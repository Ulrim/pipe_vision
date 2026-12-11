"""pytest 픽스처: sqlite 인메모리 DB로 API 통합 테스트(라이브 postgres 불필요)."""
from __future__ import annotations

import os
import tempfile

import pytest

# 테스트 전용 환경: 임시 sqlite 파일 + 시드 비활성(테스트가 직접 사용자 생성).
_TMPDIR = tempfile.mkdtemp(prefix="aivis_test_")
# AIVIS_TEST_DATABASE_URL 을 주면 그 DB(예: Postgres)로 같은 시험을 돌린다 — 클라우드 운영 DB
# (Supabase Postgres)에서만 나는 문제를 미리 잡기 위해(2026-10-15). 기본은 임시 sqlite.
os.environ["DATABASE_URL"] = os.environ.get("AIVIS_TEST_DATABASE_URL") or (
    f"sqlite:///{os.path.join(_TMPDIR, 'test.db')}"
)
os.environ["AIVIS_LOCAL_QUEUE_DIR"] = os.path.join(_TMPDIR, "queue")
os.environ["JWT_SECRET"] = "test-secret"
os.environ["AIVIS_SEED_ON_STARTUP"] = "false"
os.environ["MES_MODE"] = "table"
# 워치독 스레드는 테스트가 직접 run_watchdog_once 로 돌린다(결정성).
os.environ["MES_WATCHDOG_ENABLED"] = "false"
# 로컬 큐 주기 재처리도 마찬가지 — 시험이 직접 drain_to_db 로 돌린다(2026-12-11).
os.environ["AIVIS_LOCAL_QUEUE_RETRY_S"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402
from core.security import hash_password  # noqa: E402
from db.base import SessionLocal, init_db  # noqa: E402
from db.models import AppUser  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _setup_db():
    init_db()
    db = SessionLocal()
    try:
        # 역할별 테스트 계정.
        for username, role in [
            ("op1", "operator"),
            ("qa1", "quality"),
            ("admin1", "admin"),
        ]:
            if not db.get(AppUser, username):
                db.add(
                    AppUser(
                        username=username,
                        pw_hash=hash_password("pw12345"),
                        role=role,
                        active=True,
                    )
                )
        db.commit()
    finally:
        db.close()
    yield


@pytest.fixture(autouse=True)
def _clean_local_queue():
    """시험마다 로컬 큐(저장 실패 백업)를 비운다(2026-12-11).

    백업이 남아 있으면 /health·/system/status·KPI 가 '밀린 검사결과가 있다' 고 답한다 — 앞 시험이
    남긴 파일이 뒤 시험의 저장률·오류 목록을 바꾸지 않게 한다.
    """
    yield
    from core import local_queue

    qdir = os.environ["AIVIS_LOCAL_QUEUE_DIR"]
    if os.path.isdir(qdir):
        for name in os.listdir(qdir):
            if name.startswith("insp_"):
                try:
                    os.remove(os.path.join(qdir, name))
                except OSError:
                    pass
    local_queue.reset_state_for_tests()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _token(client, username: str) -> str:
    r = client.post("/auth/login", json={"username": username, "password": "pw12345"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture
def auth(client):
    """역할명 -> Authorization 헤더 dict."""
    def _make(username: str) -> dict:
        return {"Authorization": f"Bearer {_token(client, username)}"}
    return _make
