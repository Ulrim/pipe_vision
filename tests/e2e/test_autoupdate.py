"""자동 업데이트(scripts/aivis-autoupdate.sh) — 임시 git 저장소로 실제 스크립트를 돌려 본다 (2026-12-11).

원격(bare) → 설치본(clone) 구조를 임시 폴더에 만들고 새 커밋을 올린 뒤 스크립트를 실행한다.
재시작·정상 확인은 시험용 환경변수(AIVIS_AUTOUPDATE_RESTART_CMD / _HEALTH_CMD)로 바꿔 끼운다 —
systemd·카메라·네트워크 없이 '받기 → 적용 → 확인 → 되돌리기' 흐름만 본다.
"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import sqlite3
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="git·bash 필요")


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


class Site:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.dev = tmp / "dev"          # 개발자 작업본(원격에 올리는 쪽)
        self.origin = tmp / "origin.git"
        self.pi = tmp / "pi"            # 현장 설치본
        self.home = tmp / "home"
        self.restarts = tmp / "restarts.log"
        (self.dev / "scripts").mkdir(parents=True)
        for name in ("aivis-autoupdate.sh", "aivis-update.sh"):
            shutil.copy(REPO / "scripts" / name, self.dev / "scripts" / name)
        (self.dev / "VERSION").write_text("1\n")
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.dev)], check=True)
        _git(self.dev, "add", "-A")
        _git(self.dev, "commit", "-q", "-m", "v1")
        subprocess.run(["git", "clone", "-q", "--bare", str(self.dev), str(self.origin)], check=True)
        _git(self.dev, "remote", "add", "origin", str(self.origin))
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.pi)], check=True)
        self.home.mkdir()

    def release(self, text: str) -> str:
        (self.dev / "VERSION").write_text(text + "\n")
        _git(self.dev, "commit", "-qam", f"v{text}")
        _git(self.dev, "push", "-q", "origin", "main")
        return _git(self.dev, "rev-parse", "HEAD")

    def run(self, *args: str, healthy: str = "true", **env: str) -> subprocess.CompletedProcess:
        e = dict(os.environ)
        for k in list(e):
            if k.startswith("AIVIS_"):
                e.pop(k)
        e.update({
            "AIVIS_HOME": str(self.home), "AIVIS_BRANCH": "main", "AIVIS_AUTOUPDATE_REQUIRE_CI": "false",
            "AIVIS_AUTOUPDATE_RESTART_CMD": f"echo restart >> {self.restarts}",
            "AIVIS_AUTOUPDATE_HEALTH_CMD": healthy, "AIVIS_AUTOUPDATE_SETTLE_S": "0",
            "AIVIS_AUTOUPDATE_POLL_S": "0.1", "AIVIS_AUTOUPDATE_HEALTH_S": "3", "AIVIS_SERVICE_NAME": "",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        })
        e.update(env)
        return subprocess.run(["bash", str(self.pi / "scripts/aivis-autoupdate.sh"), *args],
                              capture_output=True, text=True, env=e, timeout=120)

    def status(self) -> dict:
        return json.loads((self.home / "update/auto.json").read_text(encoding="utf-8"))

    def head(self) -> str:
        return _git(self.pi, "rev-parse", "HEAD")

    def version(self) -> str:
        return (self.pi / "VERSION").read_text().strip()


@pytest.fixture()
def site(tmp_path: Path) -> Site:
    return Site(tmp_path)


def test_up_to_date_does_nothing(site: Site) -> None:
    r = site.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert site.status()["result"] == "up_to_date"
    assert not site.restarts.exists()


def test_new_version_is_applied_and_restarted(site: Site) -> None:
    new = site.release("2")
    r = site.run()
    assert r.returncode == 0, r.stdout + r.stderr
    st = site.status()
    assert st["result"] == "updated" and st["to"] == new and st["last_applied"] == new
    assert site.head() == new and site.version() == "2"
    assert site.restarts.read_text().count("restart") == 1


def test_unhealthy_version_is_rolled_back_and_not_retried(site: Site) -> None:
    old = site.head()
    bad = site.release("2")
    flag = site.tmp / "healthy"
    # 새 버전(VERSION=2)일 때만 비정상인 프로그램을 흉내 낸다.
    check = f"test \"$(cat {site.pi}/VERSION)\" = 1"
    r = site.run(healthy=check)
    assert r.returncode == 1
    st = site.status()
    assert st["result"] == "rolled_back", st
    assert site.head() == old and site.version() == "1"
    assert site.restarts.read_text().count("restart") == 2      # 새 버전으로 한 번, 되돌리고 한 번
    # 같은 버전은 다음 날 다시 시도하지 않는다.
    r = site.run(healthy=check)
    assert r.returncode == 0 and site.status()["result"] == "skipped"
    assert site.head() == old
    # 더 새로운(고친) 버전이 나오면 다시 적용한다.
    flag.write_text("ok")
    fixed = site.release("3")
    r = site.run(healthy="true")
    assert r.returncode == 0 and site.status()["result"] == "updated"
    assert site.head() == fixed and bad != fixed


def test_skips_while_inspecting(site: Site) -> None:
    site.release("2")
    db = site.home / "db/aivis.db"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE inspection (inspected_at TEXT)")
    con.execute("INSERT INTO inspection VALUES (?)", (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"),))
    con.commit()
    con.close()
    r = site.run()
    assert r.returncode == 0
    st = site.status()
    assert st["result"] == "skipped" and "검사 중" in st["message"]
    assert site.version() == "1" and not site.restarts.exists()


def test_off_switch_and_check_mode(site: Site) -> None:
    site.release("2")
    (site.home / "update").mkdir(parents=True, exist_ok=True)
    (site.home / "update/auto.off").write_text("off")
    assert site.run().returncode == 0 and site.version() == "1"
    (site.home / "update/auto.off").unlink()
    r = site.run("--check")
    assert r.returncode == 0 and "조건을 모두 만족" in r.stdout
    assert site.version() == "1"                                   # --check 는 아무것도 바꾸지 않는다
    assert site.run(AIVIS_AUTO_UPDATE="off").returncode == 0 and site.version() == "1"


class _CI(http.server.BaseHTTPRequestHandler):
    conclusion = "success"

    def do_GET(self) -> None:  # noqa: N802
        body = json.dumps({"check_runs": [{"app": {"slug": "github-actions"}, "status": "completed",
                                           "conclusion": type(self).conclusion}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a) -> None:  # 조용히
        pass


def test_only_versions_that_passed_ci(site: Site) -> None:
    srv = http.server.HTTPServer(("127.0.0.1", 0), _CI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # 원격 주소를 GitHub 꼴로 두되 실제로는 임시 저장소에서 받는다(insteadOf).
        _git(site.pi, "config", "remote.origin.url", "https://github.com/acme/aivis.git")
        _git(site.pi, "config", f"url.{site.origin}.insteadOf", "https://github.com/acme/aivis.git")
        env = {"AIVIS_AUTOUPDATE_REQUIRE_CI": "true", "AIVIS_AUTOUPDATE_CI_URL": f"http://127.0.0.1:{srv.server_port}"}
        site.release("2")
        _CI.conclusion = "failure"
        r = site.run(**env)
        assert r.returncode == 0 and site.status()["result"] == "skipped" and site.version() == "1"
        assert "자동 시험에 실패" in site.status()["message"]
        _CI.conclusion = "success"
        r = site.run(**env)
        assert r.returncode == 0 and site.status()["result"] == "updated" and site.version() == "2"
    finally:
        srv.shutdown()
