"""search_alert name kolonu

Revision ID: zzzzzzzp_search_alert_name
Revises: zzzzzzzzm_stream_minutes_bonus
Create Date: 2026-12-02
"""

from alembic import op
import sqlalchemy as sa

revision = "zzzzzzzp_search_alert_name"
down_revision = "zzzzzzzn_listing_video_thumbnail"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("search_alerts", sa.Column("name", sa.String(100), nullable=True))


def downgrade() -> None:
    op.drop_column("search_alerts", "name")
