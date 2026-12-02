from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class GetMyRecordingsQuery:
    """Host'un aktif kayıtlarını döner."""

    _ACTIVE_STATUSES = ("recording", "encoding", "encoded", "available", "expired")
    # 'archived' kayıtlar 14g PRO upsell penceresi kapsamında ayrıca eklenir (K3)

    def __init__(self, db: AsyncSession):
        self._db = db

    async def execute(self, host_id: int) -> list[dict]:
        rows = (
            (
                await self._db.execute(
                    text("""
            SELECT
                sr.id            AS recording_id,
                sr.stream_id,
                ls.title         AS stream_title,
                ls.category,
                ls.subcategory,
                ls.peak_viewer_count,
                sr.status,
                sr.duration_secs,
                sr.encoded_size_bytes,
                sr.available_at,
                sr.expires_at,
                sr.recording_started_at
            FROM stream_recordings sr
            JOIN live_streams ls ON ls.id = sr.stream_id
            WHERE sr.host_id = :host_id
              AND (
                sr.status = ANY(:statuses)
                OR (
                  sr.status = 'archived'
                  AND sr.created_at >= NOW() - INTERVAL '14 days'
                )
              )
            ORDER BY sr.recording_started_at DESC
        """),
                    {
                        "host_id": host_id,
                        "statuses": list(self._ACTIVE_STATUSES),
                    },
                )
            )
            .mappings()
            .all()
        )

        return [dict(r) for r in rows]
