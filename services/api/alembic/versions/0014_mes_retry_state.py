"""mes_quality_if 재시도 상태 — 행 거부 재시도 상한·보류(rest 모드)

2026-12-01 MES 연계 보완. 종전에는 `MES_MAX_RETRY`·`backoff_delay()`·`retry_count` 가
정의만 되고 쓰이지 않았고, 워치독이 매 주기 가장 오래된 N건만 집어 영구 실패 행이 배치를
채우면 rest 연계 전체가 멈췄다(선두 막힘).

추가 컬럼은 **AIVIS 내부용**이다 — MES 가 읽는 계약 컬럼이 아니다(docs/MES_INTERFACE.md §2.1).
- next_attempt_at / last_attempt_at : 다음 시도 시각 / 마지막 시도 시각
- last_status_code / last_error     : 마지막 거부의 상태코드 / 응답 본문 앞 500자
- held / held_at                    : 보류(재시도 상한 초과) 여부 / 전환 시각

- sqlite 독립형은 init_db 의 스키마 보정(reconcile_sqlite_schema)이 열을 추가한다.

Revision ID: 0014_mes_retry_state
Revises: 0013_meas_temp
Create Date: 2026-12-01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014_mes_retry_state"
down_revision = "0013_meas_temp"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("next_attempt_at", sa.DateTime(timezone=True)),
    ("last_attempt_at", sa.DateTime(timezone=True)),
    ("last_status_code", sa.Integer()),
    ("last_error", sa.Text()),
    ("held", sa.Boolean()),
    ("held_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for name, typ in _COLUMNS:
        op.add_column("mes_quality_if", sa.Column(name, typ, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(_COLUMNS):
        op.drop_column("mes_quality_if", name)
