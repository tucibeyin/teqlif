"""dm.is_delivered kolonu + listing_video_thumbnail & search_alert_name heads merge

Alıcı mesajı aldığında gönderene tek tik → çift tik güncellemesi için
is_delivered alanı ve bunu sorgulayan index eklenir.
Bu migration aynı zamanda iki paralel head'i (zzzzzzzn, zzzzzzzp) birleştirir.

Revision ID: zzzzzzzzr_dm_is_delivered
Revises: zzzzzzzn_listing_video_thumbnail, zzzzzzzp_search_alert_name
Create Date: 2026-12-13
"""

from alembic import op
import sqlalchemy as sa

revision = "zzzzzzzzr_dm_is_delivered"
down_revision = ("zzzzzzzn_listing_video_thumbnail", "zzzzzzzp_search_alert_name")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "direct_messages",
        sa.Column(
            "is_delivered",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.create_index(
        "ix_dm_undelivered",
        "direct_messages",
        ["receiver_id", "is_delivered"],
    )


def downgrade() -> None:
    op.drop_index("ix_dm_undelivered", table_name="direct_messages")
    op.drop_column("direct_messages", "is_delivered")
