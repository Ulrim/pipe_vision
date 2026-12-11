"""MES 연계 보완(2026-12-01) — API 쪽: 수신 기준 연계율, /mes/quality 정합, 상태·수동 재전송 권한.

요청서 인수 기준 7~9. (1~6 은 mes/tests/test_retry.py, 11 은 mes/tests/test_evidence.py)
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from core import report
from db.base import SessionLocal
from db.models import Inspection, MesQualityIf
from mes.adapter import STAGING_FIELDS, MesAdapter, make_idem_key_from_row
from mes.config import MesConfig
from mes.transport import FakeMesTransport
from mes.watchdog import run_watchdog_once

_ITEM = "HPHARD"
_T0 = datetime(2037, 7, 2, 1, 0, tzinfo=timezone.utc)   # 다른 시험과 겹치지 않는 달
_PERIOD = "2037-07"


def _item(client, auth):
    r = client.post("/master/items", headers=auth("qa1"), json={
        "item_code": _ITEM, "item_name": "hardening", "ref_length_mm": 250.0,
        "tol_plus_mm": 0.1, "tol_minus_mm": 0.1, "px_to_mm_scale": 0.1, "expected_count": 20,
    })
    assert r.status_code in (201, 409), r.text


def _post(client, i: int, **over) -> dict:
    body = {
        "lot": "HARD-L1", "item_code": _ITEM, "cam_id": "HARD-CAM",
        "inspected_at": (_T0 + timedelta(seconds=i)).isoformat(), "final_verdict": "OK",
        "defect_codes": [], "review_flag": False, "mes_synced": False, "tube_index": 0,
    }
    body.update(over)
    r = client.post("/inspection", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _judge(summary_json: dict):
    """리포트의 연계율 판정(True/False/None)과 표에 찍히는 실적 문구."""
    from aivis_types import KpiSummary

    s = KpiSummary(**summary_json)
    verdict = {k: ok for k, *_rest, ok in report.evaluate_targets(s, [])}
    return verdict["storage_mes_rate_pct"], report.target_actual_text("storage_mes_rate_pct", s, [])


def test_table_mode_rate_is_judged_on_mes_receipt(client, auth, monkeypatch):
    """인수 7: 스테이징만 되고 MES 가 안 가져갔으면 수신 기준 < 100, 리포트 판정 미달. 가져가면 100."""
    monkeypatch.delenv("MES_RATE_BASIS", raising=False)
    _item(client, auth)
    ids = [_post(client, i)["id"] for i in range(3)]

    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": _PERIOD}).json()
    assert (k["stored_count"], k["mes_synced_count"], k["mes_consumed_count"]) == (3, 3, 0)
    assert k["storage_mes_rate_pct"] == 100.0, "스테이징 기준은 100 — MES 가 죽어 있어도"
    assert (k["mes_consumed_rate_pct"], k["mes_rate_basis"]) == (0.0, "consumed")
    ok, text = _judge(k)
    assert ok is False and text.startswith("0.000") and "스테이징 100.000" in text

    db = SessionLocal()
    try:   # MES 가 2건 가져갔다
        for s in db.query(MesQualityIf).filter(MesQualityIf.inspection_id.in_(ids[:2])):
            s.consumed = True
        db.commit()
    finally:
        db.close()
    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": _PERIOD}).json()
    assert k["mes_consumed_rate_pct"] == 66.667 and _judge(k)[0] is False

    db = SessionLocal()
    try:
        db.query(MesQualityIf).filter(MesQualityIf.inspection_id.in_(ids)).update(
            {"consumed": True}, synchronize_session=False)
        db.commit()
    finally:
        db.close()
    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": _PERIOD}).json()
    assert k["mes_consumed_rate_pct"] == 100.0 and _judge(k)[0] is True

    # 리포트(xlsx)에 두 기준이 둘 다 찍힌다
    r = client.get("/kpi/report", headers=auth("qa1"), params={"period": _PERIOD, "fmt": "xlsx"})
    assert r.status_code == 200, r.text


def test_rate_basis_switch_back_to_synced(client, auth, monkeypatch):
    """MES_RATE_BASIS=synced: 종전 판정(스테이징 기준)으로 되돌릴 수 있다 — 발주 측 확답 전까지."""
    _item(client, auth)
    _post(client, 100, lot="HARD-L2")
    monkeypatch.setenv("MES_RATE_BASIS", "synced")
    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": _PERIOD}).json()
    assert k["mes_rate_basis"] == "synced"
    assert _judge(k)[0] is (k["storage_mes_rate_pct"] >= 100.0)
    monkeypatch.setenv("MES_RATE_BASIS", "nonsense")
    k = client.get("/kpi/summary", headers=auth("qa1"), params={"period": _PERIOD}).json()
    assert k["mes_rate_basis"] == "consumed", "잘못된 값은 더 엄격한 쪽으로"


def test_report_detail_rows_show_both_bases():
    from aivis_types import KpiSummary

    s = KpiSummary(
        period="2037-07", total_inspected=3, defect_count=0, process_defect_ppm=0,
        auto_inspected=3, auto_inspection_rate_pct=100, misjudge_count=0, miss_count=0,
        inspection_defect_rate_pct=0, stored_count=3, mes_synced_count=3,
        storage_mes_rate_pct=100.0, mes_mode="table", mes_consumed_count=1,
        mes_consumed_rate_pct=33.333, mes_rate_basis="consumed",
    )
    rows = {r[0]: r[1] for r in report._detail_rows(s, True)}
    assert rows[report.LABELS["mes_staged_rate"][0]] == "100.000"
    assert rows[report.LABELS["mes_consumed_rate"][0]] == "33.333"
    assert "수신" in rows[report.LABELS["mes_rate_basis"][0]]
    # 가짜 전송은 어느 기준이든 판정하지 않는다
    assert report.judged_mes_rate(s.model_copy(update={"mes_mode": "rest_fake"})) is None
    # rest: 실제 응답(mes_synced) 기준
    assert report.judged_mes_rate(
        s.model_copy(update={"mes_mode": "rest", "mes_rate_basis": "synced"})) == 100.0


def test_mes_quality_stages_same_columns_as_watchdog(client, auth):
    """인수 8: POST /mes/quality 로 넣은 행과 워치독이 스테이징한 행의 컬럼 값이 같다."""
    _item(client, auth)
    common = dict(
        lot="HARD-L3", item_code=_ITEM, cam_id="HARD-CAM3", work_order="WO-H1",
        final_verdict="NG", defect_codes=["COUNT"], inspection_stage="CRATE_COUNT",
        tube_index=4, manual_verdict="OK", count_detected=18, count_expected=20,
        meas_length_mm=250.125, deviation_mm=0.125,
    )
    # (가) 워치독 경로: 스테이징 안 된 검사 행(로컬 큐 복구분 같은 경우)
    db = SessionLocal()
    try:
        row = Inspection(**common, inspected_at=_T0 + timedelta(hours=1), mes_synced=False)
        db.add(row)
        db.commit()
        cfg = MesConfig(mode="table", rest_url=None, rest_timeout_s=5.0,
                        idem_header="X-Idempotency-Key", watchdog_interval_s=0.0,
                        watchdog_batch_size=500, max_retry=8, backoff_base_s=0.1,
                        backoff_max_s=1.0, consume_warn_s=0)
        run_watchdog_once(db, cfg=cfg)
        via_watchdog = db.query(MesQualityIf).filter_by(inspection_id=row.id).one()
        a = {f: getattr(via_watchdog, f) for f in STAGING_FIELDS}
    finally:
        db.close()
    # (나) REST 수신 경로
    body = dict(common, inspected_at=(_T0 + timedelta(hours=2)).isoformat(),
                review_flag=False, mes_synced=False)
    r = client.post("/mes/quality", json=body)
    assert r.status_code == 200 and r.json()["status"] == "staged", r.text
    assert r.json()["idem_key"].endswith("|HARD-CAM3|4"), "멱등키 끝은 cam_id|tube_index"
    assert client.post("/mes/quality", json=body).json()["status"] == "duplicate"
    db = SessionLocal()
    try:
        via_rest = db.get(MesQualityIf, r.json()["id"])
        b = {f: getattr(via_rest, f) for f in STAGING_FIELDS}
    finally:
        db.close()
    a.pop("inspected_at"), b.pop("inspected_at")   # 두 행은 시각만 다르게 넣었다
    assert {k: (float(v) if k.endswith("_mm") else v) for k, v in a.items()} == \
           {k: (float(v) if k.endswith("_mm") else v) for k, v in b.items()}
    assert b["inspection_stage"] == "CRATE_COUNT" and b["count_detected"] == 18, "종전엔 빠졌다"


def test_mes_status_schema_and_roles(client, auth):
    """인수 9: GET /mes/status 스키마와 권한(로그인 사용자), POST /mes/retry-held 는 관리자."""
    assert client.get("/mes/status").status_code == 401
    r = client.get("/mes/status", headers=auth("op1"))
    assert r.status_code == 200, r.text
    st = r.json()
    assert set(st) == {
        "total", "synced", "pending", "rate", "mode", "consumed", "consumed_rate", "held",
        "oldest_pending_age_s", "oldest_unconsumed_age_s", "last_error",
        "consecutive_failures", "effective_mode", "rate_basis",
        # 2026-12-11 추가(기존 필드는 그대로): 화면용 요약·미수신 건수·워치독 생존
        "state", "message", "unconsumed", "watchdog_running", "watchdog_last_cycle_age_s",
    }
    assert st["mode"] == "table" and st["total"] == st["synced"] + st["pending"]
    assert st["held"] == 0 and st["consecutive_failures"] == 0

    assert client.post("/mes/retry-held").status_code == 401
    assert client.post("/mes/retry-held", headers=auth("op1")).status_code == 403
    assert client.post("/mes/retry-held", headers=auth("qa1")).status_code == 403
    r = client.post("/mes/retry-held", headers=auth("admin1"))
    assert r.status_code == 200 and r.json() == {
        "held": 0, "attempted": 0, "synced": 0, "still_held": 0, "outage": 0}


def test_held_row_shows_in_status_and_system(client, auth):
    """보류가 생기면 /mes/status 와 /system/status 양쪽에 드러난다."""
    _item(client, auth)
    db = SessionLocal()
    try:
        row = Inspection(lot="HARD-L4", item_code=_ITEM, cam_id="HARD-CAM4",
                         inspected_at=_T0 + timedelta(hours=3), final_verdict="OK",
                         defect_codes=[], mes_synced=False, tube_index=0)
        db.add(row)
        db.commit()
        cfg = MesConfig(mode="rest", rest_url="http://mes.test", rest_timeout_s=5.0,
                        idem_header="X-Idempotency-Key", watchdog_interval_s=0.0,
                        watchdog_batch_size=10, max_retry=0, backoff_base_s=0.1,
                        backoff_max_s=1.0)
        fake = FakeMesTransport(reject_keys={make_idem_key_from_row(row)})
        MesAdapter(cfg, transport=fake).sync_row_detail(db, row)
        row_id = row.id
    finally:
        db.close()
    try:
        st = client.get("/mes/status", headers=auth("op1")).json()
        assert st["held"] == 1 and "status=422" in st["last_error"]
        assert st["oldest_pending_age_s"] is not None
        sysst = client.get("/system/status", headers=auth("op1")).json()
        assert sysst["inspection"]["mes_held"] == 1
        assert sysst["inspection"]["mes_pending"] >= 1
    finally:   # 다른 시험의 held=0 단정을 깨지 않게 치운다
        db = SessionLocal()
        try:
            db.query(MesQualityIf).filter_by(inspection_id=row_id).delete()
            db.query(Inspection).filter_by(id=row_id).delete()
            db.commit()
        finally:
            db.close()
