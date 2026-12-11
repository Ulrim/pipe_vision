"""현장 장애 주입 — 실제 프로세스(런처가 띄운 API·MES·시뮬레이터 워커)를 죽였다 살려 본다 (2026-12-11, QA).

자체 점검(scripts/aivis-selftest.py)은 '잘 되는 하루'를 본다. 이 파일은 그 하루 중에 사고가 나는 경우를 본다:

  1. 검사 중 API 가 죽었다 다시 뜬다   → 워커가 스풀에 모았다가 다시 보낸다. 빠진 검사·중복이 없어야 한다.
  2. API 가 죽으면 누가 다시 띄우나     → 런처가 다시 띄우거나, 스스로 끝나 systemd 가 다시 띄우게 해야 한다.
  3. MES 가 꺼졌다 켜진다               → 연계 표가 밀렸다가 전부 수신된다. 중복이 없어야 한다.
  4. 같은 검사를 여러 번(동시에도) 보낸다 → 행은 하나.
  5. DB 디스크가 가득 찼다 풀린다        → 그동안의 검사결과가 사람 손 없이 DB 로 돌아와야 한다.
     (백업 폴더가 업데이트에 치워지지 않는지는 test_autoupdate_faults.py 16번)

실제 포트(기본 19000/19100)를 쓰고 2분쯤 걸려 기본은 건너뛴다. 5번은 tmpfs 를 마운트하므로 root 가 필요하다
(안 되면 그 시험만 건너뛴다).

    AIVIS_RUN_FAULTS=1 pytest tests/e2e/test_field_faults.py

시뮬레이터 카메라·합성 영상이다 — **인수 증빙이 아니다**(저장·연계 경로가 장애에서 회복되는지만 본다).
`xfail` 은 오늘 확인된 결함이다(docs/RELEASE_CHECKLIST.md 의 결함 번호). 고쳐지면 XPASS → 표식을 지운다.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
API_PORT = int(os.environ.get("AIVIS_FAULTS_API_PORT", "19000"))
MES_PORT = int(os.environ.get("AIVIS_FAULTS_MES_PORT", "19100"))
INTERVAL_S = 0.7          # 자체 점검 런처 설정(AIVIS_WORKER_INTERVAL_MS=700)

pytestmark = [
    pytest.mark.skipif(os.environ.get("AIVIS_RUN_FAULTS") != "1",
                       reason="AIVIS_RUN_FAULTS=1 일 때만(실제 프로세스·포트 사용, 약 2분)"),
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc 로 프로세스 환경을 읽는다(리눅스)"),
]


def _selftest_module():
    spec = importlib.util.spec_from_file_location("aivis_selftest", REPO / "scripts/aivis-selftest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _http(method: str, url: str, body=None, token: str | None = None, timeout: float = 20.0):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"null")
        except ValueError:
            return exc.code, None
    except Exception:  # noqa: BLE001 — 연결 실패
        return 0, None


def _wait(fn, timeout: float, interval: float = 0.5):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    return last


class Stack:
    """런처가 띄운 스택 + 자식 프로세스(API·MES)를 같은 환경으로 다시 띄우는 도우미."""

    def __init__(self, home: Path, proc: subprocess.Popen, log: Path, admin_pw: str) -> None:
        self.home, self.proc, self.log, self.admin_pw = home, proc, log, admin_pw
        self.api = f"http://127.0.0.1:{API_PORT}"
        self.mes = f"http://127.0.0.1:{MES_PORT}"
        self.extra: list[subprocess.Popen] = []
        self.db_on_tmpfs = False
        self.api_supervised: bool | None = None       # 1번 시험이 채운다

    # --- 프로세스 ---------------------------------------------------------------
    def _children(self, needle: str) -> list[int]:
        out = []
        for p in Path("/proc").iterdir():
            if not p.name.isdigit():
                continue
            try:
                cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
                env = (p / "environ").read_bytes()
            except OSError:
                continue
            if needle in cmd and f"AIVIS_HOME={self.home}".encode() in env:
                out.append(int(p.name))
        return out

    def kill(self, needle: str) -> dict:
        """그 자식을 SIGKILL(갑자기 죽음). 다시 띄울 때 쓸 명령·환경·작업 폴더를 돌려준다."""
        pids = self._children(needle)
        assert len(pids) == 1, f"{needle}: {pids}"
        pid = pids[0]
        spec = {
            "argv": [a.decode() for a in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if a],
            "env": dict(kv.decode(errors="replace").split("=", 1)
                        for kv in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0") if b"=" in kv),
            "cwd": os.readlink(f"/proc/{pid}/cwd"),
        }
        os.kill(pid, signal.SIGKILL)
        _wait(lambda: not Path(f"/proc/{pid}").exists() or
              Path(f"/proc/{pid}/status").read_text().find("Z (zombie)") >= 0, 5, 0.1)
        return spec

    def respawn(self, spec: dict) -> None:
        out = (self.home / f"respawn-{len(self.extra)}.log").open("w")
        self.extra.append(subprocess.Popen(spec["argv"], cwd=spec["cwd"], env=spec["env"], stdout=out,
                                           stderr=subprocess.STDOUT, start_new_session=True))

    def up(self, base: str) -> bool:
        return _http("GET", base + "/health", timeout=2)[0] == 200

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
        for p in self.extra:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()

    # --- 상태 -------------------------------------------------------------------
    def q(self, db: str, sql: str, *args):
        con = sqlite3.connect(f"file:{self.home}/db/{db}?mode=ro", uri=True, timeout=15)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def rows(self) -> int:
        return self.q("aivis.db", "select count(*) from inspection")[0][0]

    def duplicate_keys(self) -> int:
        return self.q("aivis.db", "select count(*) from (select 1 from inspection group by lot, item_code, "
                                  "inspected_at, cam_id, coalesce(tube_index, 0) having count(*) > 1)")[0][0]

    def max_gap_s(self, since: str) -> float:
        """since(UTC 'YYYY-MM-DD HH:MM:SS') 이후 워커 검사 사이의 가장 긴 빈틈(초)."""
        r = self.q("aivis.db", "select max(d) from (select (julianday(inspected_at) - julianday(lag(inspected_at) "
                               "over (order by inspected_at))) * 86400.0 d from inspection "
                               "where cam_id = 'SELFTEST-CAM' and inspected_at >= ?)", since)
        return float(r[0][0] or 0.0)

    def spool_pending(self) -> int:
        return len(list((self.home / "spool/pending").glob("*.json")))

    def spool_dead(self) -> int:
        return len(list((self.home / "spool/dead").glob("*.json")))

    def api_queue(self) -> int:
        return len(list((self.home / "api-queue").glob("*.json")))

    def token(self) -> str:
        st, body = _http("POST", self.api + "/auth/login", {"username": "admin", "password": self.admin_pw})
        assert st == 200, (st, body)
        return body["access_token"]


def _utc_now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    for port in (API_PORT, MES_PORT):
        assert _http("GET", f"http://127.0.0.1:{port}/health", timeout=1)[0] == 0, f"포트 {port} 를 이미 쓰고 있다"
    st = _selftest_module()
    home = tmp_path_factory.mktemp("faults-home")
    (home / "db").mkdir()
    mounted = False
    if os.geteuid() == 0 and shutil.which("mount"):
        mounted = subprocess.run(["mount", "-t", "tmpfs", "-o", "size=24m", "tmpfs", str(home / "db")],
                                 capture_output=True).returncode == 0
    # 런처는 지금 환경변수를 물려받는다. 다른 시험이 심어 둔 값(MES_POLLER_ENABLED=false, DATABASE_URL …)이
    # 새어 들어가면 스택이 다르게 돈다 — 띄우는 동안만 걷어 내고 끝나면 되돌린다(자체 점검 시험과 같은 규칙).
    saved = dict(os.environ)
    for k in list(os.environ):
        if k.startswith(("DATABASE_URL", "MES_", "AIVIS_TEST_")):
            del os.environ[k]
    # API 의 저장 실패 백업 폴더를 임시 폴더로(기본값은 저장소 안 services/api/local_queue — 결함 S-03).
    os.environ["AIVIS_LOCAL_QUEUE_DIR"] = str(home / "api-queue")
    os.environ["AIVIS_API_VENV"] = os.environ["AIVIS_WORKER_VENV"] = sys.executable
    os.environ["TZ"] = "Asia/Seoul"             # 현장 시각대 — 시각 9시간 어긋남을 같이 잡는다
    log = home / "stack.log"
    try:
        proc = st.start_stack(home, API_PORT, MES_PORT, log)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    s = Stack(home, proc, log, st.ADMIN_PW)
    s.db_on_tmpfs = mounted
    try:
        assert _wait(lambda: s.up(s.api) and s.up(s.mes), 90, 1.0), log.read_text(errors="replace")[-2000:]
        assert _wait(lambda: s.rows() >= 5, 60, 1.0), "워커가 검사를 시작하지 않았다\n" + log.read_text(errors="replace")[-2000:]
        yield s
    finally:
        s.stop()
        if mounted:
            subprocess.run(["umount", str(home / "db")], capture_output=True)


# =============================================================================
# 1. 검사 중 API 가 죽었다 다시 뜬다
# =============================================================================
def test_api_crash_and_restart_loses_no_inspection(stack: Stack) -> None:
    since = _utc_now()
    before = stack.rows()
    spec = stack.kill("uvicorn main:app")
    assert not stack.up(stack.api)
    # 워커는 멈추지 않고 검사를 계속하며 스풀에 모은다.
    assert _wait(lambda: stack.spool_pending() >= 8, 30), f"스풀에 안 쌓인다(대기 {stack.spool_pending()})"
    time.sleep(8)
    # 그 사이 누가 API 를 다시 띄웠나(런처) 또는 런처가 스스로 끝났나(systemd 가 다시 띄운다) — 2번 시험이 본다.
    stack.api_supervised = stack.up(stack.api) or stack.proc.poll() is not None
    assert stack.proc.poll() is None or stack.api_supervised
    queued = stack.spool_pending()
    assert stack.rows() == before, "API 가 죽어 있는 동안에는 DB 에 들어갈 수 없다"

    if not stack.up(stack.api):
        stack.respawn(spec)
    assert _wait(lambda: stack.up(stack.api), 40), "API 가 다시 뜨지 않는다"
    assert _wait(lambda: stack.spool_pending() == 0, 60), f"스풀이 비워지지 않는다(대기 {stack.spool_pending()})"
    time.sleep(2)
    assert stack.spool_dead() == 0, "재전송이 거부돼 dead/ 로 간 검사가 있다"
    assert stack.rows() >= before + queued, (before, queued, stack.rows())
    assert stack.duplicate_keys() == 0, "재전송으로 같은 검사가 두 번 들어갔다"
    # 죽어 있던 동안의 검사도 '찍은 시각' 그대로 들어온다 — 검사 간격(0.7초)보다 긴 빈틈이 없다.
    assert stack.max_gap_s(since) < INTERVAL_S * 3, f"빠진 검사가 있다(가장 긴 빈틈 {stack.max_gap_s(since):.1f}초)"


@pytest.mark.xfail(reason="결함 S-02: 런처(aivis-standalone.sh)는 워커만 지켜본다. API(또는 MES)가 죽어도 다시 띄우지 않고 "
                          "스스로 끝나지도 않아 systemd 도 모른다 — 화면·저장이 재부팅 때까지 멈춘다(워커는 스풀에 계속 쌓음)")
def test_api_crash_is_noticed_by_the_launcher(stack: Stack) -> None:
    if stack.api_supervised is None:
        pytest.skip("1번 시험이 먼저 돌아야 한다")
    assert stack.api_supervised, "API 가 죽은 지 16초가 지나도 다시 뜨지 않았고 런처도 그대로 돌고 있다"


# =============================================================================
# 3. MES 가 꺼졌다 켜진다
# =============================================================================
def test_mes_down_then_up_catches_up_without_duplicates(stack: Stack) -> None:
    token = stack.token()
    assert _wait(lambda: stack.q("aivis.db", "select count(*) from mes_quality_if where consumed")[0][0] >= 5, 40)
    spec = stack.kill("mes_app.main:app")
    rows0 = stack.rows()
    # MES 가 없어도 검사·저장은 계속되고, 연계 표에 '아직 안 가져간 행'이 쌓인다.
    backlog = _wait(lambda: (n := stack.q("aivis.db", "select count(*) from mes_quality_if where not consumed")[0][0]) >= 8
                    and n, 40)
    assert backlog, "연계 표에 밀린 행이 안 생긴다"
    assert stack.rows() > rows0 and stack.up(stack.api)
    st, status = _http("GET", stack.api + "/mes/status", token=token)
    assert st == 200 and status["consumed"] < status["total"], status
    assert status["rate_basis"] == "consumed" and status["consumed_rate"] < 100.0, \
        "MES 가 꺼져 있는데 연계율이 100% 로 나오면 안 된다(수신 기준)"

    stack.respawn(spec)
    assert _wait(lambda: stack.up(stack.mes), 40), "MES 가 다시 뜨지 않는다"
    # 밀린 것을 다 가져간다(새로 들어오는 1~2건은 폴링 대기일 수 있다).
    assert _wait(lambda: stack.q("aivis.db", "select count(*) from mes_quality_if where not consumed")[0][0] <= 3, 60)
    time.sleep(3)
    staged = {r[0] for r in stack.q("aivis.db", "select idem_key from mes_quality_if where consumed")}
    got = [r[0] for r in stack.q("mes.db", "select idem_key from mes_quality_record")]
    assert len(got) == len(set(got)), "MES 에 같은 검사가 두 번 들어갔다"
    assert len(staged - set(got)) <= 3, f"수신 확인(consumed)됐는데 MES 에 없는 검사: {len(staged - set(got))}건"
    missing_mark = set(got) - {r[0] for r in stack.q("aivis.db", "select idem_key from mes_quality_if where consumed")}
    assert len(missing_mark) <= 3, f"MES 에는 있는데 수신 표시가 안 된 행: {len(missing_mark)}건"
    n_if, n_keys = stack.q("aivis.db", "select count(*), count(distinct idem_key) from mes_quality_if")[0]
    assert n_if == n_keys


# =============================================================================
# 4. 같은 검사를 여러 번 보낸다
# =============================================================================
def test_duplicate_posts_store_one_row(stack: Stack) -> None:
    token = stack.token()
    st, rows = _http("GET", stack.api + "/inspection?limit=1", token=token)
    assert st == 200 and rows
    row = rows[0]
    payload = {k: v for k, v in row.items() if k != "id"}
    # (1) 이미 저장된 검사를 다시 보낸다(응답이 유실돼 워커가 재전송한 경우).
    for _ in range(2):
        st, body = _http("POST", stack.api + "/inspection", payload)
        assert st in (200, 201) and body["status"] == "stored" and body["id"] == row["id"], (st, body)
    # (2) 새 검사를 10곳에서 동시에 보낸다.
    new = dict(payload, lot="QA-DUP-LOT", inspected_at="2026-01-02T03:04:05.123456Z")
    res: list = []
    threads = [threading.Thread(target=lambda: res.append(_http("POST", stack.api + "/inspection", new)))
               for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    time.sleep(1)
    assert all(s in (200, 201) for s, _ in res), [s for s, _ in res]
    assert stack.q("aivis.db", "select count(*) from inspection where lot = 'QA-DUP-LOT'")[0][0] == 1
    assert stack.q("aivis.db", "select count(*) from mes_quality_if where idem_key like 'QA-DUP-LOT%'")[0][0] == 1
    assert len({b.get("id") for _, b in res if b and b.get("status") == "stored"}) == 1
    assert stack.duplicate_keys() == 0


# =============================================================================
# 5. DB 디스크가 가득 찼다 풀린다
# =============================================================================
def _fill(path: Path) -> None:
    with open(path, "wb") as fh:
        try:
            while True:
                fh.write(b"\0" * 65536)
                fh.flush()
        except OSError:
            pass


@pytest.fixture()
def db_disk_full_window(stack: Stack):
    """DB 디스크를 10초쯤 가득 채웠다 푼다. 그동안 API 가 저장 실패로 백업해 둔 건수를 돌려준다."""
    if not stack.db_on_tmpfs:
        pytest.skip("tmpfs 를 마운트할 수 없는 환경(root 아님)")
    since = _utc_now()
    filler = stack.home / "db/FILLER"
    _fill(filler)
    try:
        assert _wait(lambda: stack.api_queue() >= 8, 40), \
            f"디스크가 가득 찼는데 API 백업 폴더에 안 쌓인다(백업 {stack.api_queue()}, 워커 스풀 {stack.spool_pending()})"
    finally:
        filler.unlink()
    return since, stack.api_queue()


@pytest.mark.xfail(reason="결함 S-01: DB 저장이 실패하면 API 는 '저장됨(201, queued)' 으로 답하고 파일로 백업해 두는데, "
                          "그 백업을 다시 넣는 것은 사람이 POST /inspection/retry-queue 를 불러야만 된다(자동 재처리 없음, "
                          "화면에 표시 없음). 그동안 KPI 는 빠진 검사를 세지 않아 자동검사율·저장률이 100% 로 나온다")
def test_results_from_a_full_db_disk_come_back_by_themselves(stack: Stack, db_disk_full_window) -> None:
    since, _ = db_disk_full_window
    try:
        ok = _wait(lambda: stack.api_queue() == 0 and stack.max_gap_s(since) < INTERVAL_S * 3, 45, 1.0)
        assert ok, (f"디스크가 풀린 지 45초가 지나도 백업 {stack.api_queue()}건이 DB 에 들어오지 않았다 "
                    f"(가장 긴 빈틈 {stack.max_gap_s(since):.1f}초)")
    finally:
        _http("POST", stack.api + "/inspection/retry-queue", token=stack.token())     # 다음 시험을 위해 비운다


def test_results_from_a_full_db_disk_are_not_lost(stack: Stack, db_disk_full_window) -> None:
    """자동은 아니어도(위 결함) 잃지는 않는다 — 수동 재처리 한 번으로 빈틈 없이 전부 돌아온다."""
    since, queued = db_disk_full_window
    st, health = _http("GET", stack.api + "/health")
    assert st == 200
    st, body = _http("POST", stack.api + "/inspection/retry-queue", token=stack.token())
    assert st == 200 and body["pending"] == 0 and body["drained"] >= queued, body
    time.sleep(2)
    assert stack.api_queue() == 0
    assert stack.max_gap_s(since) < INTERVAL_S * 3, f"빠진 검사가 있다(가장 긴 빈틈 {stack.max_gap_s(since):.1f}초)"
    assert stack.duplicate_keys() == 0
