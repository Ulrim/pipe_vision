"""기준정보 관리 라우터 (CLAUDE.md §5 M13, §7.4 CRUD /master/items).

변경 시 version 자동 증가, 수정 권한은 품질관리자/관리자(quality+)로 제한.
추가: /master/active — "현재 검사 오더"(발주 기반 품목/LOT/작업지시) 단일 행.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from aivis_types import (
    CalibrationRequest,
    InspectionStage,
    ItemMaster as ItemMasterSchema,
    ItemMasterCreate,
    ItemMasterUpdate,
    ItemSpecUpdate,
    LogCategory,
    Role,
)

from core import order_rev
from core.config import get_settings
from core.logging import write_log
from core.security import CurrentUser, require_min_role, require_operator_or_service
from db.base import get_db
from db.models import ActiveOrder, ItemMaster, StationConfig
from core.training import is_training_lot
from db.serialize import item_to_schema

router = APIRouter(prefix="/master/items", tags=["master"])

#: 치수 사양(기준길이·공차)을 고칠 수 있는 최소 권한.
#:
#: **작업자(operator) 로 확정**(2026-10-03 도입기업 결정). 제품 길이가 주문마다
#: 바뀌는 공정이라 오더 교체 때마다 품질관리자를 부르면 라인이 선다. 권한을
#: 여는 대신 **바꿀 수 있는 항목을 기준길이·공차·개수로 좁히고**
#: (ItemSpecUpdate), 변경은 version 증가와 감사 로그(이전값→새값)로 남긴다.
#: px→mm 보정계수와 표면 임계값은 이 경로로 전송 자체가 불가능하다.
#:
#: AIVIS_SPEC_EDIT_MIN_ROLE 은 확정 정책을 뒤집는 스위치가 아니라, 현장 정책이
#: 바뀌었을 때 재배포 없이 조일 수 있는 비상구다(quality|admin). 기본값을 코드에서
#: 바꾸지 마라 — test_item_spec.py 가 operator 기본값을 못 박아 두었다.
_SPEC_EDIT_MIN_ROLE = {
    "operator": Role.OPERATOR,
    "quality": Role.QUALITY,
    "admin": Role.ADMIN,
}.get(os.getenv("AIVIS_SPEC_EDIT_MIN_ROLE", "operator").strip().lower(), Role.OPERATOR)

#: 현장에서 작업지시를 고르는 권한(PUT/DELETE /master/active/work-order, 2026-12-02).
#: 기본 작업자 — 라인에서 작업지시가 바뀔 때마다 품질관리자를 부르면 라인이 선다(오더 교체와 같은 이유).
#: 범위는 좁다: 품목·LOT·작업지시 번호 셋을 함께 바꾸는 것뿐이고 전건 감사 로그가 남는다.
_ORDER_SELECT_MIN_ROLE = {
    "operator": Role.OPERATOR,
    "quality": Role.QUALITY,
    "admin": Role.ADMIN,
}.get(os.getenv("AIVIS_ORDER_SELECT_MIN_ROLE", "operator").strip().lower(), Role.OPERATOR)

# /master/active 는 /master/items CRUD 와 prefix 가 달라 별도 라우터로 둔다
# (같은 라우터에 넣으면 /master/items/active 가 되어 GET /master/items/{item_code}
# 와 경로가 섞인다). main.py 에서 함께 등록한다.
active_router = APIRouter(prefix="/master", tags=["master"])


class ActiveOrderIn(BaseModel):
    """PUT /master/active 본문. 발주 1건 = 품목 + LOT(+작업지시)."""

    item_code: str
    lot: Optional[str] = None
    work_order: Optional[str] = None
    #: 검사 단계(=모드) 덮어쓰기. None 이면 워커 env 기본값(스테이션 고정).
    inspection_stage: Optional[InspectionStage] = None


class ActiveStageIn(BaseModel):
    """PUT /master/active/stage 본문 — **모드만** 바꾼다.

    오더 전체(PUT /master/active)는 quality+ 인데, 모드 전환은 작업자가 라인에서
    한다(길이 스테이션에서 개수 확인으로 카메라를 돌려 세우는 식). 그래서
    바꿀 수 있는 것을 모드 하나로 좁히고 권한을 열었다 — /spec 과 같은 설계.
    """

    item_code: str
    inspection_stage: InspectionStage
    #: 주면 **그 스테이션만** 바꾼다(station_config). 비우면 전역(active_order).
    #: 2대 이상이면 반드시 줘야 한다 — 전역을 바꾸면 두 대가 같이 바뀐다.
    cam_id: Optional[str] = None


class ActiveOrderOut(ActiveOrderIn):
    """현재 검사 오더 응답. 미설정 시 엔드포인트가 JSON null 을 반환한다.

    `?cam_id=` 로 조회하면 `inspection_stage` 는 **그 스테이션에 적용될 모드**
    (station_config > active_order)이고 `stage_source` 가 어디서 왔는지 말한다.
    """

    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None
    stage_source: Optional[str] = None  # "station" | "order" | None
    #: LOT 이 수집용(TRAIN-…)인가 — KPI·통계·MES 에서 빠진다(2026-10-11).
    training: bool = False
    #: 이 품목·LOT·작업지시가 어디서 왔나(2026-12-11): "station" = 그 스테이션만의 오더,
    #: "global" = 전역 오더. `?cam_id=` 없이 조회하면 항상 "global".
    order_source: Optional[str] = None
    #: 연속 NG 알람 임계값(AIVIS_CONSEC_NG_THRESHOLD, 2026-12-11) — 화면이 숫자를 박아 두지 않게.
    consecutive_ng_threshold: Optional[int] = None


class StationOut(BaseModel):
    cam_id: str
    inspection_stage: Optional[str] = None
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None
    #: 그 스테이션만의 오더(2026-12-11). 셋 다 null 이면 전역 오더를 따른다.
    item_code: Optional[str] = None
    lot: Optional[str] = None
    work_order: Optional[str] = None
    order_updated_by: Optional[str] = None
    order_updated_at: Optional[datetime] = None


def station_has_order(station: Optional[StationConfig]) -> bool:
    """그 스테이션만의 오더가 있나(없으면 전역 오더를 따른다)."""
    return station is not None and bool(station.item_code)


def _active_out(row: Optional[ActiveOrder],
                station: Optional[StationConfig] = None) -> Optional[ActiveOrderOut]:
    """그 스테이션에 적용되는 오더. 품목·LOT·작업지시: 스테이션 오더 > 전역 오더.
    모드: station_config > active_order. 전역도 스테이션 오더도 없으면 None."""
    stage = row.inspection_stage if row is not None else None
    source = "order" if stage else None
    if station is not None and station.inspection_stage:
        stage, source = station.inspection_stage, "station"
    if station_has_order(station):
        item, lot, wo = station.item_code, station.lot, station.work_order
        by, at, order_source = station.order_updated_by, station.order_updated_at, "station"
    elif row is not None:
        item, lot, wo = row.item_code, row.lot, row.work_order
        by, at, order_source = row.updated_by, row.updated_at, "global"
    else:
        return None
    return ActiveOrderOut(
        item_code=item,
        lot=lot,
        work_order=wo,
        inspection_stage=stage,
        stage_source=source,
        updated_by=by,
        updated_at=at,
        training=is_training_lot(lot),
        order_source=order_source,
        consecutive_ng_threshold=get_settings().consec_ng_threshold,
    )


def _station_out(row: StationConfig) -> StationOut:
    return StationOut(cam_id=row.cam_id, inspection_stage=row.inspection_stage,
                      updated_by=row.updated_by, updated_at=row.updated_at,
                      item_code=row.item_code, lot=row.lot, work_order=row.work_order,
                      order_updated_by=row.order_updated_by,
                      order_updated_at=row.order_updated_at)


@active_router.get("/active", response_model=Optional[ActiveOrderOut])
def get_active_order(
    db: Session = Depends(get_db),
    cam_id: Optional[str] = None,
    _user: CurrentUser = Depends(require_operator_or_service),
):
    """현재 검사 오더 조회. 미설정이면 200 + JSON null (404 아님 — 분기 단순화).

    발주마다 품목(모양/외경/개수)·절단 길이가 달라지므로, 워커가 이 값을
    폴링(핫리로드 주기, 기본 15s)해 재시작 없이 품목/LOT/작업지시를 전환한다.
    미설정이면 워커는 기존 env(AIVIS_ITEM_CODE/AIVIS_LOT) 동작을 유지한다.
    """
    row = db.get(ActiveOrder, 1)
    station = db.get(StationConfig, cam_id) if cam_id else None
    # 전역 오더도 그 스테이션만의 오더도 없으면 null — 스테이션 모드만 있어도 품목 없는 오더
    # 응답은 만들지 않는다. 모드만 필요한 쪽은 /master/stations/{cam_id} 를 본다.
    return _active_out(row, station)


@active_router.get("/stations", response_model=list[StationOut])
def list_stations(
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.OPERATOR)),
):
    """스테이션별 설정(현재는 모드). 모니터·HMI 가 2대 이상을 구분해 보여줄 때."""
    rows = db.execute(select(StationConfig).order_by(StationConfig.cam_id)).scalars().all()
    return [_station_out(r) for r in rows]


@active_router.get("/stations/{cam_id}", response_model=Optional[StationOut])
def get_station(
    cam_id: str,
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.OPERATOR)),
):
    """한 스테이션의 모드. 미설정이면 200 + null(워커는 전역/env 로 떨어진다)."""
    row = db.get(StationConfig, cam_id)
    return _station_out(row) if row else None


@active_router.delete("/stations/{cam_id}", status_code=status.HTTP_204_NO_CONTENT)
def clear_station(
    cam_id: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(_SPEC_EDIT_MIN_ROLE)),
):
    """스테이션별 모드 해제 → 그 스테이션은 다시 전역(오더) 모드/env 를 따른다.

    없는 스테이션이어도 204(멱등). 작업자 권한(= 모드 변경과 같은 정책).
    """
    row = db.get(StationConfig, cam_id)
    if row:
        before = row.inspection_stage
        if station_has_order(row):
            # 그 스테이션만의 오더가 걸려 있으면 모드만 비운다 — 행을 지우면 오더까지 사라져
            # 그 스테이션이 말없이 전역 오더(다른 LOT)로 넘어간다(2026-12-11).
            row.inspection_stage = None
            row.updated_by = user.username
            row.updated_at = datetime.now(timezone.utc)
        else:
            db.delete(row)
        write_log(
            db,
            category=LogCategory.USER,
            message=f"master.active.stage clear [station={cam_id}] {before}→(global) by={user.username}",
            payload={"scope": f"station={cam_id}", "cam_id": cam_id,
                     "before": before, "after": None},
            commit=False,
        )
        db.commit()
        order_rev.bump()


@active_router.delete("/stations/{cam_id}/order", response_model=Optional[ActiveOrderOut])
def clear_station_order(
    cam_id: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(_ORDER_SELECT_MIN_ROLE)),
):
    """그 스테이션만의 오더를 없앤다 → 다시 **전역 오더를 따른다**(2026-12-11, 작업자 권한).

    작업지시를 끝냈을 때 쓰는 `DELETE /master/active/work-order` 와 다르다 — 그쪽은 LOT·작업지시만
    비우고 스테이션 오더는 남긴다(전역의 다른 LOT 으로 말없이 넘어가지 않게). 모드는 그대로.
    없는 스테이션이어도 200(멱등). 응답은 이제 그 스테이션에 적용되는 오더(없으면 null).
    """
    station = db.get(StationConfig, cam_id)
    if station_has_order(station):
        before = {"item_code": station.item_code, "lot": station.lot,
                  "work_order": station.work_order}
        station.item_code = station.lot = station.work_order = None
        station.order_updated_by = user.username
        station.order_updated_at = datetime.now(timezone.utc)
        write_log(
            db,
            category=LogCategory.USER,
            message=(f"master.active.work-order follow-global [station={cam_id}] "
                     f"{before['work_order']} lot={before['lot']} by={user.username}"),
            payload={"scope": f"station={cam_id}", "cam_id": cam_id, "before": before,
                     "after": None},
            commit=False,
        )
        db.commit()
        order_rev.bump()
    return _active_out(db.get(ActiveOrder, 1), db.get(StationConfig, cam_id))


@active_router.put("/active", response_model=ActiveOrderOut)
def put_active_order(
    body: ActiveOrderIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(Role.QUALITY)),
):
    """현재 검사 오더 설정(단일 행 upsert, quality+).

    품목이 기준정보에 없으면 404. 저장 후 워커가 15초 내 자동 전환한다.
    """
    if not db.get(ItemMaster, body.item_code):
        raise HTTPException(status_code=404, detail="품목 없음(기준정보 먼저 등록)")
    row = db.get(ActiveOrder, 1)
    if not row:
        row = ActiveOrder(id=1)
        db.add(row)
    row.item_code = body.item_code
    row.lot = body.lot
    row.work_order = body.work_order
    # 모드는 보낼 때만 바꾼다(2026-10-14). MES '검사기에 오더 내리기'·기준정보 오더 폼은
    # 품목·LOT·작업지시만 보내는데, 그때 전역 모드가 기본값으로 지워지면 안 된다.
    # 지우려면 inspection_stage 를 null 로 보낸다.
    if "inspection_stage" in body.model_fields_set:
        stage = body.inspection_stage
        row.inspection_stage = stage.value if stage is not None else None
    row.updated_by = user.username
    row.updated_at = datetime.now(timezone.utc)
    write_log(
        db,
        category=LogCategory.USER,
        message=(
            f"master.active {body.item_code} lot={body.lot} "
            f"wo={body.work_order} stage={row.inspection_stage} by={user.username}"
        ),
        commit=False,
    )
    db.commit()
    db.refresh(row)
    order_rev.bump()
    return _active_out(row)


class WorkOrderSelectIn(BaseModel):
    """작업지시 선택(현장) — 품목·LOT·작업지시 번호 셋 다 있어야 한다."""

    item_code: str = Field(..., min_length=1)
    lot: str = Field(..., min_length=1)
    work_order: str = Field(..., min_length=1)
    #: 주면 **그 스테이션만** 바꾼다(2026-12-11). 비우면 전역(스테이션 오더가 없는 모든 스테이션).
    #: 2대 이상이고 라인마다 다른 LOT 을 볼 수 있으면(절단=다음 LOT, 크레이트=앞 LOT) 줘야 한다.
    cam_id: Optional[str] = None


@active_router.put("/active/work-order", response_model=ActiveOrderOut)
def select_work_order(
    body: WorkOrderSelectIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(_ORDER_SELECT_MIN_ROLE)),
):
    """현장에서 작업지시를 고른다(2026-12-02, 작업자 권한).

    작업자 화면(HMI)이 MES 의 작업지시 목록에서 하나를 고르면 그 품목·LOT·작업지시 번호로
    검사 오더를 바꾼다. 종전엔 `PUT /master/active`(품질관리자)뿐이라, 라인에서 작업지시가
    바뀔 때마다 사무실 PC 에서 다른 계정으로 눌러야 했다.

    오더 교체(/spec)와 같은 원칙 — **권한을 넓히는 대신 범위를 좁힌다**: 셋 다 있어야 하고
    (빈 LOT·빈 작업지시로 지울 수 없다), 검사 모드는 건드리지 않으며, 이전값→새값을 감사
    로그로 남긴다. 조이려면 `AIVIS_ORDER_SELECT_MIN_ROLE=quality|admin`.
    """
    item = body.item_code.strip()
    if not db.get(ItemMaster, item):
        raise HTTPException(status_code=404, detail="품목 없음(검사 기준정보에 먼저 등록)")
    now = datetime.now(timezone.utc)
    cam = (body.cam_id or "").strip()
    row = db.get(ActiveOrder, 1)
    if cam:
        # 그 스테이션만. 전역 오더와 다른 스테이션은 건드리지 않는다(2026-12-11).
        station = db.get(StationConfig, cam)
        if station is None:
            station = StationConfig(cam_id=cam)
            db.add(station)
        before = {"item_code": station.item_code, "lot": station.lot,
                  "work_order": station.work_order}
        station.item_code, station.lot, station.work_order = (
            item, body.lot.strip(), body.work_order.strip())
        station.order_updated_by = user.username
        station.order_updated_at = now
        after = {"item_code": station.item_code, "lot": station.lot,
                 "work_order": station.work_order}
        write_log(
            db,
            category=LogCategory.USER,
            message=(f"master.active.work-order [station={cam}] "
                     f"{before['work_order']}→{after['work_order']} "
                     f"lot={after['lot']} item={after['item_code']} by={user.username}"),
            payload={"scope": f"station={cam}", "cam_id": cam, "before": before, "after": after},
            commit=False,
        )
        db.commit()
        db.refresh(station)
        order_rev.bump()
        return _active_out(row, station)
    if not row:
        row = ActiveOrder(id=1)
        db.add(row)
    before = {"item_code": row.item_code, "lot": row.lot, "work_order": row.work_order}
    row.item_code, row.lot, row.work_order = item, body.lot.strip(), body.work_order.strip()
    row.updated_by = user.username
    row.updated_at = now
    after = {"item_code": row.item_code, "lot": row.lot, "work_order": row.work_order}
    write_log(
        db,
        category=LogCategory.USER,
        message=(f"master.active.work-order {before['work_order']}→{after['work_order']} "
                 f"lot={after['lot']} item={after['item_code']} by={user.username}"),
        payload={"scope": "global", "before": before, "after": after},
        commit=False,
    )
    db.commit()
    db.refresh(row)
    order_rev.bump()
    return _active_out(row)


@active_router.delete("/active/work-order", response_model=Optional[ActiveOrderOut])
def release_work_order(
    work_order: Optional[str] = None,
    cam_id: Optional[str] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(_ORDER_SELECT_MIN_ROLE)),
):
    """작업지시를 검사기에서 뗀다(2026-12-02, 작업자 권한) — 작업지시를 완료·취소했을 때.

    LOT·작업지시 번호만 비운다(품목·검사 모드는 그대로). 안 떼면 끝난 작업지시의 LOT 으로
    검사 결과가 계속 쌓인다.

    무엇을 떼나(2026-12-11 스테이션별 오더):
    - `work_order` 를 주면 **그 번호가 걸린 곳 전부**(전역 오더 + 그 번호가 걸린 모든 스테이션)에서
      뗀다 — 끝난 작업지시가 어느 스테이션에도 남지 않게. 그사이 다른 작업지시로 바뀐 곳은 그대로.
    - `work_order` 없이 `cam_id` 만 주면 그 스테이션에 지금 적용 중인 것(스테이션 오더가 있으면
      그것, 없으면 전역)을 뗀다.
    - 둘 다 없으면 전역 오더를 뗀다(종전).
    스테이션 오더는 LOT·작업지시만 비우고 **남긴다** — 지우면 그 스테이션이 말없이 전역의 다른
    LOT 으로 넘어간다. 전역을 따르게 하려면 `DELETE /master/stations/{cam_id}/order`.
    응답은 `cam_id`(없으면 전역)에 지금 적용되는 오더. 아무것도 없으면 null.
    """
    row = db.get(ActiveOrder, 1)
    asked = db.get(StationConfig, cam_id) if cam_id else None
    now = datetime.now(timezone.utc)
    released: list[dict] = []

    def _release_global() -> None:
        if row is None or (row.lot is None and row.work_order is None):
            return
        released.append({"scope": "global", "lot": row.lot, "work_order": row.work_order})
        row.lot, row.work_order = None, None
        row.updated_by = user.username
        row.updated_at = now

    def _release_station(st: StationConfig) -> None:
        if st.lot is None and st.work_order is None:
            return
        released.append({"scope": f"station={st.cam_id}", "lot": st.lot,
                         "work_order": st.work_order})
        st.lot, st.work_order = None, None
        st.order_updated_by = user.username
        st.order_updated_at = now

    if work_order is not None:
        if row is not None and (row.work_order or "") == work_order:
            _release_global()
        for st in db.execute(
            select(StationConfig).where(StationConfig.work_order == work_order)
        ).scalars().all():
            if station_has_order(st):
                _release_station(st)
    elif station_has_order(asked):
        _release_station(asked)
    else:
        _release_global()

    for rel in released:
        write_log(
            db,
            category=LogCategory.USER,
            message=(f"master.active.work-order release [{rel['scope']}] {rel['work_order']} "
                     f"lot={rel['lot']} by={user.username}"),
            payload={"scope": rel["scope"],
                     "before": {"lot": rel["lot"], "work_order": rel["work_order"]},
                     "after": {"lot": None, "work_order": None}},
            commit=False,
        )
    if released:
        db.commit()
        order_rev.bump()
    return _active_out(db.get(ActiveOrder, 1), db.get(StationConfig, cam_id) if cam_id else None)


@active_router.put("/active/stage", response_model=ActiveOrderOut)
def put_active_stage(
    body: ActiveStageIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(_SPEC_EDIT_MIN_ROLE)),
):
    """검사 모드(단계)만 바꾼다. 작업자 권한(= /spec 과 같은 정책).

    활성 오더가 없으면 품목으로 새로 만든다(LOT/작업지시는 비움) — 모드를
    바꾸려는데 "오더부터 설정하라" 고 막으면 벤치에서 아무것도 못 한다.
    품목이 기준정보에 없으면 404. 워커가 15초 내 자동 전환한다.
    """
    if not db.get(ItemMaster, body.item_code):
        raise HTTPException(status_code=404, detail="품목 없음(기준정보 먼저 등록)")
    row = db.get(ActiveOrder, 1)
    if not row:
        row = ActiveOrder(id=1, item_code=body.item_code)
        db.add(row)
    now = datetime.now(timezone.utc)
    station: Optional[StationConfig] = None

    if body.cam_id:
        # 스테이션 하나만. 전역(active_order.inspection_stage)은 건드리지 않는다.
        station = db.get(StationConfig, body.cam_id)
        if station is None:
            station = StationConfig(cam_id=body.cam_id)
            db.add(station)
        before = station.inspection_stage
        station.inspection_stage = body.inspection_stage.value
        station.updated_by = user.username
        station.updated_at = now
        scope = f"station={body.cam_id}"
        after = station.inspection_stage
    else:
        before = row.inspection_stage
        row.inspection_stage = body.inspection_stage.value
        scope = "global"
        after = row.inspection_stage

    if not station_has_order(station):
        # 그 스테이션만의 오더가 있으면 화면이 보낸 품목은 그 스테이션 것이다 — 전역 오더의
        # 품목을 덮어쓰면 다른 스테이션이 엉뚱한 기준으로 검사한다(2026-12-11).
        row.item_code = body.item_code
        row.updated_by = user.username
        row.updated_at = now
    write_log(
        db,
        category=LogCategory.USER,
        message=(
            f"master.active.stage {body.item_code} [{scope}] {before}→{after} "
            f"by={user.username}"
        ),
        payload={"scope": scope, "cam_id": body.cam_id, "before": before, "after": after},
        commit=False,
    )
    db.commit()
    db.refresh(row)
    if station is not None:
        db.refresh(station)
    order_rev.bump()
    return _active_out(row, station)


@active_router.delete("/active", status_code=status.HTTP_204_NO_CONTENT)
def clear_active_order(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(Role.QUALITY)),
):
    """현재 검사 오더(전역) 해제(quality+).

    워커는 다음 확인 때 LOT·작업지시를 떼고 env LOT(`AIVIS_LOT`, 없으면 날짜)으로 찍는다 — 해제된
    작업지시로 실적이 계속 쌓이지 않게(2026-12-11, 종전엔 워커가 마지막 값을 끝까지 유지했다).
    품목·검사 모드는 바꾸지 않는다(검사 중인 제품의 기준이 갑자기 바뀌면 전부 NG 가 된다).
    스테이션만의 오더가 걸린 스테이션은 그대로다.
    """
    row = db.get(ActiveOrder, 1)
    if row:
        db.delete(row)
        write_log(
            db,
            category=LogCategory.USER,
            message=f"master.active clear by={user.username}",
            commit=False,
        )
        db.commit()
        order_rev.bump()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("", response_model=list[ItemMasterSchema])
def list_items(
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.OPERATOR)),
):
    """기준정보 목록 조회. 로그인 필요(operator+)."""
    rows = db.execute(select(ItemMaster).order_by(ItemMaster.item_code)).scalars().all()
    return [item_to_schema(r) for r in rows]


@router.get("/{item_code}", response_model=ItemMasterSchema)
def get_item(
    item_code: str,
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_operator_or_service),
):
    """기준정보 단건 조회. 로그인(operator+) 또는 검사워커 서비스 토큰."""
    row = db.get(ItemMaster, item_code)
    if not row:
        raise HTTPException(status_code=404, detail="품목 없음")
    return item_to_schema(row)


@router.post("", response_model=ItemMasterSchema, status_code=status.HTTP_201_CREATED)
def create_item(
    body: ItemMasterCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(Role.QUALITY)),
):
    if db.get(ItemMaster, body.item_code):
        raise HTTPException(status_code=409, detail="이미 존재하는 품목")
    row = ItemMaster(
        item_code=body.item_code,
        item_name=body.item_name,
        ref_length_mm=body.ref_length_mm,
        tol_plus_mm=body.tol_plus_mm,
        tol_minus_mm=body.tol_minus_mm,
        px_to_mm_scale=body.px_to_mm_scale,
        oil_threshold=body.oil_threshold,
        discolor_threshold=body.discolor_threshold,
        scratch_threshold=body.scratch_threshold,
        capture_recipe=body.capture_recipe,
        expected_count=body.expected_count,
        outer_diameter_mm=body.outer_diameter_mm,
        version=1,
        updated_by=user.username,
        updated_at=datetime.now(timezone.utc),
    )
    db.add(row)
    write_log(
        db,
        category=LogCategory.USER,
        message=f"master.create {body.item_code} by={user.username}",
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return item_to_schema(row)


@router.put("/{item_code}", response_model=ItemMasterSchema)
def update_item(
    item_code: str,
    body: ItemMasterUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(Role.QUALITY)),
):
    """부분 갱신. 변경 시 version 증가 + updated_by/at 기록(변경 이력)."""
    row = db.get(ItemMaster, item_code)
    if not row:
        raise HTTPException(status_code=404, detail="품목 없음")
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="변경할 항목 없음")
    for field, value in changes.items():
        setattr(row, field, value)
    row.version = (row.version or 1) + 1
    row.updated_by = user.username
    row.updated_at = datetime.now(timezone.utc)
    write_log(
        db,
        category=LogCategory.USER,
        message=f"master.update {item_code} v{row.version} by={user.username}",
        payload={"changes": list(changes.keys())},
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return item_to_schema(row)




@router.put("/{item_code}/spec", response_model=ItemMasterSchema)
def update_item_spec(
    item_code: str,
    body: ItemSpecUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(_SPEC_EDIT_MIN_ROLE)),
):
    """오더 교체용 치수 사양 변경 — 기준길이·공차만.

    전체 갱신(PUT /{item_code})과 달리 px→mm 보정계수나 표면 임계값은 건드릴
    수 없다. 라인에서 급히 바꾸다 엉뚱한 값을 흔드는 사고를 막기 위함이다.

    감사 로그에 **이전값과 새값을 함께** 남긴다. 판정 결과가 이상할 때 "언제
    누가 무엇을 얼마에서 얼마로 바꿨나" 를 되짚을 수 있어야 한다.
    """
    row = db.get(ItemMaster, item_code)
    if not row:
        raise HTTPException(status_code=404, detail="품목 없음")

    before = {
        "ref_length_mm": float(row.ref_length_mm),
        "tol_plus_mm": float(row.tol_plus_mm),
        "tol_minus_mm": float(row.tol_minus_mm),
    }
    after = {
        "ref_length_mm": float(body.ref_length_mm),
        "tol_plus_mm": float(body.tol_plus_mm),
        "tol_minus_mm": float(body.tol_minus_mm),
    }
    if body.expected_count is not None:
        before["expected_count"] = int(row.expected_count or 1)
        after["expected_count"] = int(body.expected_count)
    if before == after:
        # 값이 같으면 version 을 올리지 않는다 — 이력이 의미 없는 줄로 불어난다.
        return item_to_schema(row)

    row.ref_length_mm = after["ref_length_mm"]
    row.tol_plus_mm = after["tol_plus_mm"]
    row.tol_minus_mm = after["tol_minus_mm"]
    if body.expected_count is not None:
        row.expected_count = int(body.expected_count)
    row.version = (row.version or 1) + 1
    row.updated_by = user.username
    row.updated_at = datetime.now(timezone.utc)
    write_log(
        db,
        category=LogCategory.USER,
        message=(
            f"master.spec {item_code} v{row.version} "
            f"{before['ref_length_mm']}→{after['ref_length_mm']}mm "
            f"(+{after['tol_plus_mm']}/-{after['tol_minus_mm']}) by={user.username}"
        ),
        payload={"before": before, "after": after},
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return item_to_schema(row)


@router.post("/{item_code}/calibrate", response_model=ItemMasterSchema)
def calibrate_item(
    item_code: str,
    body: CalibrationRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(Role.QUALITY)),
):
    """웹 자기보정: px_to_mm_scale := 기존 scale × (actual_mm / measured_mm).

    기준품(알려진 실제 길이)을 검사해 시스템 측정값 measured_mm 와 실제값
    actual_mm 을 입력하면 스케일을 보정한다. version 증가 + updated_by/at 기록.
    measured_mm/actual_mm ≤ 0 은 스키마(gt=0)에서 422로 거부.
    """
    row = db.get(ItemMaster, item_code)
    if not row:
        raise HTTPException(status_code=404, detail="품목 없음")
    old_scale = float(row.px_to_mm_scale)
    new_scale = old_scale * (body.actual_mm / body.measured_mm)
    row.px_to_mm_scale = new_scale
    row.version = (row.version or 1) + 1
    row.updated_by = user.username
    row.updated_at = datetime.now(timezone.utc)
    write_log(
        db,
        category=LogCategory.USER,
        message=f"master.calibrate {item_code} v{row.version} by={user.username}",
        payload={
            "old_scale": old_scale,
            "new_scale": new_scale,
            "measured_mm": body.measured_mm,
            "actual_mm": body.actual_mm,
        },
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return item_to_schema(row)


@router.delete("/{item_code}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(
    item_code: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_min_role(Role.ADMIN)),
):
    """품목 삭제(관리자 전용)."""
    row = db.get(ItemMaster, item_code)
    if not row:
        raise HTTPException(status_code=404, detail="품목 없음")
    db.delete(row)
    write_log(
        db,
        category=LogCategory.USER,
        message=f"master.delete {item_code} by={user.username}",
        commit=False,
    )
    db.commit()
