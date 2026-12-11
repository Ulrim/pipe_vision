"""MES 연계 설정 (환경변수 기반, CLAUDE.md §7.3).

MES_MODE = table | rest 로 인터페이스 방식을 전환한다. §7.3 우선순위에 따라
기본값은 'table'(스테이징 테이블, 가장 안정). REST 모드는 외부 MES 엔드포인트로
직접 POST 전송하고 실패 시 지수 백오프 재시도 큐로 연계율 100% 를 보장한다.

backend 소유의 core.config.Settings.mes_mode 를 단일 진실원으로 재사용하고,
MES 전용 추가 파라미터(엔드포인트/주기/배치/백오프)는 여기서 읽는다.
core/config.py 는 변경하지 않는다(소유권 경계).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from core.config import get_settings

# 유효 모드 화이트리스트.
_VALID_MODES = {"table", "rest"}


def _int(env: str, default: int) -> int:
    raw = os.getenv(env)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _float(env: str, default: float) -> float:
    raw = os.getenv(env)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class MesConfig:
    """MES 연계 런타임 설정 스냅샷."""

    mode: str                     # table | rest
    rest_url: str | None          # 외부 MES REST 엔드포인트 (rest 모드)
    rest_timeout_s: float         # REST 요청 타임아웃(초)
    idem_header: str              # 멱등키 전달 헤더명
    watchdog_interval_s: float    # 워치독 주기(초)
    watchdog_batch_size: int      # 1회 재시도 배치 크기
    max_retry: int                # 행 거부 재시도 상한(초과 시 보류 — 삭제하지 않는다)
    backoff_base_s: float         # 지수 백오프 기준(초)
    backoff_max_s: float          # 지수 백오프 상한(초)
    #: rest 모드인데 MES_REST_URL 이 없을 때 가짜 전송을 쓸지(시험·시연 전용).
    #: 2026-10-10 점검: 종전엔 URL 이 없으면 **자동으로** 가짜 전송이 켜져
    #: mes_synced=true 가 찍혔다 → "연계율 100%" 가 실제 MES 와 무관하게 나왔다.
    #: 이제 명시적으로 켜야 하고, 켜면 KPI·리포트에 '가짜 전송'으로 표시된다.
    rest_fake: bool = False
    #: MES 수신 토큰(MES_REST_TOKEN). 있으면 `Authorization: Bearer <토큰>` 을 싣는다
    #: (자체 MES 의 MES_INTAKE_TOKEN 과 같은 값, 2026-10-14).
    rest_token: str | None = None
    #: 보류(held) 행을 다시 시도하는 긴 주기(초, MES_HELD_RETRY_INTERVAL_S). 0 이하면 자동 재시도 없이
    #: 수동 재전송(`python -m mes.cli retry-held`, `POST /mes/retry-held`)만 (2026-12-01).
    held_retry_interval_s: float = 600.0
    #: table 모드: 스테이징 후 이 시간(초, MES_CONSUME_WARN_S)이 지나도 MES 가 안 가져간 행이 있으면
    #: 경고한다 — MES 폴러 정지 감지(2026-12-01).
    consume_warn_s: float = 300.0
    #: 연계율 판정 기준(MES_RATE_BASIS, 2026-12-01). consumed = MES 수신 확인(기본),
    #: synced = 종전(table 은 스테이징 적재). rest 모드는 어느 쪽이든 실제 응답(mes_synced)으로 판정한다.
    rate_basis: str = "consumed"
    #: 연계 표 보관기한(일, MES_IF_RETENTION_DAYS, 2026-12-11). MES 가 가져간 지 이 기간이 지난 행을
    #: 지운다(수신 사실은 inspection.mes_consumed_at 에 남긴다). 0 이하 = 정리 안 함(기본).
    if_retention_days: float = 0.0
    #: 정리 주기(초)와 한 번에 지우는 행 수 — 한꺼번에 지워 DB 를 오래 잠그지 않는다.
    if_retention_interval_s: float = 3600.0
    if_retention_batch: int = 5000
    #: 미수신 경고(LOG_UNCONSUMED)를 다시 남기는 간격(초, MES_CONSUME_WARN_REPEAT_S, 2026-12-11).
    #: 종전엔 MES 가 꺼져 있는 동안 워치독 주기(10초)마다 1건씩 쌓였다(하루 8,640건).
    consume_warn_repeat_s: float = 3600.0

    @property
    def is_rest(self) -> bool:
        return self.mode == "rest"

    @property
    def is_table(self) -> bool:
        return self.mode == "table"

    @property
    def effective_mode(self) -> str:
        """KPI·리포트에 적을 연계 방식.

        table            스테이징 테이블 적재(MES 가 폴링해 가져감 — consumed 로 확인)
        rest             실제 MES REST 응답으로 확인
        rest_fake        가짜 전송(MES_REST_FAKE=true) — 인수 증빙이 아니다
        rest_unconfigured  rest 인데 URL 없음 — 연계 보류(행은 미연계로 남는다)
        """
        if self.is_table:
            return "table"
        if self.rest_url:
            return "rest"
        return "rest_fake" if self.rest_fake else "rest_unconfigured"


def resolve_rest_url(env=None) -> Optional[str]:
    """MES 수신 주소. `MES_REST_URL`(전체 주소)이 우선, 없으면 Vercel 서비스 바인딩이 넣어 주는
    `MES_SERVICE_URL`(MES 서비스의 내부 기본 주소) + `/intake/quality` (2026-10-21)."""
    e = os.environ if env is None else env
    explicit = (e.get("MES_REST_URL") or "").strip()
    if explicit:
        return explicit
    base = (e.get("MES_SERVICE_URL") or "").strip().rstrip("/")
    return f"{base}/intake/quality" if base else None


def _rate_basis(raw: str | None) -> str:
    """MES_RATE_BASIS: consumed | synced. 잘못된 값은 더 엄격한 consumed 로."""
    v = (raw or "").strip().lower()
    return v if v in ("consumed", "synced") else "consumed"


def get_mes_config() -> MesConfig:
    """환경변수에서 MES 설정을 읽어 스냅샷 생성.

    캐시하지 않는다 → 테스트/워치독이 env 를 바꿔 재구성할 수 있게.
    """
    mode = (get_settings().mes_mode or "table").strip().lower()
    if mode not in _VALID_MODES:
        # 잘못된 값은 가장 안정한 table 로 폴백(§7.3 우선순위).
        mode = "table"

    return MesConfig(
        mode=mode,
        rest_url=resolve_rest_url(),
        rest_fake=(os.getenv("MES_REST_FAKE", "false").strip().lower() in ("1", "true", "yes")),
        rest_token=(os.getenv("MES_REST_TOKEN") or "").strip() or None,
        rest_timeout_s=_float("MES_REST_TIMEOUT_S", 5.0),
        idem_header=os.getenv("MES_IDEM_HEADER", "X-Idempotency-Key"),
        watchdog_interval_s=_float("MES_WATCHDOG_INTERVAL_S", 10.0),
        watchdog_batch_size=_int("MES_WATCHDOG_BATCH", 100),
        max_retry=_int("MES_MAX_RETRY", 8),
        backoff_base_s=_float("MES_BACKOFF_BASE_S", 0.5),
        backoff_max_s=_float("MES_BACKOFF_MAX_S", 30.0),
        held_retry_interval_s=_float("MES_HELD_RETRY_INTERVAL_S", 600.0),
        consume_warn_s=_float("MES_CONSUME_WARN_S", 300.0),
        rate_basis=_rate_basis(os.getenv("MES_RATE_BASIS")),
        if_retention_days=_float("MES_IF_RETENTION_DAYS", 0.0),
        if_retention_interval_s=_float("MES_IF_RETENTION_INTERVAL_S", 3600.0),
        if_retention_batch=_int("MES_IF_RETENTION_BATCH", 5000),
        consume_warn_repeat_s=_float("MES_CONSUME_WARN_REPEAT_S", 3600.0),
    )


def backoff_delay(cfg: MesConfig, attempt: int) -> float:
    """지수 백오프 지연(초). attempt 는 0부터. 상한 적용."""
    if attempt < 0:
        attempt = 0
    delay = cfg.backoff_base_s * (2 ** attempt)
    return min(delay, cfg.backoff_max_s)
