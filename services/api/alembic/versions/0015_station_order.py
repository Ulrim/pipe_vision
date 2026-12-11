"""station_config 에 스테이션별 오더 + 연계 색인 2개 + inspection.mes_consumed_at

2026-12-11 MES 연동 상용화 점검.

1) 스테이션별 오더(item_code·lot·work_order·order_updated_by·order_updated_at, 모두 NULL 허용).
   2대 구성에서 절단 라인(길이)이 다음 LOT 으로 넘어가도 크레이트(개수) 스테이션은 아직 앞 LOT 을
   세고 있다. 오더가 전역 하나뿐이면 앞 LOT 의 크레이트 개수가 새 작업지시 실적으로 들어간다.
   비어 있으면(item_code NULL) 그 스테이션은 종전처럼 전역 오더(active_order)를 따른다.

2) ix_mesif_inspection — mes_quality_if(inspection_id). 재확인 되돌림·워치독·연계 상태·KPI 수신 건수가
   모두 inspection_id 로 연계 행을 찾는데 색인이 없어 매번 표 전체를 훑었다(행이 늘수록 느려진다).

3) ix_insp_mes_pending — inspection(mes_synced, inspected_at). 워치독이 10초마다 미전송 행을 찾는다.

4) inspection.mes_consumed_at — MES 수신 확인 시각의 사본. 수신이 끝난 연계 행을 보관기한으로 정리할 때
   (MES_IF_RETENTION_DAYS, 기본 0 = 정리 안 함) 옮겨 적는다. 평소엔 NULL.

- sqlite 독립형은 init_db 가 열(reconcile_sqlite_schema)과 색인(ensure_sqlite_indexes)을 맞춘다.
- 운영 DB 가 크면 CREATE INDEX 동안 쓰기가 잠긴다 — 검사가 없는 시간에 올린다.

Revision ID: 0015_station_order
Revises: 0014_mes_retry_state
Create Date: 2026-12-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015_station_order"
down_revision = "0014_mes_retry_state"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("item_code", sa.Text()),
    ("lot", sa.Text()),
    ("work_order", sa.Text()),
    ("order_updated_by", sa.Text()),
    ("order_updated_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for name, typ in _COLUMNS:
        op.add_column("station_config", sa.Column(name, typ, nullable=True))
    op.create_index("ix_mesif_inspection", "mes_quality_if", ["inspection_id"])
    op.create_index("ix_insp_mes_pending", "inspection", ["mes_synced", "inspected_at"])
    op.add_column("inspection",
                  sa.Column("mes_consumed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("inspection", "mes_consumed_at")
    op.drop_index("ix_insp_mes_pending", table_name="inspection")
    op.drop_index("ix_mesif_inspection", table_name="mes_quality_if")
    for name, _ in reversed(_COLUMNS):
        op.drop_column("station_config", name)
