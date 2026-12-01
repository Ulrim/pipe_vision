"""AIVIS → MES 종단 연계 (2026-10-14).

인수 지표 4 '데이터 저장 & MES 연계율 100%' 를 **상대가 실제로 받았는지**로 보인다.
종전엔 MES 가 없어 연계율이 'AIVIS 자기 테이블 적재율' 이었다(10/10 점검 지적).

흐름: AIVIS POST /inspection → mes_quality_if 적재 → MES 가 같은 DB 의 연계 테이블을
폴링해 품질이력에 적재하고 consumed 표시 → AIVIS KPI 의 'MES 수신 확인' 이 올라간다.
재확인(AI NG → 사람 OK)은 연계 행을 되돌려 MES 생산실적까지 바뀐다.
로그인은 하나 — AIVIS 가 발급한 토큰으로 MES 를 그대로 쓴다.
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_MES_DIR = Path(__file__).resolve().parents[2] / "services" / "mes"
if str(_MES_DIR) not in sys.path:
    sys.path.insert(0, str(_MES_DIR))

# MES 설정은 import 시점에 굳는다 — 먼저 정한다. 인터페이스 DB = AIVIS DB(독립형 파이와 같은 구성).
os.environ["MES_DATABASE_URL"] = (
    f"sqlite:///{os.path.join(tempfile.mkdtemp(prefix='aivis_mes_e2e_'), 'mes.db')}"
)
os.environ["MES_AIVIS_DB_URL"] = os.environ["DATABASE_URL"]
os.environ["MES_POLLER_ENABLED"] = "false"

_T0 = datetime(2036, 5, 2, 1, 0, tzinfo=timezone.utc)
_LOT = "E2E-MES-L1"


def _ins(i: int, **over) -> dict:
    body = {
        "lot": _LOT, "work_order": "WO-E2E-1", "item_code": "HPE2E", "cam_id": "E2E-CAM",
        "inspected_at": (_T0 + timedelta(seconds=i)).isoformat(), "final_verdict": "OK",
        "defect_codes": [], "review_flag": False, "mes_synced": False, "tube_index": i,
        "inspection_stage": "CUT_LENGTH",
    }
    body.update(over)
    return body


def test_aivis_to_mes_end_to_end():
    from fastapi.testclient import TestClient

    from core.config import get_settings
    from core.security import hash_password
    from db.base import SessionLocal, init_db
    from db.models import AppUser
    from main import app as aivis_app

    from mes_app.main import app as mes_app

    init_db()
    db = SessionLocal()
    try:
        if not db.get(AppUser, "e2e_qa"):
            db.add(AppUser(username="e2e_qa", pw_hash=hash_password("pw12345"),
                           role="quality", active=True))
            db.commit()
    finally:
        db.close()
    svc = get_settings().service_token
    internal = {"X-Service-Token": svc} if svc else {}

    with TestClient(aivis_app) as aivis, TestClient(mes_app) as mes:
        login = aivis.post("/auth/login", json={"username": "e2e_qa", "password": "pw12345"})
        h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        r = aivis.post("/master/items", headers=h, json={
            "item_code": "HPE2E", "item_name": "e2e", "ref_length_mm": 250.0,
            "tol_plus_mm": 0.1, "tol_minus_mm": 0.1, "px_to_mm_scale": 0.1,
            "expected_count": 3})
        assert r.status_code in (201, 409), r.text

        # MES: 작업지시(같은 토큰 — 로그인 하나)
        r = mes.post("/work-orders", headers=h, json={
            "wo_no": "WO-E2E-1", "item_code": "HPE2E", "lot": _LOT, "plan_qty": 3})
        assert r.status_code == 201, r.text
        wo_id = r.json()["id"]

        # AIVIS: 길이 검사 3개(NG 1) + 크레이트 개수 확인 1판(3개)
        ng_id = None
        for i, over in enumerate([{}, {"final_verdict": "NG", "defect_codes": ["LEN"],
                                       "review_flag": True}, {}]):
            r = aivis.post("/inspection", headers=internal, json=_ins(i, **over))
            assert r.status_code == 201, r.text
            if over:
                ng_id = r.json()["id"]
        r = aivis.post("/inspection", headers=internal, json=_ins(
            10, tube_index=0, inspection_stage="CRATE_COUNT", count_detected=3,
            count_expected=3))
        assert r.status_code == 201, r.text

        kpi = aivis.get("/kpi/summary", headers=h, params={"period": "2036-05"}).json()
        assert kpi["mes_mode"] == "table" and kpi["mes_consumed_count"] == 0, "아직 안 가져갔다"

        # MES 가 가져간다
        res = mes.post("/intake/poll", headers=h).json()
        # 같은 DB 에 다른 시험이 남긴 행도 있을 수 있다 — 우리 4건 이상, 가져간 것은 전부 표시.
        assert res["error"] is None and res["stored"] >= 4
        assert res["marked"] == res["stored"]

        kpi = aivis.get("/kpi/summary", headers=h, params={"period": "2036-05"}).json()
        assert kpi["stored_count"] == 4
        assert kpi["mes_consumed_count"] == 4, "MES 수신 확인 = 상대가 실제로 가져간 건수"
        assert kpi["storage_mes_rate_pct"] == 100.0

        d = mes.get(f"/work-orders/{wo_id}", headers=h).json()
        p = d["production"]
        assert d["work_order"]["status"] == "RUNNING", "첫 검사결과로 자동 시작"
        assert (p["good_qty"], p["good_source"], p["defect_total"]) == (3, "crate", 1)
        assert p["stages"][0]["stage"] == "CUT_LENGTH" and p["stages"][0]["final_ng"] == 1

        # 작업자 재확인: 그 NG 는 사실 양품 → MES 실적의 불량에서 빠져야 한다
        r = aivis.patch(f"/inspection/{ng_id}/review", headers=h, json={"manual_verdict": "OK"})
        assert r.status_code == 200, r.text
        res = mes.post("/intake/poll", headers=h).json()
        assert (res["updated"], res["marked"]) == (1, 1)
        p = mes.get(f"/work-orders/{wo_id}", headers=h).json()["production"]
        assert p["defect_total"] == 0 and p["stages"][0]["reviewed"] == 1

        st = mes.get("/intake/status", headers=h).json()
        assert st["interface_pending"] == 0 and st["records_total"] >= 4


# ---- 2026-12-01 MES 연계 보완: MES 정지 → 검사 발생 → MES 재기동 → 전 건 수신, 중복 0 ----

def _setup_user(username: str):
    from core.security import hash_password
    from db.base import SessionLocal, init_db
    from db.models import AppUser

    init_db()
    db = SessionLocal()
    try:
        if not db.get(AppUser, username):
            db.add(AppUser(username=username, pw_hash=hash_password("pw12345"),
                           role="admin", active=True))
            db.commit()
    finally:
        db.close()


def _mes_count(mes, h, lot: str) -> int:
    return len(mes.get("/quality", headers=h, params={"lot": lot, "limit": 500}).json())


def test_mes_down_then_restart_table_mode():
    """table 모드: MES 폴러가 멈춘 동안 AIVIS 는 스테이징만 한다 — 수신 기준 연계율이 그것을 드러낸다.
    MES 가 다시 돌면 전 건을 가져가고, 한 번 더 폴링해도 중복이 없다."""
    from fastapi.testclient import TestClient

    from core.config import get_settings
    from main import app as aivis_app
    from mes_app.main import app as mes_app

    _setup_user("e2e_admin")
    svc = get_settings().service_token
    internal = {"X-Service-Token": svc} if svc else {}
    lot, n = "E2E-DOWN-T1", 6
    t0 = datetime(2038, 2, 3, 1, 0, tzinfo=timezone.utc)

    with TestClient(aivis_app) as aivis, TestClient(mes_app) as mes:
        login = aivis.post("/auth/login", json={"username": "e2e_admin", "password": "pw12345"})
        h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        aivis.post("/master/items", headers=h, json={
            "item_code": "HPE2E", "item_name": "e2e", "ref_length_mm": 250.0,
            "tol_plus_mm": 0.1, "tol_minus_mm": 0.1, "px_to_mm_scale": 0.1, "expected_count": 3})
        mes.post("/intake/poll", headers=h)          # 앞선 시험이 남긴 행을 먼저 비운다
        before = aivis.get("/mes/status", headers=h).json()

        # MES 정지(폴링 없음) 중에 검사가 발생한다
        for i in range(n):
            r = aivis.post("/inspection", headers=internal, json=_ins(
                i, lot=lot, work_order=None, cam_id="E2E-DOWN",
                inspected_at=(t0 + timedelta(seconds=i)).isoformat()))
            assert r.status_code == 201, r.text
        st = aivis.get("/mes/status", headers=h).json()
        assert st["synced"] - before["synced"] == n, "스테이징은 됐다"
        assert st["consumed"] == before["consumed"], "MES 는 아직 못 받았다"
        assert st["oldest_unconsumed_age_s"] is not None
        k = aivis.get("/kpi/summary", headers=h, params={"period": "2038-02"}).json()
        assert (k["storage_mes_rate_pct"], k["mes_consumed_rate_pct"]) == (100.0, 0.0)
        assert k["mes_rate_basis"] == "consumed"
        assert _mes_count(mes, h, lot) == 0

        # MES 재기동 → 전 건 수신
        res = mes.post("/intake/poll", headers=h).json()
        assert res["error"] is None and res["stored"] == n and res["marked"] == n
        assert _mes_count(mes, h, lot) == n
        # 한 번 더 — 중복 0
        again = mes.post("/intake/poll", headers=h).json()
        assert (again["stored"], again["updated"]) == (0, 0)
        assert _mes_count(mes, h, lot) == n
        k = aivis.get("/kpi/summary", headers=h, params={"period": "2038-02"}).json()
        assert k["mes_consumed_count"] == n and k["mes_consumed_rate_pct"] == 100.0
        st = aivis.get("/mes/status", headers=h).json()
        assert st["consumed"] - before["consumed"] == n and st["held"] == 0


def test_mes_down_then_restart_rest_mode():
    """rest 모드: MES 가 죽어 있는 동안 워치독은 배치를 멈추고 물러선다(행은 보류되지 않는다).
    MES 가 살아나면 실제 MES 수신 엔드포인트로 전 건이 한 번씩 들어간다."""
    from fastapi.testclient import TestClient

    from db.base import SessionLocal
    from db.models import Inspection, ItemMaster, MesQualityIf
    from main import app as aivis_app
    from mes.adapter import MesAdapter
    from mes.config import MesConfig
    from mes.transport import HttpxMesTransport
    from mes.watchdog import WatchdogState, get_linkage_status, next_delay_s, run_watchdog_once
    from mes_app.main import app as mes_app

    _setup_user("e2e_admin")
    lot, n = "E2E-DOWN-R1", 5
    t0 = datetime(2038, 3, 3, 1, 0, tzinfo=timezone.utc)
    cfg = MesConfig(mode="rest", rest_url="/intake/quality", rest_timeout_s=5.0,
                    idem_header="X-Idempotency-Key", watchdog_interval_s=10.0,
                    watchdog_batch_size=2, max_retry=2, backoff_base_s=10.0, backoff_max_s=40.0)

    class _Link:
        """AIVIS → MES 사이의 선. down 이면 연결 실패."""

        def __init__(self, mes):
            self.mes, self.down, self.posts = mes, True, 0

        def post(self, url, json=None, headers=None):
            if self.down:
                raise ConnectionError("MES 정지")
            self.posts += 1
            return self.mes.post(url, json=json, headers=headers)

    with TestClient(aivis_app) as aivis, TestClient(mes_app) as mes:
        login = aivis.post("/auth/login", json={"username": "e2e_admin", "password": "pw12345"})
        h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        db = SessionLocal()
        try:
            if not db.get(ItemMaster, "HPE2E"):
                db.add(ItemMaster(item_code="HPE2E", item_name="e2e", ref_length_mm=250.0,
                                  tol_plus_mm=0.1, tol_minus_mm=0.1, px_to_mm_scale=0.1))
            # 다른 시험이 남긴 미전송 행은 이 시험의 대상이 아니다 — 연계된 것으로 치워 둔다.
            db.query(Inspection).filter(Inspection.mes_synced.is_(False)).update(
                {"mes_synced": True}, synchronize_session=False)
            ids = []
            for i in range(n):   # rest 모드로 들어온 검사: 스테이징 없이 미전송
                row = Inspection(lot=lot, item_code="HPE2E", cam_id="E2E-REST", tube_index=i,
                                 inspected_at=t0 + timedelta(seconds=i), final_verdict="OK",
                                 defect_codes=[], mes_synced=False,
                                 inspection_stage="CUT_LENGTH")
                db.add(row)
                db.flush()
                ids.append(row.id)
            db.commit()

            link = _Link(mes)
            adapter = MesAdapter(cfg, transport=HttpxMesTransport(cfg.rest_url, client=link))
            state = WatchdogState()
            delays = []
            for _ in range(cfg.max_retry * 3):       # MES 정지 구간
                res = run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state)
                assert res.outage and res.scanned == 1
                delays.append(next_delay_s(cfg, state))
            assert delays == [10.0, 20.0, 40.0, 40.0, 40.0, 40.0], "주기 단위 지수 백오프"
            st = get_linkage_status(db, cfg)
            assert (st.pending, st.held, st.consecutive_failures) == (n, 0, 6)
            assert db.query(MesQualityIf).filter(MesQualityIf.inspection_id.in_(ids)).count() == 0
            assert _mes_count(mes, h, lot) == 0

            link.down = False                        # MES 재기동
            for _ in range(4):
                run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state)
            assert next_delay_s(cfg, state) == 10.0, "복구 후 기본 주기"
            st = get_linkage_status(db, cfg)
            assert (st.pending, st.held, st.consecutive_failures) == (0, 0, 0)
            assert link.posts == n, "한 건에 한 번씩만 보냈다"
            assert _mes_count(mes, h, lot) == n, "전 건 수신, 중복 0"
            assert db.query(MesQualityIf).filter(
                MesQualityIf.inspection_id.in_(ids), MesQualityIf.consumed.is_(True)).count() == n
            # 같은 것을 다시 보내도 MES 는 중복으로 답하고 늘지 않는다
            db.query(Inspection).filter(Inspection.id == ids[0]).update({"mes_synced": False})
            db.commit()
            run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state)
            assert _mes_count(mes, h, lot) == n
        finally:
            db.close()
