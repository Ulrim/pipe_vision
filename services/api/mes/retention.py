"""연계 표(mes_quality_if) 보관기한 정리 (2026-12-11, docs/MES_INTERFACE.md §6.4).

연계 표는 **줄(queue)** 이다 — MES 가 가져간(consumed) 행은 할 일이 끝났다. 그런데 지우는 규칙이
없어 검사 표와 같은 속도로 영원히 커졌다(행당 약 310바이트 — 검사 표와 비슷한 크기라 DB 증가분의
절반 가까이가 이 표다).

무엇을 지우나 — 아래를 **모두** 만족하는 행만:
- MES 가 가져갔다(`consumed=true`) — 안 가져간 행은 기한이 지나도 절대 지우지 않는다.
- 보류가 아니다(`held` 아님).
- 검사 행이 연계 완료다(`inspection.mes_synced=true`) — 재전송 대상이면 남긴다.
- 가져간 지(`consumed_at`, 없으면 적재 시각) `MES_IF_RETENTION_DAYS` 일이 지났다.

지우기 전에 그 행의 수신 시각을 검사 행(`inspection.mes_consumed_at`)에 옮겨 적는다. KPI·연계 상태·
증빙의 'MES 수신 확인' 은 "연계 행이 consumed 이거나, 연계 행이 없고 사본이 있다" 로 세므로 정리
전후로 숫자가 달라지지 않는다. 정리된 검사를 나중에 재확인하면 연계 행을 다시 만든다
(`mes.adapter.restage_after_review`) — MES 는 같은 멱등키로 갱신한다.

기본은 **끔**(`MES_IF_RETENTION_DAYS=0`). 켜면 워치독이 `MES_IF_RETENTION_INTERVAL_S`(기본 1시간)마다
한 번, 한 번에 `MES_IF_RETENTION_BATCH`(기본 5000)행씩 지운다 — 한꺼번에 지워 DB 를 오래 잠그지 않는다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from db.models import Inspection, MesQualityIf
from mes.config import MesConfig, get_mes_config

_CHUNK = 500  # sqlite 변수 상한 회피


def prune_consumed(
    db: Session,
    *,
    cfg: MesConfig | None = None,
    now: Optional[datetime] = None,
    retention_days: Optional[float] = None,
    batch: Optional[int] = None,
) -> int:
    """보관기한이 지난 '수신 끝난' 연계 행을 지운다. 지운 행 수를 돌려준다(꺼져 있으면 0)."""
    cfg = cfg or get_mes_config()
    days = cfg.if_retention_days if retention_days is None else retention_days
    if days <= 0:
        return 0
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    limit = max(1, int(batch if batch is not None else cfg.if_retention_batch))

    rows = db.execute(
        select(MesQualityIf.id, MesQualityIf.inspection_id, MesQualityIf.consumed_at,
               MesQualityIf.created_at)
        .outerjoin(Inspection, Inspection.id == MesQualityIf.inspection_id)
        .where(
            MesQualityIf.consumed.is_(True),
            MesQualityIf.held.is_not(True),
            func.coalesce(MesQualityIf.consumed_at, MesQualityIf.created_at) < cutoff,
            # 검사 행이 없는 연계 행(POST /mes/quality 로 받은 것)은 연계 표시가 따로 없다.
            or_(MesQualityIf.inspection_id.is_(None), Inspection.mes_synced.is_(True)),
        )
        .order_by(MesQualityIf.id)
        .limit(limit)
    ).all()
    if not rows:
        return 0

    ids = [r[0] for r in rows]
    for i in range(0, len(ids), _CHUNK):
        # consumed 를 다시 확인한다 — 고르고 지우는 사이 재확인으로 되돌려진 행은 지우지 않는다.
        db.execute(delete(MesQualityIf).where(
            MesQualityIf.id.in_(ids[i:i + _CHUNK]), MesQualityIf.consumed.is_(True)))
    kept: set[int] = set()
    for i in range(0, len(ids), _CHUNK):
        kept.update(sid for (sid,) in db.execute(
            select(MesQualityIf.id).where(MesQualityIf.id.in_(ids[i:i + _CHUNK]))).all())
    # 실제로 지워진 행만 수신 시각을 검사 행에 옮겨 적는다(같은 트랜잭션 — 둘 중 하나만 되는 일은 없다).
    for sid, iid, consumed_at, created_at in rows:
        if sid in kept or iid is None:
            continue
        db.execute(
            update(Inspection).where(Inspection.id == iid)
            .values(mes_consumed_at=consumed_at or created_at or now)
        )
    db.commit()
    return len(ids) - len(kept)
