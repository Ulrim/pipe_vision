"""연계율 증빙 출력(인수 기준 11): 시드한 건수와 출력 수치가 같고, 빈 기간은 0건으로 낸다."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone

from db.models import Inspection, MesQualityIf, SysLog
from mes import cli, evidence
from mes.adapter import MesAdapter, make_idem_key_from_row
from mes.config import MesConfig
from mes.transport import FakeMesTransport
from mes.watchdog import WatchdogState, run_watchdog_once

KST = timezone(timedelta(hours=9))
D0, D1 = date(2026, 11, 1), date(2026, 11, 30)
NOON = datetime(2026, 11, 10, 3, 0, tzinfo=timezone.utc)   # KST 정오


def _kst(*args) -> datetime:
    """KST 벽시계 → UTC. 워커는 검사 시각을 UTC 로 보낸다(sqlite 는 시간대를 저장하지 않는다)."""
    return datetime(*args, tzinfo=KST).astimezone(timezone.utc)


def _cfg(mode="table", **over) -> MesConfig:
    base = dict(mode=mode, rest_url=("http://mes.test" if mode == "rest" else None),
                rest_timeout_s=5.0, idem_header="X-Idempotency-Key", watchdog_interval_s=10.0,
                watchdog_batch_size=100, max_retry=0, backoff_base_s=1.0, backoff_max_s=30.0,
                consume_warn_s=0)
    base.update(over)
    return MesConfig(**base)


def _add(db, i, *, lot="P-1", cam="PI-CAM1", at=None, synced=True, staged=True,
         consumed=False, held=False):
    r = Inspection(lot=lot, item_code="HP12", cam_id=cam, tube_index=i,
                   inspected_at=at or NOON + timedelta(seconds=i),
                   final_verdict="OK", defect_codes=[], mes_synced=synced)
    db.add(r)
    db.flush()
    if staged:
        db.add(MesQualityIf(inspection_id=r.id, lot=lot, item_code="HP12",
                            inspected_at=r.inspected_at, cam_id=cam,
                            idem_key=f"k-{lot}-{cam}-{i}-{r.id}", final_verdict="OK",
                            consumed=consumed, held=held))
    return r


def test_evidence_counts_match_seed(db, tmp_path):
    for i in range(6):                                   # 수신 확인 6
        _add(db, i, consumed=True)
    for i in range(6, 9):                                # 스테이징만 3(MES 가 아직 안 가져감)
        _add(db, i)
    _add(db, 9, synced=False, staged=False)              # 미연계 1(스테이징 전)
    _add(db, 10, synced=False, held=True)                # 미연계 1(보류)
    for i in range(4):                                   # 수집용 LOT 4 — 합계 제외
        _add(db, 20 + i, lot="TRAIN-OIL-1", consumed=True)
    for i in range(2):                                   # 데모(시뮬레이터 카메라) 2 — 합계 제외
        _add(db, 30 + i, cam="SIM-PC", consumed=True)
    # 기간 밖(12/1 00:00 KST) — 안 센다. 11/30 23:59 KST 는 센다.
    _add(db, 40, at=_kst(2026, 12, 1, 0, 0), consumed=True)
    _add(db, 41, at=_kst(2026, 11, 30, 23, 59), consumed=True)
    db.commit()

    ev = evidence.collect(db, D0, D1, cfg=_cfg(), label="개발 DB(시험 시드)")
    assert (ev.total, ev.staged, ev.synced, ev.consumed) == (12, 11, 10, 7)
    assert (ev.pending, ev.held, ev.training, ev.demo, ev.fake_sent) == (2, 1, 4, 2, 0)
    assert (ev.synced_rate, ev.consumed_rate) == (83.333, 58.333)
    assert ev.mode == "table" and ev.outages == []

    md_path, csv_path = evidence.write(ev, tmp_path / "ev.md")
    md = md_path.read_text(encoding="utf-8")
    assert "| 건수 | 전체 검사 건수 | 12 |" in md and "| 건수 | MES 수신 확인 건수 | 7 |" in md
    assert "| 연계율 | MES 수신 기준 (%) | 58.333 |" in md
    assert "개발 DB(시험 시드)" in md and "기간 중 상대 장애 기록 없음" in md
    assert f"DB 종류: {db.get_bind().dialect.name}" in md and "password" not in md.lower()
    rows = {(r["구분"], r["항목"]): r["값"]
            for r in csv.DictReader(csv_path.open(encoding="utf-8-sig"))}
    assert rows[("건수", "전체 검사 건수")] == "12"
    assert rows[("건수", "보류 건수")] == "1"
    assert rows[("연계율", "스테이징·전송 기준 (%)")] == "83.333"
    assert rows[("합계 제외", "수집용 LOT 건수")] == "4"
    assert rows[("합계 제외", "데모 건수")] == "2"


def test_empty_period_is_zero_not_100(db, tmp_path):
    """빈 기간: 0건으로 내고 연계율은 '산출 불가' — 100% 로 내지 않는다."""
    _add(db, 1, consumed=True)   # 기간 밖(11월) 데이터만 있다
    db.commit()
    ev = evidence.collect(db, date(2026, 9, 1), date(2026, 9, 30), cfg=_cfg())
    assert ev.total == 0 and ev.synced_rate is None and ev.consumed_rate is None
    md_path, csv_path = evidence.write(ev, tmp_path / "empty")
    md = md_path.read_text(encoding="utf-8")
    assert "0건" in md and "산출 불가" in md and "100" not in md.split("## 산출 기준")[0].replace(
        "100% 로 읽지 말 것", "")
    assert "산출 불가" in csv_path.read_text(encoding="utf-8-sig")


def test_fake_transport_rows_are_kept_out_of_totals(db):
    """가짜 전송으로 연계 표시된 건은 연계 건수에 섞지 않는다."""
    cfg = _cfg("rest", rest_url=None, rest_fake=True)
    for i in range(3):
        _add(db, i, synced=False, staged=False)
    db.commit()
    run_watchdog_once(db, cfg=cfg)          # MES_REST_FAKE 전송 — mes_synced=true, consumed=false
    ev = evidence.collect(db, D0, D1, cfg=cfg)
    assert ev.mode == "rest_fake"
    assert (ev.total, ev.synced, ev.consumed, ev.fake_sent, ev.pending) == (3, 0, 0, 3, 0)
    assert ev.synced_rate == 0.0
    assert "인수 증빙이 아니다" in evidence.to_markdown(ev)


def test_outage_intervals_come_from_watchdog_logs(db):
    """연속 실패 구간(시작·종료·복구 후 처리 건수)을 워치독 로그에서 읽는다."""
    cfg = _cfg("rest", max_retry=8)
    rows = [_add(db, i, synced=False, staged=False) for i in range(4)]
    db.commit()
    fake = FakeMesTransport(down=True, down_status=503)
    adapter = MesAdapter(cfg, transport=fake)
    state = WatchdogState()
    t = [datetime(2026, 11, 12, 3, 0, tzinfo=timezone.utc)]
    for _ in range(3):
        run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state, now_fn=lambda: t[0])
        t[0] += timedelta(seconds=30)
    fake.down = False
    run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state, now_fn=lambda: t[0])
    # 로그 시각은 DB 가 찍는다(지금) — 기간 안으로 옮긴다
    for j, log in enumerate(db.query(SysLog).order_by(SysLog.id)):
        log.ts = datetime(2026, 11, 12, 3, 0, tzinfo=timezone.utc) + timedelta(seconds=30 * j)
    db.commit()

    ev = evidence.collect(db, D0, D1, cfg=cfg)
    assert (ev.total, ev.synced, ev.consumed, ev.pending) == (4, 4, 4, 0)
    assert len(ev.outages) == 1
    o = ev.outages[0]
    assert o.start == datetime(2026, 11, 12, 3, 0, tzinfo=timezone.utc)
    assert o.end is not None and (o.cycles, o.backlog) == (3, 4)
    assert "강제 단절" in o.error
    md = evidence.to_markdown(ev)
    assert "| 1 | 2026-11-12 12:00:00 |" in md and "| 3 | 4 |" in md
    assert sorted(fake.sent_keys) == sorted(make_idem_key_from_row(r) for r in rows)


def test_cli_evidence_and_retry_held(db, tmp_path, capsys):
    _add(db, 1, consumed=True)
    db.commit()
    out = tmp_path / "sub" / "mes_evidence"
    assert cli.main(["evidence", "--from", "2026-11-01", "--to", "2026-11-30",
                     "--out", str(out), "--label", "개발 DB"]) == 0
    assert out.with_suffix(".md").exists() and out.with_suffix(".csv").exists()
    assert "전체 1건" in capsys.readouterr().out
    assert cli.main(["evidence", "--from", "2026-11-30", "--to", "2026-11-01",
                     "--out", str(out)]) == 2
    assert cli.main(["retry-held"]) == 0
    assert '"held": 0' in capsys.readouterr().out
