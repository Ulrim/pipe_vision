"""MES 연계 보완(2026-12-01): 실패 분류·주기 백오프·행 재시도 상한·보류·선두 막힘.

요청서 인수 기준 1~6. 시간은 시계·sleep 주입으로만 흐른다(실제 sleep 없음).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from db.models import Inspection, MesQualityIf, SysLog
from mes.adapter import (
    OUT_DUPLICATE, OUT_HELD, OUT_ROW, OUT_TRANSPORT, MesAdapter, make_idem_key_from_row,
    restage_after_review, retry_held,
)
from mes.config import MesConfig, backoff_delay
from mes.transport import (
    KIND_ROW, KIND_TRANSPORT, FakeMesTransport, HttpxMesTransport, MesTransportError,
    UnconfiguredMesTransport, classify_status,
)
from mes.watchdog import (
    LOG_OUTAGE, LOG_RECOVERED, WatchdogState, get_linkage_status, next_delay_s,
    run_watchdog_forever, run_watchdog_once,
)

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


class Clock:
    """손으로 돌리는 시계."""

    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _cfg(**over) -> MesConfig:
    base = dict(
        mode="rest", rest_url="http://mes.test/intake/quality", rest_timeout_s=5.0,
        idem_header="X-Idempotency-Key", watchdog_interval_s=10.0,
        watchdog_batch_size=100, max_retry=3, backoff_base_s=1.0, backoff_max_s=60.0,
        held_retry_interval_s=600.0,
    )
    base.update(over)
    return MesConfig(**base)


def _seed(db, n, *, start=0):
    rows = []
    for i in range(start, start + n):
        r = Inspection(
            lot=f"LOT{i}", item_code="HP12", cam_id="CAM1",
            inspected_at=T0 - timedelta(hours=1) + timedelta(seconds=i),
            final_verdict="OK", defect_codes=[], mes_synced=False, tube_index=0,
        )
        db.add(r)
        rows.append(r)
    db.commit()
    return rows


def _staged(db, row) -> MesQualityIf | None:
    db.expire_all()
    return db.query(MesQualityIf).filter_by(inspection_id=row.id).first()


class _Resp:
    def __init__(self, status_code, text="", body=None):
        self.status_code, self.text, self._body = status_code, text, body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class _Client:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, 0

    def post(self, url, json=None, headers=None):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return self.resp


# ---- R1 실패 분류 --------------------------------------------------------------------

@pytest.mark.parametrize("status,kind", [
    (None, KIND_TRANSPORT), (408, KIND_TRANSPORT), (429, KIND_TRANSPORT),
    (500, KIND_TRANSPORT), (502, KIND_TRANSPORT), (503, KIND_TRANSPORT),
    (401, KIND_TRANSPORT), (403, KIND_TRANSPORT),
    (400, KIND_ROW), (404, KIND_ROW), (422, KIND_ROW),
])
def test_classify_status(status, kind):
    assert classify_status(status) == kind


def test_httpx_transport_classifies_responses():
    send = lambda **kw: HttpxMesTransport("http://x", client=_Client(**kw)).send({}, idem_key="k")  # noqa: E731
    assert send(resp=_Resp(200, body={"status": "stored"})) == {"status": "stored"}
    assert send(resp=_Resp(409, "exists"))["http_status"] == 409, "409 는 실패가 아니다"

    with pytest.raises(MesTransportError) as e:
        send(resp=_Resp(422, "x" * 900))
    assert (e.value.kind, e.value.status_code, len(e.value.body)) == (KIND_ROW, 422, 500)
    with pytest.raises(MesTransportError) as e:
        send(resp=_Resp(503, "down"))
    assert e.value.kind == KIND_TRANSPORT
    with pytest.raises(MesTransportError) as e:
        send(resp=_Resp(401, "no"))
    assert e.value.kind == KIND_TRANSPORT and "MES_REST_TOKEN" in str(e.value), "토큰 확인 안내"
    with pytest.raises(MesTransportError) as e:
        send(exc=TimeoutError("timed out"))
    assert e.value.kind == KIND_TRANSPORT and e.value.status_code is None
    with pytest.raises(MesTransportError) as e:
        UnconfiguredMesTransport().send({}, idem_key="k")
    assert e.value.kind == KIND_TRANSPORT, "주소 미설정은 상대 장애 — 행을 보류하지 않는다"


def test_409_marks_synced_and_is_not_resent(db):
    """인수 1: 409 → mes_synced=true, 재전송 없음."""
    (row,) = _seed(db, 1)
    key = make_idem_key_from_row(row)
    fake = FakeMesTransport(duplicate_keys={key})
    adapter = MesAdapter(_cfg(), transport=fake)
    out = adapter.sync_row_detail(db, row)
    assert out.ok and out.status == OUT_DUPLICATE
    db.refresh(row)
    assert row.mes_synced is True
    assert db.query(SysLog).filter(SysLog.message.like("%409%"), SysLog.level == "INFO").count() == 1
    res = run_watchdog_once(db, cfg=adapter.cfg, adapter=adapter)
    assert res.scanned == 0 and fake.calls == 1, "다시 보내지 않는다"


# ---- R2 주기 단위 백오프 ---------------------------------------------------------------

def test_outage_aborts_batch_without_touching_rows(db):
    """인수 2-a: 5xx/연결 실패 → 배치 즉시 중단(전송 1회), 행 재시도 횟수 0 유지, 로그 1건."""
    rows = _seed(db, 5)
    fake = FakeMesTransport(down=True, down_status=503)
    adapter = MesAdapter(_cfg(), transport=fake)
    state = WatchdogState()
    res = run_watchdog_once(db, cfg=adapter.cfg, adapter=adapter, state=state, now_fn=Clock())
    assert fake.calls == 1, "나머지 행에 같은 실패를 반복하지 않는다"
    assert (res.scanned, res.synced, res.failed, res.outage) == (1, 0, 1, True)
    assert state.consecutive_failures == 1
    assert db.query(MesQualityIf).count() == 0, "상대 장애로는 행 상태를 남기지 않는다"
    assert all(_staged(db, r) is None for r in rows)
    assert db.query(SysLog).filter(SysLog.message.like(f"{LOG_OUTAGE}%")).count() == 1
    assert db.query(SysLog).filter_by(category="mes").count() == 1, "주기마다 1건"


def test_cycle_backoff_grows_exponentially_and_resets(db):
    """인수 2-b: 다음 대기 시간이 지수로 증가, 성공 후 기본 주기로 복귀."""
    _seed(db, 3)
    cfg = _cfg(watchdog_interval_s=10.0, backoff_base_s=10.0, backoff_max_s=100.0)
    fake = FakeMesTransport(down=True)
    adapter = MesAdapter(cfg, transport=fake)
    sleeps: list[float] = []

    def _sleep(s):
        sleeps.append(s)
        if len(sleeps) == 6:      # 6번 실패한 뒤 복구
            fake.down = False

    run_watchdog_forever(cfg=cfg, adapter=adapter, max_cycles=8, sleep_fn=_sleep, now_fn=Clock())
    assert sleeps[:6] == [10.0, 20.0, 40.0, 80.0, 100.0, 100.0], "지수 증가, 상한에서 멈춤"
    assert sleeps[6] == 10.0, "한 번 성공하면 기본 주기"
    db.expire_all()
    assert get_linkage_status(db, cfg).pending == 0
    assert db.query(SysLog).filter(SysLog.message.like(f"{LOG_OUTAGE}%")).count() == 6
    rec = db.query(SysLog).filter(SysLog.message.like(f"{LOG_RECOVERED}%")).all()
    assert len(rec) == 1 and "밀린 3건" in rec[0].message and rec[0].level == "INFO"


def test_backoff_never_shorter_than_normal_interval():
    cfg = _cfg(watchdog_interval_s=10.0, backoff_base_s=0.5, backoff_max_s=30.0)
    delays = [next_delay_s(cfg, WatchdogState(consecutive_failures=n)) for n in range(0, 9)]
    assert delays[0] == 10.0
    assert delays == sorted(delays) and min(delays) == 10.0 and max(delays) == 30.0
    assert backoff_delay(cfg, 0) == 0.5, "backoff_delay 자체는 그대로"


def test_outage_recovery_links_everything_and_holds_nothing(db):
    """인수 3: 상대 장애를 MES_MAX_RETRY 의 3배 주기만큼 지속 → 복구 후 전 건 연계, 보류 0.

    docs/MES_INTERFACE.md §8 시험 5번(단절 → 복구 후 자동 연계)."""
    rows = _seed(db, 7)
    cfg = _cfg(max_retry=3, watchdog_batch_size=3)
    fake = FakeMesTransport(down=True)
    adapter = MesAdapter(cfg, transport=fake)
    state, clock = WatchdogState(), Clock()
    for _ in range(cfg.max_retry * 3):
        res = run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state, now_fn=clock)
        assert res.outage
        clock.advance(next_delay_s(cfg, state))
    st = get_linkage_status(db, cfg, now=clock())
    assert (st.pending, st.held, st.consecutive_failures) == (7, 0, 9)
    assert "강제 단절" in (st.last_error or "")
    assert db.query(MesQualityIf).count() == 0, "장애 동안 어떤 행도 재시도 횟수가 오르지 않았다"

    fake.down = False
    for _ in range(4):
        run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state, now_fn=clock)
        clock.advance(next_delay_s(cfg, state))
    st = get_linkage_status(db, cfg, now=clock())
    assert (st.pending, st.held, st.synced, st.consecutive_failures) == (0, 0, 7, 0)
    assert st.last_error is None
    assert sorted(fake.sent_keys) == sorted(make_idem_key_from_row(r) for r in rows), "중복 없이 한 번씩"


def test_unconfigured_url_holds_nothing_then_drains(db):
    """주소가 없으면 보류 없이 기다리고, 주소가 생기면 밀린 것이 전부 나간다."""
    _seed(db, 3)
    cfg = _cfg(rest_url=None)
    state = WatchdogState()
    for _ in range(20):
        run_watchdog_once(db, cfg=cfg, state=state, now_fn=Clock())
    assert get_linkage_status(db, cfg).held == 0 and db.query(MesQualityIf).count() == 0
    fake = FakeMesTransport()
    run_watchdog_once(db, cfg=_cfg(), adapter=MesAdapter(_cfg(), transport=fake), state=state)
    assert get_linkage_status(db, _cfg()).pending == 0 and len(fake.sent) == 3


# ---- R3 행 단위 재시도·보류·선두 막힘 ------------------------------------------------------

def test_head_of_line_blocking_is_gone(db):
    """인수 4: 오래된 2건이 422 로 계속 거부돼도 나머지 3건이 연계된다(5건, batch=2)."""
    rows = _seed(db, 5)
    bad = {make_idem_key_from_row(r) for r in rows[:2]}
    cfg = _cfg(watchdog_batch_size=2, max_retry=8)
    fake = FakeMesTransport(reject_keys=bad)
    adapter = MesAdapter(cfg, transport=fake)
    clock = Clock()
    for _ in range(20):
        run_watchdog_once(db, cfg=cfg, adapter=adapter, now_fn=clock)
        clock.advance(cfg.watchdog_interval_s)
    db.expire_all()
    assert [r.mes_synced for r in db.query(Inspection).order_by(Inspection.inspected_at)] == [
        False, False, True, True, True]
    assert sorted(fake.sent_keys) == sorted(make_idem_key_from_row(r) for r in rows[2:])


def test_row_rejection_records_error_and_backs_off(db):
    (row,) = _seed(db, 1)
    cfg = _cfg(max_retry=3, backoff_base_s=4.0)
    fake = FakeMesTransport(reject_keys={make_idem_key_from_row(row)})
    adapter = MesAdapter(cfg, transport=fake)
    clock = Clock()
    out = adapter.sync_row_detail(db, row, now=clock())
    assert out.status == OUT_ROW and not out.ok
    s = _staged(db, row)
    assert (s.retry_count, s.last_status_code, s.held, s.consumed) == (1, 422, False, False)
    assert "status=422" in s.last_error and "rejected by fake" in s.last_error
    assert s.next_attempt_at.replace(tzinfo=timezone.utc) == T0 + timedelta(seconds=4)

    # 다음 시도 시각 전에는 고르지 않는다
    clock.advance(3)
    assert run_watchdog_once(db, cfg=cfg, adapter=adapter, now_fn=clock).scanned == 0
    clock.advance(2)
    assert run_watchdog_once(db, cfg=cfg, adapter=adapter, now_fn=clock).rejected == 1
    s = _staged(db, row)
    assert s.retry_count == 2
    assert s.next_attempt_at.replace(tzinfo=timezone.utc) == clock() + timedelta(seconds=8)
    assert get_linkage_status(db, cfg, now=clock()).last_error == s.last_error


def test_exceeding_max_retry_holds_row_and_manual_retry_works(db):
    """인수 5: 상한 초과 → 보류, ERROR 1건, 일반 배치에서 제외, retry-held 로 재시도."""
    good, bad = _seed(db, 2)
    bad_key = make_idem_key_from_row(bad)
    cfg = _cfg(max_retry=2, backoff_base_s=1.0, held_retry_interval_s=600.0)
    fake = FakeMesTransport(reject_keys={bad_key, make_idem_key_from_row(good)})
    adapter = MesAdapter(cfg, transport=fake)
    clock = Clock()
    outcomes = []
    for _ in range(3):  # max_retry=2 → 3번째 거부에서 보류
        outcomes.append(adapter.sync_row_detail(db, bad, now=clock()).status)
        clock.advance(100)
    assert outcomes == [OUT_ROW, OUT_ROW, OUT_HELD]
    s = _staged(db, bad)
    assert (s.held, s.retry_count) == (True, 3) and s.held_at is not None
    db.refresh(bad)
    assert bad.mes_synced is False, "보류 행은 지우지 않고 미연계로 남는다"
    held_logs = db.query(SysLog).filter(SysLog.message.like("MES 연계 보류%")).all()
    assert len(held_logs) == 1 and held_logs[0].level == "ERROR"
    assert held_logs[0].payload["event"] == "held"
    assert get_linkage_status(db, cfg, now=clock()).held == 1

    # 일반 배치에서 빠진다(긴 주기가 오기 전) — 다른 행만 시도한다
    before = fake.calls
    res = run_watchdog_once(db, cfg=cfg, adapter=adapter, now_fn=clock)
    assert res.scanned == 1 and fake.calls == before + 1
    # 긴 주기가 지나면 한 번 다시 시도하고, 또 거부되면 보류로 남는다(로그는 늘지 않는다)
    clock.advance(600)
    run_watchdog_once(db, cfg=cfg, adapter=adapter, now_fn=clock)
    s = _staged(db, bad)
    assert s.held is True and s.retry_count == 4
    assert s.next_attempt_at.replace(tzinfo=timezone.utc) == clock() + timedelta(seconds=600)
    assert db.query(SysLog).filter(SysLog.message.like("MES 연계 보류%")).count() == 1

    # 상대가 고쳐진 뒤 수동 재전송
    fake.reject_keys.clear()
    r = retry_held(db, cfg=cfg, adapter=adapter, now_fn=clock)
    assert (r["held"], r["synced"], r["still_held"]) == (1, 1, 0)
    s = _staged(db, bad)
    assert (s.held, s.retry_count, s.last_error, s.consumed) == (False, 0, None, True)
    assert get_linkage_status(db, cfg, now=clock()).held == 0


def test_held_auto_retry_can_be_turned_off(db):
    """MES_HELD_RETRY_INTERVAL_S <= 0: 자동 재시도 없이 수동 재전송만."""
    (row,) = _seed(db, 1)
    cfg = _cfg(max_retry=0, held_retry_interval_s=0)
    fake = FakeMesTransport(reject_keys={make_idem_key_from_row(row)})
    adapter = MesAdapter(cfg, transport=fake)
    clock = Clock()
    assert adapter.sync_row_detail(db, row, now=clock()).status == OUT_HELD
    assert _staged(db, row).next_attempt_at is None
    clock.advance(10 ** 6)
    assert run_watchdog_once(db, cfg=cfg, adapter=adapter, now_fn=clock).scanned == 0
    assert retry_held(db, cfg=cfg, adapter=adapter, now_fn=clock)["attempted"] == 1


def test_retry_held_stops_on_outage(db):
    rows = _seed(db, 3)
    cfg = _cfg(max_retry=0)
    fake = FakeMesTransport(reject_keys={make_idem_key_from_row(r) for r in rows})
    adapter = MesAdapter(cfg, transport=fake)
    for r in rows:
        adapter.sync_row_detail(db, r, now=T0)
    fake.down = True
    before = fake.calls
    r = retry_held(db, cfg=cfg, adapter=adapter)
    assert (r["held"], r["attempted"], r["synced"], r["outage"]) == (3, 1, 0, 1)
    assert fake.calls == before + 1
    assert get_linkage_status(db, cfg).held == 3, "상대 장애로 보류가 풀리거나 늘지 않는다"


def test_review_change_resets_held_row(db):
    """인수 6: 재확인으로 값이 바뀐 보류 행은 초기화되어 다시 나간다."""
    (row,) = _seed(db, 1)
    key = make_idem_key_from_row(row)
    cfg = _cfg(max_retry=0)
    fake = FakeMesTransport(reject_keys={key})
    adapter = MesAdapter(cfg, transport=fake)
    clock = Clock()
    assert adapter.sync_row_detail(db, row, now=clock()).status == OUT_HELD
    assert run_watchdog_once(db, cfg=cfg, adapter=adapter, now_fn=clock).scanned == 0

    row.manual_verdict = "NG"
    restage_after_review(db, row, cfg)
    db.commit()
    s = _staged(db, row)
    assert (s.held, s.retry_count, s.next_attempt_at, s.last_error) == (False, 0, None, None)
    assert s.manual_verdict == "NG"

    fake.reject_keys.clear()   # 고친 값은 받아 준다
    res = run_watchdog_once(db, cfg=cfg, adapter=adapter, now_fn=clock)
    assert (res.scanned, res.synced) == (1, 1)
    assert fake.sent[-1]["payload"]["manual_verdict"] == "NG"


def test_transport_outcome_keeps_bool_api(db):
    (row,) = _seed(db, 1)
    adapter = MesAdapter(_cfg(), transport=FakeMesTransport(down=True))
    assert adapter.sync_row_detail(db, row).status == OUT_TRANSPORT
    assert adapter.sync_row(db, row) is False
