"""포터블 컬럼 타입 (Postgres 우선, sqlite 폴백).

- 운영 DB는 Postgres(§3): defect_codes=TEXT[], payload/capture_recipe=JSONB.
- 개발/테스트는 sqlite: 동일 모델을 JSON 직렬화로 저장한다.
SQLAlchemy variant 로 방언별 실제 타입을 분기한다.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.types import Text, TypeDecorator


# Postgres 에선 TEXT[], 그 외(sqlite)에선 JSON 으로 list[str] 저장.
StringArray = ARRAY(Text()).with_variant(JSON(), "sqlite")

# Postgres 에선 JSONB, 그 외(sqlite)에선 JSON.
JsonB = JSONB().with_variant(JSON(), "sqlite")


class UTCDateTime(TypeDecorator):
    """항상 UTC 시각(tz 포함)으로 돌려주는 TIMESTAMPTZ (2026-12-02).

    sqlite 는 시간대를 저장하지 않는다 — 읽으면 tz 없는 시각이 나오고, 그대로 응답하면
    `2026-12-02T10:13:24` 처럼 'Z' 없이 나간다. 브라우저는 그것을 **현지 시각**으로 읽어,
    현장 단독(파이 + sqlite) 구성의 검사이력 화면이 9시간 이르게 보였다(19:14 검사가 10:14).
    Postgres(TIMESTAMPTZ)에서는 원래 tz 가 붙어 나와 문제가 없었다.

    - 저장: tz 가 있으면 UTC 로 바꿔 저장(sqlite 는 tz 를 떼고). KST 로 들어온 시각도 같은 순간으로 남는다.
    - 읽기: tz 가 없으면 UTC 를 붙인다.
    DDL 은 그대로 DateTime(timezone=True) — 마이그레이션이 필요 없다.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
            if dialect.name == "sqlite":
                value = value.replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
