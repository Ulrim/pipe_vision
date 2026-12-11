"""자동 업데이트를 일부러 깨뜨려 본다 — 현장에서 실제로 날 수 있는 경우 (2026-12-11, QA).

`test_autoupdate.py` 가 '잘 되는 길'(적용·되돌림·건너뜀·CI 확인)을 본다면 이 파일은 그 옆길을 본다:
설치(빌드) 실패, 로컬 수정본, 인터넷 없음, 원격이 뒤로 감·다시 쓰임(force push), 동시에 두 번 실행,
`--force`, 되돌린 뒤 수동 업데이트, 상태 파일 내용, 공백이 든 경로, 재시작 실패, `aivis.sh autoupdate`.

같은 방식이다 — 임시 git 저장소(원격 bare → 설치본 clone)에 **실제 스크립트**를 복사해 돌린다.
systemd·카메라·네트워크는 쓰지 않는다(재시작·정상 확인은 시험용 환경변수로 바꿔 끼운다).

`xfail` 로 표시한 시험은 **오늘 확인된 결함**이다(docs/RELEASE_CHECKLIST.md 의 결함 번호와 같다).
scripts/ 는 QA 소유가 아니라 고치지 않고 재현만 남긴다. 고쳐지면 XPASS 로 보인다 → 표식을 지운다.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sqlite3
import stat
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from .test_autoupdate import REPO, Site, _git

pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="git·bash 필요")

_BUSY = "수동 업데이트가 진행 중"


class FaultSite(Site):
    """Site + 조작 메뉴(aivis.sh) + 수동 업데이트 실행 + 가짜 pip."""

    def __init__(self, tmp: Path) -> None:
        super().__init__(tmp)
        shutil.copy(REPO / "scripts" / "aivis.sh", self.dev / "scripts" / "aivis.sh")
        _git(self.dev, "add", "-A")
        _git(self.dev, "commit", "-q", "-m", "조작 메뉴 추가")
        _git(self.dev, "push", "-q", "origin", "main")
        _git(self.pi, "pull", "-q", "--ff-only")
        self.calls = tmp / "pip-calls.log"

    # --- 실행 -----------------------------------------------------------------
    def _env(self, healthy: str = "true", **env: str) -> dict:
        e = {k: v for k, v in os.environ.items() if not k.startswith("AIVIS_")}
        e.update({
            "AIVIS_HOME": str(self.home), "AIVIS_BRANCH": "main", "AIVIS_AUTOUPDATE_REQUIRE_CI": "false",
            # 경로에 공백이 있어도 되게 따옴표로 감싼다(시험 쪽 명령이 깨져서 통과·실패가 갈리면 안 된다).
            "AIVIS_AUTOUPDATE_RESTART_CMD": f"echo restart >> {shlex.quote(str(self.restarts))}",
            "AIVIS_AUTOUPDATE_HEALTH_CMD": healthy, "AIVIS_AUTOUPDATE_SETTLE_S": "0",
            "AIVIS_AUTOUPDATE_POLL_S": "0.1", "AIVIS_AUTOUPDATE_HEALTH_S": "3", "AIVIS_SERVICE_NAME": "",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
            "NO_COLOR": "1",
        })
        e.update(env)
        return {k: v for k, v in e.items() if v is not None}

    def run(self, *args: str, healthy: str = "true", **env: str) -> subprocess.CompletedProcess:
        """자동 업데이트 1회. '수동 업데이트 진행 중' 으로 건너뛰면 잠깐 기다렸다 다시 한다(지금은 저장소별 잠금이라
        다른 저장소의 업데이트에는 걸리지 않는다 — 종전 pgrep 방식의 흔적)."""
        r = None
        for _ in range(60):
            r = subprocess.run(["bash", str(self.pi / "scripts/aivis-autoupdate.sh"), *args],
                               capture_output=True, text=True, env=self._env(healthy, **env), timeout=120)
            if _BUSY not in r.stdout:
                break
            time.sleep(1.0)
        return r

    def update(self, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        """수동 업데이트(scripts/aivis-update.sh)."""
        return subprocess.run(["bash", str(self.pi / "scripts/aivis-update.sh"), *args], cwd=str(cwd or self.tmp),
                              capture_output=True, text=True, env=self._env(**env), timeout=120,
                              stdin=subprocess.DEVNULL)

    def menu(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        """조작 메뉴(scripts/aivis.sh)."""
        r = None
        for _ in range(60):
            r = subprocess.run(["bash", str(self.pi / "scripts/aivis.sh"), *args], cwd=str(self.tmp),
                               capture_output=True, text=True, env=self._env(**env), timeout=120,
                               stdin=subprocess.DEVNULL)
            if _BUSY not in r.stdout:
                break
            time.sleep(1.0)
        return r

    # --- 도우미 ---------------------------------------------------------------
    def release_file(self, rel: str, text: str, message: str = "변경") -> str:
        p = self.dev / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        _git(self.dev, "add", "-A")
        _git(self.dev, "commit", "-q", "-m", message)
        _git(self.dev, "push", "-q", "origin", "main")
        return _git(self.dev, "rev-parse", "HEAD")

    def fake_python(self) -> Path:
        """pip 대신 도는 가짜 파이썬 — requirements 에 BROKEN 이 있으면 실패한다(설치 실패 흉내)."""
        py = self.tmp / "fake-python"
        py.write_text("#!/usr/bin/env bash\n"
                      f"echo \"$*\" >> {shlex.quote(str(self.calls))}\n"
                      "for a in \"$@\"; do [ -f \"$a\" ] && grep -q BROKEN \"$a\" && exit 1; done\n"
                      "exit 0\n")
        py.chmod(py.stat().st_mode | stat.S_IXUSR)
        return py

    def inspecting_now(self) -> None:
        db = self.home / "db/aivis.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE IF NOT EXISTS inspection (inspected_at TEXT)")
        con.execute("INSERT INTO inspection VALUES (?)", (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"),))
        con.commit()
        con.close()

    def bad_commit(self) -> str | None:
        p = self.home / "update/auto.bad_commit"
        return p.read_text().strip() if p.exists() else None

    def restart_count(self) -> int:
        return self.restarts.read_text().count("restart") if self.restarts.exists() else 0

    def log(self) -> str:
        p = self.home / "update/auto.log"
        return p.read_text(encoding="utf-8") if p.exists() else ""


@pytest.fixture()
def site(tmp_path: Path) -> FaultSite:
    return FaultSite(tmp_path)


@pytest.fixture()
def spaced(tmp_path: Path) -> FaultSite:
    """저장소·데이터 폴더 경로에 공백과 한글이 든 설치본."""
    root = tmp_path / "현장 1호기 (pi)"
    root.mkdir()
    return FaultSite(root)


# =============================================================================
# 1. 설치(빌드) 단계 실패
# =============================================================================
def test_build_failure_keeps_old_version_and_does_not_restart(site: FaultSite) -> None:
    """새 버전의 패키지 설치가 실패하면: 코드는 이전 버전으로, 재시작은 하지 않고, 그 버전은 다시 받지 않는다."""
    site.release_file("services/api/requirements.txt", "fastapi\n", "의존 목록 추가")
    assert site.run(AIVIS_API_VENV=str(site.fake_python())).returncode == 0
    old = site.head()
    assert site.restart_count() == 1
    bad = site.release_file("services/api/requirements.txt", "fastapi\nBROKEN-PACKAGE\n", "깨진 의존")

    r = site.run(AIVIS_API_VENV=str(site.fake_python()))
    assert r.returncode == 1, r.stdout + r.stderr
    st = site.status()
    assert st["result"] == "failed" and "설치에 실패" in st["message"], st
    assert st["from"] == old and st["to"] == bad
    assert site.head() == old, "설치 실패 뒤 코드가 이전 버전으로 돌아와 있어야 한다"
    assert (site.pi / "services/api/requirements.txt").read_text() == "fastapi\n"
    assert site.restart_count() == 1, "설치에 실패했으면 돌고 있는 프로그램을 재시작하지 않는다"
    assert site.bad_commit() == bad
    assert st["last_applied"] == old, "마지막으로 적용된 버전 기록은 그대로"
    # 되돌릴 때 이전 버전의 패키지를 다시 설치했다(가짜 pip 이 이전 requirements 로 한 번 더 불렸다).
    assert site.calls.read_text().count("pip install -r") >= 3

    # 다음 날: 같은 버전은 건너뛴다. 고친 버전이 나오면 적용한다.
    r = site.run(AIVIS_API_VENV=str(site.fake_python()))
    assert r.returncode == 0 and site.status()["result"] == "skipped" and site.head() == old
    fixed = site.release_file("services/api/requirements.txt", "fastapi\nuvicorn\n", "의존 고침")
    r = site.run(AIVIS_API_VENV=str(site.fake_python()))
    assert r.returncode == 0 and site.status()["result"] == "updated" and site.head() == fixed
    assert site.bad_commit() is None


# =============================================================================
# 2. 로컬 수정본(stash)
# =============================================================================
def test_local_changes_are_stashed_not_lost(site: FaultSite) -> None:
    """현장에서 고친 파일·새로 만든 파일이 있어도 업데이트는 되고, 그 내용은 stash 에 남는다(지우지 않는다)."""
    (site.pi / "VERSION").write_text("현장에서 고침\n")
    (site.pi / "site-note.txt").write_text("현장 메모\n")
    new = site.release("2")
    r = site.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert site.status()["result"] == "updated" and site.head() == new and site.version() == "2"
    stashes = _git(site.pi, "stash", "list")
    assert "aivis-update-" in stashes, stashes
    assert "현장에서 고침" in _git(site.pi, "show", "stash@{0}:VERSION")
    assert "현장 메모" in _git(site.pi, "show", "stash@{0}^3:site-note.txt")
    # 보관했다는 사실이 자동 업데이트 로그에 남는다(밤에 일어난 일이라 사람이 못 본다).
    assert "stash" in site.log()


def test_local_changes_are_reported_in_status(site: FaultSite) -> None:
    (site.pi / "VERSION").write_text("현장에서 고침\n")
    site.release("2")
    assert site.run().returncode == 0
    msg = site.status()["message"]
    assert "보관" in msg or "stash" in msg, msg


def test_rollback_restores_local_changes(site: FaultSite) -> None:
    (site.pi / "site-note.txt").write_text("현장 메모\n")       # 예: 저장소 폴더에 둔 보정 파일
    site.release("2")
    r = site.run(healthy=f"test \"$(cat {shlex.quote(str(site.pi))}/VERSION)\" = 1")
    assert r.returncode == 1 and site.status()["result"] == "rolled_back"
    assert site.version() == "1"
    assert (site.pi / "site-note.txt").exists(), "되돌렸으면 업데이트 전에 있던 파일도 돌아와야 한다"


def test_local_changes_without_git_identity(site: FaultSite) -> None:
    """새로 설치한 파이에는 git 사용자 정보(user.name/email)가 없다. npm install 이 package-lock.json 을 고쳐
    쓰는 것만으로도 '로컬 수정본'이 생긴다 — 그 상태에서도 업데이트가 돼야 한다(git stash 는 사용자 정보가
    없어도 된다. 스크립트가 stash 대신 commit 을 쓰게 바뀌면 이 시험이 잡는다)."""
    _git(site.pi, "config", "user.useConfigOnly", "true")        # '사용자 정보를 알아낼 수 없음'을 흉내
    (site.pi / "VERSION").write_text("npm 이 고쳐 쓴 파일\n")
    new = site.release("2")
    r = site.run(GIT_AUTHOR_NAME=None, GIT_AUTHOR_EMAIL=None, GIT_COMMITTER_NAME=None, GIT_COMMITTER_EMAIL=None,
                 GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    assert r.returncode == 0, site.log()[-600:]
    assert site.head() == new


# =============================================================================
# 3. 인터넷 없음 / 원격 이상
# =============================================================================
def test_no_internet_is_a_quiet_skip(site: FaultSite) -> None:
    site.release("2")
    old = site.head()
    _git(site.pi, "remote", "set-url", "origin", str(site.tmp / "없는-원격.git"))
    r = site.run()
    assert r.returncode == 0, "인터넷이 없는 것은 실패가 아니다(타이머가 매일 빨갛게 뜨면 안 된다)"
    st = site.status()
    assert st["result"] == "skipped" and "확인하지 못했습니다" in st["message"]
    assert site.head() == old and site.restart_count() == 0
    # 연결이 돌아오면 다음 실행에서 적용된다.
    _git(site.pi, "remote", "set-url", "origin", str(site.origin))
    assert site.run().returncode == 0 and site.version() == "2"


def test_missing_remote_branch_fails_without_touching_code(site: FaultSite) -> None:
    old = site.head()
    r = site.run(AIVIS_BRANCH="release-없음")
    assert r.returncode == 1
    st = site.status()
    assert st["result"] == "failed" and "release-없음" in st["message"] and st["branch"] == "release-없음"
    assert site.head() == old and site.restart_count() == 0


def test_remote_moved_backwards_is_not_a_downgrade(site: FaultSite) -> None:
    """원격이 예전 커밋으로 돌아갔다(force push 로 릴리스 취소). 설치본을 내리지 않고, 실패로도 치지 않는다."""
    v1 = _git(site.dev, "rev-parse", "HEAD")
    v2 = site.release("2")
    assert site.run().returncode == 0 and site.head() == v2
    _git(site.dev, "reset", "-q", "--hard", v1)
    _git(site.dev, "push", "-q", "--force", "origin", "main")
    r = site.run()
    assert r.returncode == 0
    st = site.status()
    assert st["result"] == "up_to_date" and "앞서" in st["message"]
    assert site.head() == v2 and site.restart_count() == 1
    assert st["last_applied"] == v2, "건너뛴 실행이 '마지막 적용' 기록을 지우면 안 된다"


def test_rewritten_remote_history_still_converges(site: FaultSite) -> None:
    v1 = _git(site.dev, "rev-parse", "HEAD")
    site.release("2")
    assert site.run().returncode == 0 and site.version() == "2"
    # 개발자가 v2 를 취소하고 다른 내용(v3)으로 다시 올렸다.
    _git(site.dev, "reset", "-q", "--hard", v1)
    (site.dev / "VERSION").write_text("3\n")
    _git(site.dev, "commit", "-qam", "v3 (v2 대체)")
    _git(site.dev, "push", "-q", "--force", "origin", "main")
    v3 = _git(site.dev, "rev-parse", "HEAD")
    r = site.run()
    assert r.returncode == 0, site.status()
    assert site.head() == v3 and site.version() == "3"


def test_rewritten_remote_history_never_leaves_a_half_state(site: FaultSite) -> None:
    """위 결함이 있는 동안에도 지켜져야 하는 것: 코드는 그대로, 재시작 없음, 실패로 기록."""
    v1 = _git(site.dev, "rev-parse", "HEAD")
    v2 = site.release("2")
    assert site.run().returncode == 0
    _git(site.dev, "reset", "-q", "--hard", v1)
    (site.dev / "VERSION").write_text("3\n")
    _git(site.dev, "commit", "-qam", "v3 (v2 대체)")
    _git(site.dev, "push", "-q", "--force", "origin", "main")
    r = site.run()
    if r.returncode == 0:            # 결함 D-01 이 고쳐진 경우 — 위 시험이 본다
        assert site.version() == "3"
        return
    assert site.status()["result"] == "failed"
    assert site.head() == v2 and site.version() == "2" and site.restart_count() == 1
    assert _git(site.pi, "status", "--porcelain") == ""


# =============================================================================
# 4. 동시에 두 번 실행(잠금)
# =============================================================================
def test_two_runs_at_once_apply_only_once(site: FaultSite) -> None:
    new = site.release("2")
    slow = f"sleep 3; echo restart >> {shlex.quote(str(site.restarts))}"
    first = subprocess.Popen(["bash", str(site.pi / "scripts/aivis-autoupdate.sh")], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, env=site._env(AIVIS_AUTOUPDATE_RESTART_CMD=slow))
    try:
        lock = site.home / "update/auto.lock"
        for _ in range(100):
            if lock.exists():
                break
            time.sleep(0.05)
        time.sleep(0.5)
        second = site.run()
        assert second.returncode == 0
        assert "이미 자동 업데이트가 돌고 있습니다" in second.stdout, second.stdout
        out, _ = first.communicate(timeout=60)
    finally:
        if first.poll() is None:
            first.kill()
    assert first.returncode == 0, out
    assert site.status()["result"] == "updated" and site.head() == new
    assert site.restart_count() == 1, "두 번째 실행이 재시작을 한 번 더 걸면 안 된다"
    # 잠금은 끝나면 풀린다 — 다음 실행이 막히지 않는다.
    r = site.run()
    assert r.returncode == 0 and site.status()["result"] == "up_to_date"


# =============================================================================
# 5. --force
# =============================================================================
def test_force_overrides_inspecting_off_switch_and_bad_mark(site: FaultSite) -> None:
    new = site.release("2")
    site.inspecting_now()
    (site.home / "update").mkdir(parents=True, exist_ok=True)
    (site.home / "update/auto.off").write_text("off")
    (site.home / "update/auto.bad_commit").write_text(new + "\n")
    assert site.run().returncode == 0 and site.version() == "1"            # 꺼져 있다
    r = site.run("--force")
    assert r.returncode == 0, r.stdout + r.stderr
    assert site.status()["result"] == "updated" and site.head() == new
    assert site.bad_commit() is None, "정상으로 떴으면 '되돌렸던 버전' 표식을 지운다"
    assert (site.home / "update/auto.off").exists(), "--force 가 끄기 설정을 지우지는 않는다"


def test_force_still_rolls_back_an_unhealthy_version(site: FaultSite) -> None:
    old = site.head()
    bad = site.release("2")
    site.inspecting_now()
    r = site.run("--force", healthy=f"test \"$(cat {shlex.quote(str(site.pi))}/VERSION)\" = 1")
    assert r.returncode == 1 and site.status()["result"] == "rolled_back"
    assert site.head() == old and site.bad_commit() == bad


def test_force_does_not_override_env_off(site: FaultSite) -> None:
    """설정 파일에서 끈 것(AIVIS_AUTO_UPDATE=off)은 --force 로도 켜지지 않는다(사람이 일부러 잠근 것)."""
    site.release("2")
    r = site.run("--force", AIVIS_AUTO_UPDATE="off")
    assert r.returncode == 0 and site.version() == "1" and site.restart_count() == 0


def test_bad_arguments(site: FaultSite) -> None:
    r = site.run("--nonsense")
    assert r.returncode == 2 and "알 수 없는 옵션" in r.stdout
    r = site.run("--help")
    assert r.returncode == 0 and "--force" in r.stdout and "set -uo" not in r.stdout
    r = site.run("--status")
    assert r.returncode == 0 and "기록이 없습니다" in r.stdout


# =============================================================================
# 6. 되돌린 뒤 수동 업데이트
# =============================================================================
def test_manual_update_after_auto_rollback_reaches_latest(site: FaultSite) -> None:
    old = site.head()
    bad = site.release("2")
    r = site.run(healthy=f"test \"$(cat {shlex.quote(str(site.pi))}/VERSION)\" = 1")
    assert r.returncode == 1 and site.head() == old
    # 사람이 '그래도 올려 보겠다'고 수동 업데이트를 돌린다 — 되돌렸던 버전이라도 수동은 막지 않는다.
    r = site.update("--no-restart")
    assert r.returncode == 0, r.stdout + r.stderr
    assert site.head() == bad and site.version() == "2"
    assert _git(site.pi, "rev-parse", "--abbrev-ref", "HEAD") == "main", "분리된 HEAD 로 남으면 안 된다"
    # 그리고 수동 되돌리기는 자동이 되돌렸던 그 버전(old)으로 간다.
    r = site.update("--rollback", "--no-restart")
    assert r.returncode == 0 and site.head() == old


def test_manual_rollback_rebuilds_what_changed(site: FaultSite) -> None:
    """--rollback 이 코드만 되돌리지 않고 바뀐 패키지도 이전 것으로 다시 설치한다(2026-12-11 변경)."""
    py = str(site.fake_python())
    site.release_file("services/api/requirements.txt", "fastapi==1\n", "의존 v1")
    assert site.update("--no-restart", AIVIS_API_VENV=py).returncode == 0
    old = site.head()
    site.release_file("services/api/requirements.txt", "fastapi==2\n", "의존 v2")
    assert site.update("--no-restart", AIVIS_API_VENV=py).returncode == 0
    before = site.calls.read_text().count("pip install -r")
    r = site.update("--rollback", "--no-restart", AIVIS_API_VENV=py)
    assert r.returncode == 0, r.stdout + r.stderr
    assert site.head() == old and "되돌리기 완료" in r.stdout
    assert site.calls.read_text().count("pip install -r") == before + 1
    assert (site.pi / "services/api/requirements.txt").read_text() == "fastapi==1\n"


def test_second_manual_update_keeps_the_rollback_point(site: FaultSite) -> None:
    old = site.head()
    site.release("2")
    assert site.update("--no-restart").returncode == 0 and site.version() == "2"
    assert site.update("--no-restart").returncode == 0           # 확인차 한 번 더(받을 것 없음)
    r = site.update("--rollback", "--no-restart")
    assert r.returncode == 0
    assert site.head() == old, "두 번 눌렀다고 되돌릴 곳을 잃으면 안 된다"


def test_rollback_record_when_home_is_not_writable(site: FaultSite, tmp_path: Path) -> None:
    old = site.head()
    site.release("2")
    nohome = "/proc/aivis-no-such-home"                         # 만들 수 없는 곳(root 도)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    r = site.update("--no-restart", cwd=elsewhere, AIVIS_HOME=nohome)
    assert r.returncode == 0 and site.version() == "2"
    r = site.update("--rollback", "--no-restart", cwd=elsewhere, AIVIS_HOME=nohome)
    assert r.returncode == 0, r.stdout[-400:] + r.stderr[-400:]
    assert site.head() == old


# =============================================================================
# 7. 상태 파일(auto.json)
# =============================================================================
def test_status_file_contents_and_history(site: FaultSite) -> None:
    old = site.head()
    t0 = time.time()
    # 커밋 제목에 따옴표·달러·역따옴표·한글 — 상태 파일이 깨지거나 명령으로 실행되면 안 된다.
    marker = site.tmp / "pwned"
    subject = f'v2 "따옴표" $(touch {marker}) `touch {marker}` \\ 끝'
    (site.dev / "VERSION").write_text("2\n")
    _git(site.dev, "commit", "-qam", subject)
    _git(site.dev, "push", "-q", "origin", "main")
    new = _git(site.dev, "rev-parse", "HEAD")
    assert site.run().returncode == 0
    raw = (site.home / "update/auto.json").read_text(encoding="utf-8")
    st = json.loads(raw)
    assert set(st) == {"last_run_at", "result", "message", "from", "to", "branch", "last_applied_at", "last_applied"}
    assert st["result"] == "updated" and st["from"] == old and st["to"] == new and st["branch"] == "main"
    assert t0 <= st["last_run_at"] <= time.time() and st["last_applied_at"] == st["last_run_at"]
    assert st["last_applied"] == new
    assert subject in st["message"] and "따옴표" in raw, "한글은 \\u 이스케이프 없이 그대로 적는다"
    assert not marker.exists(), "커밋 제목이 명령으로 실행됐다"
    applied_at = st["last_applied_at"]

    # 다음 실행(받을 것 없음): 결과는 바뀌고 '마지막 적용' 은 남는다. from 은 있고 to 는 같다.
    time.sleep(0.05)
    assert site.run().returncode == 0
    st2 = site.status()
    assert st2["result"] == "up_to_date" and st2["last_applied_at"] == applied_at and st2["last_applied"] == new
    assert st2["last_run_at"] > st["last_run_at"] and st2["from"] == new

    # --check·--status 는 상태 파일을 건드리지 않는다.
    site.release("3")
    before = (site.home / "update/auto.json").read_text(encoding="utf-8")
    r = site.run("--check")
    assert r.returncode == 0 and "조건을 모두 만족" in r.stdout
    r = site.run("--status")
    assert r.returncode == 0 and json.loads(r.stdout.strip().splitlines()[0])["result"] == "up_to_date"
    assert (site.home / "update/auto.json").read_text(encoding="utf-8") == before
    assert site.version() == "2"


def test_status_file_survives_a_corrupt_previous_file(site: FaultSite) -> None:
    """전원이 나가 상태 파일이 반쯤 쓰인 경우 — 다음 실행이 멈추지 않고 새로 쓴다."""
    (site.home / "update").mkdir(parents=True, exist_ok=True)
    (site.home / "update/auto.json").write_text('{"result": "upda')
    (site.home / "update/auto.bad_commit").write_text("")          # 빈 표식 파일
    new = site.release("2")
    r = site.run()
    assert r.returncode == 0 and site.status()["result"] == "updated" and site.head() == new


def test_api_reads_what_the_script_writes(site: FaultSite, monkeypatch: pytest.MonkeyPatch) -> None:
    """대시보드가 읽는 쪽(services/api/core/updater.auto_status)과 스크립트가 쓰는 쪽의 항목 이름이 맞는지."""
    site.release("2")
    assert site.run().returncode == 0
    from core import updater                                         # tests/conftest.py 가 services/api 를 경로에 넣는다

    monkeypatch.setattr(updater, "AUTO_STATUS_FILE", site.home / "update/auto.json")
    monkeypatch.setattr(updater, "AUTO_OFF_FILE", site.home / "update/auto.off")
    monkeypatch.delenv("AIVIS_AUTO_UPDATE", raising=False)
    a = updater.auto_status()
    assert a["result"] == "updated" and a["enabled"] is True and "새 버전으로 바꿨습니다" in a["message"]
    assert a["last_run_at"] and a["last_applied_at"] == a["last_run_at"]
    # 메뉴에서 끄면 API 도 꺼짐으로 본다(같은 표식 파일).
    assert site.menu("autoupdate", "off").returncode == 0
    assert updater.auto_status()["enabled"] is False


# =============================================================================
# 8. 공백·한글이 든 경로
# =============================================================================
def test_paths_with_spaces_update_and_rollback(spaced: FaultSite) -> None:
    site = spaced
    assert " " in str(site.pi) and " " in str(site.home)
    old = site.head()
    new = site.release("2")
    site.inspecting_now()
    r = site.run()
    assert r.returncode == 0 and site.status()["result"] == "skipped" and "검사 중" in site.status()["message"]
    r = site.run("--force")
    assert r.returncode == 0, r.stdout + r.stderr + site.log()
    assert site.status()["result"] == "updated" and site.head() == new and site.restart_count() == 1
    bad = site.release("3")
    r = site.run("--force", healthy=f"test \"$(cat {shlex.quote(str(site.pi))}/VERSION)\" = 2")
    assert r.returncode == 1 and site.status()["result"] == "rolled_back", site.log()
    assert site.head() == new and site.bad_commit() == bad
    assert old != new
    # 수동 업데이트·되돌리기도 같은 경로에서 된다.
    assert site.update("--no-restart").returncode == 0 and site.version() == "3"
    assert site.update("--rollback", "--no-restart").returncode == 0 and site.version() == "2"
    # 엉뚱한 곳에 파일을 만들지 않았다(공백에서 잘린 경로).
    stray = [p.name for p in site.tmp.parent.iterdir() if p != site.tmp]
    assert stray == [], stray


# =============================================================================
# 9. 재시작 실패 / 되돌린 버전도 안 뜸
# =============================================================================
def test_failed_restart_is_retried_next_run(site: FaultSite) -> None:
    site.release("2")
    r = site.run(AIVIS_AUTOUPDATE_RESTART_CMD="exit 1")
    assert r.returncode == 1 and "재시작하지 못했습니다" in site.status()["message"]
    # 다음 실행(재시작이 이제 된다): 이전 실행이 재시작을 못 했다는 것을 기억하고 재시작해야 한다.
    r = site.run()
    assert site.restart_count() == 1, site.status()


def test_both_versions_unhealthy_is_reported_as_failed(site: FaultSite) -> None:
    old = site.head()
    bad = site.release("2")
    r = site.run(healthy="false")
    assert r.returncode == 1
    st = site.status()
    assert st["result"] == "failed" and "점검이 필요" in st["message"]
    assert site.head() == old and site.bad_commit() == bad, "그래도 코드는 이전 버전으로 돌려 둔다"
    assert site.restart_count() == 2


def test_health_must_hold_not_just_blink(site: FaultSite) -> None:
    """한 번 정상이었다가 죽는(떴다 꺼졌다 하는) 버전은 정상으로 치지 않는다 — 연속 4번 확인."""
    old = site.head()
    site.release("2")
    counter = site.tmp / "probe-count"
    pi = shlex.quote(str(site.pi))
    c = shlex.quote(str(counter))
    # 새 버전: 3번째 확인마다 실패(연속 4번을 못 채운다). 이전 버전: 항상 정상.
    flappy = (f"if [ \"$(cat {pi}/VERSION)\" = 1 ]; then exit 0; fi; "
              f"n=$(( $(cat {c} 2>/dev/null || echo 0) + 1 )); echo $n > {c}; [ $(( n % 3 )) -ne 0 ]")
    r = site.run(healthy=flappy, AIVIS_AUTOUPDATE_HEALTH_S="2", AIVIS_AUTOUPDATE_POLL_S="0.05")
    assert r.returncode == 1 and site.status()["result"] == "rolled_back", site.status()
    assert site.head() == old and int(counter.read_text()) >= 6


# =============================================================================
# 10. 검사 중 판단(마지막 검사 시각)
# =============================================================================
@pytest.mark.parametrize("fmt", [
    "%Y-%m-%d %H:%M:%S.%f",          # SQLAlchemy 가 sqlite 에 쓰는 꼴(운영)
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%fZ",
    "%Y-%m-%dT%H:%M:%S.%f+00:00",
])
def test_inspecting_is_detected_for_timestamp_formats(site: FaultSite, fmt: str) -> None:
    site.release("2")
    db = site.home / "db/aivis.db"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE inspection (inspected_at TEXT)")
    con.execute("INSERT INTO inspection VALUES (?)", (datetime.now(timezone.utc).strftime(fmt),))
    con.commit()
    con.close()
    r = site.run()
    assert r.returncode == 0 and site.status()["result"] == "skipped", site.status()
    assert site.version() == "1" and site.restart_count() == 0


def test_inspecting_is_detected_for_offset_without_fraction(site: FaultSite) -> None:
    site.release("2")
    db = site.home / "db/aivis.db"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE inspection (inspected_at TEXT)")
    con.execute("INSERT INTO inspection VALUES (?)", (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00"),))
    con.commit()
    con.close()
    site.run()
    assert site.status()["result"] == "skipped" and site.version() == "1"


def test_worker_only_pi_uses_last_saved_photo(site: FaultSite) -> None:
    """워커 전용 파이에는 DB 가 없다 — 방금 저장된 사진이 있으면 검사 중으로 본다."""
    site.release("2")
    raw = site.home / "images/raw"
    raw.mkdir(parents=True)
    (raw / "LOT_HP12_CAM_20261211_OK.jpg").write_bytes(b"x")
    r = site.run()
    assert r.returncode == 0 and site.status()["result"] == "skipped" and "검사 중" in site.status()["message"]
    # 사진이 오래됐으면 적용한다.
    old_t = time.time() - 3600
    os.utime(raw / "LOT_HP12_CAM_20261211_OK.jpg", (old_t, old_t))
    assert site.run().returncode == 0 and site.status()["result"] == "updated"


def test_locked_db_does_not_block_or_crash(site: FaultSite) -> None:
    """API 가 DB 를 쓰는 중(쓰기 잠금)에도 '검사 중' 판단이 된다(읽기 전용으로 연다)."""
    site.release("2")
    site.inspecting_now()
    con = sqlite3.connect(site.home / "db/aivis.db", isolation_level=None)
    con.execute("BEGIN EXCLUSIVE")
    try:
        r = site.run(AIVIS_AUTOUPDATE_IDLE_MIN="20")
        # 잠겨서 못 읽으면 '모름' → 지금 구현은 검사 안 하는 것으로 보고 적용한다. 적어도 죽지는 않아야 한다.
        assert r.returncode == 0, r.stdout + r.stderr
        assert site.status()["result"] in ("skipped", "updated")
    finally:
        con.execute("ROLLBACK")
        con.close()


# =============================================================================
# 11. 자동 시험(CI) 확인의 나머지 경우
# =============================================================================
def _ci_server(payload: dict | None, status: int = 200):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload if payload is not None else {}).encode())

        def log_message(self, *a) -> None:
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _as_github(site: FaultSite, url: str = "https://github.com/acme/aivis.git") -> None:
    _git(site.pi, "config", "remote.origin.url", url)
    _git(site.pi, "config", f"url.{site.origin}.insteadOf", url)


_GA = {"app": {"slug": "github-actions"}}


@pytest.mark.parametrize("payload,status,expect", [
    ({"check_runs": [{**_GA, "status": "in_progress", "conclusion": None}]}, 200, "아직 끝나지"),
    ({"check_runs": [{**_GA, "status": "completed", "conclusion": "success"},
                     {**_GA, "status": "queued", "conclusion": None}]}, 200, "아직 끝나지"),
    ({"check_runs": []}, 200, "기록이 없어"),
    ({"check_runs": [{"app": {"slug": "vercel"}, "status": "completed", "conclusion": "success"}]}, 200, "기록이 없어"),
    ({"check_runs": [{**_GA, "status": "completed", "conclusion": "success"},
                     {**_GA, "status": "completed", "conclusion": "cancelled"}]}, 200, "자동 시험에 실패"),
    ({"message": "API rate limit exceeded"}, 403, "확인하지 못했습니다"),
    ({"message": "Not Found"}, 404, "확인하지 못했습니다"),
], ids=["진행중", "일부대기", "기록없음", "다른앱만", "일부취소", "한도초과", "없는저장소"])
def test_ci_gate_blocks_anything_but_a_clean_pass(site: FaultSite, payload: dict, status: int, expect: str) -> None:
    srv = _ci_server(payload, status)
    try:
        _as_github(site)
        site.release("2")
        r = site.run(AIVIS_AUTOUPDATE_REQUIRE_CI="true", AIVIS_AUTOUPDATE_CI_URL=f"http://127.0.0.1:{srv.server_port}")
        assert r.returncode == 0
        st = site.status()
        assert st["result"] == "skipped" and expect in st["message"], st
        assert site.version() == "1" and site.restart_count() == 0
    finally:
        srv.shutdown()


def test_ci_gate_unreachable_server_is_a_skip(site: FaultSite) -> None:
    _as_github(site)
    site.release("2")
    r = site.run(AIVIS_AUTOUPDATE_REQUIRE_CI="true", AIVIS_AUTOUPDATE_CI_URL="http://127.0.0.1:9")
    assert r.returncode == 0 and site.status()["result"] == "skipped" and site.version() == "1"


@pytest.mark.parametrize("url", [
    "git@github.com:acme/aivis.git",
    "https://github.com/acme/aivis",
    "ssh://git@github.com/acme/aivis.git",
    "https://github.com/acme/aivis/",
])
def test_ci_gate_recognises_github_url_forms(site: FaultSite, url: str) -> None:
    """원격 주소 꼴이 달라도 자동 시험 확인을 건너뛰면 안 된다(실패한 버전은 적용하지 않는다)."""
    srv = _ci_server({"check_runs": [{**_GA, "status": "completed", "conclusion": "failure"}]})
    try:
        _as_github(site, url)
        site.release("2")
        r = site.run(AIVIS_AUTOUPDATE_REQUIRE_CI="true", AIVIS_AUTOUPDATE_CI_URL=f"http://127.0.0.1:{srv.server_port}")
        assert r.returncode == 0
        assert site.version() == "1", site.status()
        assert "자동 시험에 실패" in site.status()["message"]
    finally:
        srv.shutdown()


# =============================================================================
# 12. 조작 메뉴(aivis.sh autoupdate)
# =============================================================================
def test_menu_off_on_status_check(site: FaultSite) -> None:
    new = site.release("2")
    r = site.menu("autoupdate", "off")
    assert r.returncode == 0 and (site.home / "update/auto.off").exists()
    assert site.run().returncode == 0 and site.version() == "1", "끈 뒤에는 타이머가 불러도 아무것도 하지 않는다"
    r = site.menu("autoupdate", "status")
    assert "꺼짐" in r.stdout and r.returncode == 0       # 종료 코드 0(결함 D-09 수정 — systemd 가 안 도는 곳에서도)
    r = site.menu("autoupdate", "on")
    assert r.returncode == 0 and not (site.home / "update/auto.off").exists()
    r = site.menu("autoupdate", "check")
    assert r.returncode == 0 and "조건을 모두 만족" in r.stdout and site.version() == "1"
    r = site.menu("autoupdate", "now")
    assert r.returncode == 0, r.stdout + r.stderr
    assert site.head() == new and site.status()["result"] == "updated"
    r = site.menu("autoupdate", "status")
    assert '"result": "updated"' in r.stdout


def test_menu_now_passes_force_and_rejects_unknown(site: FaultSite) -> None:
    new = site.release("2")
    site.inspecting_now()
    r = site.menu("autoupdate", "now")
    assert r.returncode == 0 and site.version() == "1" and "검사 중" in site.status()["message"]
    r = site.menu("autoupdate", "now", "--force")
    assert r.returncode == 0 and site.head() == new
    r = site.menu("autoupdate", "뭔가")
    assert r.returncode == 2, "모르는 하위 명령은 종료 코드 2"


# =============================================================================
# 13. 타이머는 root 로 돈다 — 저장소 주인이 다른 계정일 때
# =============================================================================
@pytest.mark.skipif(os.geteuid() != 0 or shutil.which("runuser") is None, reason="root + runuser 필요")
def test_root_timer_leaves_no_root_owned_files(tmp_path_factory: pytest.TempPathFactory) -> None:
    """타이머(root)가 돌고 난 뒤 저장소·데이터 폴더에 root 소유 파일이 남으면, 서비스 계정이 다음 수동 업데이트나
    대시보드 버튼을 못 쓴다. 저장소 주인 계정으로 git·빌드를 하고 상태 폴더 소유를 돌려 놓는지 본다."""
    import pwd
    import tempfile

    try:
        owner = pwd.getpwnam("nobody")
    except KeyError:
        pytest.skip("nobody 계정 없음")
    base = Path(tempfile.mkdtemp(prefix="aivis-owner-"))            # pytest 임시 폴더는 root 만 들어갈 수 있다
    try:
        base.chmod(0o755)
        site = FaultSite(base)
        new = site.release("2")
        v3 = site.release("3")
        _git(site.origin, "update-ref", "refs/heads/main", new)     # 원격은 아직 2 — 3 은 나중에 올린다
        (site.pi / "site-note.txt").write_text("현장 메모\n")       # 로컬 수정본도 하나
        # 원격(bare)도 같은 계정 것으로 — 로컬 경로 원격은 git 이 소유자를 따진다(실제 원격은 GitHub 라 무관).
        for root in (site.pi, site.home, site.origin):
            for d, _, files in os.walk(root):
                os.chown(d, owner.pw_uid, owner.pw_gid)
                for f in files:
                    os.chown(os.path.join(d, f), owner.pw_uid, owner.pw_gid)
        site.restarts.touch()
        os.chmod(site.restarts, 0o666)
        probe = subprocess.run(["runuser", "-u", "nobody", "--", "git", "-C", str(site.pi), "status", "--porcelain"],
                               capture_output=True, text=True)
        if probe.returncode != 0:
            pytest.skip(f"이 환경에서는 nobody 로 git 을 못 돌린다: {probe.stderr.strip()[:120]}")

        r = site.run()
        assert r.returncode == 0, r.stdout + r.stderr + site.log()
        assert site.status()["result"] == "updated", site.status()["message"] + "\n" + site.log()
        head = subprocess.run(["runuser", "-u", "nobody", "--", "git", "-C", str(site.pi), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        assert head == new

        def root_owned(root: Path) -> list[str]:
            out = []
            for d, dirs, files in os.walk(root):
                for n in dirs + files:
                    q = os.path.join(d, n)
                    if os.lstat(q).st_uid == 0:
                        out.append(os.path.relpath(q, root))
            return out

        assert root_owned(site.pi) == [], "저장소에 root 소유 파일이 남았다"
        assert root_owned(site.home / "update") == [], "상태 폴더에 root 소유 파일이 남았다(API 가 못 쓴다)"
        # 서비스 계정으로 수동 업데이트가 그대로 된다.
        subprocess.run(["runuser", "-u", "nobody", "--", "git", "-C", str(site.origin), "update-ref",
                        "refs/heads/main", v3], check=True)
        r = subprocess.run(["runuser", "-u", "nobody", "--", "env", f"AIVIS_HOME={site.home}", "NO_COLOR=1",
                            "bash", str(site.pi / "scripts/aivis-update.sh"), "--no-restart"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, cwd="/")
        assert r.returncode == 0, r.stdout[-600:] + r.stderr[-300:]
        assert (site.pi / "VERSION").read_text().strip() == "3"
    finally:
        shutil.rmtree(base, ignore_errors=True)


# =============================================================================
# 14. 화면 빌드 도구(npm)가 타이머의 PATH 에 없을 때
# =============================================================================
def test_missing_npm_is_not_reported_as_full_success(site: FaultSite) -> None:
    site.release_file("apps/hmi/src/main.tsx", "export {}\n", "v2")
    def has_npm(d: str) -> bool:
        try:
            return (Path(d) / "npm").exists()
        except OSError:                      # 읽을 수 없는 PATH 폴더(권한) — npm 이 있다고 보고 뺀다
            return True
    keep = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d and not has_npm(d)]
    if any(has_npm(d) for d in keep) or not all(shutil.which(t, path=os.pathsep.join(keep))
                                                                for t in ("git", "bash", "python3", "flock")):
        pytest.skip("npm 만 빼고 PATH 를 만들 수 없는 환경")
    r = site.run(PATH=os.pathsep.join(keep))
    assert "화면 빌드를 건너뜁니다" in site.log()              # 전제: 정말 건너뛰었다
    st = site.status()
    assert r.returncode in (0, 1)
    assert st["result"] != "updated" or "건너" in st["message"], st


# =============================================================================
# 15. 새 버전의 업데이트 스크립트 자체가 깨져 있을 때
# =============================================================================
def test_new_version_with_broken_update_script_is_still_rolled_back(site: FaultSite) -> None:
    """되돌리기는 '지금 디스크에 있는'(= 새 버전의) aivis-update.sh 로 한다. 그 스크립트가 깨져 있어도
    코드는 이전 버전으로 돌아와야 하고, 다음 날 자동 업데이트가 다시 돌 수 있어야 한다."""
    old = site.head()
    (site.dev / "VERSION").write_text("2\n")
    bad = site.release_file("scripts/aivis-update.sh", "#!/usr/bin/env bash\nif then fi (((\n", "깨진 스크립트")
    r = site.run(healthy=f"test \"$(cat {shlex.quote(str(site.pi))}/VERSION)\" = 1")
    assert r.returncode == 1, r.stdout + r.stderr
    assert site.status()["result"] == "rolled_back", site.status()
    assert site.head() == old and site.version() == "1" and site.bad_commit() == bad
    assert "set -uo pipefail" in (site.pi / "scripts/aivis-update.sh").read_text()
    # 고친 버전이 나오면 다시 적용된다.
    (site.dev / "VERSION").write_text("3\n")
    shutil.copy(REPO / "scripts/aivis-update.sh", site.dev / "scripts/aivis-update.sh")
    _git(site.dev, "commit", "-qam", "고침")
    _git(site.dev, "push", "-q", "origin", "main")
    r = site.run()
    assert r.returncode == 0 and site.status()["result"] == "updated" and site.version() == "3"


def test_errors_after_lock_still_reach_the_journal(site: FaultSite) -> None:
    """잠금을 잡은 뒤에도 오류 출력(stderr)이 보여야 한다 — 타이머 로그(journalctl)에서 원인을 찾을 수 있게."""
    site.release("2")
    r = site.run(AIVIS_AUTOUPDATE_RESTART_CMD="echo 재시작-오류-메시지 >&2")
    assert r.returncode == 0
    assert "재시작-오류-메시지" in r.stderr + r.stdout


# =============================================================================
# 16. 업데이트가 치우면 안 되는 것 — API 의 저장 실패 백업 폴더(정적 확인)
# =============================================================================
def test_api_backup_queue_is_safe_from_updates() -> None:
    launcher = (REPO / "scripts/aivis-standalone.sh").read_text(encoding="utf-8")
    ignored = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", "services/api/local_queue/x.json"]).returncode == 0
    assert "AIVIS_LOCAL_QUEUE_DIR" in launcher or ignored


# =============================================================================
# 17. 검사가 계속되면 억지로 재시작하지 않는다(2026-12-11)
# =============================================================================
def test_never_restarts_while_inspection_continues(site: FaultSite) -> None:
    """파일을 받은 뒤에도 검사가 이어지면: 재시작하지 않고, 받은 파일은 이전 버전으로 되돌리고, 다음에 다시 시도한다.
    (종전에는 30분 기다린 뒤 그냥 재시작했다 — 검사가 끊긴다.)"""
    site.release("2")
    db = site.home / "db/aivis.db"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE inspection (inspected_at TEXT)")
    con.execute("INSERT INTO inspection VALUES (?)", (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"),))
    con.commit()
    con.close()
    # 적용 조건(마지막 검사 후 N분)은 통과시키고, 재시작 직전 확인에서 걸리게 한다.
    r = site.run(AIVIS_AUTOUPDATE_IDLE_MIN="0", AIVIS_AUTOUPDATE_RESTART_WAIT_MIN="0")
    assert r.returncode == 0, r.stdout[-400:] + r.stderr[-400:]
    st = site.status()
    assert st["result"] == "skipped" and "검사가 계속" in st["message"], st
    assert site.version() == "1" and site.restart_count() == 0
    assert not (site.home / "update/auto.bad_commit").exists(), "되돌린 버전으로 표시하면 다음에 다시 받지 않는다"
    # 검사가 멈춘 뒤 다음 실행에서는 적용된다.
    con = sqlite3.connect(db)
    con.execute("DELETE FROM inspection")
    con.commit()
    con.close()
    r = site.run()
    assert r.returncode == 0 and site.status()["result"] == "updated" and site.version() == "2"
    assert site.restart_count() == 1


def test_manual_update_lock_is_per_repository(site: FaultSite, tmp_path: Path) -> None:
    """'수동 업데이트 진행 중' 은 이 저장소의 잠금으로만 판단한다 — 명령줄에 경로 문자열만 든 무관한 프로세스에
    걸리지 않고, 실제로 이 저장소의 잠금이 잡혀 있을 때만 비킨다."""
    site.release("2")
    decoy = subprocess.Popen(["bash", "-c", "sleep 30 # scripts/aivis-update.sh"])
    try:
        r = subprocess.run(["bash", str(site.pi / "scripts/aivis-autoupdate.sh"), "--check"], capture_output=True,
                           text=True, env=site._env(), timeout=60)
        assert _BUSY not in r.stdout + r.stderr
    finally:
        decoy.kill()
    lock = Path(_git(site.pi, "rev-parse", "--absolute-git-dir")) / "aivis-update.lock"
    holder = subprocess.Popen(["flock", str(lock), "sleep", "30"])
    try:
        time.sleep(0.5)
        r = subprocess.run(["bash", str(site.pi / "scripts/aivis-autoupdate.sh")], capture_output=True, text=True,
                           env=site._env(), timeout=60)
        assert site.status()["result"] == "skipped" and _BUSY in site.status()["message"]
        assert site.version() == "1"
    finally:
        holder.kill()
