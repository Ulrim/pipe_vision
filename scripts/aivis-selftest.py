#!/usr/bin/env python3
"""AIVIS 자체 점검 — 검사기 + MES 를 따로 띄워 수주부터 출하까지 한 바퀴 돌려 본다 (2026-12-03).

    python3 scripts/aivis-selftest.py            # 임시 폴더·다른 포트에 따로 띄워 점검하고 끝나면 지운다
    python3 scripts/aivis-selftest.py --keep     # 끝나도 임시 폴더(DB·로그)를 남긴다
    python3 scripts/aivis-selftest.py --json out.json

무엇을 하나:
  독립형 런처(scripts/aivis-standalone.sh)를 **임시 폴더 + 다른 포트(18000/18100) + 시뮬레이터 카메라**로
  띄우고, 현장 하루와 같은 순서로 실제 API 를 부른다 —
  기준정보 등록 → 자재 입고 → 수주·작업지시 → 작업자가 작업지시 선택 → 검사기가 그 LOT 으로 검사 →
  MES 수신 → 재확인 반영 → 자재 투입 → 공정 시작·완료(설비 가동·대기) → 작업 완료(검사기에서 떼기, 생산 입고)
  → 출하(재고 차감) → 월 KPI → AIVIS KPI 반영.

왜 따로 띄우나: 운영 중인 DB 에 시험 데이터를 넣지 않기 위해서다. 운영 포트(8000/8100)와 운영 데이터 폴더는
건드리지 않으므로 운영 중인 파이에서도 돌릴 수 있다(카메라는 쓰지 않는다 — 시뮬레이터).

한계: 실제 카메라·조명·트리거는 점검하지 않는다. 그것은 라이브 뷰와 `vision.tools.run_msa` 로 본다.
표준 라이브러리만 쓴다. 끝나면 항목별 PASS/FAIL 을 찍고, 하나라도 실패하면 종료 코드 1.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))
ITEM = "HP12"            # 런처가 심는 데모 품목(검사 기준정보)
RAW = "ST-AL-TUBE"       # 자체 점검용 원자재
ADMIN_PW = "selftest-admin-pw"
USER_PW = "selftest-pw-1"


class Http:
    """표준 라이브러리 HTTP. (상태코드, 본문) 을 돌려준다 — 4xx/5xx 도 예외가 아니다."""

    def __init__(self, base: str) -> None:
        self.base = base

    def call(self, method: str, path: str, token: str | None = None, body=None,
             params: dict | None = None, timeout: float = 20.0):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except Exception as exc:  # 연결 실패 등
            return 0, {"error": str(exc)}
        try:
            return status, json.loads(raw.decode() or "null")
        except ValueError:
            return status, {"raw": raw[:200].decode(errors="replace")}


class Report:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append({"name": name, "result": "PASS" if ok else "FAIL", "detail": detail})
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
        return ok

    def skip(self, name: str, why: str) -> None:
        self.rows.append({"name": name, "result": "SKIP", "detail": why})
        print(f"  [SKIP] {name} — {why}", flush=True)

    def count(self, result: str) -> int:
        return sum(1 for r in self.rows if r["result"] == result)


def wait_for(fn, timeout: float, interval: float = 1.0):
    """fn() 이 참을 돌려줄 때까지 기다린다. 마지막 값을 돌려준다(시간 초과면 거짓 값)."""
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    return last


def start_stack(home: Path, api_port: int, mes_port: int, log_path: Path) -> subprocess.Popen:
    env = dict(os.environ)
    py = sys.executable
    api_venv = REPO / "services/api/.venv-api/bin/python"
    worker_venv = REPO / "services/vision/.venv/bin/python"
    env.update({
        "AIVIS_HOME": str(home),
        "API_PORT": str(api_port),
        "MES_PORT": str(mes_port),
        "AIVIS_CAMERA": "sim",
        "AIVIS_CAM_ID": "SELFTEST-CAM",
        "AIVIS_ITEM_CODE": ITEM,
        "AIVIS_WORKER_INTERVAL_MS": "700",
        "AIVIS_SERVE_HMI": "false",
        "AIVIS_SERVE_DASHBOARD": "false",
        "AIVIS_RUN_MES": "true",
        "AIVIS_ADMIN_PASSWORD": ADMIN_PW,
        "JWT_SECRET": "selftest-secret-not-for-production",
        "AIVIS_SKIP_BRANCH_CHECK": "1",
        "MES_POLL_INTERVAL_S": "2",
        # 운영 설정이 새어 들어오지 않게: 자체 점검은 항상 table 연계, 로컬 저장, 토큰 없음.
        "MES_MODE": "table",
        "AIVIS_STORAGE_BACKEND": "local",
        "AIVIS_SERVICE_TOKEN": "",
        "AIVIS_REQUIRE_SERVICE_TOKEN": "false",
        "AIVIS_TRIGGER": "timer",
        # 파이에는 전용 venv 가 있다. 없으면(개발 PC·CI) 지금 파이썬으로.
        "AIVIS_API_VENV": env.get("AIVIS_API_VENV") or (str(api_venv) if api_venv.exists() else py),
        "AIVIS_WORKER_VENV": env.get("AIVIS_WORKER_VENV")
        or (str(worker_venv) if worker_venv.exists() else py),
    })
    for k in ("DATABASE_URL", "MES_DATABASE_URL", "MES_AIVIS_DB_URL", "MES_REST_URL",
              "AIVIS_API_URL", "AIVIS_LOT", "AIVIS_ROI", "AIVIS_ARCHIVE_DIR",
              "AIVIS_INSPECTION_STAGE"):
        env.pop(k, None)
    log = log_path.open("w")
    return subprocess.Popen(
        ["bash", str(REPO / "scripts/aivis-standalone.sh")],
        cwd=str(REPO), env=env, stdout=log, stderr=subprocess.STDOUT,
        start_new_session=True,   # 끝낼 때 프로세스 그룹째로 정리한다
    )


def stop_stack(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def run_scenario(api: Http, mes: Http, rep: Report) -> None:
    c = rep.check
    today = datetime.now(KST).date()
    period = today.strftime("%Y-%m")

    # ---- 1. 로그인·계정 ---------------------------------------------------------
    print("\n[1] 로그인·계정")
    st, body = api.call("POST", "/auth/login", body={"username": "admin", "password": ADMIN_PW})
    if not c("관리자 로그인", st == 200 and "access_token" in (body or {}), f"status={st}"):
        return
    admin = body["access_token"]
    tokens = {"admin": admin}
    for name, role in (("st_line", "operator"), ("st_qc", "quality")):
        st, _ = api.call("POST", "/auth/users", admin,
                         {"username": name, "password": USER_PW, "role": role})
        st2, b2 = api.call("POST", "/auth/login", body={"username": name, "password": USER_PW})
        c(f"{role} 계정 생성·로그인", st in (200, 201, 409) and st2 == 200, f"create={st} login={st2}")
        tokens[role] = (b2 or {}).get("access_token")
    op, qc = tokens.get("operator"), tokens.get("quality")
    st, _ = mes.call("GET", "/work-orders", op)
    c("MES 가 검사기 로그인 토큰을 그대로 받는다(로그인 하나)", st == 200, f"status={st}")
    st, _ = mes.call("GET", "/work-orders")
    c("토큰 없이는 MES 가 거부한다", st == 401, f"status={st}")

    # ---- 2. 기준정보 -----------------------------------------------------------
    print("\n[2] 기준정보(품목·BOM·설비·라우팅)")
    st, _ = api.call("GET", f"/master/items/{ITEM}", op)
    c(f"검사 기준정보에 품목 {ITEM} 가 있다", st == 200, f"status={st}")
    st, _ = mes.call("POST", "/items", op, {"item_code": RAW, "name": "원자재", "item_type": "RAW"})
    c("작업자는 기준정보를 등록할 수 없다", st == 403, f"status={st}")
    s1, _ = mes.call("POST", "/items", qc, {"item_code": RAW, "name": "클래드 알루미늄 튜브(점검)",
                                            "item_type": "RAW", "unit": "m", "safety_stock": 100})
    s2, _ = mes.call("POST", "/items", qc, {"item_code": ITEM, "name": "헤더 파이프(점검)",
                                            "item_type": "FG"})
    c("품목 등록(원자재·제품)", s1 == 201 and s2 == 201, f"{s1}/{s2}")
    st, bom = mes.call("PUT", f"/bom/{ITEM}", qc,
                       {"lines": [{"component_code": RAW, "qty_per": 0.25, "scrap_pct": 4}]})
    c("BOM 등록", st == 200 and len(bom) == 1, f"status={st}")
    st, _ = mes.call("POST", "/equipment", qc, {"code": "ST-SAW", "name": "톱 절단기(점검)",
                                                "process_code": "CUT"})
    c("설비 등록", st == 201, f"status={st}")
    st, routing = mes.call("PUT", "/routings/*", qc, {"steps": [
        {"process_code": "CUT", "equipment_code": "ST-SAW"}, {"process_code": "WASH"},
        {"process_code": "INSPECT"}, {"process_code": "PACK"}]})
    c("공통 라우팅 등록(절단→세척→검사→포장)",
      st == 200 and [s["process_code"] for s in routing["steps"]] == ["CUT", "WASH", "INSPECT", "PACK"])

    # ---- 3. 자재 입고 ----------------------------------------------------------
    print("\n[3] 자재 입고")
    st, _ = mes.call("POST", "/stock/receipts", op, {"item_code": RAW, "qty": 20, "lot": "ST-RM-01"})
    _, stock = mes.call("GET", "/stock", op)
    onhand = {r["item_code"]: r for r in stock}
    c("입고 → 현재고 20, 안전재고(100) 미달 경고",
      st == 201 and onhand[RAW]["on_hand"] == 20 and onhand[RAW]["below_safety"] is True)

    # ---- 4. 수주·작업지시 -------------------------------------------------------
    print("\n[4] 수주·작업지시")
    order_date = today - timedelta(days=3)
    st, so = mes.call("POST", "/orders", qc, {"customer": "점검고객", "item_code": ITEM, "qty": 100,
                                              "order_date": order_date.isoformat(),
                                              "due_date": (today + timedelta(days=2)).isoformat()})
    c("수주 등록", st == 201, f"status={st}")
    st, wo = mes.call("POST", "/work-orders", qc, {"so_id": so["id"], "plan_qty": 100})
    c("작업지시 등록(품목은 수주에서, LOT 자동)", st == 201 and wo["item_code"] == ITEM and wo["lot"],
      f"{wo.get('wo_no')} / {wo.get('lot')}")
    wo_id, wo_no, lot = wo["id"], wo["wo_no"], wo["lot"]
    _, ops = mes.call("GET", f"/work-orders/{wo_id}/operations", op)
    c("공정 목록이 라우팅에서 만들어졌다(4개, 전부 대기)",
      [o["process_code"] for o in ops] == ["CUT", "WASH", "INSPECT", "PACK"]
      and all(o["status"] == "PENDING" for o in ops))
    st, other = mes.call("POST", "/work-orders", qc, {"item_code": "ST-NO-SUCH-ITEM", "plan_qty": 10})
    c("검사 기준정보에 없는 품목의 작업지시도 MES 에는 등록된다", st == 201)

    # ---- 5. 라인에서 작업지시 선택 ------------------------------------------------
    print("\n[5] 작업자가 작업지시를 고른다 → 검사기 전환")
    st, _ = api.call("PUT", "/master/active", op, {"item_code": ITEM, "lot": lot, "work_order": wo_no})
    c("넓은 경로(PUT /master/active)는 작업자에게 막혀 있다", st == 403, f"status={st}")
    st, body = api.call("PUT", "/master/active/work-order", op,
                        {"item_code": "ST-NO-SUCH-ITEM", "lot": other["lot"], "work_order": other["wo_no"]})
    c("기준정보에 없는 품목은 고를 수 없다(404, 안내 문구)",
      st == 404 and "품목" in str((body or {}).get("detail", "")), f"status={st}")
    st, act = api.call("PUT", "/master/active/work-order", op,
                       {"item_code": ITEM, "lot": lot, "work_order": wo_no})
    c("작업자가 작업지시를 건다", st == 200 and act["work_order"] == wo_no and act["lot"] == lot,
      f"status={st}")

    def lot_rows():
        s, rows = api.call("GET", "/inspection", op, params={"lot": lot, "limit": 200})
        return rows if s == 200 and isinstance(rows, list) and len(rows) >= 8 else None

    rows = wait_for(lot_rows, timeout=60, interval=2)
    if not c("검사기가 그 LOT 으로 검사한다(60초 안에 8건 이상)", bool(rows),
             f"{len(rows) if rows else 0}건"):
        return
    c("검사 행에 작업지시 번호가 실린다", all(r.get("work_order") == wo_no for r in rows))
    ts = rows[0]["inspected_at"]
    aware = ts.endswith("Z") or "+" in ts[10:]
    drift = None
    if aware:
        drift = abs((datetime.now(timezone.utc)
                     - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds())
    c("검사시각에 시간대 표시가 붙고 실제 시각과 맞는다(9시간 오차 없음)",
      aware and drift is not None and drift < 120, f"{ts}")
    proc = [r["proc_time_ms"] for r in rows if r.get("proc_time_ms") is not None]
    c("처리시간이 기록된다(목표 300ms/ea 이하, 시뮬레이터)",
      bool(proc) and max(proc) <= 300, f"최대 {max(proc) if proc else '-'}ms")

    # ---- 6. MES 수신 -----------------------------------------------------------
    print("\n[6] 검사결과 → MES")

    def received():
        s, d = mes.call("GET", f"/work-orders/{wo_id}", op)
        return d if s == 200 and d["production"]["inspected_rows"] >= 8 else None

    detail = wait_for(received, timeout=40, interval=2)
    if not c("MES 가 검사결과를 가져간다(40초 안에 8건 이상)", bool(detail)):
        return
    c("작업지시가 자동으로 진행 중이 된다", detail["work_order"]["status"] == "RUNNING")
    _, ops = mes.call("GET", f"/work-orders/{wo_id}/operations", op)
    insp = next(o for o in ops if o["process_code"] == "INSPECT")
    c("검사 공정이 자동으로 진행 중이 된다(작업자가 누르지 않는다)",
      insp["status"] == "RUNNING" and insp["auto"] is True and insp["worker"] == "검사기")
    c("검사 공정 수량은 검사기 집계에서 온다", insp["auto_good_qty"] is not None,
      f"양품 {insp['auto_good_qty']} · 불량 {insp['auto_defect_qty']}")

    def linked():
        s, d = api.call("GET", "/mes/status", op)
        return d if s == 200 and d["pending"] == 0 and d["consumed"] > 0 else None

    link = wait_for(linked, timeout=30, interval=2) or api.call("GET", "/mes/status", op)[1]
    c("연계 상태: 미전송 0, 보류 0, 상대 장애 없음",
      link.get("pending") == 0 and link.get("held") == 0 and link.get("consecutive_failures") == 0,
      f"total={link.get('total')} consumed={link.get('consumed')}")
    c("MES 가 오래 안 가져간 건이 없다(폴러 동작)",
      link.get("oldest_unconsumed_age_s") is None or link["oldest_unconsumed_age_s"] < 30,
      f"{link.get('oldest_unconsumed_age_s')}초")
    st, kpi = api.call("GET", "/kpi/summary", qc, params={"period": period})
    c("KPI 연계율 판정 기준이 MES 수신(consumed)이다",
      st == 200 and kpi.get("mes_mode") == "table" and kpi.get("mes_rate_basis") == "consumed")
    # 검사가 계속 도는 중이라 방금 찍힌 몇 건은 다음 폴링(2초)을 기다린다 — 비율 문턱 대신
    # "수신 건수가 있고, 안 가져간 건이 워커 몇 주기 분량을 넘지 않는다" 로 본다(멈춘 폴러는 위에서 잡는다).
    lag = (kpi.get("stored_count") or 0) - (kpi.get("mes_consumed_count") or 0)
    c("KPI 에 수신 기준 연계율이 스테이징 기준과 따로 나온다(미수신은 폴링 대기분뿐)",
      kpi.get("mes_consumed_rate_pct") is not None and (kpi.get("mes_consumed_count") or 0) > 0
      and 0 <= lag <= 15,
      f"수신 {kpi.get('mes_consumed_rate_pct')}% · 스테이징 {kpi.get('storage_mes_rate_pct')}% · 대기 {lag}건")

    # ---- 7. 재확인 → MES 실적 ----------------------------------------------------
    print("\n[7] 재확인 결과가 MES 실적까지 간다")
    ng = next((r for r in rows if r["final_verdict"] == "NG"), None)
    if ng is None:
        _, more = api.call("GET", "/inspection", op, params={"lot": lot, "verdict": "NG", "limit": 5})
        ng = more[0] if more else None
    if ng is None:
        rep.skip("재확인(AI NG → 사람 OK)이 MES 불량 수를 줄인다", "이 실행에는 NG 판정이 없었다")
    else:
        st, _ = api.call("PATCH", f"/inspection/{ng['id']}/review", op, {"manual_verdict": "OK"})
        ok_patch = st == 200

        def reviewed():
            s, q = mes.call("GET", "/quality", op, params={"lot": lot, "limit": 500})
            hit = [x for x in q if x.get("inspection_id") == ng["id"]] if s == 200 else []
            return hit[0] if hit and hit[0].get("manual_verdict") == "OK" else None

        got = wait_for(reviewed, timeout=30, interval=2)
        c("재확인(AI NG → 사람 OK)이 MES 품질이력에 반영된다", ok_patch and bool(got),
          f"review={st}")

    # ---- 8. 자재 투입 ----------------------------------------------------------
    print("\n[8] 자재 소요·투입")
    _, mat = mes.call("GET", f"/work-orders/{wo_id}/materials", op)
    line = mat["lines"][0]
    c("자재 소요 = 지시 100 × 0.25 × 1.04 = 26, 현재고 20 → 부족 6",
      (line["required"], line["on_hand"], line["shortage"]) == (26, 20, 6),
      f"필요 {line['required']} · 현재고 {line['on_hand']} · 부족 {line['shortage']}")
    st, body = mes.call("POST", f"/work-orders/{wo_id}/materials/issue", op, {})
    c("재고가 모자라면 투입을 막고 부족 품목을 알려 준다(409)",
      st == 409 and RAW in str((body or {}).get("detail", "")), f"status={st}")
    mes.call("POST", "/stock/receipts", op, {"item_code": RAW, "qty": 10, "lot": "ST-RM-02"})
    st, mat = mes.call("POST", f"/work-orders/{wo_id}/materials/issue", op, {})
    line = mat["lines"][0] if st == 200 else {}
    c("추가 입고 후 투입 → 투입 26, 현재고 4",
      st == 200 and (line.get("issued"), line.get("on_hand")) == (26, 4), f"status={st}")

    # ---- 9. 공정·설비 ----------------------------------------------------------
    print("\n[9] 공정 진행과 설비 상태")
    cut = next(o for o in ops if o["process_code"] == "CUT")
    wash = next(o for o in ops if o["process_code"] == "WASH")
    base = f"/work-orders/{wo_id}/operations"
    st, _ = mes.call("POST", "/equipment/ST-SAW/state", op, {"state": "DOWN"})
    c("고장은 사유 없이 기록할 수 없다(422)", st == 422, f"status={st}")
    mes.call("POST", "/equipment/ST-SAW/state", op, {"state": "DOWN", "reason": "점검용 고장"})
    st, _ = mes.call("POST", f"{base}/{cut['id']}/start", op, {})
    c("고장 난 설비로는 공정을 시작할 수 없다(409)", st == 409, f"status={st}")
    mes.call("POST", "/equipment/ST-SAW/state", op, {"state": "IDLE"})
    st, _ = mes.call("POST", f"{base}/{cut['id']}/start", op, {})
    _, eqs = mes.call("GET", "/equipment", op)
    eq = next(e for e in eqs if e["code"] == "ST-SAW")
    c("공정 시작 → 설비가 가동, 이 작업지시로 표시",
      st == 200 and eq["state"] == "RUN" and eq["wo_no"] == wo_no, f"state={eq['state']}")
    st, _ = mes.call("POST", f"{base}/{cut['id']}/complete", op, {})
    c("수량 없이는 완료할 수 없다(422)", st == 422, f"status={st}")
    st, _ = mes.call("POST", f"{base}/{cut['id']}/complete", op, {"good_qty": 98, "defect_qty": 2})
    _, eqs = mes.call("GET", "/equipment", op)
    eq = next(e for e in eqs if e["code"] == "ST-SAW")
    c("공정 완료 → 설비가 대기", st == 200 and eq["state"] == "IDLE", f"state={eq['state']}")
    st, _ = mes.call("POST", f"{base}/{wash['id']}/skip", op)
    c("건너뛰기는 작업자에게 막혀 있다(403)", st == 403, f"status={st}")
    st, _ = mes.call("POST", f"{base}/{wash['id']}/start", op, {})   # 진행 중인 채로 작업지시를 끝낸다
    _, util = mes.call("GET", "/equipment-utilization", op)
    row = next(r for r in util["rows"] if r["equipment_code"] == "ST-SAW")
    c("가동률이 계산된다(고장 1회 기록)", row["down_count"] == 1 and row["availability_pct"] is not None,
      f"가동률 {row['availability_pct']}% · 고장 {row['down_count']}회")

    # ---- 10. 작업 완료 ---------------------------------------------------------
    print("\n[10] 작업 완료 → 검사기에서 떼기, 생산 입고")
    st, done = mes.call("PATCH", f"/work-orders/{wo_id}", op, {"status": "DONE"})
    c("작업자가 작업지시를 완료한다", st == 200 and done["status"] == "DONE", f"status={st}")
    good = done.get("good_qty", 0)
    st, rel = api.call("DELETE", "/master/active/work-order", op, params={"work_order": wo_no})
    c("검사기에서 작업지시를 뗀다(LOT·작업지시만 비움)",
      st == 200 and rel["work_order"] is None and rel["lot"] is None and rel["item_code"] == ITEM)
    _, ops = mes.call("GET", f"/work-orders/{wo_id}/operations", op)
    by = {o["process_code"]: o["status"] for o in ops}
    c("끝난 작업지시의 공정이 정리된다(검사 완료, 진행 중이던 세척은 건너뜀, 포장은 대기)",
      by == {"CUT": "DONE", "WASH": "SKIPPED", "INSPECT": "DONE", "PACK": "PENDING"}, str(by))
    _, stock = mes.call("GET", "/stock", op)
    onhand = {r["item_code"]: r["on_hand"] for r in stock}
    c("양품 수만큼 제품 재고가 늘었다", good > 0 and onhand.get(ITEM) == good,
      f"양품 {good} · 재고 {onhand.get(ITEM)}")
    _, txns = mes.call("GET", "/stock/txns", op, params={"wo_id": wo_id})
    kinds = sorted(t["txn_type"] for t in txns)
    c("수불 이력: 투입 1건 + 생산 입고 1건", kinds == ["ISSUE", "PRODUCE"], str(kinds))

    # ---- 11. 출하·KPI ----------------------------------------------------------
    print("\n[11] 출하 → 재고 차감 → 월 KPI → 검사기 KPI 반영")
    ship_qty = max(1, min(good, 5))
    st, _ = mes.call("POST", "/shipments", op, {"so_id": so["id"], "qty": ship_qty,
                                                "ship_date": today.isoformat()})
    c("작업자는 출하를 등록할 수 없다(403)", st == 403, f"status={st}")
    st, ship = mes.call("POST", "/shipments", qc, {"so_id": so["id"], "qty": ship_qty, "lot": lot,
                                                   "ship_date": today.isoformat()})
    c("출하 등록(리드타임 3일, 납기 준수)",
      st == 201 and ship["lead_time_days"] == 3 and ship["on_time"] is True, f"status={st}")
    _, stock = mes.call("GET", "/stock", op)
    onhand = {r["item_code"]: r["on_hand"] for r in stock}
    c("출하한 만큼 제품 재고가 줄었다", onhand.get(ITEM) == good - ship_qty,
      f"{good} − {ship_qty} = {onhand.get(ITEM)}")
    mes.call("POST", "/claims", qc, {"customer": "점검고객", "lot": lot, "defect_qty": 1,
                                     "defect_type": "LEN", "occurred_date": today.isoformat()})
    st, mk = mes.call("GET", "/kpi/monthly", op, params={"period": period})
    c("MES 월 KPI: 출하수량·리드타임·Claim",
      st == 200 and mk["shipped_qty"] == ship_qty and mk["lead_time_days"] == 3.0
      and mk["claim_count"] == 1 and mk["leak_defect_qty"] == 1,
      f"출하 {mk.get('shipped_qty')} · 리드타임 {mk.get('lead_time_days')} · Claim {mk.get('claim_count')}")
    st, _ = api.call("POST", "/kpi/manual", qc, {
        "period": date(today.year, today.month, 1).isoformat(),
        "claim_count": mk["claim_count"], "lead_time_days": mk["lead_time_days"],
        "shipped_qty": mk["shipped_qty"], "leak_defect_qty": mk["leak_defect_qty"]})
    _, kpi = api.call("GET", "/kpi/summary", qc, params={"period": period})
    c("검사기 KPI 에 반영된다(출하수량·리드타임·Claim·출하유출불량률)",
      st in (200, 201) and kpi.get("shipped_qty") == ship_qty and kpi.get("lead_time_days") == 3.0
      and kpi.get("claim_count") == 1 and kpi.get("shipment_leak_ppm") is not None,
      f"status={st} ppm={kpi.get('shipment_leak_ppm')}")
    st, _ = api.call("GET", "/kpi/report", qc, params={"period": period, "fmt": "xlsx"})
    c("월간 리포트가 만들어진다", st == 200, f"status={st}")

    # ---- 12. 마무리 확인 --------------------------------------------------------
    print("\n[12] 마무리")
    # 워커는 오더를 15초마다 읽는다 — 떼고 나서 최대 그만큼은 앞 LOT 으로 찍힐 수 있다.
    def moved_on():
        s, r = api.call("GET", "/inspection", op, params={"limit": 3})
        return r if s == 200 and r and all(x["lot"] != lot for x in r) else None

    after = wait_for(moved_on, timeout=45, interval=3)
    c("떼어 낸 뒤(45초 안)의 검사는 끝난 LOT 으로 쌓이지 않는다", bool(after),
      f"최근 LOT {after[0]['lot'] if after else lot}")
    _, un = mes.call("GET", "/production/unassigned", op)
    c("작업지시 없이 찍힌 검사는 MES 에 '작업지시 없는 LOT' 으로 따로 모인다",
      isinstance(un, list) and all(u["lot"] != lot for u in un), f"{len(un)}개 LOT")
    st, logs = api.call("GET", "/logs", admin, params={"category": "user", "limit": 200})
    msgs = " ".join(str(x.get("message", "")) for x in logs) if st == 200 else ""
    c("작업지시 선택·해제가 감사 로그에 남는다",
      "master.active.work-order" in msgs and "release" in msgs, f"status={st}")


def main() -> int:
    ap = argparse.ArgumentParser(description="AIVIS 자체 점검(검사기 + MES, 시뮬레이터 카메라)")
    ap.add_argument("--api-port", type=int, default=18000)
    ap.add_argument("--mes-port", type=int, default=18100)
    ap.add_argument("--keep", action="store_true", help="임시 폴더(DB·로그)를 지우지 않는다")
    ap.add_argument("--json", dest="json_out", help="결과를 JSON 으로도 저장")
    args = ap.parse_args()

    home = Path(tempfile.mkdtemp(prefix="aivis_selftest_"))
    log_path = home / "stack.log"
    api, mes = Http(f"http://127.0.0.1:{args.api_port}"), Http(f"http://127.0.0.1:{args.mes_port}")
    rep = Report()
    print(f"AIVIS 자체 점검 — 임시 폴더 {home} · 포트 {args.api_port}/{args.mes_port} · 시뮬레이터 카메라")
    for port, http in ((args.api_port, api), (args.mes_port, mes)):
        if http.call("GET", "/health", timeout=2)[0] != 0:
            print(f"포트 {port} 를 이미 다른 프로그램이 쓰고 있습니다. --api-port/--mes-port 로 바꿔 주세요.")
            return 2
    started = time.monotonic()
    proc = start_stack(home, args.api_port, args.mes_port, log_path)
    try:
        print("\n[0] 기동")
        up = wait_for(lambda: api.call("GET", "/health", timeout=3)[0] == 200
                      and mes.call("GET", "/health", timeout=3)[0] == 200, timeout=90, interval=1.5)
        if not rep.check("검사기 API 와 MES 가 뜬다(90초 안)", bool(up)):
            print(log_path.read_text(errors="replace")[-2000:])
        else:
            _, h = mes.call("GET", "/health")
            rep.check("MES 가 연계 테이블을 읽고 있다", h.get("table_intake") is True, json.dumps(h))
            try:
                run_scenario(api, mes, rep)
            except Exception as exc:  # 점검 스크립트 자체의 오류도 실패로 남긴다
                rep.check("점검 시나리오가 끝까지 돈다", False, f"{type(exc).__name__}: {exc}")
    finally:
        stop_stack(proc)
        if args.keep:
            print(f"\n임시 폴더를 남겼습니다: {home}")
        else:
            shutil.rmtree(home, ignore_errors=True)

    p, f, s = rep.count("PASS"), rep.count("FAIL"), rep.count("SKIP")
    print(f"\n결과: PASS {p} · FAIL {f} · SKIP {s}  ({time.monotonic() - started:.0f}초)")
    if f:
        print("실패한 항목:")
        for r in rep.rows:
            if r["result"] == "FAIL":
                print(f"  - {r['name']}" + (f" — {r['detail']}" if r["detail"] else ""))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(
            {"generated_at": datetime.now(KST).isoformat(), "pass": p, "fail": f, "skip": s,
             "note": "시뮬레이터 카메라 기준 — 실제 카메라·조명은 점검하지 않는다. 인수 증빙이 아니다.",
             "checks": rep.rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if f else 0


if __name__ == "__main__":
    sys.exit(main())
