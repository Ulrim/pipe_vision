"""스테이션별 오더 + 오더 개정 표식 (2026-12-11).

2대 구성: 절단 라인(길이)은 다음 LOT 으로 넘어갔는데 크레이트(개수) 스테이션은 아직 앞 LOT 을 센다.
오더가 전역 하나뿐이면 한쪽에서 작업지시를 고르는 순간 다른 쪽 LOT 도 바뀌어, 앞 LOT 의 크레이트
개수가 새 작업지시 실적으로 들어간다. `PUT /master/active/work-order` 에 cam_id 를 주면 그 스테이션만 바뀐다.
"""
from __future__ import annotations

import pytest

from core import order_rev
from db.base import SessionLocal
from db.models import ActiveOrder, StationConfig, SysLog

_ITEM, _ITEM2 = "HPSTORD", "HPSTORD2"
_URL = "/master/active/work-order"


@pytest.fixture(autouse=True)
def _clean():
    db = SessionLocal()
    try:
        db.query(StationConfig).delete()
        db.query(ActiveOrder).delete()
        db.commit()
    finally:
        db.close()
    yield


def _items(client, auth):
    for code in (_ITEM, _ITEM2):
        r = client.post("/master/items", headers=auth("qa1"), json={
            "item_code": code, "item_name": "station order", "ref_length_mm": 250.0,
            "tol_plus_mm": 0.1, "tol_minus_mm": 0.1, "px_to_mm_scale": 0.1})
        assert r.status_code in (201, 409), r.text


def _active(client, auth, cam=None):
    return client.get("/master/active", headers=auth("op1"),
                      params={"cam_id": cam} if cam else None).json()


def _select(client, auth, wo, lot, cam=None, item=_ITEM):
    body = {"item_code": item, "lot": lot, "work_order": wo}
    if cam:
        body["cam_id"] = cam
    r = client.put(_URL, headers=auth("op1"), json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_station_order_does_not_move_the_other_station(client, auth):
    _items(client, auth)
    # 두 스테이션이 전역 오더 A 를 보고 있다.
    _select(client, auth, "WO-A", "L-A")
    assert _active(client, auth, "CAM-LEN")["lot"] == "L-A"
    assert _active(client, auth, "CAM-CRATE")["order_source"] == "global"

    # 절단 라인만 다음 작업지시 B 로(다른 품목).
    got = _select(client, auth, "WO-B", "L-B", cam="CAM-LEN", item=_ITEM2)
    assert (got["item_code"], got["lot"], got["work_order"], got["order_source"]) == (
        _ITEM2, "L-B", "WO-B", "station")

    crate = _active(client, auth, "CAM-CRATE")
    assert (crate["item_code"], crate["lot"], crate["work_order"]) == (_ITEM, "L-A", "WO-A"), \
        "크레이트 스테이션은 앞 LOT 을 계속 센다"
    assert _active(client, auth)["work_order"] == "WO-A", "전역 오더는 그대로"
    assert _active(client, auth, "CAM-LEN")["work_order"] == "WO-B"

    db = SessionLocal()
    try:
        log = db.query(SysLog).filter(
            SysLog.message.like("master.active.work-order [station=CAM-LEN]%")
        ).order_by(SysLog.id.desc()).first()
        assert log is not None and log.payload["after"]["work_order"] == "WO-B"
        assert log.payload["cam_id"] == "CAM-LEN"
    finally:
        db.close()


def test_station_order_works_without_any_global_order(client, auth):
    _items(client, auth)
    assert _active(client, auth, "CAM-LEN") is None
    _select(client, auth, "WO-B", "L-B", cam="CAM-LEN")
    assert _active(client, auth, "CAM-LEN")["lot"] == "L-B"
    assert _active(client, auth, "CAM-CRATE") is None, "다른 스테이션은 여전히 오더 없음"
    assert _active(client, auth) is None


def test_station_stage_and_station_order_are_independent(client, auth):
    _items(client, auth)
    _select(client, auth, "WO-A", "L-A")
    _select(client, auth, "WO-B", "L-B", cam="CAM-CRATE", item=_ITEM2)
    # 그 스테이션의 모드 변경(화면은 자기 품목을 보낸다)이 전역 오더의 품목을 덮어쓰지 않는다.
    r = client.put("/master/active/stage", headers=auth("op1"), json={
        "item_code": _ITEM2, "inspection_stage": "CRATE_COUNT", "cam_id": "CAM-CRATE"})
    assert r.status_code == 200, r.text
    assert (r.json()["work_order"], r.json()["inspection_stage"]) == ("WO-B", "CRATE_COUNT")
    assert _active(client, auth)["item_code"] == _ITEM
    # 스테이션 모드 해제는 그 스테이션의 오더를 지우지 않는다.
    assert client.delete("/master/stations/CAM-CRATE", headers=auth("op1")).status_code == 204
    got = _active(client, auth, "CAM-CRATE")
    assert (got["work_order"], got["order_source"], got["stage_source"]) == ("WO-B", "station", None)


def test_release_by_number_detaches_everywhere_it_is_attached(client, auth):
    _items(client, auth)
    _select(client, auth, "WO-A", "L-A")                      # 전역 A
    _select(client, auth, "WO-A", "L-A", cam="CAM-CRATE")     # 크레이트도 A(스테이션 오더)
    _select(client, auth, "WO-B", "L-B", cam="CAM-LEN")       # 절단은 B

    r = client.delete(_URL, headers=auth("op1"), params={"work_order": "WO-A", "cam_id": "CAM-CRATE"})
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["lot"], got["work_order"], got["order_source"]) == (None, None, "station"), \
        "스테이션 오더는 남기고 LOT·작업지시만 비운다(전역의 다른 LOT 으로 넘어가지 않게)"
    assert got["item_code"] == _ITEM
    assert _active(client, auth)["work_order"] is None, "전역에 걸린 같은 번호도 뗀다"
    assert _active(client, auth, "CAM-LEN")["work_order"] == "WO-B", "다른 작업지시는 그대로"

    # 그사이 다른 작업지시로 바뀐 곳은 건드리지 않는다.
    r = client.delete(_URL, headers=auth("op1"), params={"work_order": "WO-A", "cam_id": "CAM-LEN"})
    assert r.json()["work_order"] == "WO-B"


def test_release_without_number_targets_what_the_station_uses(client, auth):
    _items(client, auth)
    _select(client, auth, "WO-A", "L-A")
    _select(client, auth, "WO-B", "L-B", cam="CAM-LEN")
    r = client.delete(_URL, headers=auth("op1"), params={"cam_id": "CAM-LEN"})
    assert r.json()["work_order"] is None and r.json()["order_source"] == "station"
    assert _active(client, auth)["work_order"] == "WO-A"
    # 스테이션 오더가 없는 스테이션은 전역을 뗀다(종전 동작과 같다).
    r = client.delete(_URL, headers=auth("op1"), params={"cam_id": "CAM-CRATE"})
    assert r.json()["work_order"] is None and r.json()["order_source"] == "global"


def test_follow_global_again(client, auth):
    _items(client, auth)
    _select(client, auth, "WO-A", "L-A")
    _select(client, auth, "WO-B", "L-B", cam="CAM-LEN")
    assert client.delete("/master/stations/CAM-LEN/order").status_code == 401
    r = client.delete("/master/stations/CAM-LEN/order", headers=auth("op1"))
    assert r.status_code == 200 and r.json()["work_order"] == "WO-A"
    assert r.json()["order_source"] == "global"
    st = client.get("/master/stations/CAM-LEN", headers=auth("op1")).json()
    assert st["work_order"] is None and st["item_code"] is None
    # 멱등
    assert client.delete("/master/stations/CAM-LEN/order", headers=auth("op1")).status_code == 200


def test_station_select_needs_known_item_and_all_three(client, auth):
    _items(client, auth)
    h = auth("op1")
    assert client.put(_URL, headers=h, json={
        "item_code": "NOPE", "lot": "L", "work_order": "W", "cam_id": "CAM-LEN"}).status_code == 404
    assert client.put(_URL, headers=h, json={
        "item_code": _ITEM, "lot": "", "work_order": "W", "cam_id": "CAM-LEN"}).status_code == 422


def test_order_rev_changes_on_every_order_or_mode_change_and_rides_the_heartbeat(client, auth):
    _items(client, auth)

    def beat():
        r = client.post("/inspection/status", json={
            "cam_id": "CAM-LEN", "item_code": _ITEM, "expected": 1, "detected": 0,
            "ts": "2026-12-11T00:00:00+00:00"})
        assert r.status_code == 202, r.text
        return r.json()["order_rev"]

    seen = [beat()]
    assert beat() == seen[0], "바뀐 것이 없으면 그대로"
    steps = [
        lambda: _select(client, auth, "WO-A", "L-A"),
        lambda: _select(client, auth, "WO-B", "L-B", cam="CAM-LEN"),
        lambda: client.put("/master/active/stage", headers=auth("op1"), json={
            "item_code": _ITEM, "inspection_stage": "CRATE_COUNT", "cam_id": "CAM-LEN"}),
        lambda: client.delete(_URL, headers=auth("op1"), params={"work_order": "WO-B"}),
        lambda: client.put("/master/active", headers=auth("qa1"), json={
            "item_code": _ITEM, "lot": "L-C", "work_order": "WO-C"}),
        lambda: client.delete("/master/stations/CAM-LEN/order", headers=auth("op1")),
        lambda: client.delete("/master/stations/CAM-LEN", headers=auth("op1")),
        lambda: client.delete("/master/active", headers=auth("qa1")),
    ]
    for step in steps:
        step()
        seen.append(beat())
    # 스테이션 오더를 이미 비운 뒤의 follow-global 은 바뀐 것이 없다 — 그 한 번만 같을 수 있다.
    changes = sum(1 for a, b in zip(seen, seen[1:]) if a != b)
    assert changes >= len(steps) - 1, seen
    assert order_rev.current() == seen[-1]
    # 아무것도 뗄 것이 없는 요청은 표식을 올리지 않는다(워커를 헛되이 깨우지 않는다).
    before = order_rev.current()
    client.delete(_URL, headers=auth("op1"), params={"work_order": "WO-NONE"})
    assert order_rev.current() == before


def test_mes_mode_with_stray_case_or_space_still_stages_in_the_same_transaction(
        client, auth, monkeypatch):
    """`.env` 에 `MES_MODE=Table ` 처럼 적어도 연계 행이 검사 저장과 같은 트랜잭션에 들어간다.

    종전: 저장 경로는 설정값을 글자 그대로 "table" 과 견줘 스테이징을 건너뛰었다(워치독이 꺼져
    있으면 영영 미연계). 연계 설정(mes.config)은 같은 값을 table 로 읽고 있었다.
    """
    from core.config import get_settings
    from db.models import Inspection, MesQualityIf

    _items(client, auth)
    monkeypatch.setattr(get_settings(), "mes_mode", " Table ")
    r = client.post("/inspection", json={
        "lot": "L-MODE", "item_code": _ITEM, "cam_id": "CAM-MODE",
        "inspected_at": "2026-12-11T01:02:03.004000+00:00", "final_verdict": "OK",
        "defect_codes": []})
    assert r.status_code in (200, 201), r.text
    iid = r.json()["id"]
    db = SessionLocal()
    try:
        assert db.get(Inspection, iid).mes_synced is True
        assert db.query(MesQualityIf).filter(MesQualityIf.inspection_id == iid).count() == 1
    finally:
        db.close()
