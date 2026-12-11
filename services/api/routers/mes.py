"""MES 연계 REST 엔드포인트 (CLAUDE.md §7.3, §7.4).

- POST /mes/quality    : REST 모드 MES 연계 수신 + 멱등 스테이징(서비스 토큰).
- GET  /mes/status     : 연계 상태(총건수·연계·수신 확인·미전송·보류·마지막 오류). 로그인 사용자.
- POST /mes/retry-held : 보류 행 수동 재전송. 관리자.

멱등키 = lot|item_code|inspected_at|cam_id|tube_index (5요소 — 다발의 튜브마다 한 행).
워치독·재시도 규칙은 mes/watchdog.py, docs/MES_INTERFACE.md §1.2.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from aivis_types import InspectionResult, LogCategory, Role

from core.inspection_service import make_idem_key
from core.logging import write_log
from core.security import CurrentUser, get_current_user, require_internal, require_min_role
from db.base import get_db
from db.models import MesQualityIf
from mes.adapter import retry_held, staging_values
from mes.watchdog import get_linkage_status

router = APIRouter(prefix="/mes", tags=["mes"])


class MesStatusOut(BaseModel):
    """GET /mes/status 응답 — mes.watchdog.LinkageStatus 그대로."""

    total: int
    synced: int
    pending: int
    rate: float
    mode: str
    consumed: int
    consumed_rate: float
    held: int
    oldest_pending_age_s: Optional[float] = None
    oldest_unconsumed_age_s: Optional[float] = None
    last_error: Optional[str] = None
    consecutive_failures: int = 0
    effective_mode: str
    rate_basis: str
    # ---- 2026-12-11: 화면용 요약(뜻은 mes.watchdog.LinkageStatus) ----
    state: str = "ok"            # ok|pending|held|stalled|outage|watchdog_down|unconfigured|fake
    message: str = ""            # 그 상태를 현장 말로 한 줄
    unconsumed: int = 0          # 적재됐는데 MES 가 아직 안 가져간 건수(table)
    watchdog_running: Optional[bool] = None       # None = 이 프로세스에서 돌지 않는다
    watchdog_last_cycle_age_s: Optional[float] = None


class RetryHeldOut(BaseModel):
    held: int          # 재전송 전 보류 건수
    attempted: int     # 시도한 건수(상대 장애를 만나면 거기서 멈춘다)
    synced: int        # 연계된 건수(보류 해제)
    still_held: int    # 여전히 보류
    outage: int        # 1 = 상대 장애로 중단


@router.post("/quality", dependencies=[Depends(require_internal)])
def mes_quality(body: InspectionResult, db: Session = Depends(get_db)):
    """REST 모드 MES 연계 수신. 멱등키로 중복 적재 방지.

    내부 가드(2026-10-15): 종전엔 인증이 전혀 없어, 공개된 클라우드 API 에서는 누구나 연계
    표에 행을 넣고 MES 가 그것을 품질이력으로 가져갈 수 있었다. POST /inspection 과 같은
    서비스 토큰을 요구한다(토큰 미설정 사내 구성은 종전대로).

    적재 필드는 `mes.adapter.staging_values` 한 곳에서 정한다(2026-12-01) — 종전엔 여기서
    12개만 따로 적어, 단계·튜브 번호·재확인·크레이트 개수가 빠진 행이 들어갔다.
    """
    idem = make_idem_key(body)
    exists = db.execute(
        select(MesQualityIf).where(MesQualityIf.idem_key == idem)
    ).scalar_one_or_none()
    if exists:
        return {"status": "duplicate", "idem_key": idem, "id": exists.id}

    row = MesQualityIf(**staging_values(body), idem_key=idem)
    db.add(row)
    write_log(db, category=LogCategory.MES, message=f"mes.rest staged {idem}", commit=False)
    db.commit()
    db.refresh(row)
    return {"status": "staged", "idem_key": idem, "id": row.id}


@router.get("/status", response_model=MesStatusOut)
def mes_status(db: Session = Depends(get_db),
               _user: CurrentUser = Depends(get_current_user)):
    """연계 상태. 현장에서 로그 없이 연계가 도는지 본다(2026-12-01).

    - pending 이 줄지 않고 consecutive_failures > 0 → 상대(MES) 장애. last_error 를 본다.
    - held > 0 → MES 가 계속 거부하는 행이 있다. 원인을 고친 뒤 POST /mes/retry-held.
    - table 모드에서 oldest_unconsumed_age_s 가 계속 커진다 → MES 폴러가 멈췄다.
    """
    return MesStatusOut(**get_linkage_status(db).as_dict())


@router.post("/retry-held", response_model=RetryHeldOut)
def mes_retry_held(db: Session = Depends(get_db),
                   user: CurrentUser = Depends(require_min_role(Role.ADMIN))):
    """보류 행을 지금 한 번씩 다시 보낸다(관리자). 원인을 고친 뒤에 누른다."""
    result = retry_held(db)
    write_log(
        db, category=LogCategory.USER,
        message=f"MES 보류 수동 재전송 by {user.username}: {result}",
        payload={"event": "retry_held", **result, "by": user.username},
    )
    return RetryHeldOut(**result)
