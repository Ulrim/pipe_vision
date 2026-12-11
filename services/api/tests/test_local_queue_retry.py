"""저장 실패 백업(로컬 큐)의 자동 재처리와 드러내기 — 결함 S-01·S-05 (2026-12-11).

종전: DB 저장이 실패하면 201 queued 로 답하고 파일로 백업하는데, 다시 넣는 것은 사람이
`POST /inspection/retry-queue` 를 불러야만 됐다. 그동안 /health 는 ok, /system/status 의
recent_errors 는 빈 배열, KPI 저장·연계율은 100% 였다(빠진 검사가 분모에도 없어서).
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from core import local_queue
from db.base import SessionLocal
from db.models import Inspection

ITEM = "HPLQ"
T0 = datetime(2061, 3, 5, 1, 0, tzinfo=timezone.utc)   # 다른 시험과 겹치지 않는 달


def _insp(i: int, **over) -> dict:
    """i 의 십의 자리마다 LOT·달이 다르다 — 시험끼리 행이 섞이지 않게(시험 DB 는 세션 동안 하나다)."""
    base = {
        "lot": f"LQ-L{i // 10}", "item_code": ITEM, "cam_id": "LQ-CAM",
        "inspected_at": (T0 + timedelta(days=40 * (i // 10), seconds=i)).isoformat(),
        "final_verdict": "OK", "defect_codes": [], "review_flag": False, "mes_synced": False,
        "proc_time_ms": 100, "inspection_stage": "CUT_LENGTH",
    }
    base.update(over)
    return base


@pytest.fixture
def item(client, auth):
    client.post("/master/items", headers=auth("qa1"), json={
        "item_code": ITEM, "item_name": "큐 시험", "ref_length_mm": 250.0,
        "tol_plus_mm": 0.5, "tol_minus_mm": 0.5, "px_to_mm_scale": 0.05})


class _DbFull:
    """DB 를 쓸 수 없는 상태(디스크 가득)를 흉내 낸다 — 저장만 실패하고 읽기는 된다."""

    def __init__(self, monkeypatch) -> None:
        import core.inspection_service as svc
        import routers.inspection as insp_mod

        self._mp, self._mods = monkeypatch, (insp_mod, svc)
        self._real = svc.save_inspection

    def fill(self) -> None:
        def boom(*a, **k):
            raise OperationalError("INSERT", {}, Exception("database or disk is full"))

        for m in self._mods:
            self._mp.setattr(m, "save_inspection", boom)

    def release(self) -> None:
        for m in self._mods:
            self._mp.setattr(m, "save_inspection", self._real)


@pytest.fixture
def db_full(monkeypatch):
    return _DbFull(monkeypatch)


def _rows(lot: str) -> list[Inspection]:
    db = SessionLocal()
    try:
        return list(db.execute(select(Inspection).where(Inspection.lot == lot)
                               .order_by(Inspection.inspected_at)).scalars())
    finally:
        db.close()


def test_backlog_is_visible_everywhere_then_comes_back(client, auth, item, db_full):
    """밀린 동안: /health·/system/status·KPI 가 전부 '밀렸다' 고 답한다. 풀리면 사람 손 없이 돌아온다."""
    assert client.post("/inspection", json=_insp(0)).json()["status"] == "stored"   # 정상 1건
    db_full.fill()                                            # ---- DB 를 못 쓰는 동안 3건 ----
    for i in (1, 2, 3):
        r = client.post("/inspection", json=_insp(i))
        assert r.status_code == 201 and r.json()["status"] == "queued"

    h = client.get("/health").json()
    assert h["status"] == "ok" and h["db"] == "up"            # 종전 계약 그대로(자동 업데이트의 정상 확인)
    assert h["store_pending"] == 3 and h["db_write"] == "failing"
    assert h["degraded"] is True
    assert set(h["degraded_reasons"]) == {"db_write_failing", "store_pending"}

    s = client.get("/system/status", headers=auth("op1")).json()
    assert s["inspection"]["store_pending"] == 3
    assert s["inspection"]["db_write"] == "failing"
    assert "disk is full" in (s["inspection"]["store_last_error"] or "")
    assert s["recent_errors"] and "3건" in s["recent_errors"][0]["message"]

    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": "2061-03"}).json()
    assert k["stored_count"] == 1 and k["store_pending_count"] == 3
    assert k["storage_mes_rate_pct"] == 25.0                  # 1 ÷ (1 + 3) — 종전엔 100.0
    assert k["mes_consumed_rate_pct"] < 100.0

    # 아직 못 쓰는 동안의 재처리: 아무것도 지우지 않는다. DB 장애면 첫 건에서 멈춘다.
    out = local_queue.drain_to_db()
    assert out["drained"] == 0 and out["pending"] == 3 and "disk is full" in out["error"]

    # ---- 풀렸다 → 주기 재처리 한 번 ----
    db_full.release()
    out = local_queue.drain_to_db()
    assert out == {"drained": 3, "pending": 0, "error": None}
    rows = _rows("LQ-L0")
    assert len(rows) == 4                                      # 빠진 것도 중복도 없다
    assert all(r.mes_synced for r in rows)                     # table 모드: 연계 표에도 같은 트랜잭션으로

    h = client.get("/health").json()
    assert h["store_pending"] == 0 and h["db_write"] == "ok" and h["degraded"] is False
    s = client.get("/system/status", headers=auth("op1")).json()
    assert s["inspection"]["store_pending"] == 0
    assert not any("파일로 보관" in e["message"] for e in s["recent_errors"])
    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": "2061-03"}).json()
    assert k["stored_count"] == 4 and k["store_pending_count"] == 0
    assert k["storage_mes_rate_pct"] == 100.0


def test_retry_loop_brings_results_back_without_anyone_asking(client, auth, item, db_full):
    db_full.fill()
    for i in (10, 11):
        assert client.post("/inspection", json=_insp(i)).json()["status"] == "queued"
    db_full.release()
    th, stop = local_queue.start_retry_loop(0.05)
    try:
        assert local_queue.status()["retry_running"] is True
        end = time.monotonic() + 5
        while time.monotonic() < end and local_queue.pending_count():
            time.sleep(0.05)
        assert local_queue.pending_count() == 0
        assert len(_rows("LQ-L1")) == 2
    finally:
        local_queue.stop_retry_loop(th, stop)
    assert local_queue.status()["retry_running"] is False


def test_api_starts_the_retry_loop(monkeypatch):
    """API 가 뜨면 주기 재처리가 같이 뜬다(환경변수로 끄지 않는 한)."""
    from fastapi.testclient import TestClient

    from main import app

    monkeypatch.setenv("AIVIS_LOCAL_QUEUE_RETRY_S", "30")
    with TestClient(app):
        assert local_queue.status()["retry_running"] is True
    assert local_queue.status()["retry_running"] is False
    monkeypatch.setenv("AIVIS_LOCAL_QUEUE_RETRY_S", "0")
    with TestClient(app):
        assert local_queue.status()["retry_running"] is False


def test_db_outage_stops_the_round_but_one_bad_result_does_not_block_the_rest(client, auth, item):
    from aivis_types import InspectionResult

    for i in (20, 21, 22):
        local_queue.backup(InspectionResult.model_validate(_insp(i)))
        time.sleep(0.002)
    calls: list[str] = []

    def down(r):
        calls.append(r.inspected_at.isoformat())
        raise OperationalError("INSERT", {}, Exception("database is locked"))

    assert local_queue.drain(down) == 0
    assert len(calls) == 1 and local_queue.pending_count() == 3      # 첫 건에서 멈췄다, 전부 남았다

    first = min(local_queue.pending_files())
    seen: list[str] = []

    def picky(r):
        seen.append(r.inspected_at.isoformat())
        if len(seen) == 1:
            raise ValueError("이 건만 받을 수 없다")
        local_queue._default_saver(r)

    assert local_queue.drain(picky) == 2
    assert local_queue.pending_files() == [first]                    # 그 건만 남고 뒤의 둘은 들어갔다
    st = local_queue.status()
    assert st["pending"] == 1 and "이 건만 받을 수 없다" in st["last_error"]
    assert len(_rows("LQ-L2")) == 2


def test_unreadable_backup_is_kept_aside_not_deleted(client, auth, item):
    from aivis_types import InspectionResult

    good = local_queue.backup(InspectionResult.model_validate(_insp(30)))
    broken = os.path.join(os.path.dirname(good), "insp_00000000-000000_broken00.json")
    with open(broken, "w", encoding="utf-8") as f:
        f.write("{ 반쯤 쓰다 만")
    out = local_queue.drain_to_db()
    assert out["drained"] == 1 and out["pending"] == 0
    assert os.path.exists(broken + local_queue.BAD_SUFFIX) and not os.path.exists(broken)
    assert local_queue.status()["bad"] == 1


def test_draining_a_result_that_is_already_stored_makes_no_duplicate(client, auth, item):
    from aivis_types import InspectionResult

    assert client.post("/inspection", json=_insp(40)).json()["status"] == "stored"
    local_queue.backup(InspectionResult.model_validate(_insp(40)))   # 응답만 잃은 재전송과 같은 상황
    assert local_queue.drain_to_db()["drained"] == 1
    assert len(_rows("LQ-L4")) == 1


def test_manual_retry_endpoint_still_works(client, auth, item, db_full):
    db_full.fill()
    assert client.post("/inspection", json=_insp(50)).json()["status"] == "queued"
    db_full.release()
    assert client.post("/inspection/retry-queue", headers=auth("op1")).status_code == 403
    r = client.post("/inspection/retry-queue", headers=auth("qa1"))
    assert r.status_code == 200
    body = r.json()
    assert body["drained"] == 1 and body["pending"] == 0


def test_backlog_of_another_month_or_training_lot_is_not_counted_in_this_month(client, auth, item):
    from aivis_types import InspectionResult

    local_queue.backup(InspectionResult.model_validate(
        _insp(60, inspected_at=datetime(2063, 2, 2, tzinfo=timezone.utc).isoformat())))
    local_queue.backup(InspectionResult.model_validate(
        _insp(61, lot="TRAIN-LQ", inspected_at=datetime(2063, 1, 2, tzinfo=timezone.utc).isoformat())))
    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": "2063-01"}).json()
    assert k["store_pending_count"] == 0                 # 다른 달 것·수집용 LOT 은 이 달 분모에 안 들어간다
    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": "2063-02"}).json()
    assert k["store_pending_count"] == 1 and k["stored_count"] == 0
    assert k["storage_mes_rate_pct"] == 0.0              # 검사는 했는데 저장된 것이 없다 — 100 이 아니다
