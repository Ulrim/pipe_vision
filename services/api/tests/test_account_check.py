"""토큰의 계정이 실제로 있고 켜져 있고 권한이 같은지 확인한다 — 결함 S-04 (2026-12-11).

종전엔 서명만 맞으면 통과했다. 서명키를 아는 사람은 없는 계정의 admin 토큰을 만들 수 있었고,
비활성으로 바꾼 계정의 토큰도 만료(8시간)까지 통했다.
"""
from __future__ import annotations

import pytest
from starlette.websockets import WebSocketDisconnect

from core import security as sec
from core.security import create_access_token, hash_password
from db.base import SessionLocal
from db.models import AppUser


def _h(username: str, role: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(username, role)}"}


def _set_user(username: str, role: str = "operator", active: bool = True) -> None:
    db = SessionLocal()
    try:
        u = db.get(AppUser, username)
        if u is None:
            db.add(AppUser(username=username, pw_hash=hash_password("pw12345"), role=role, active=active))
        else:
            u.role, u.active = role, active
        db.commit()
    finally:
        db.close()


def _drop_user(username: str) -> None:
    db = SessionLocal()
    try:
        u = db.get(AppUser, username)
        if u is not None:
            db.delete(u)
            db.commit()
    finally:
        db.close()


def test_signed_token_for_an_account_that_does_not_exist_is_refused(client):
    """서명키만 알면 되던 것 — 없는 계정의 admin 토큰."""
    ghost = _h("no-such-admin", "admin")
    assert client.get("/system/status", headers=ghost).status_code == 401
    r = client.post("/auth/users", headers=ghost,
                    json={"username": "made-by-ghost", "password": "pw12345", "role": "admin"})
    assert r.status_code == 401 and "없는 계정" in r.json()["detail"]
    db = SessionLocal()
    try:
        assert db.get(AppUser, "made-by-ghost") is None
    finally:
        db.close()


def test_real_accounts_still_work(client, auth):
    assert client.get("/system/status", headers=auth("op1")).status_code == 200
    assert client.get("/auth/me", headers=auth("admin1")).json()["role"] == "admin"
    assert client.get("/system/status", headers=_h("op1", "operator")).status_code == 200


def test_deactivated_account_token_stops_working_at_once(client):
    _set_user("acct-off")
    try:
        r = client.post("/auth/login", json={"username": "acct-off", "password": "pw12345"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert client.get("/system/status", headers=h).status_code == 200
        _set_user("acct-off", active=False)
        r = client.get("/system/status", headers=h)
        assert r.status_code == 401 and "중지" in r.json()["detail"]
    finally:
        _drop_user("acct-off")


def test_token_role_must_match_the_account(client):
    """작업자 계정 이름으로 admin 토큰을 만들어도, 권한이 낮아진 뒤의 옛 토큰도 통하지 않는다."""
    _set_user("acct-role", role="operator")
    try:
        forged = _h("acct-role", "admin")
        r = client.post("/auth/users", headers=forged,
                        json={"username": "made-by-forged", "password": "pw12345", "role": "admin"})
        assert r.status_code == 401
        old_admin = None
        _set_user("acct-role", role="admin")
        old_admin = _h("acct-role", "admin")
        assert client.get("/logs", headers=old_admin).status_code == 200
        _set_user("acct-role", role="operator")          # 권한을 낮췄다
        assert client.get("/logs", headers=old_admin).status_code == 401
        assert client.get("/system/status", headers=_h("acct-role", "operator")).status_code == 200
    finally:
        _drop_user("acct-role")


def test_service_token_paths_do_not_need_an_account(client, auth, monkeypatch):
    """검사워커는 계정이 아니라 서비스 토큰으로 온다 — 그 길은 그대로다."""
    real = sec.get_settings()

    class _S:
        service_token = "svc-token"

        def __getattr__(self, name):
            return getattr(real, name)

    monkeypatch.setattr(sec, "get_settings", lambda: _S())
    h = {"X-Service-Token": "svc-token"}
    assert client.get("/master/active", headers=h, params={"cam_id": "PI-CAM1"}).status_code == 200
    r = client.post("/inspection/status", headers=h, json={
        "cam_id": "ACCT-CAM", "item_code": "HP12", "expected": 1, "detected": 1,
        "ts": "2026-12-11T00:00:00+00:00"})
    assert r.status_code == 202, r.text
    assert client.get("/master/active", headers={"X-Service-Token": "wrong"}).status_code == 401


def test_websocket_refuses_a_token_without_an_account(client):
    token = create_access_token("no-such-admin", "admin")
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/live?token={token}") as ws:
            ws.receive_text()
    assert exc.value.code == 1008
    ok = create_access_token("op1", "operator")
    with client.websocket_connect(f"/ws/live?token={ok}"):
        pass


def test_when_the_db_is_down_known_accounts_pass_and_unknown_ones_do_not(client, auth, monkeypatch):
    """상태 화면은 DB 가 죽어도 답해야 한다 — 전에 확인한 계정은 통과, 확인한 적 없는 토큰은 503."""
    import db.base as base

    h = auth("op1")
    assert client.get("/system/status", headers=h).status_code == 200      # 확인됨
    sec.forget_account("never-seen")

    def down(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(base, "SessionLocal", down)
    assert sec.account_problem("op1", "operator") is None
    assert sec.account_problem("op1", "admin")[0] == 503                    # 권한이 다르면 기억으로도 안 된다
    assert sec.account_problem("never-seen", "admin")[0] == 503
