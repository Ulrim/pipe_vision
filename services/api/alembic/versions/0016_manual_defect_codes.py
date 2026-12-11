"""inspection.manual_defect_codes — 미검 입력 때 작업자가 고른 불량유형

작업자 화면에서 검사기가 OK 로 본 것을 '실제 불량'으로 넣을 때(미검) 불량유형을 고르는데,
재확인 API 에 실을 자리가 없어 화면에만 남았다. 검사기 판정(defect_codes)과는 따로 둔다.

Revision ID: 0016_manual_defect_codes
Revises: 0015_station_order
Create Date: 2026-12-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0016_manual_defect_codes"
down_revision = "0015_station_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "inspection",
        sa.Column("manual_defect_codes", ARRAY(sa.Text()).with_variant(sa.JSON(), "sqlite"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("inspection", "manual_defect_codes")
