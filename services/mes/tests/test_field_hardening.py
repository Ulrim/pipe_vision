"""MES 연동 상용화 점검(2026-12-11) — 현장에서 어긋나는 경계 사례.

- 받은 검사결과는 **항상** 작업지시 하나 또는 '작업지시 없는 LOT' 중 한 곳에만 나온다.
- 잘못된 인터페이스 행 하나가 그 뒤의 수신 전체를 막지 않는다.
- MES 가 몇 시간 꺼졌다 켜지면 밀린 것을 주기를 기다리지 않고 이어서 가져온다(순서·중복 없이).
- 작업지시를 끝낸 뒤에도 검사가 들어오면 보인다(검사기에서 안 뗐다).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mes_app.db import SessionLocal
from mes_app.intake import InterfaceReader, Poller
from mes_app.models import QualityRecord

from .conftest import IFACE, IFACE_ENGINE, iface_row, insert_iface, token
from .test_orders_production import _wo


def _poll(client):
    r = client.post("/intake/poll", headers=token())
    assert r.status_code == 200, r.text
    return r.json()


def _unassigned(client):
    return {u["lot"]: u["production"]["inspected_rows"]
            for u in client.get("/production/unassigned", headers=token()).json()}


def _rows_of(client, wo):
    return client.get(f"/work-orders/{wo['id']}", headers=token()).json()["work_order"]["inspected_rows"]


# ---- 실적이 어느 화면에도 없는 일이 없다 -----------------------------------------------

def test_every_received_row_shows_up_exactly_once(client):
    """작업지시 번호가 MES 에 없는 번호여도(손으로 넣다 틀림·MES 재설치) LOT 으로 이어진다.

    종전: LOT 은 맞고 번호가 다른 행은 그 작업지시에도, '작업지시 없는 LOT' 에도 나오지 않았다.
    """
    a = _wo(client, item_code="HP12", lot="L-A", wo_no="WO-A")
    b = _wo(client, item_code="HP12", lot="L-B", wo_no="WO-B")
    insert_iface(
        iface_row(1, lot="L-A", work_order="WO-A"),      # 번호·LOT 모두 A
        iface_row(2, lot="L-A", work_order=None),         # 번호 없음 → LOT 으로 A
        iface_row(3, lot="L-A", work_order="WO-TYPO"),    # 없는 번호 → LOT 으로 A (종전: 사라짐)
        iface_row(4, lot="L-A", work_order="WO-B"),       # 다른 작업지시의 번호 → B
        iface_row(5, lot="L-NEW", work_order="WO-GONE"),  # 번호도 LOT 도 모름 → 작업지시 없는 LOT
        iface_row(6, lot="L-NEW", work_order=None),
    )
    assert _poll(client)["stored"] == 6
    assert (_rows_of(client, a), _rows_of(client, b)) == (3, 1)
    assert _unassigned(client) == {"L-NEW": 2}
    assert _rows_of(client, a) + _rows_of(client, b) + sum(_unassigned(client).values()) == 6, \
        "받은 6건이 빠짐없이, 겹치지 않게 보인다"

    # 없는 번호였던 작업지시를 나중에 만들면 그 행은 번호를 따라 그쪽으로 옮겨 간다(겹치지 않는다).
    typo = _wo(client, item_code="HP12", lot="L-T", wo_no="WO-TYPO")
    assert (_rows_of(client, a), _rows_of(client, typo)) == (2, 1)
    assert _rows_of(client, a) + _rows_of(client, b) + _rows_of(client, typo) + 2 == 6


def test_rows_after_close_are_visible(client):
    """끝낸 작업지시로 검사가 계속 들어오면 after_close_rows 가 늘어난다(실적에서 빼지는 않는다)."""
    wo = _wo(client, item_code="HP12", lot="L-C", plan_qty=2)
    insert_iface(iface_row(1, lot="L-C"), iface_row(2, lot="L-C"))
    _poll(client)
    done = client.patch(f"/work-orders/{wo['id']}", headers=token(), json={"status": "DONE"}).json()
    assert done["after_close_rows"] == 0 and done["good_qty"] == 2

    late = datetime.now(timezone.utc) + timedelta(seconds=5)
    insert_iface(iface_row(3, lot="L-C", inspected_at=late),
                 iface_row(4, lot="L-C", inspected_at=late + timedelta(seconds=1)))
    _poll(client)
    d = client.get(f"/work-orders/{wo['id']}", headers=token()).json()
    assert d["work_order"]["after_close_rows"] == 2
    assert d["production"]["after_close_rows"] == 2
    assert d["work_order"]["inspected_rows"] == 4, "실적에서 빼지 않는다 — 보이게만 한다"
    lst = {w["wo_no"]: w for w in client.get("/work-orders", headers=token()).json()}
    assert lst[wo["wo_no"]]["after_close_rows"] == 2

    # 다시 진행 중으로 되돌리면 '끝낸 뒤' 가 아니다.
    back = client.patch(f"/work-orders/{wo['id']}", headers=token(), json={"status": "RUNNING"}).json()
    assert back["after_close_rows"] == 0


# ---- 잘못된 행 하나가 수신을 막지 않는다 ----------------------------------------------

def test_one_bad_interface_row_does_not_block_the_rest(client):
    """종전: 배치 전체를 되돌리고 같은 500건을 영원히 다시 읽었다 — 그 뒤의 검사결과가 전부 멈췄다."""
    insert_iface(iface_row(1, lot="L-OK"), iface_row(2, lot=""), iface_row(3, lot="L-OK"))
    r = _poll(client)
    assert (r["scanned"], r["stored"], r["rejected"], r["marked"]) == (3, 2, 1, 2), r
    assert "내용 오류" in r["error"]
    with IFACE_ENGINE.connect() as conn:
        left = [dict(x) for x in conn.execute(IFACE.select().order_by(IFACE.c.id)).mappings()]
    assert [bool(x["consumed"]) for x in left] == [True, False, True], \
        "잘못된 행은 지우지 않고 '안 가져감' 으로 남긴다"

    st = client.get("/intake/status", headers=token("op1", "operator")).json()
    assert st["interface_rejected"] == 1 and "lot" in st["interface_rejected_reason"]

    # 다음 회차: 잘못된 행은 건너뛰고(매번 다시 읽지 않는다) 새 행은 받는다.
    insert_iface(iface_row(4, lot="L-OK"))
    r = _poll(client)
    assert (r["scanned"], r["stored"], r["rejected"], r["error"]) == (1, 1, 0, None), r

    # AIVIS 가 그 행을 고치면(updated_at 변경) 기다리지 않고 다시 읽어 받는다.
    with IFACE_ENGINE.begin() as conn:
        conn.execute(IFACE.update().where(IFACE.c.id == left[1]["id"]).values(
            lot="L-FIXED", updated_at=datetime.now(timezone.utc)))
    _poll(client)            # 고친 것을 알아챈다
    r = _poll(client)
    db = SessionLocal()
    try:
        assert db.query(QualityRecord).filter(QualityRecord.lot == "L-FIXED").count() == 1
    finally:
        db.close()
    assert client.get("/intake/status", headers=token()).json()["interface_rejected"] == 0


def test_rest_intake_answers_422_for_bad_content_not_500(client):
    """내용 문제를 5xx 로 답하면 AIVIS 는 MES 가 죽은 줄 알고 그 건에서 계속 멈춘다(규격 §3.2)."""
    body = {"idem_key": "k-bad", "lot": "", "item_code": "HP12", "cam_id": "CAM1",
            "inspected_at": "2026-12-11T00:00:00+00:00", "final_verdict": "OK"}
    r = client.post("/intake/quality", json=body)
    assert r.status_code == 422, r.text
    assert "lot" in r.json()["detail"]
    body["lot"] = "L-1"
    assert client.post("/intake/quality", json=body).status_code == 200


# ---- 밀린 연계를 주기를 기다리지 않고 따라잡는다 ---------------------------------------

def test_backlog_is_drained_in_one_wake_up_in_order_without_duplicates():
    """MES 가 꺼져 있던 동안 쌓인 것을 한 번 깨어났을 때 전부 가져온다(순서대로, 중복 없이)."""
    insert_iface(*[iface_row(i, lot="L-BACKLOG") for i in range(1, 24)])   # 23건, 배치 5
    poller = Poller(InterfaceReader(IFACE_ENGINE), SessionLocal, interval_s=10.0, batch=5)
    n = poller.drain()
    assert n == 5, "5·5·5·5·3 — 덜 찬 배치가 오면 멈춘다"
    db = SessionLocal()
    try:
        recs = db.query(QualityRecord).order_by(QualityRecord.id).all()
        assert [r.tube_index for r in recs] == list(range(1, 24)), "오래된 것부터 순서대로"
        assert len({r.idem_key for r in recs}) == 23
    finally:
        db.close()
    assert poller.reader.pending_count() == 0
    assert poller.drain() == 1 and poller.last_result.scanned == 0, "더 없으면 한 번 보고 쉰다"


def test_drain_stops_on_error_and_respects_the_cap(monkeypatch):
    insert_iface(*[iface_row(i, lot="L-CAP") for i in range(1, 12)])
    poller = Poller(InterfaceReader(IFACE_ENGINE), SessionLocal, interval_s=10.0, batch=2)
    assert poller.drain(max_batches=3) == 3
    assert poller.reader.pending_count() == 5, "상한까지만 돌고 나머지는 다음 주기"

    import mes_app.intake as intake_mod
    from sqlalchemy.exc import OperationalError

    def locked(*a, **k):
        raise OperationalError("upsert", {}, Exception("database is locked"))

    monkeypatch.setattr(intake_mod, "upsert_record", locked)
    assert poller.drain() == 1, "일시 오류(잠김)면 멈추고 주기를 기다린다"
    assert "적재 실패" in poller.last_result.error and poller.last_result.rejected == 0
    assert poller.reader.pending_count() == 5, "아무것도 표시하지 않았다 — 다음에 다시 읽는다"
