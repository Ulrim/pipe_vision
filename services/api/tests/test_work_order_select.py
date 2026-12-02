"""현장에서 작업지시 고르기·떼기 (2026-12-02) — PUT/DELETE /master/active/work-order.

작업자 화면(HMI)이 MES 작업지시 목록에서 고른 것을 검사 오더로 건다. 작업자 권한이지만
범위가 좁다: 품목·LOT·작업지시 번호 셋을 함께 바꾸는 것뿐, 검사 모드는 그대로, 감사 로그.
"""
from __future__ import annotations

from db.base import SessionLocal
from db.models import SysLog

_ITEM = "HPWOSEL"
_URL = "/master/active/work-order"


def _item(client, auth, code=_ITEM):
    r = client.post("/master/items", headers=auth("qa1"), json={
        "item_code": code, "item_name": "wo select", "ref_length_mm": 250.0,
        "tol_plus_mm": 0.1, "tol_minus_mm": 0.1, "px_to_mm_scale": 0.1,
    })
    assert r.status_code in (201, 409), r.text


def test_operator_selects_work_order_and_stage_is_kept(client, auth):
    _item(client, auth)
    # 품질관리자가 전역 모드를 정해 둔 상태
    r = client.put("/master/active", headers=auth("qa1"), json={
        "item_code": _ITEM, "lot": "OLD-LOT", "work_order": "WO-OLD",
        "inspection_stage": "CUT_LENGTH"})
    assert r.status_code == 200, r.text

    assert client.put(_URL, json={"item_code": _ITEM, "lot": "L-1", "work_order": "WO-1"}
                      ).status_code == 401
    r = client.put(_URL, headers=auth("op1"),
                   json={"item_code": _ITEM, "lot": " L-20261202-01 ", "work_order": "WO-20261202-001"})
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["item_code"], got["lot"], got["work_order"]) == (
        _ITEM, "L-20261202-01", "WO-20261202-001")
    assert got["inspection_stage"] == "CUT_LENGTH", "검사 모드는 건드리지 않는다"
    assert got["updated_by"] == "op1"
    # 워커가 읽는 값
    act = client.get("/master/active", headers=auth("op1")).json()
    assert (act["lot"], act["work_order"]) == ("L-20261202-01", "WO-20261202-001")

    db = SessionLocal()
    try:
        log = db.query(SysLog).filter(SysLog.message.like("master.active.work-order WO-OLD→%")
                                      ).order_by(SysLog.id.desc()).first()
        assert log is not None and log.category == "user"
        assert log.payload["before"]["lot"] == "OLD-LOT"
        assert log.payload["after"]["work_order"] == "WO-20261202-001"
    finally:
        db.close()


def test_select_requires_all_three_and_known_item(client, auth):
    _item(client, auth)
    h = auth("op1")
    for body in (
        {"item_code": _ITEM, "lot": "", "work_order": "WO-1"},
        {"item_code": _ITEM, "lot": "L-1", "work_order": ""},
        {"item_code": _ITEM, "lot": "L-1"},
        {"lot": "L-1", "work_order": "WO-1"},
    ):
        assert client.put(_URL, headers=h, json=body).status_code == 422, body
    r = client.put(_URL, headers=h, json={"item_code": "NO-SUCH", "lot": "L-1", "work_order": "WO-1"})
    assert r.status_code == 404 and "품목" in r.json()["detail"]


def test_release_clears_lot_and_work_order_only(client, auth):
    _item(client, auth)
    client.put("/master/active", headers=auth("qa1"), json={
        "item_code": _ITEM, "lot": "L-9", "work_order": "WO-9", "inspection_stage": "CRATE_COUNT"})
    # 다른 작업지시 번호를 대면 건드리지 않는다(그사이 바뀐 경우)
    r = client.delete(_URL, headers=auth("op1"), params={"work_order": "WO-OTHER"})
    assert r.status_code == 200 and r.json()["work_order"] == "WO-9"
    r = client.delete(_URL, headers=auth("op1"), params={"work_order": "WO-9"})
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["item_code"], got["lot"], got["work_order"]) == (_ITEM, None, None)
    assert got["inspection_stage"] == "CRATE_COUNT"
    # 두 번 눌러도 같다
    assert client.delete(_URL, headers=auth("op1")).json()["work_order"] is None
    assert client.delete(_URL).status_code == 401


def test_full_active_put_still_needs_quality(client, auth):
    """넓은 경로(PUT /master/active)는 그대로 품질관리자 이상."""
    _item(client, auth)
    r = client.put("/master/active", headers=auth("op1"),
                   json={"item_code": _ITEM, "lot": None, "work_order": None})
    assert r.status_code == 403
