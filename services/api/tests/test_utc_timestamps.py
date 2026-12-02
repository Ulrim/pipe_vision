"""시각은 항상 UTC 표시(tz)가 붙어 나간다 (2026-12-02).

현장 단독(파이 + sqlite) 구성에서 검사이력의 검사시각이 9시간 이르게 보였다 — sqlite 가 tz 를
저장하지 않아 응답이 'Z' 없이 나갔고, 브라우저가 그것을 현지 시각으로 읽었다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from db.base import SessionLocal
from db.models import Inspection, MesQualityIf
from mes.adapter import make_idem_key_from_row

_ITEM = "HPUTC"


def _item(client, auth):
    r = client.post("/master/items", headers=auth("qa1"), json={
        "item_code": _ITEM, "item_name": "utc", "ref_length_mm": 250.0,
        "tol_plus_mm": 0.1, "tol_minus_mm": 0.1, "px_to_mm_scale": 0.1,
    })
    assert r.status_code in (201, 409), r.text


def _has_tz(iso: str) -> bool:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).tzinfo is not None


def test_inspection_times_carry_utc_offset(client, auth):
    _item(client, auth)
    at = datetime(2039, 4, 5, 10, 13, 24, 381000, tzinfo=timezone.utc)
    r = client.post("/inspection", json={
        "lot": "UTC-L1", "item_code": _ITEM, "cam_id": "UTC-CAM", "inspected_at": at.isoformat(),
        "final_verdict": "OK", "defect_codes": [], "review_flag": False, "mes_synced": False,
        "tube_index": 0})
    assert r.status_code == 201, r.text
    one = client.get(f"/inspection/{r.json()['id']}", headers=auth("op1")).json()
    assert _has_tz(one["inspected_at"]), one["inspected_at"]
    assert datetime.fromisoformat(one["inspected_at"].replace("Z", "+00:00")) == at
    rows = client.get("/inspection", headers=auth("op1"), params={"lot": "UTC-L1"}).json()
    assert rows and all(_has_tz(x["inspected_at"]) for x in rows)


def test_kst_input_is_stored_as_the_same_instant(client, auth):
    """KST 로 들어온 시각도 같은 순간으로 저장된다(sqlite 가 벽시계 값으로 저장하던 것)."""
    _item(client, auth)
    kst = timezone(timedelta(hours=9))
    at = datetime(2039, 4, 6, 19, 0, 0, tzinfo=kst)       # = 10:00 UTC
    r = client.post("/inspection", json={
        "lot": "UTC-L2", "item_code": _ITEM, "cam_id": "UTC-CAM", "inspected_at": at.isoformat(),
        "final_verdict": "OK", "defect_codes": [], "review_flag": False, "mes_synced": False,
        "tube_index": 0})
    assert r.status_code == 201, r.text
    got = client.get(f"/inspection/{r.json()['id']}", headers=auth("op1")).json()["inspected_at"]
    assert datetime.fromisoformat(got.replace("Z", "+00:00")) == at
    # 기간 검색도 같은 순간 기준이다
    hit = client.get("/inspection", headers=auth("op1"), params={
        "lot": "UTC-L2", "from": "2039-04-06T09:59:00+00:00", "to": "2039-04-06T10:01:00+00:00"})
    assert hit.status_code == 200 and len(hit.json()) == 1


def test_row_idem_key_matches_staged_key(client, auth):
    """검사 행에서 다시 만든 멱등키가 적재 때의 키와 같다 — 종전 sqlite 는 tz 표기가 달랐다."""
    _item(client, auth)
    at = datetime(2039, 4, 7, 1, 2, 3, tzinfo=timezone.utc)
    r = client.post("/inspection", json={
        "lot": "UTC-L3", "item_code": _ITEM, "cam_id": "UTC-CAM", "inspected_at": at.isoformat(),
        "final_verdict": "OK", "defect_codes": [], "review_flag": False, "mes_synced": False,
        "tube_index": 2})
    db = SessionLocal()
    try:
        row = db.get(Inspection, r.json()["id"])
        staged = db.query(MesQualityIf).filter_by(inspection_id=row.id).one()
        assert row.inspected_at.tzinfo is not None
        assert make_idem_key_from_row(row) == staged.idem_key
        assert staged.inspected_at == at
    finally:
        db.close()
