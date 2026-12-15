"""
Like (Beğeni) servisi — Listing, Story ve LiveStream için.

Kural Özeti:
  Listing  → toggle  (beğenilmemişse ekle, beğenilmişse kaldır)
  Story    → toggle  (aynı kural)
  Stream   → add-only (art arda kalp — Redis INCRBY, DB'ye yazılmaz)

Stream Kalp Mimarisi:
  Her kalp için DB INSERT+COMMIT yoktur (bkz. SRE-105).
  Redis'te iki sayaç tutulur:
    stream:likes:{stream_id}          — toplam sayaç (okuma için)
    stream:likes:pending:{stream_id}  — birikimli delta (ticker tüketir)
  stream_like_ticker her ~1 saniyede pending key'i GETDEL ile alır ve
  stream_like_batch WS sinyali olarak tüm odaya yayar.
  Yayın sonlanırken total_likes DB sütununa yazılır (finalize_stream).

Hata Yönetimi:
  DB hataları  → logger.error + capture_exception → DatabaseException (500)
  Bulunamadan  → NotFoundException (404)
"""

import contextlib

from sqlalchemy import distinct, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestException, DatabaseException, NotFoundException
from app.core.logger import capture_exception, fire_and_forget, get_logger
from app.models.enums import ListingStatus
from app.models.like import ListingLike, StoryLike
from app.models.listing import Listing
from app.models.story import Story
from app.models.stream import LiveStream

logger = get_logger(__name__)


class LikeService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── İlan Beğeni Toggle ────────────────────────────────────────────────────

    async def toggle_listing_like(self, listing_id: int, user_id: int) -> dict:
        """
        İlanı beğen / beğeniyi kaldır (toggle).
        İlan soft-deleted veya yoksa 404 döner.
        Güncel `likes_count` ve `is_liked` durumu döner.
        """
        # İlan kontrolü
        listing_exists = await self.db.scalar(
            select(Listing.id).where(Listing.id == listing_id, Listing.status != ListingStatus.DELETED)
        )
        if not listing_exists:
            raise NotFoundException(code="LISTING_NOT_FOUND")

        # Mevcut beğeni var mı?
        existing = await self.db.scalar(
            select(ListingLike).where(
                ListingLike.listing_id == listing_id,
                ListingLike.user_id == user_id,
            )
        )

        try:
            if existing:
                await self.db.delete(existing)
                is_liked = False
                action = "kaldırıldı"
            else:
                self.db.add(ListingLike(listing_id=listing_id, user_id=user_id))
                is_liked = True
                action = "eklendi"
            await self.db.commit()
        except Exception as exc:
            await self.db.rollback()
            logger.error(
                "[LIKES] İlan beğeni DB hatası | listing_id=%s user_id=%s | %s",
                listing_id,
                user_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="LIKE_FAILED") from exc

        # Cache invalidation — fresh count bir sonraki batch_listing_likes çağrısında yeniden doldurulur
        try:
            from app.utils.redis_client import get_redis

            redis = await get_redis()
            await redis.delete(f"listing:engagement:{listing_id}")
        except Exception:
            pass

        counts, _ = await self.batch_listing_likes(self.db, [listing_id])
        count = counts.get(listing_id, 0)

        logger.info(
            "[LIKES] İlan beğeni %s | listing_id=%s user_id=%s likes_count=%s",
            action,
            listing_id,
            user_id,
            count,
        )
        return {"likes_count": count, "is_liked": is_liked}

    # ── Hikaye Beğeni Toggle ──────────────────────────────────────────────────

    async def toggle_story_like(
        self,
        story_id: int,
        user_id: int,
        sender_username: str,
    ) -> dict:
        """
        Hikayeyi beğen / beğeniyi kaldır (toggle).
        Güncel `likes_count` ve `is_liked` durumu döner.
        Beğeni eklendiğinde hikaye sahibine push bildirimi gönderilir (öz-beğeni hariç).
        """

        from app.services.notification_service import push_notification

        # Hikaye + sahip kontrolü
        row = (
            await self.db.execute(
                select(Story.id, Story.user_id).where(Story.id == story_id, Story.expires_at > func.now())
            )
        ).first()
        if not row:
            raise NotFoundException(code="STORY_NOT_FOUND")
        story_owner_id: int = row.user_id

        if story_owner_id == user_id:
            raise ValidationException(code="SELF_LIKE_NOT_ALLOWED")

        existing = await self.db.scalar(
            select(StoryLike).where(
                StoryLike.story_id == story_id,
                StoryLike.user_id == user_id,
            )
        )

        try:
            if existing:
                await self.db.delete(existing)
                is_liked = False
                action = "kaldırıldı"
            else:
                self.db.add(StoryLike(story_id=story_id, user_id=user_id))
                is_liked = True
                action = "eklendi"
            await self.db.commit()
        except Exception as exc:
            await self.db.rollback()
            logger.error(
                "[LIKES] Hikaye beğeni DB hatası | story_id=%s user_id=%s | %s",
                story_id,
                user_id,
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise DatabaseException(code="LIKE_FAILED") from exc

        count = await self.db.scalar(select(func.count(StoryLike.id)).where(StoryLike.story_id == story_id)) or 0

        logger.info(
            "[LIKES] Hikaye beğeni %s | story_id=%s user_id=%s likes_count=%s",
            action,
            story_id,
            user_id,
            count,
        )

        if is_liked and story_owner_id != user_id:
            fire_and_forget(
                push_notification(
                    user_id=story_owner_id,
                    notif={
                        "type": "story_liked",
                        "i18n": {
                            "title_key": "notifStoryLiked",
                            "title_params": {"username": sender_username},
                        },
                        "related_id": story_id,  # cleanup için story_id saklanır
                        "sender_username": sender_username,
                    },
                    pref_key="story_likes",
                )
            )

        return {"likes_count": count, "is_liked": is_liked}

    # ── Canlı Yayın Kalp (Add-Only) ───────────────────────────────────────────

    async def add_stream_like(
        self,
        stream_id: int,
        user_id: int,
        username: str,
        count: int = 1,
    ) -> dict:
        """
        Canlı yayına kalp gönder (art arda gönderilebilir, toggle yok).

        DB'ye yazılmaz — yalnızca Redis sayaçları güncellenir.
        stream_like_ticker her ~1 saniyede pending sayacı okuyup
        stream_like_batch WS sinyali olarak yayar.
        Yayın aktif değilse 404 döner.
        """
        count = max(1, min(count, 50))  # istemci gönderimini sınırla

        # is_live kontrolü — Redis önbellekten (DB'ye gitmez)
        try:
            from app.utils.redis_client import get_redis

            redis = await get_redis()
            is_live = await redis.get(f"stream:is_live:{stream_id}")
        except Exception:
            is_live = None

        if is_live is None:
            # Cache miss — DB fallback + write-back (Redis restart / 12h expire / gecikmeli kalp)
            stream_exists = await self.db.scalar(
                select(LiveStream.id).where(LiveStream.id == stream_id, LiveStream.is_live)
            )
            if not stream_exists:
                with contextlib.suppress(Exception):
                    await redis.set(f"stream:is_live:{stream_id}", "0", ex=60)
                raise NotFoundException(code="STREAM_NOT_FOUND")
            with contextlib.suppress(Exception):
                await redis.set(f"stream:is_live:{stream_id}", "1", ex=12 * 3600)
        elif is_live == "0":
            raise NotFoundException(code="STREAM_NOT_FOUND")

        try:
            key = f"stream:likes:{stream_id}"
            pending_key = f"stream:likes:pending:{stream_id}"
            total = await redis.incrby(key, count)
            pending = await redis.incrby(pending_key, count)
            # EXPIRE: key yeni oluştuğunda veya pending yeni oluştuğunda set et
            if total == count:
                await redis.expire(key, 48 * 3600)
            if pending == count:
                await redis.expire(pending_key, 48 * 3600)
        except Exception:
            pass

        return {"ok": True}

    # ── Yardımcı: Batch Likes Count ───────────────────────────────────────────

    @staticmethod
    async def batch_listing_likes(
        db: AsyncSession,
        listing_ids: list[int],
        current_user_id: int | None = None,
    ) -> tuple[dict[int, int], set[int]]:
        """
        Verilen ilan ID listesi için tüm beğeni sayılarını ve
        giriş yapan kullanıcının beğenilerini döner.

        Read-through cache: Redis'te varsa Redis'ten, yoksa DB'den alır ve Redis'e yazar.

        Returns:
            counts   : {listing_id: count}
            liked_set: {listing_id} — kullanıcının beğendiği ilan ID'leri
        """
        if not listing_ids:
            return {}, set()

        from app.models.favorite import Favorite
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        _TTL = 7 * 24 * 3600  # 7 gün rolling TTL

        # 1. Redis batch okuma
        keys = [f"listing:engagement:{lid}" for lid in listing_ids]
        cached = await redis.mget(*keys)
        counts: dict[int, int] = {}
        missing_ids: list[int] = []
        for lid, val in zip(listing_ids, cached, strict=False):
            if val is not None:
                counts[lid] = int(val)
            else:
                missing_ids.append(lid)

        # 2. Cache miss → DB sorgu (UNION ALL: ListingLike + Favorite)
        if missing_ids:
            q1 = select(ListingLike.listing_id, ListingLike.user_id).where(ListingLike.listing_id.in_(missing_ids))
            q2 = select(Favorite.listing_id, Favorite.user_id).where(Favorite.listing_id.in_(missing_ids))
            union_sub = union_all(q1, q2).subquery()
            db_rows = await db.execute(
                select(union_sub.c.listing_id, func.count(distinct(union_sub.c.user_id)).label("cnt")).group_by(
                    union_sub.c.listing_id
                )
            )
            db_counts = {row.listing_id: row.cnt for row in db_rows}
            for lid in missing_ids:
                counts[lid] = db_counts.get(lid, 0)

            # Redis'e yaz (pipeline)
            pipe = redis.pipeline(transaction=False)
            for lid in missing_ids:
                pipe.setex(f"listing:engagement:{lid}", _TTL, counts[lid])
            await pipe.execute()

        # 3. liked_set kullanıcıya özel — her zaman DB'den
        liked_set: set[int] = set()
        if current_user_id:
            liked_rows = await db.execute(
                select(ListingLike.listing_id).where(
                    ListingLike.listing_id.in_(listing_ids),
                    ListingLike.user_id == current_user_id,
                )
            )
            fav_rows = await db.execute(
                select(Favorite.listing_id).where(
                    Favorite.listing_id.in_(listing_ids),
                    Favorite.user_id == current_user_id,
                )
            )
            liked_set = {row.listing_id for row in liked_rows}.union({row.listing_id for row in fav_rows})

        return counts, liked_set

    @staticmethod
    async def batch_story_likes(
        db: AsyncSession,
        story_ids: list[int],
        current_user_id: int | None = None,
    ) -> tuple[dict[int, int], set[int]]:
        """
        Verilen hikaye ID listesi için tek sorguda beğeni sayılarını ve
        giriş yapan kullanıcının beğenilerini döner.
        """
        if not story_ids:
            return {}, set()

        count_rows = await db.execute(
            select(StoryLike.story_id, func.count(StoryLike.id).label("cnt"))
            .where(StoryLike.story_id.in_(story_ids))
            .group_by(StoryLike.story_id)
        )
        counts = {row.story_id: row.cnt for row in count_rows}

        liked_set: set[int] = set()
        if current_user_id:
            liked_rows = await db.execute(
                select(StoryLike.story_id).where(
                    StoryLike.story_id.in_(story_ids),
                    StoryLike.user_id == current_user_id,
                )
            )
            liked_set = {row.story_id for row in liked_rows}

        return counts, liked_set

    async def get_story_likers(
        self,
        story_id: int,
        current_user_id: int,
    ) -> list[dict]:
        """
        Hikayeyi beğenen kullanıcıları döner. Yalnızca hikaye sahibi erişebilir.
        Sıralama: en son beğenen önce (created_at DESC).
        """
        from app.models.user import User

        # Hikaye + sahip doğrulama
        row = await self.db.scalar(
            select(Story.user_id).where(Story.id == story_id)
        )
        if row is None:
            raise NotFoundException(code="STORY_NOT_FOUND")
        if row != current_user_id:
            raise BadRequestException(code="FORBIDDEN")

        result = await self.db.execute(
            select(
                StoryLike.created_at.label("liked_at"),
                User.id.label("user_id"),
                User.username,
                User.full_name,
                User.profile_image_thumb_url,
            )
            .join(User, User.id == StoryLike.user_id)
            .where(StoryLike.story_id == story_id)
            .order_by(StoryLike.created_at.desc())
        )
        return [row._asdict() for row in result]

    @staticmethod
    async def batch_stream_likes(
        db: AsyncSession,
        stream_ids: list[int],
    ) -> dict[int, int]:
        """Verilen yayın ID listesi için toplam beğeni sayılarını döner (Redis read-through)."""
        if not stream_ids:
            return {}

        from app.utils.redis_client import get_redis

        redis = await get_redis()

        keys = [f"stream:likes:{sid}" for sid in stream_ids]
        cached = await redis.mget(*keys)
        counts: dict[int, int] = {}
        missing_ids: list[int] = []
        for sid, val in zip(stream_ids, cached, strict=False):
            if val is not None:
                counts[sid] = int(val)
            else:
                missing_ids.append(sid)

        if missing_ids:
            rows = await db.execute(select(LiveStream.id, LiveStream.total_likes).where(LiveStream.id.in_(missing_ids)))
            for row in rows:
                counts[row.id] = row.total_likes or 0

        return counts
