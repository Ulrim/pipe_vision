"""GET /inspection — 날짜만 온 기간은 한국 날짜의 하루, 전체 건수는 X-Total-Count (2026-12-11)."""
from __future__ import annotations

from datetime import datetime, timezone

ITEM = "HPPER"
LOT = "PER-L1"


def _post(client, ts: datetime, **over):
    body = {
        "lot": LOT, "item_code": ITEM, "cam_id": "PER-CAM", "inspected_at": ts.isoformat(),
        "final_verdict": "OK", "defect_codes": [], "review_flag": False, "mes_synced": False,
    }
    body.update(over)
    r = client.post("/inspection", json=body)
    assert r.status_code == 201 and r.json()["status"] == "stored", r.text


def _seed(client, auth):
    client.post("/master/items", headers=auth("qa1"), json={
        "item_code": ITEM, "item_name": "기간 시험", "ref_length_mm": 250.0,
        "tol_plus_mm": 0.5, "tol_minus_mm": 0.5, "px_to_mm_scale": 0.05})
    # 한국 날짜 2045-07-10 하루: UTC 로는 07-09 15:00 ~ 07-10 15:00
    for ts in (
        datetime(2045, 7, 9, 14, 59, 59, tzinfo=timezone.utc),    # 07-09 23:59:59 KST — 전날
        datetime(2045, 7, 9, 15, 0, 0, tzinfo=timezone.utc),      # 07-10 00:00:00 KST — 그날 첫 검사
        datetime(2045, 7, 9, 23, 30, 0, tzinfo=timezone.utc),     # 07-10 08:30 KST — 아침(UTC 로는 전날)
        datetime(2045, 7, 10, 6, 0, 0, tzinfo=timezone.utc),      # 07-10 15:00 KST
        datetime(2045, 7, 10, 14, 59, 59, tzinfo=timezone.utc),   # 07-10 23:59:59 KST — 그날 마지막
        datetime(2045, 7, 10, 15, 0, 0, tzinfo=timezone.utc),     # 07-11 00:00 KST — 다음 날
    ):
        _post(client, ts)


def _times(client, auth, **params) -> list[str]:
    r = client.get("/inspection", headers=auth("op1"), params={"lot": LOT, **params})
    assert r.status_code == 200, r.text
    return sorted(x["inspected_at"][:19] for x in r.json())


def test_date_only_means_the_korean_day_end_date_included(client, auth):
    _seed(client, auth)
    got = _times(client, auth, **{"from": "2045-07-10", "to": "2045-07-10"})
    # 종전(0시 UTC 로 읽음)엔 from=to 같은 날이면 0시 정각 것 말고는 아무것도 안 나왔다.
    assert got == ["2045-07-09T15:00:00", "2045-07-09T23:30:00",
                   "2045-07-10T06:00:00", "2045-07-10T14:59:59"]
    assert len(_times(client, auth, **{"from": "2045-07-09", "to": "2045-07-09"})) == 1
    assert len(_times(client, auth, **{"from": "2045-07-10"})) == 5          # 그날 0시(KST)부터
    assert len(_times(client, auth, to="2045-07-10")) == 5                    # 그날 끝(KST)까지


def test_full_timestamps_keep_their_old_meaning(client, auth):
    """시각까지 준 경우는 종전 그대로 — 그 시각 이상·이하(대시보드가 이미 이렇게 보낸다)."""
    got = _times(client, auth, **{"from": "2045-07-09T23:30:00Z", "to": "2045-07-10T06:00:00+00:00"})
    assert got == ["2045-07-09T23:30:00", "2045-07-10T06:00:00"]
    got = _times(client, auth, **{"from": "2045-07-10T00:00:00+09:00", "to": "2045-07-10T08:30:00+09:00"})
    assert got == ["2045-07-09T15:00:00", "2045-07-09T23:30:00"]
    # 표시 없는 시각은 종전처럼 UTC 로 읽는다.
    assert _times(client, auth, **{"from": "2045-07-10T00:00:00", "to": "2045-07-10T06:00:00"}) == [
        "2045-07-10T06:00:00"]


def test_bad_period_is_a_422_with_a_reason(client, auth):
    r = client.get("/inspection", headers=auth("op1"), params={"from": "어제"})
    assert r.status_code == 422 and "from" in r.json()["detail"]
    r = client.get("/inspection", headers=auth("op1"), params={"to": "2045-13-40"})
    assert r.status_code == 422


def test_total_count_header_ignores_paging_and_body_stays_a_list(client, auth):
    r = client.get("/inspection", headers=auth("op1"), params={"lot": LOT, "limit": 2, "offset": 1})
    assert r.status_code == 200
    assert isinstance(r.json(), list) and len(r.json()) == 2      # 본문 형식은 종전 그대로
    assert r.headers["X-Total-Count"] == "6"
    r = client.get("/inspection", headers=auth("op1"),
                   params={"lot": LOT, "from": "2045-07-10", "to": "2045-07-10", "limit": 1})
    assert len(r.json()) == 1 and r.headers["X-Total-Count"] == "4"
    r = client.get("/inspection", headers=auth("op1"), params={"lot": "PER-NONE"})
    assert r.json() == [] and r.headers["X-Total-Count"] == "0"


def test_total_count_header_is_readable_from_another_origin(client, auth):
    """다른 출처(클라우드 화면)의 브라우저는 내놓은 헤더만 읽는다."""
    r = client.get("/inspection", headers={**auth("op1"), "Origin": "https://example.invalid"},
                   params={"lot": LOT, "limit": 1})
    assert "x-total-count" in r.headers.get("access-control-expose-headers", "").lower()


def test_consecutive_ng_threshold_is_served(client, auth):
    """HMI 가 3 을 박아 두지 않게 — 서버 설정값을 내려준다."""
    from core.config import get_settings

    want = get_settings().consec_ng_threshold
    s = client.get("/system/status", headers=auth("op1")).json()
    assert s["consecutive_ng_threshold"] == want
    client.put("/master/active", headers=auth("qa1"),
               json={"item_code": ITEM, "lot": "PER-ACTIVE", "work_order": None})
    try:
        a = client.get("/master/active", headers=auth("op1")).json()
        assert a["consecutive_ng_threshold"] == want
    finally:
        client.delete("/master/active", headers=auth("qa1"))      # 다른 시험에 오더를 남기지 않는다


def test_worker_error_detail_reaches_the_live_view(client, auth):
    """워커가 보낸 한국어 요약(error)과 원문(error_detail)이 둘 다 실시간 현황까지 간다."""
    r = client.post("/inspection/status", json={
        "cam_id": "PER-ERR-CAM", "item_code": ITEM, "expected": 1, "detected": 0, "mismatch": True,
        "ts": "2045-07-10T06:00:00+00:00",
        "error": "사진을 찍지 못했습니다(3번 시도): 카메라가 응답하지 않습니다 — 카메라 케이블·전원을 확인하세요",
        "error_detail": "acquisition failed after 3 retries: camera grab watchdog timeout",
    })
    assert r.status_code == 202, r.text
    st = client.get("/system/stations", headers=auth("op1")).json()["stations"]
    me = next(s for s in st if s["cam_id"] == "PER-ERR-CAM")
    assert me["error"].startswith("사진을 찍지 못했습니다")
    assert me["error_detail"] == "acquisition failed after 3 retries: camera grab watchdog timeout"
    # 구 워커(원문만 보냄)도 그대로 받는다.
    r = client.post("/inspection/status", json={
        "cam_id": "PER-ERR-CAM", "item_code": ITEM, "expected": 1, "detected": 0,
        "ts": "2045-07-10T06:00:01+00:00", "error": "grab timeout"})
    assert r.status_code == 202
    me = next(s for s in client.get("/system/stations", headers=auth("op1")).json()["stations"]
              if s["cam_id"] == "PER-ERR-CAM")
    assert me["error"] == "grab timeout" and me["error_detail"] is None


# --- 미검 입력의 불량 유형(2026-12-11) ---------------------------------------------
def test_review_keeps_manual_defect_codes(client, auth):
    """양품 건을 '실제 불량'으로 넣을 때 고른 유형이 기록에 남고, 검사기 판정은 그대로다. 양품으로 되돌리면 비운다."""
    _seed(client, auth)
    h = auth("op1")
    ts = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)
    _post(client, ts, cam_id="MISS-CAM")
    rid = next(x for x in client.get("/inspection", headers=h, params={"limit": 200}).json()
               if x["cam_id"] == "MISS-CAM")["id"]
    r = client.patch(f"/inspection/{rid}/review", headers=h,
                     json={"manual_verdict": "NG", "manual_defect_codes": ["OIL", "SCR", "OIL"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["manual_verdict"] == "NG" and body["manual_defect_codes"] == ["OIL", "SCR"]
    assert body["final_verdict"] == "OK" and body["defect_codes"] == []
    # 목록에서도 같다(새로고침한 화면이 읽는 곳).
    rows = client.get("/inspection", headers=h, params={"limit": 50}).json()
    assert next(x for x in rows if x["id"] == rid)["manual_defect_codes"] == ["OIL", "SCR"]
    # 유형 없이 다시 불량으로 저장하면 종전 값을 둔다(옛 화면 호환).
    r = client.patch(f"/inspection/{rid}/review", headers=h, json={"manual_verdict": "NG"})
    assert r.json()["manual_defect_codes"] == ["OIL", "SCR"]
    # 모르는 코드는 받지 않는다.
    r = client.patch(f"/inspection/{rid}/review", headers=h,
                     json={"manual_verdict": "NG", "manual_defect_codes": ["BOGUS"]})
    assert r.status_code == 422
    # 양품으로 되돌리면 비운다.
    r = client.patch(f"/inspection/{rid}/review", headers=h, json={"manual_verdict": "OK"})
    assert r.json()["manual_verdict"] == "OK" and r.json()["manual_defect_codes"] is None
