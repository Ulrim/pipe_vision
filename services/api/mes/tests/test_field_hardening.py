"""MES 연동 상용화 점검(2026-12-11): 경고 간격, 상태 요약, 연계 표 보관기한 정리, 색인.

- 미수신 경고는 주기마다가 아니라 처음 1건 + 긴 간격으로(MES 를 안 쓰는 구성에서 로그가 무한히 쌓였다).
- `GET /mes/status` 의 state·message — 화면이 로그 없이 '연동이 끊겼다' 를 보인다.
- 보관기한 정리는 **MES 가 가져간 행만** 지우고, 수신 사실은 검사 행에 남긴다(KPI·증빙 불변).
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from db.models import Inspection, MesQualityIf, SysLog
from mes import watchdog as wd
from mes.adapter import restage_after_review
from mes.config import MesConfig
from mes.evidence import collect
from mes.retention import prune_consumed
from mes.transport import FakeMesTransport
from mes.adapter import MesAdapter
from mes.watchdog import (
    LOG_CONSUME_RESUMED,
    LOG_UNCONSUMED,
    WatchdogState,
    get_linkage_status,
    run_watchdog_once,
)

T0 = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _no_inprocess_watchdog(monkeypatch):
    """다른 시험이 띄웠다 내린 워치독 스레드의 흔적을 지운다(상태 요약이 그것을 본다)."""
    monkeypatch.setitem(wd._RUNTIME, "thread", None)
    monkeypatch.setitem(wd._RUNTIME, "last_cycle_at", None)


def _cfg(**over) -> MesConfig:
    base = dict(
        mode="table", rest_url=None, rest_timeout_s=5.0, idem_header="X-Idempotency-Key",
        watchdog_interval_s=10.0, watchdog_batch_size=100, max_retry=3, backoff_base_s=1.0,
        backoff_max_s=60.0, consume_warn_s=300.0, consume_warn_repeat_s=3600.0,
    )
    base.update(over)
    return MesConfig(**base)


def _seed(db, n, *, at=T0, consumed=True, consumed_at=None, lot="L-1", synced=True):
    out = []
    for i in range(n):
        ts = at + timedelta(seconds=i)
        r = Inspection(lot=lot, item_code="HP12", cam_id="CAM1", inspected_at=ts,
                       final_verdict="OK", defect_codes=[], mes_synced=synced, tube_index=0)
        db.add(r)
        db.flush()
        db.add(MesQualityIf(
            inspection_id=r.id, lot=lot, item_code="HP12", inspected_at=ts, cam_id="CAM1",
            idem_key=f"{lot}|HP12|{ts.isoformat()}|CAM1|0", final_verdict="OK", defect_codes=[],
            consumed=consumed, consumed_at=(consumed_at or ts) if consumed else None,
            created_at=ts, retry_count=0, held=False))
        out.append(r)
    db.commit()
    return out


def _logs(db, head):
    return db.query(SysLog).filter(SysLog.message.like(f"{head}%")).count()


# ---- 미수신 경고 간격 ---------------------------------------------------------------

def test_unconsumed_warning_is_not_written_every_cycle(db):
    """MES 가 꺼진 채(또는 MES 를 안 쓰는 구성) 하루가 지나도 경고는 몇 건뿐이다. 종전 8,640건."""
    _seed(db, 3, consumed=False)
    cfg, state = _cfg(), WatchdogState()
    start = T0 + timedelta(minutes=10)
    for i in range(0, 24 * 360):                    # 10초 주기로 24시간
        run_watchdog_once(db, cfg=cfg, state=state, now_fn=lambda i=i: start + timedelta(seconds=10 * i))
    n = _logs(db, LOG_UNCONSUMED)
    assert 1 <= n <= 24, n

    # MES 가 가져가면 '수신 재개' 1건, 다시 멈추면 경고가 다시 1건부터.
    db.query(MesQualityIf).update({"consumed": True})
    db.commit()
    later = start + timedelta(days=1)
    run_watchdog_once(db, cfg=cfg, state=state, now_fn=lambda: later)
    run_watchdog_once(db, cfg=cfg, state=state, now_fn=lambda: later + timedelta(seconds=10))
    assert _logs(db, LOG_CONSUME_RESUMED) == 1
    assert state.last_unconsumed_warn_at is None


# ---- 상태 요약 ---------------------------------------------------------------------

def test_state_ok_pending_stalled(db):
    assert get_linkage_status(db, _cfg(), now=T0).state == "ok"
    _seed(db, 2, consumed=False)
    st = get_linkage_status(db, _cfg(), now=T0 + timedelta(seconds=30))
    assert (st.state, st.unconsumed) == ("pending", 2)
    st = get_linkage_status(db, _cfg(), now=T0 + timedelta(minutes=20))
    assert st.state == "stalled" and "20분" in st.message and "2건" in st.message
    # 수집용 LOT 은 연계 대상이 아니다 — 밀린 것으로 세지 않는다.
    db.query(MesQualityIf).update({"lot": "TRAIN-1"})
    db.query(Inspection).update({"lot": "TRAIN-1"})
    db.commit()
    assert get_linkage_status(db, _cfg(), now=T0 + timedelta(minutes=20)).state == "ok"


def test_state_unconfigured_outage_held_fake(db):
    _seed(db, 2, consumed=False, synced=False)
    rest = dict(mode="rest", consume_warn_s=300.0)
    st = get_linkage_status(db, _cfg(**rest, rest_url=None), now=T0)
    assert st.state == "unconfigured" and "MES_REST_URL" in st.message and st.pending == 2

    cfg = _cfg(**rest, rest_url="http://mes.test/intake/quality")
    state = WatchdogState()
    down = MesAdapter(cfg, transport=FakeMesTransport(down=True))
    run_watchdog_once(db, cfg=cfg, adapter=down, state=state, now_fn=lambda: T0)
    st = get_linkage_status(db, cfg, now=T0)
    assert st.state == "outage" and st.consecutive_failures == 1

    # 복구 — 한 건은 계속 거부당해 보류된다.
    rows = db.execute(select(Inspection).order_by(Inspection.id)).scalars().all()
    from mes.adapter import make_idem_key_from_row
    bad = FakeMesTransport(reject_keys={make_idem_key_from_row(rows[0])})
    adapter = MesAdapter(cfg, transport=bad)
    for k in range(1, 12):
        run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state,
                          now_fn=lambda k=k: T0 + timedelta(minutes=5 * k))
    st = get_linkage_status(db, cfg, now=T0 + timedelta(hours=1))
    assert (st.state, st.held) == ("held", 1) and "보류" in st.message

    st = get_linkage_status(db, _cfg(mode="rest", rest_url=None, rest_fake=True), now=T0)
    assert st.state in ("fake", "held")  # 가짜 전송 구성 — 보류가 남아 있으면 그것이 먼저다


def test_watchdog_runtime_reports_dead_thread(db, monkeypatch):
    assert wd.watchdog_runtime()["running"] is None or isinstance(
        wd.watchdog_runtime()["running"], bool)
    th = threading.Thread(target=lambda: None)
    th.start()
    th.join()
    monkeypatch.setitem(wd._RUNTIME, "thread", th)
    assert wd.watchdog_runtime()["running"] is False
    st = get_linkage_status(db, _cfg(), now=T0)
    assert st.state == "watchdog_down" and st.watchdog_running is False

    stop = threading.Event()
    live = threading.Thread(target=stop.wait, daemon=True)
    live.start()
    monkeypatch.setitem(wd._RUNTIME, "thread", live)
    monkeypatch.setitem(wd._RUNTIME, "last_cycle_at", datetime.now(timezone.utc))
    assert wd.watchdog_runtime()["running"] is True
    # 살아 있어도 한참 돌지 않았으면 멈춘 것이다.
    monkeypatch.setitem(wd._RUNTIME, "last_cycle_at",
                        datetime.now(timezone.utc) - timedelta(minutes=30))
    assert wd.watchdog_runtime()["running"] is False
    stop.set()


def test_watchdog_loop_records_its_heartbeat(db, monkeypatch):
    monkeypatch.setitem(wd._RUNTIME, "last_cycle_at", None)
    wd.run_watchdog_forever(cfg=_cfg(), max_cycles=1, sleep_fn=lambda s: None)
    assert wd._RUNTIME["last_cycle_at"] is not None


# ---- 보관기한 정리 ------------------------------------------------------------------

def test_prune_is_off_by_default_and_never_touches_unconsumed_rows(db):
    old = T0 - timedelta(days=200)
    _seed(db, 3, at=old, consumed=True)
    _seed(db, 2, at=old + timedelta(minutes=1), consumed=False, lot="L-WAIT")   # MES 가 안 가져갔다
    assert prune_consumed(db, cfg=_cfg(), now=T0) == 0, "기본은 끔"
    assert db.query(MesQualityIf).count() == 5

    cfg = _cfg(if_retention_days=90)
    assert prune_consumed(db, cfg=cfg, now=T0) == 3
    left = db.query(MesQualityIf).all()
    assert len(left) == 2 and all(r.lot == "L-WAIT" and not r.consumed for r in left), \
        "안 가져간 행은 기한이 지나도 지우지 않는다"
    assert prune_consumed(db, cfg=cfg, now=T0) == 0


def test_prune_keeps_recent_held_and_unsynced_rows(db):
    old = T0 - timedelta(days=200)
    _seed(db, 1, at=T0 - timedelta(days=10), consumed=True, lot="L-RECENT")
    held = _seed(db, 1, at=old, consumed=True, lot="L-HELD")[0]
    unsynced = _seed(db, 1, at=old + timedelta(minutes=1), consumed=True, lot="L-RESEND",
                     synced=False)[0]
    db.query(MesQualityIf).filter_by(inspection_id=held.id).update({"held": True})
    db.commit()
    assert prune_consumed(db, cfg=_cfg(if_retention_days=90), now=T0) == 0
    assert db.query(MesQualityIf).count() == 3
    assert unsynced.mes_synced is False


def test_prune_keeps_the_receipt_so_rates_do_not_change(db):
    """정리 전후로 연계 상태·KPI 수신 건수·증빙이 같다."""
    from routers.kpi import count_consumed

    old = T0 - timedelta(days=120)
    _seed(db, 4, at=old, consumed=True, consumed_at=old + timedelta(seconds=30))
    _seed(db, 2, at=T0 - timedelta(days=1), consumed=True, lot="L-NEW")
    _seed(db, 1, at=T0 - timedelta(hours=1), consumed=False, lot="L-WAIT")
    cfg = _cfg(if_retention_days=90)

    def snapshot():
        db.expire_all()
        st = get_linkage_status(db, cfg, now=T0)
        rows = db.execute(select(Inspection)).scalars().all()
        ev = collect(db, date(2026, 8, 1), date(2026, 12, 31), cfg=cfg, now=T0)
        return ((st.total, st.synced, st.consumed, st.consumed_rate), count_consumed(db, rows),
                (ev.total, ev.staged, ev.consumed, ev.synced, ev.pending))

    before = snapshot()
    assert before[0][2] == 6 and before[1] == 6
    assert prune_consumed(db, cfg=cfg, now=T0) == 4
    assert db.query(MesQualityIf).count() == 3
    assert snapshot() == before, "정리로 숫자가 달라지면 안 된다"
    pruned = db.execute(select(Inspection).where(Inspection.lot == "L-1")).scalars().all()
    assert all(r.mes_consumed_at is not None for r in pruned)
    assert collect(db, date(2026, 8, 1), date(2026, 12, 31), cfg=cfg, now=T0).pruned == 4


def test_review_after_prune_restages_the_row(db):
    """정리된 검사를 나중에 재확인해도 MES 가 그 값을 가져간다(연계 행을 다시 만든다)."""
    old = T0 - timedelta(days=120)
    row = _seed(db, 1, at=old, consumed=True)[0]
    key = db.query(MesQualityIf).one().idem_key
    cfg = _cfg(if_retention_days=90)
    assert prune_consumed(db, cfg=cfg, now=T0) == 1
    assert get_linkage_status(db, cfg, now=T0).consumed == 1

    row = db.get(Inspection, row.id)
    row.manual_verdict = "NG"
    restage_after_review(db, row, cfg)
    db.commit()
    staged = db.query(MesQualityIf).one()
    assert (staged.idem_key, staged.manual_verdict, bool(staged.consumed)) == (key, "NG", False), \
        "같은 멱등키로 다시 내놓는다 — MES 는 갱신한다"
    st = get_linkage_status(db, cfg, now=T0)
    assert (st.consumed, st.unconsumed) == (0, 1), "다시 가져갈 때까지는 '아직 안 받음'"


def test_watchdog_prunes_on_its_own_schedule_and_drains_a_backlog(db):
    old = T0 - timedelta(days=120)
    _seed(db, 7, at=old, consumed=True)
    cfg = _cfg(if_retention_days=90, if_retention_batch=3, if_retention_interval_s=3600.0)
    state = WatchdogState()
    r1 = run_watchdog_once(db, cfg=cfg, state=state, now_fn=lambda: T0)
    assert r1.pruned == 3 and state.last_prune_at is None, "덜 지웠으면 다음 주기에 이어서"
    run_watchdog_once(db, cfg=cfg, state=state, now_fn=lambda: T0 + timedelta(seconds=10))
    r3 = run_watchdog_once(db, cfg=cfg, state=state, now_fn=lambda: T0 + timedelta(seconds=20))
    assert r3.pruned == 1 and db.query(MesQualityIf).count() == 0
    assert state.last_prune_at is not None
    # 다 지웠으면 다음 정리 시각까지는 표를 건드리지 않는다.
    _seed(db, 1, at=old + timedelta(hours=1), consumed=True, lot="L-2")
    r4 = run_watchdog_once(db, cfg=cfg, state=state, now_fn=lambda: T0 + timedelta(seconds=30))
    assert r4.pruned == 0
    r5 = run_watchdog_once(db, cfg=cfg, state=state, now_fn=lambda: T0 + timedelta(hours=2))
    assert r5.pruned == 1


# ---- 색인 --------------------------------------------------------------------------

def test_existing_sqlite_db_gets_the_missing_indexes(tmp_path, monkeypatch):
    """예전 DB(색인 없이 만든 표)로 기동해도 색인이 생긴다. 큰 표는 건너뛰고 CLI 로 만든다."""
    from sqlalchemy import create_engine, inspect

    from db import base as dbbase

    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}", future=True)
    dbbase.Base.metadata.create_all(eng)
    con = sqlite3.connect(tmp_path / "old.db")
    con.execute("DROP INDEX ix_mesif_inspection")
    con.execute("DROP INDEX ix_insp_mes_pending")
    con.commit()
    con.close()
    monkeypatch.setattr(dbbase, "engine", eng)

    def names(table):
        return {ix["name"] for ix in inspect(eng).get_indexes(table)}

    assert "ix_mesif_inspection" not in names("mes_quality_if")
    out = dbbase.ensure_sqlite_indexes(max_rows=0)      # 빈 표(0행)는 기준을 넘지 않는다 → 만든다
    assert set(out["created"]) == {"ix_mesif_inspection", "ix_insp_mes_pending"}
    assert "ix_mesif_inspection" in names("mes_quality_if")
    assert "ix_insp_mes_pending" in names("inspection")
    assert dbbase.ensure_sqlite_indexes() == {"created": [], "skipped": []}

    # 행이 많은 표는 기동 중에 만들지 않는다.
    con = sqlite3.connect(tmp_path / "old.db")
    con.execute("DROP INDEX ix_mesif_inspection")
    con.execute("INSERT INTO mes_quality_if (lot, inspected_at, cam_id, idem_key, final_verdict,"
                " consumed, retry_count) VALUES ('L', '2026-12-11', 'C', 'k1', 'OK', 0, 0),"
                " ('L', '2026-12-11', 'C', 'k2', 'OK', 0, 0)")
    con.commit()
    con.close()
    out = dbbase.ensure_sqlite_indexes(max_rows=1)
    assert out == {"created": [], "skipped": ["ix_mesif_inspection"]}
    assert dbbase.ensure_sqlite_indexes(max_rows=None)["created"] == ["ix_mesif_inspection"]
