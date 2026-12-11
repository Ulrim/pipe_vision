"""인증/RBAC 유틸 (CLAUDE.md §5 M14). JWT + 비밀번호 해시 + 역할 가드."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from aivis_types import Role

from core.config import get_settings

_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login", auto_error=False)


def hash_password(plain: str) -> str:
    return _pwd.hash(plain)


def verify_password(plain: str, pw_hash: str) -> bool:
    try:
        return _pwd.verify(plain, pw_hash)
    except ValueError:
        return False


def create_access_token(username: str, role: str) -> str:
    settings = get_settings()
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": username, "role": role, "exp": expire}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


class CurrentUser:
    """디코드된 JWT 주체."""

    def __init__(self, username: str, role: str) -> None:
        self.username = username
        self.role = role


# ---- 계정 확인 (결함 S-04, 2026-12-11) ------------------------------------------------
# 종전엔 서명만 맞으면 통과했다 — 서명키를 아는 사람은 **없는 계정**의 admin 토큰을 만들 수 있었고,
# 계정을 비활성으로 바꾸거나 권한을 낮춰도 이미 발급된 토큰은 만료(기본 8시간)까지 그대로 통했다.
# 이제 요청마다 계정이 실제로 있고, 켜져 있고, 토큰의 권한이 지금 권한과 같은지 본다(PK 조회 1회).
#
# DB 에 닿지 못할 때: 이 프로세스가 **전에 확인한 적 있는 계정**이면 그때 권한으로 통과시킨다.
# 상태 화면(/system/status)은 DB 가 죽어도 답해야 하고, DB 가 죽어 있는 동안은 계정을 바꿀 길도
# 없다. 확인한 적 없는 계정은 503 — 서명만 맞는 토큰을 믿지 않는다.
_VERIFIED: dict[str, str] = {}          # username -> 마지막으로 확인한 권한
_VERIFIED_LOCK = threading.Lock()


def forget_account(username: str) -> None:
    """계정이 바뀌었다(비활성·권한 변경·삭제) — DB 장애 때 쓰는 기억에서 지운다."""
    with _VERIFIED_LOCK:
        _VERIFIED.pop(username, None)


def account_problem(username: str, role: str) -> Optional[tuple[int, str]]:
    """토큰의 계정이 지금도 유효한가. 유효하면 None, 아니면 (HTTP 상태, 사유)."""
    from db.base import SessionLocal
    from db.models import AppUser

    try:
        db = SessionLocal()
        try:
            row = db.get(AppUser, username)
            found = None if row is None else (bool(row.active), str(row.role))
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - DB 에 닿지 못했다
        with _VERIFIED_LOCK:
            known = _VERIFIED.get(username)
        if known is not None and known == role:
            return None
        return status.HTTP_503_SERVICE_UNAVAILABLE, "계정을 확인할 수 없습니다(DB 에 닿지 않음)"
    if found is None:
        forget_account(username)
        return status.HTTP_401_UNAUTHORIZED, "없는 계정의 토큰"
    active, db_role = found
    if not active:
        forget_account(username)
        return status.HTTP_401_UNAUTHORIZED, "사용이 중지된 계정"
    if db_role != role:
        forget_account(username)
        return status.HTTP_401_UNAUTHORIZED, "계정 권한이 바뀌었습니다 — 다시 로그인하세요"
    with _VERIFIED_LOCK:
        _VERIFIED[username] = db_role
    return None


def get_current_user(token: str | None = Depends(oauth2_scheme)) -> CurrentUser:
    settings = get_settings()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="인증 토큰 없음"
        )
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="유효하지 않은 토큰"
        )
    username = payload.get("sub")
    role = payload.get("role")
    if not username or not role:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="토큰 클레임 누락"
        )
    problem = account_problem(str(username), str(role))
    if problem is not None:
        raise HTTPException(status_code=problem[0], detail=problem[1])
    return CurrentUser(username=username, role=role)


# RBAC 역할 위계: admin > quality > operator.
_ROLE_RANK = {Role.OPERATOR.value: 1, Role.QUALITY.value: 2, Role.ADMIN.value: 3}


def require_role(*allowed: Role):
    """지정 역할 이상만 허용하는 FastAPI 의존성 팩토리.

    allowed 에 포함된 역할 중 하나라도 만족하면 통과(정확 매칭).
    예: require_role(Role.QUALITY, Role.ADMIN).
    """
    allowed_values = {r.value for r in allowed}

    def _guard(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in allowed_values:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"권한 부족: {allowed_values} 필요 (현재 {user.role})",
            )
        return user

    return _guard


def require_min_role(minimum: Role):
    """최소 역할 위계 이상이면 허용(예: quality 이상 = quality+admin)."""
    min_rank = _ROLE_RANK[minimum.value]

    def _guard(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if _ROLE_RANK.get(user.role, 0) < min_rank:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"권한 부족: 최소 {minimum.value} 필요 (현재 {user.role})",
            )
        return user

    return _guard


def require_operator_or_service(
    x_service_token: Optional[str] = Header(None, alias="X-Service-Token"),
    token: Optional[str] = Depends(oauth2_scheme),
) -> CurrentUser:
    """작업자 로그인(JWT) 또는 검사워커 서비스 토큰(2026-10-15).

    워커는 기준정보·현재 오더를 읽으려고 **관리자 계정으로 로그인**했다. 클라우드에서는
    파이마다 SD 카드에 관리자 비밀번호가 남는다는 뜻이다. 이미 가진 서비스 토큰
    (`X-Service-Token`, POST /inspection 과 같은 값)으로 읽기만 허용한다 — 쓰기 권한은 없다.
    토큰이 설정되지 않은 구성(사내 단일 호스트)에서는 종전대로 로그인을 요구한다.
    """
    expected = get_settings().service_token
    if expected and x_service_token and x_service_token == expected:
        return CurrentUser(username="service:worker", role=Role.OPERATOR.value)
    user = get_current_user(token)
    if _ROLE_RANK.get(user.role, 0) < _ROLE_RANK[Role.OPERATOR.value]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="권한 부족")
    return user


def require_internal(
    x_service_token: Optional[str] = Header(None, alias="X-Service-Token"),
    token: Optional[str] = Depends(oauth2_scheme),
) -> None:
    """검사워커(내부 호출) 전용 가드 (M14).

    인증 정책:
    - `AIVIS_SERVICE_TOKEN` 미설정(기본): 내부 POST 는 화이트리스트로 무인증 허용.
      (단일 호스트 토폴로지 §4 에서 vision 워커가 사내 네트워크에서 호출.)
    - 설정된 경우: `X-Service-Token` 헤더 또는 Bearer 토큰이 일치해야 허용,
      아니면 401. 운영 시 서비스 토큰을 주입해 외부 호출을 차단한다.
    """
    settings = get_settings()
    expected = settings.service_token
    if not expected:
        return None
    presented = x_service_token or token
    if presented != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="내부 서비스 토큰이 필요합니다(POST /inspection).",
        )
    return None
