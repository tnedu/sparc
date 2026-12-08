"""Index fiscal-month dashboard aggregation scans.

Revision ID: 0027_dash_month_idx
Revises: 0026_actual_parent_issue
Create Date: 2026-12-08
"""

from collections.abc import Sequence

from alembic import op


revision: str = "0027_dash_month_idx"
down_revision: str | None = "0026_actual_parent_issue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_forecast_entries_fiscal_month_id", "forecast_entries", ["fiscal_month_id"])
    op.create_index("ix_actual_entries_fiscal_month_id", "actual_entries", ["fiscal_month_id"])


def downgrade() -> None:
    op.drop_index("ix_actual_entries_fiscal_month_id", table_name="actual_entries")
    op.drop_index("ix_forecast_entries_fiscal_month_id", table_name="forecast_entries")
