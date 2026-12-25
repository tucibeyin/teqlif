from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy import delete as sa_delete
from sqlalchemy import update as sa_update

from app.core.logger import fire_and_forget, get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.message import DirectMessage
from app.models.message_thread import MessageThread
from app.services.relationship_service import RelationshipStateService

logger = get_logger(__name__)


async def _purge_media(urls: list[str]) -> None:
    from app.services import storage_service as storage

    for url in urls:
        try:
            if storage.is_dm_url(url):
                await storage.delete_object_dm(url)
            else:
                await storage.delete_object(url)
        except Exception as exc:
            logger.error("[DeleteConversation] MinIO silme hatası: url=%s | %s", url, exc)


class DeleteConversationCommand:
    def __init__(self, uow: AbstractUnitOfWork, session_factory=None):
        self.uow = uow
        self._session_factory = session_factory

    def _make_session(self):
        if self._session_factory is not None:
            return self._session_factory()
        from app.database import AsyncSessionLocal
        return AsyncSessionLocal()

    async def execute(self, uid: int, other_user_id: int) -> None:
        user_a_id = min(uid, other_user_id)
        user_b_id = max(uid, other_user_id)
        media_urls: list[str] = []
        hard_deleted = False

        async with self.uow:
            result = await self.uow.session.execute(
                select(MessageThread).where(
                    MessageThread.user_a_id == user_a_id,
                    MessageThread.user_b_id == user_b_id,
                )
            )
            thread = result.scalar_one_or_none()
            if not thread:
                return

            now = datetime.now(UTC)
            if uid == thread.user_a_id:
                thread.deleted_at_a = now
            else:
                thread.deleted_at_b = now

            # Tek taraf sildi: soft-delete yeterli — ama rozet temizlenmeli
            if thread.deleted_at_a is None or thread.deleted_at_b is None:
                await self.uow.session.execute(
                    sa_update(DirectMessage)
                    .where(
                        DirectMessage.receiver_id == uid,
                        DirectMessage.sender_id == other_user_id,
                        ~DirectMessage.is_read,
                    )
                    .values(is_read=True)
                )
                return

            # ── Her iki taraf da sildi: tüm veriyi hard-delete et ──
            logger.info(
                "[DeleteConversation] Karşılıklı silme — hard-delete başlatıldı | user_a=%s user_b=%s",
                user_a_id,
                user_b_id,
            )

            # Medya URL'lerini commit öncesi topla
            media_rows = await self.uow.session.execute(
                select(DirectMessage.media_url, DirectMessage.thumbnail_url).where(
                    or_(
                        and_(DirectMessage.sender_id == user_a_id, DirectMessage.receiver_id == user_b_id),
                        and_(DirectMessage.sender_id == user_b_id, DirectMessage.receiver_id == user_a_id),
                    )
                )
            )
            media_urls = [url for row in media_rows for url in (row.media_url, row.thumbnail_url) if url]

            # Tüm mesajları hard-delete et
            await self.uow.session.execute(
                sa_delete(DirectMessage).where(
                    or_(
                        and_(DirectMessage.sender_id == user_a_id, DirectMessage.receiver_id == user_b_id),
                        and_(DirectMessage.sender_id == user_b_id, DirectMessage.receiver_id == user_a_id),
                    )
                )
            )

            await self.uow.session.delete(thread)
            hard_deleted = True

        # ── Commit sonrası — UoW session kapalı, taze session aç ──
        if not hard_deleted:
            return

        # Taze bağımsız session: kapalı UoW session'ını asla kullanma (IllegalStateChangeError)
        rel_state = None
        async with self._make_session() as fresh_session:
            rel_state = await RelationshipStateService.recompute_and_cache(user_a_id, user_b_id, fresh_session)

        if media_urls:
            fire_and_forget(_purge_media(media_urls))
            logger.info("[DeleteConversation] %d medya dosyası silinmek üzere kuyruğa alındı", len(media_urls))

        if rel_state is not None:
            RelationshipStateService.broadcast(rel_state)
