"""
ARQ Worker — arka plan görev tanımları.

Başlatmak için sunucuda ayrı bir process olarak çalıştır:
    arq app.worker.WorkerSettings

Her task:
- Hata durumunda logger.error + Sentry ile raporlar (error-logger standardı)
- raise ile hatayı yeniden fırlatır → ARQ görevi "failed" işaretler ve retries devreye girer
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC
from typing import ClassVar

from arq import cron
from arq.connections import RedisSettings

from app.config import settings
from app.core.logger import capture_exception, fire_and_forget, get_logger
from app.models.enums import ListingStatus
from app.schedule_loader import build_cron_jobs
from app.services.edge_orchestrator import ServiceType, orchestrator
from app.services.feed.foryou_worker import populate_foryou_feed_task
from app.tasks.analytics_tasks import cleanup_hype_highlights_task, process_churn_and_airdrop
from app.tasks.dm_archive_tasks import archive_old_dm_task
from app.tasks.listing_tasks import (
    deactivate_expired_listings_task,
    delete_expired_inactive_listings_task,
    notify_listing_expiry_task,
)
from app.tasks.rating_tasks import notify_post_sale_rating_task
from app.tasks.stream_concat_task import stream_concat_task
from app.tasks.stream_recording_tasks import archive_recordings_task, expire_recordings_task, notify_new_recordings_task
from app.tasks.video_tasks import capture_hype_highlight, process_listing_video_task, process_story_video_task
from app.tasks.wallet_tasks import (
    check_expired_pro_users_task,
    daily_financial_reconciliation_task,
    notify_pending_referral_bonuses_task,
    notify_subscription_expiry_task,
    process_store_notification_task,
    release_pending_earnings_task,
    reset_monthly_withdrawal_quota_task,
)

logger = get_logger(__name__)

# Embedding metninde kullanılan Türkçe condition etiketleri
_CONDITION_EMBED: dict[str, str] = {
    "new": "sıfır",
    "like_new": "az kullanılmış",
    "used": "ikinci el",
    "damaged": "hasarlı",
}


_EMBED_EXTRA_KEYS = (
    # Araç ortak: marka/model/yıl/kilometre/yakıt/vites/kasa/renk/hasar
    "brand",
    "model",
    "year",
    "mileage",
    "fuel_type",
    "transmission",
    "body_type",
    "color",
    "damage_status",
    # Araç spesifik: motor hacmi, tip (moto/tekne/elektrikli/kamyon türü), menzil, uzunluk, çalışma saati
    "engine_cc",
    "type",
    "range_km",
    "length",
    "working_hours",
    # Gayrimenkul: oda sayısı, brüt/net/arsa m², kat, kat sayısı, bina yaşı, ısıtma, eşya, asansör, otopark, tapu, imar, daire sayısı
    "room_count",
    "gross_sqm",
    "net_sqm",
    "sqm",
    "land_sqm",
    "floor",
    "floor_count",
    "building_age",
    "heating",
    "furnishing",
    "elevator",
    "parking",
    "title_deed",
    "land_use",
    "unit_count",
    # Elektronik: depolama, RAM, işlemci, ekran boyutu
    "storage",
    "ram",
    "processor",
    "screen_size",
    # Giyim / ayakkabı / aksesuar / takı / saat
    "gender",
    "size",
    "shoe_size",
    "material",
    "gold_carat",
    "silver_purity",
    # Yedek parça
    "compatible_model",
    "part_type",
    # Kitap / hobi / spor
    "book_title",
    "author",
    "publisher",
    "sport_type",
    "wheel_size",
    # Evcil hayvan
    "breed",
)


async def _agent_ok(ctx: dict, job_name: str) -> None:
    """teqlif-agent watchdog'a 'job çalıştı' sinyali gönderir."""
    try:
        from datetime import datetime

        from app.utils.redis_client import get_redis

        redis = ctx.get("redis") or await get_redis()
        await redis.hset("teqlif:agent:job_ok", job_name, datetime.now(UTC).isoformat())
    except Exception:
        pass  # watchdog opsiyonel — worker'ı durdurmamalı


def _listing_embed_text(listing) -> str:
    """Tutarlı embedding metni — tüm üretim noktaları bu fonksiyonu kullanır."""
    parts = [listing.title or ""]
    if listing.description:
        parts.append(listing.description)
    if listing.category:
        parts.append(listing.category)
    if listing.subcategory:
        parts.append(listing.subcategory)
    if listing.condition:
        parts.append(_CONDITION_EMBED.get(listing.condition, listing.condition))
    ef = listing.extra_fields or {}
    for key in _EMBED_EXTRA_KEYS:
        val = ef.get(key)
        if val:
            parts.append(str(val))
    return " ".join(parts).strip()


# ── Task: E-posta Gönderimi ──────────────────────────────────────────────────


async def send_verification_email_task(
    ctx: dict,
    email: str,
    full_name: str,
    code: str,
    has_phone: bool = False,
    lang: str = "tr",
) -> None:
    """
    Doğrulama kodunu e-posta ile iletir.
    Brevo API çağrısı bu task içinde yapılır; API endpoint'i bloklamaz.
    """
    try:
        from app.utils.email import send_verification_code

        await send_verification_code(email, full_name, code, has_phone=has_phone, lang=lang)
        logger.info("[Worker] Doğrulama e-postası gönderildi: %s", email)
    except Exception as exc:
        logger.error(
            "[Worker] Doğrulama e-postası gönderilemedi [%s]: %s",
            email,
            str(exc),
            exc_info=True,
        )
        capture_exception(exc)
        raise  # ARQ görevi "failed" olarak işaretlenir


async def send_telegram_notification_task(
    ctx: dict,
    message: str,
) -> None:
    """
    Telegram üzerinden sistem bildirimleri gönderir.
    ARQ üzerinden asenkron çalıştığı için API'yi bloklamaz.
    """
    try:
        from app.utils.telegram import send_telegram_message

        success = await send_telegram_message(message)
        if success:
            logger.info("[Worker] Telegram bildirimi gönderildi.")
        else:
            logger.warning("[Worker] Telegram bildirimi gönderilemedi (success=False).")
    except Exception as exc:
        logger.error(
            "[Worker] Telegram bildirimi gönderilirken beklenmeyen hata: %s",
            str(exc),
            exc_info=True,
        )
        capture_exception(exc)
        raise


async def send_welcome_email_task(
    ctx: dict,
    email: str,
    full_name: str,
    has_phone: bool = False,
    lang: str = "tr",
) -> None:
    try:
        from app.utils.email import send_welcome_email

        await send_welcome_email(email, full_name, has_phone=has_phone, lang=lang)
        logger.info("[Worker] Hoşgeldin e-postası gönderildi: %s", email)
    except Exception as exc:
        logger.error("[Worker] Hoşgeldin e-postası gönderilemedi [%s]: %s", email, str(exc), exc_info=True)
        capture_exception(exc)
        raise  # ARQ'nun yeniden denemesi için exception'ı yeniden fırlat


# ── Task: FCM Push Bildirimi ─────────────────────────────────────────────────


async def send_push_notification_task(
    ctx: dict,
    fcm_token: str,
    title: str,
    body: str | None = None,
    badge: int | None = None,
    notif_type: str | None = None,
    extra_data: dict[str, str] | None = None,
    image_url: str | None = None,
) -> None:
    """
    FCM üzerinden push bildirimi gönderir.
    Firebase SDK çağrısı bu task içinde yapılır; API endpoint'i bloklamaz.
    """
    if not fcm_token:
        logger.warning("[Worker] send_push_notification_task: fcm_token boş, atlanıyor")
        return
    try:
        from app.services.firebase_service import InvalidFCMTokenError, send_push

        await send_push(
            fcm_token, title, body, badge=badge, notif_type=notif_type, extra_data=extra_data, image_url=image_url
        )
        logger.info("[Worker] Push bildirimi gönderildi | token=%s…", fcm_token[:12])
    except InvalidFCMTokenError:
        # raise edilmez — ARQ retry yapmasın, kalıcı hata, event_bus temizler
        pass
    except Exception as exc:
        logger.error(
            "[Worker] Push bildirimi gönderilemedi | token=%s… | %s",
            fcm_token[:12],
            str(exc),
            exc_info=True,
        )
        capture_exception(exc)
        raise  # ARQ görevi "failed" olarak işaretlenir (geçici hatalar için retry)


# ── Task: Stream Başladı Push Bildirimi (Multicast) ──────────────────────────


async def send_stream_started_notifications(
    ctx: dict,
    host_id: int,
    username: str,
    stream_title: str | None,
    stream_id: int,
) -> None:
    """
    Takipçilere 'yayın başladı' bildirimi gönderir.

    1. Takipçileri notification_prefs ile çek; stream_started=False olanları filtrele.
    2. DB'ye toplu notification INSERT (tek sorgu).
    3. Redis pipeline ile hangi kullanıcıların WS bağlantısı aktif olduğunu tespit et.
    4. Online + in_app_banner_enabled=True → WS (in-app banner).
       Online + in_app_banner_enabled=False → FCM (kullanıcı banner'ı kapattı).
    5. Offline takipçiler → FCM multicast.
    """
    try:
        from datetime import datetime

        from sqlalchemy import insert as sa_insert
        from sqlalchemy import select

        from app.core.di import container
        from app.core.ports.push_notification_port import PushNotificationPort
        from app.core.ws_manager import ws_manager
        from app.database import AsyncSessionLocal
        from app.models.follow import Follow
        from app.models.notification import Notification
        from app.models.user import User
        from app.models.user_device import UserDevice
        from app.schemas.user import DEFAULT_NOTIF_PREFS
        from app.utils.redis_client import get_redis

        notif_title = f"@{username} yayında!"
        notif_body = stream_title or ""

        # 1. Takipçileri notification_prefs ile birlikte çek
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(User.id, User.notification_prefs)
                    .join(Follow, Follow.follower_id == User.id)
                    .where(Follow.followed_id == host_id)
                )
            ).all()

        # stream_started tercihini kapat → bildirim gönderme
        follower_data = [
            (r[0], r[1] or {}) for r in rows
            if {**DEFAULT_NOTIF_PREFS, **(r[1] or {})}.get("stream_started", True)
        ]
        prefs_by_uid = {uid: prefs for uid, prefs in follower_data}
        follower_ids = list(prefs_by_uid.keys())

        if not follower_ids:
            logger.info("[Worker] stream_started: bildirim alacak takipçi yok | stream=%d", stream_id)
            return

        # 2. DB'ye toplu notification INSERT
        now = datetime.now(UTC)
        CHUNK = 1000
        async with AsyncSessionLocal() as db:
            mappings = [
                {
                    "user_id": uid,
                    "type": "stream_started",
                    "title": notif_title,
                    "body": notif_body,
                    "related_id": stream_id,
                    "created_at": now,
                    "is_read": False,
                }
                for uid in follower_ids
            ]
            for i in range(0, len(mappings), CHUNK):
                await db.execute(sa_insert(Notification), mappings[i : i + CHUNK])
            await db.commit()

        # 3. Redis pipeline ile online kullanıcıları toplu tespit et
        online_ids: set[int] = set()
        try:
            redis = await get_redis()
            pipe = redis.pipeline()
            for uid in follower_ids:
                pipe.exists(f"ws_notif_online:{uid}")
            results = await pipe.execute()
            online_ids = {uid for uid, exists in zip(follower_ids, results, strict=False) if exists}
        except Exception as exc:
            logger.warning("[Worker] stream_started: Redis online check başarısız | %s", exc)

        # 4. Online takipçiler → WS (in-app banner) veya FCM (banner kapalıysa)
        # publish() Redis Stream üzerinden tüm worker/API süreçlerine yayar;
        # broadcast_local() sadece aynı süreci hedefler (arq ≠ uvicorn süreci).
        ws_payload = {
            "type": "notification",
            "notif_type": "stream_started",
            "title": notif_title,
            "body": notif_body,
            "related_id": stream_id,
            "stream_id": stream_id,
            "username": username,
        }
        ws_sent = 0
        banner_off_ids: list[int] = []  # online ama banner kapalı → FCM'e düşer
        for uid in online_ids:
            merged = {**DEFAULT_NOTIF_PREFS, **prefs_by_uid.get(uid, {})}
            if merged.get("in_app_banner_enabled", True):
                await ws_manager.publish("dm_broadcast", f"notif:{uid}", ws_payload)
                ws_sent += 1
            else:
                banner_off_ids.append(uid)

        # 5. Offline + banner kapalı online → FCM multicast
        fcm_target_ids = [uid for uid in follower_ids if uid not in online_ids] + banner_off_ids
        fcm_success = fcm_failure = 0
        if fcm_target_ids:
            async with AsyncSessionLocal() as db:
                token_rows = (
                    await db.execute(select(UserDevice.fcm_token).where(UserDevice.user_id.in_(fcm_target_ids)))
                ).all()
            tokens = [r[0] for r in token_rows if r[0]]
            if tokens:
                push_port = container.resolve(PushNotificationPort)
                result = await push_port.send_multicast(
                    tokens=tokens,
                    title=notif_title,
                    body=notif_body,
                    data={"type": "stream_started", "stream_id": str(stream_id), "username": username},
                )
                fcm_success, fcm_failure = result["success"], result["failure"]

        logger.info(
            "[Worker] stream_started | stream=%d followers=%d opted_in=%d online=%d ws_sent=%d fcm_success=%d fcm_failure=%d",
            stream_id,
            len(rows),
            len(follower_ids),
            len(online_ids),
            ws_sent,
            fcm_success,
            fcm_failure,
        )
    except Exception as exc:
        logger.error(
            "[Worker] send_stream_started_notifications başarısız | stream_id=%d | %s",
            stream_id,
            str(exc),
            exc_info=True,
        )
        capture_exception(exc)
        raise


# ── Task: Lead Blast — Toplu In-App Bildirim + Firebase Multicast Push ───────


async def process_lead_blast_task(
    ctx: dict,
    campaign_id: int,
    recipient_ids: list[int],
    fcm_tokens: list[str],
    notif_title: str,
    notif_body: str,
    listing_id: int | None = None,
    stream_id: int | None = None,
) -> None:
    """
    HTTP handler'dan delege edilen lead blast işleyicisi.

    1. Notification satırlarını 1.000'lik chunk'larla bulk INSERT eder (ORM obje yok).
    2. Firebase multicast ile tüm tokenlara push gönderir.
    3. Kampanya sent_count'unu günceller.
    """
    from sqlalchemy import insert, text

    from app.core.di import container
    from app.core.ports.push_notification_port import PushNotificationPort
    from app.database import AsyncSessionLocal
    from app.models.notification import Notification

    logger.info(
        "[LeadBlast] İşleniyor | campaign_id=%s recipients=%d push_tokens=%d",
        campaign_id,
        len(recipient_ids),
        len(fcm_tokens),
    )
    try:
        # ── 1. Bulk in-app bildirim INSERT (idempotent) ───────────────────────
        if recipient_ids:
            mappings = [
                {
                    "user_id": uid,
                    "type": "lead_blast",
                    "title": notif_title,
                    "body": notif_body,
                    "related_id": listing_id,
                }
                for uid in recipient_ids
            ]
            CHUNK = 1000
            async with AsyncSessionLocal() as session:
                # Atomik kilit: sent_count = 0 ise al ve güncelle; ARQ retry'da
                # sent_count zaten > 0 olacağı için claim None döner → erken çık.
                claim = await session.execute(
                    text(
                        "UPDATE mass_notification_campaigns "
                        "SET sent_count = :sent WHERE id = :cid AND sent_count = 0 "
                        "RETURNING id"
                    ),
                    {"sent": len(recipient_ids), "cid": campaign_id},
                )
                if claim.fetchone() is None:
                    logger.warning(
                        "[LeadBlast] Kampanya zaten işlenmiş, retry atlanıyor | campaign_id=%s",
                        campaign_id,
                    )
                    return
                for i in range(0, len(mappings), CHUNK):
                    await session.execute(insert(Notification), mappings[i : i + CHUNK])
                await session.commit()

        # ── 2. Firebase multicast push ────────────────────────────────────────
        if fcm_tokens:
            data: dict[str, str] = {
                "type": "lead_blast",
                "campaign_id": str(campaign_id),
            }
            if listing_id:
                data["listing_id"] = str(listing_id)
            if stream_id:
                data["stream_id"] = str(stream_id)
            push_port = container.resolve(PushNotificationPort)
            result = await push_port.send_multicast(fcm_tokens, notif_title, notif_body, data)
            logger.info(
                "[LeadBlast] Push tamamlandı | campaign_id=%s success=%d failure=%d",
                campaign_id,
                result.get("success", 0),
                result.get("failure", 0),
            )

        logger.info("[LeadBlast] Tamamlandı | campaign_id=%s", campaign_id)

    except Exception as exc:
        logger.error("[LeadBlast] Hata | campaign_id=%s | %s", campaign_id, exc, exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Süresi Dolan Hikaye Temizliği ──────────────────────────────────────


async def batch_delete_minio_objects_task(ctx: dict, *, keys: list[str]) -> None:
    """
    cleanup_expired_stories_task tarafından enqueue edilir.
    DB transaction kapandıktan sonra MinIO nesnelerini paralel siler.
    NoSuchKey hataları storage_service içinde sessizce yutulur.
    """
    if not keys:
        return
    from app.services import storage_service as storage

    await asyncio.gather(*[storage.delete_object(k) for k in keys])
    logger.info("[Worker] batch_delete_minio_objects: %d nesne silindi", len(keys))


async def cleanup_expired_stories_task(ctx: dict) -> None:
    """
    Her saat başında çalışır; expires_at geçmiş hikayeleri DB'den siler.
    MinIO silme işlemi DB transaction kapandıktan sonra batch_delete_minio_objects_task
    ile arka planda yürütülür — açık transaction'da ağ çağrısı yapılmaz.
    """
    try:
        from app.database import AsyncSessionLocal
        from app.services.story_service import StoryService

        async with AsyncSessionLocal() as db:
            deleted, minio_keys = await StoryService.cleanup_expired_stories(db)
            logger.info("[Worker] Story cleanup DB fazı | silinen=%d", deleted)

        if minio_keys:
            from app.core.task_queue import get_pool

            pool = get_pool()
            if pool:
                await pool.enqueue_job(
                    "batch_delete_minio_objects_task",
                    keys=minio_keys,
                    _job_id=f"story_minio_drain:{int(asyncio.get_event_loop().time())}",
                )
                logger.info("[Worker] MinIO drain enqueue edildi | key=%d", len(minio_keys))

        await _agent_ok(ctx, "cleanup_expired_stories_task")
    except Exception as exc:
        logger.error("[Worker] Story cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Eski Bildirimleri Temizle ──────────────────────────────────────────


async def cleanup_old_notifications_task(ctx: dict) -> None:
    """
    Her gün 03:00'da çalışır; 30 günden eski bildirimleri 5.000'lik batch'ler halinde siler.

    Kullanıcı başına birikim: ~30 bildirim/gün × 1000 kullanıcı = 900K satır/ay.
    30 günlük retention yeterli; daha eskisi operasyonel değer taşımaz.
    Batch delete: tek devasa DELETE yerine 5.000'lik adımlar — WAL şişmesini ve
    RowExclusiveLock süresini sınırlar. VACUUM autovacuum daemon'ına bırakılır.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM notifications
                    WHERE id IN (
                        SELECT id FROM notifications
                        WHERE created_at < NOW() - INTERVAL '30 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
        logger.info("[Worker] Bildirim cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_notifications_task")
    except Exception as exc:
        logger.error("[Worker] Bildirim cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Eski Analitik Eventleri Temizle ────────────────────────────────────


async def cleanup_old_analytics_task(ctx: dict) -> None:
    """
    Her Pazartesi 04:00'da çalışır; 90 günden eski analytics_events kayıtlarını 5.000'lik
    batch'ler halinde siler.

    Bu tablo en hızlı büyüyen tablodur; retention olmadan GB'larca büyür.
    90 günlük veri çoğu analiz ihtiyacı için fazlasıyla yeterli.
    Batch delete: WAL şişmesini ve RowExclusiveLock süresini sınırlar.
    VACUUM autovacuum daemon'ına bırakılır.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM analytics_events
                    WHERE id IN (
                        SELECT id FROM analytics_events
                        WHERE created_at < NOW() - INTERVAL '90 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
        logger.info("[Worker] Analytics cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_analytics_task")
    except Exception as exc:
        logger.error("[Worker] Analytics cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


async def cleanup_old_user_interactions_task(ctx: dict) -> None:
    """
    Her Salı 04:00'da çalışır; 90 günden eski user_interactions kayıtlarını 5.000'lik
    batch'ler halinde siler.

    flush_interactions_to_db her 5 dakikada INSERT eder — temizlenmezse tablo
    sınırsız büyür ve compute_trending_listings_task sorguları yavaşlar.
    Batch delete: WAL şişmesini ve RowExclusiveLock süresini sınırlar.
    VACUUM autovacuum daemon'ına bırakılır.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM user_interactions
                    WHERE id IN (
                        SELECT id FROM user_interactions
                        WHERE created_at < NOW() - INTERVAL '90 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
        logger.info("[Worker] user_interactions cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_user_interactions_task")
    except Exception as exc:
        logger.error("[Worker] user_interactions cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Eski Stream Kalplerini Temizle ─────────────────────────────────────


async def cleanup_old_stream_likes_task(ctx: dict) -> None:
    """
    Her gün 01:00'da çalışır; 7 günden eski stream_likes kayıtlarını 5.000'lik
    batch'ler halinde siler.

    stream_likes unique constraint içermez — kalp animasyonu için her tıkta 1 satır.
    Canlı yayın genellikle birkaç saat sürer; 7 gün sonra bu kayıtların
    hiçbir operasyonel ya da analitik değeri kalmaz.

    Not: stream bitişinde inline temizlik de yapılır (stream_service.py).
    Bu job, o temizliği atlayan edge case'leri yakalar.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM stream_likes
                    WHERE ctid IN (
                        SELECT ctid FROM stream_likes
                        WHERE created_at < NOW() - INTERVAL '7 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[Worker] Stream likes cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_stream_likes_task")
    except Exception as exc:
        logger.error("[Worker] Stream likes cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Eski Stream Viewer Kayıtlarını Temizle ─────────────────────────────


async def cleanup_old_stream_viewers_task(ctx: dict) -> None:
    """
    Her Perşembe 04:00'da çalışır; 10 yıldan eski tamamlanmış izleyici kayıtlarını
    5.000'lik batch'ler halinde siler.

    left_at IS NOT NULL filtresi zorunlu — aktif izleyicileri silmemek için.
    Retention: 10 yıl (3650 gün) — uzun tutulmasının nedeni fraud/analitik sorguları.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM live_stream_viewers
                    WHERE ctid IN (
                        SELECT ctid FROM live_stream_viewers
                        WHERE left_at IS NOT NULL
                          AND joined_at < NOW() - INTERVAL '3650 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[Worker] Stream viewer cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_stream_viewers_task")
    except Exception as exc:
        logger.error("[Worker] Stream viewer cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: GC3 — Eski Listing Offers Temizle ──────────────────────────────────


async def cleanup_old_listing_offers_task(ctx: dict) -> None:
    """
    Her Cuma 04:00'da çalışır; 1 yıldan eski reddedilmiş/süresi dolmuş teklifleri
    5.000'lik batch'ler halinde siler.

    BAĞIMLILIK: listing_offers.status kolonu (TASK-yeni-A) tamamlanmış olmalı.
    status filtresi zorunlu — aktif teklifler korunmalı.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM listing_offers
                    WHERE ctid IN (
                        SELECT ctid FROM listing_offers
                        WHERE status IN ('declined', 'expired')
                          AND created_at < NOW() - INTERVAL '365 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[GC3] listing_offers cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_listing_offers_task")
    except Exception as exc:
        logger.error("[GC3] listing_offers cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: TCMB Döviz Kuru Güncellemesi ──────────────────────────────────────


async def update_tcmb_rates_task(ctx: dict) -> None:
    """Günlük TCMB döviz kurlarını çekip DB'ye yazar.

    schedule.yaml: gün içi 2 kez çalışır (09:00 + 16:30 UTC).
    TCMB kurları iş günlerinde ~15:30 TRT (12:30 UTC) yayınlanır;
    ikinci çalışma güncel kuru, birincisi önceki günün fallback kurunu alır.
    """
    try:
        from app.services.tcmb_service import run_tcmb_job_once

        await run_tcmb_job_once()
        await _agent_ok(ctx, "update_tcmb_rates_task")
    except Exception as exc:
        logger.error("[TCMB] ARQ task başarısız | %r", exc, exc_info=True)
        capture_exception(exc)
        raise


# ── Task: GC4 — Eski Exchange Rates Temizle ───────────────────────────────────


async def cleanup_old_exchange_rates_task(ctx: dict) -> None:
    """Ayın 1'i 05:00'de çalışır; 10 yıldan eski kur kayıtlarını 5.000'lik batch'ler halinde siler (R10)."""
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM exchange_rates
                    WHERE ctid IN (
                        SELECT ctid FROM exchange_rates
                        WHERE date < CURRENT_DATE - INTERVAL '3650 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[GC4] exchange_rates cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_exchange_rates_task")
    except Exception as exc:
        logger.error("[GC4] exchange_rates cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Eski Chat Mesajlarını Temizle ──────────────────────────────────────


async def cleanup_old_stream_chat_messages_task(ctx: dict) -> None:
    """
    Her gün 04:30 UTC'de çalışır; kayıt available olmayan stream'lerin chat satırlarını
    5.000'lik batch'ler halinde siler.

    Video olmadan replay açılamaz; dolayısıyla stream_recordings.status != 'available'
    olan stream'lerin chat mesajlarının DB'de kalmasının işlevsel karşılığı yoktur.
    1 günlük tampon: yayın biter bitmez çalışan janitor'ın kayıt işlemi devam eden
    stream'lerin chat'ini yanlışlıkla silmesini önler.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM stream_chat_messages
                    WHERE ctid IN (
                        SELECT scm.ctid FROM stream_chat_messages scm
                        WHERE scm.stream_id IN (
                            SELECT ls.id FROM live_streams ls
                            WHERE NOT EXISTS (
                                SELECT 1 FROM stream_recordings sr
                                WHERE sr.stream_id = ls.id
                                  AND sr.status = 'available'
                            )
                            AND ls.ended_at < NOW() - INTERVAL '1 day'
                        )
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[Worker] Chat cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_stream_chat_messages_task")
    except Exception as exc:
        logger.error("[Worker] Chat cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Başarısız Chat Dump'larını Yeniden Dene ────────────────────────────


async def retry_failed_chat_dumps_task(ctx: dict) -> None:
    """
    Her 30 dakikada bir çalışır; finalize sırasında DB'ye yazılamayan
    chat geçmişlerini yeniden dener.

    Strateji:
    - Son 2 saatte kapanmış (ended_at) stream'leri DB'den sorgular.
    - Her stream için Redis'te chat key var mı kontrol eder.
    - Key varsa → dump_ok dönene kadar yeniden yazar → başarılıysa key'i siler.
    - 2 saatlik pencere: aynı stream maksimum 4 kez retry edilir.
      2 saat sonra sorgu dışına düşer; Redis key 24h TTL'inde expire olur.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal
        from app.use_cases.chat.chat_utils import chat_key
        from app.use_cases.streams.stream_finalizer import dump_chat_to_db
        from app.utils.redis_client import get_redis

        redis = await get_redis()

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text("""
                SELECT id FROM live_streams
                WHERE ended_at > NOW() - INTERVAL '2 hours'
                  AND ended_at < NOW() - INTERVAL '5 minutes'
            """)
            )
            stream_ids = [row[0] for row in result.fetchall()]

        if not stream_ids:
            await _agent_ok(ctx, "retry_failed_chat_dumps_task")
            return

        retried = 0
        for stream_id in stream_ids:
            key = chat_key(stream_id)
            if not await redis.exists(key):
                continue
            async with AsyncSessionLocal() as db:
                ok = await dump_chat_to_db(stream_id, db)
            if ok:
                await redis.delete(key)
                retried += 1
                logger.info("[Worker] Chat dump retry başarılı | stream_id=%s", stream_id)
            else:
                logger.warning("[Worker] Chat dump retry başarısız | stream_id=%s", stream_id)

        logger.info("[Worker] retry_failed_chat_dumps_task tamamlandı | kontrol=%d retry=%d", len(stream_ids), retried)
        await _agent_ok(ctx, "retry_failed_chat_dumps_task")
    except Exception as exc:
        logger.error("[Worker] retry_failed_chat_dumps_task başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: GC5 — Eski Live Streams Temizle ────────────────────────────────────


async def cleanup_old_streams_task(ctx: dict) -> None:
    """
    Ayın 1'i 06:00'da çalışır; 10 yıldan eski bitmiş yayınları 5.000'lik batch'ler halinde siler (R3).

    BAĞIMLILIK: TASK-02 (FK SET NULL) tamamlanmış olmalı.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM live_streams
                    WHERE ctid IN (
                        SELECT ctid FROM live_streams
                        WHERE status = 'ended'
                          AND ended_at < NOW() - INTERVAL '3650 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[GC5] live_streams cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_streams_task")
    except Exception as exc:
        logger.error("[GC5] live_streams cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: GC2 — Eski Çağrıları Temizle ───────────────────────────────────────


async def cleanup_old_calls_task(ctx: dict) -> None:
    """Her Perşembe 04:00'da çalışır; 2 yıldan eski bitmiş/cevapsız çağrıları 5.000'lik batch'ler halinde siler (GC2)."""
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM calls
                    WHERE ctid IN (
                        SELECT ctid FROM calls
                        WHERE status IN ('ended', 'missed')
                          AND ended_at < NOW() - INTERVAL '730 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[GC2] calls cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_calls_task")
    except Exception as exc:
        logger.error("[GC2] calls cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: GC6 — Mesajsız Boş Thread'leri Temizle ─────────────────────────────


async def cleanup_empty_message_threads_task(ctx: dict) -> None:
    """Her Pazar 05:00'da çalışır; 30 günden eski, mesajsız ve pending olmayan thread'leri
    5.000'lik batch'ler halinde siler (GC6)."""
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM message_threads
                    WHERE ctid IN (
                        SELECT mt.ctid FROM message_threads mt
                        WHERE mt.status != 'pending'
                          AND mt.has_archive = FALSE
                          AND NOT EXISTS (
                              SELECT 1 FROM direct_messages dm
                              WHERE (dm.sender_id = mt.user_a_id AND dm.receiver_id = mt.user_b_id)
                                 OR (dm.sender_id = mt.user_b_id AND dm.receiver_id = mt.user_a_id)
                          )
                          AND mt.created_at < NOW() - INTERVAL '30 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[GC6] message_threads cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_empty_message_threads_task")
    except Exception as exc:
        logger.error("[GC6] message_threads cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: GC7 — Eski Search Alert'leri Temizle ────────────────────────────────


async def cleanup_inactive_search_alerts_task(ctx: dict) -> None:
    """Her Pazar 06:00'da çalışır; 180 günden eski arama alarmlarını 5.000'lik batch'ler halinde siler (GC7)."""
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM search_alerts
                    WHERE ctid IN (
                        SELECT ctid FROM search_alerts
                        WHERE created_at < NOW() - INTERVAL '180 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info("[GC7] search_alerts cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_inactive_search_alerts_task")
    except Exception as exc:
        logger.error("[GC7] search_alerts cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Gizlenmiş Mesajları Temizle ────────────────────────────────────────


async def cleanup_hidden_messages_task(ctx: dict) -> None:
    """
    Her gün 02:30'da çalışır; is_hidden=True olan ve 60 günden eski direkt mesajları
    ve 365 günden eski okunmamış mesajları 5.000'lik batch'ler halinde hard-delete eder.

    is_hidden flag'i moderasyon/shadowban için kullanılır; gizlenen mesajlar
    görüntülenmez ama tabloda kalır. 60 gün sonra itiraz penceresi kapanmış
    sayılır ve kayıtlar silinebilir.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total_hidden = 0
        total_abandoned = 0
        async with AsyncSessionLocal() as db:
            while True:
                r = await db.execute(
                    text("""
                    DELETE FROM direct_messages
                    WHERE ctid IN (
                        SELECT ctid FROM direct_messages
                        WHERE is_hidden = TRUE
                          AND created_at < NOW() - INTERVAL '60 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total_hidden += r.rowcount
                if r.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
            while True:
                r = await db.execute(
                    text("""
                    DELETE FROM direct_messages
                    WHERE ctid IN (
                        SELECT ctid FROM direct_messages
                        WHERE is_read = FALSE
                          AND is_hidden = FALSE
                          AND created_at < NOW() - INTERVAL '365 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total_abandoned += r.rowcount
                if r.rowcount == 0:
                    break
                await asyncio.sleep(0.05)
        logger.info(
            "[Worker] DM cleanup tamamlandı | gizli=%d terk_edilmiş=%d",
            total_hidden,
            total_abandoned,
        )
        await _agent_ok(ctx, "cleanup_hidden_messages_task")
    except Exception as exc:
        logger.error("[Worker] Gizli mesaj cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: 30 Günden Eski Medya Mesajlarını Sil ───────────────────────────────


async def cleanup_old_media_messages_task(ctx: dict) -> None:
    """
    Her gün 06:30'da çalışır; 30 günden eski medya mesajlarını (image/video/voice/file)
    500'lük batch'ler halinde MinIO'dan ve DB'den siler.

    text dışındaki tüm content_type'lar hedeflenir.
    MinIO nesnesi yoksa (zaten silinmiş) sessizce geçilir.

    Atomiklik: önce DB'de media_url/thumbnail_url NULL'lanır + commit, ardından MinIO'dan
    silinir. DB commit başarısız olursa MinIO nesneleri korunur (veri kaybı yok).
    """
    from datetime import datetime, timedelta

    from sqlalchemy import or_, select

    from app.database import AsyncSessionLocal
    from app.models.message import DirectMessage
    from app.services import storage_service as storage

    cutoff = datetime.now(UTC) - timedelta(days=30)
    total = 0
    try:
        while True:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(DirectMessage)
                    .where(
                        DirectMessage.content_type != "text",
                        DirectMessage.created_at < cutoff,
                        or_(
                            DirectMessage.media_url.is_not(None),
                            DirectMessage.thumbnail_url.is_not(None),
                        ),
                    )
                    .limit(500)
                )
                messages = result.scalars().all()
                if not messages:
                    break

                # Önce DB'de URL'leri NULL'la + commit — atomiklik garantisi
                minio_keys: list[str] = []
                for msg in messages:
                    if msg.media_url:
                        minio_keys.append(storage.url_to_key(msg.media_url))
                        msg.media_url = None
                    if msg.thumbnail_url:
                        minio_keys.append(storage.url_to_key(msg.thumbnail_url))
                        msg.thumbnail_url = None
                await db.commit()
                total += len(messages)

            # DB commit başarılı — şimdi MinIO'dan sil
            for key in minio_keys:
                await storage.delete_object_dm(key)

            await asyncio.sleep(0.05)

        logger.info("[Worker] Medya mesaj cleanup tamamlandı | temizlenen=%d", total)
        await _agent_ok(ctx, "cleanup_old_media_messages_task")
    except Exception as exc:
        logger.error("[Worker] Medya mesaj cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: DM Video Thumbnail (SRE-135) ───────────────────────────────────────


async def generate_dm_video_thumbnail_task(ctx: dict, dm_message_id: int, video_url: str) -> None:
    """
    DM video mesajı için thumbnail'i arka planda oluşturur.

    VideoProcessor HTTP isteği döngüsünde FFmpeg çalıştırmak yerine bu görevi kuyruğa alır.
    WorkerSettingsVideo (max_jobs=2) aynı anda en fazla 2 FFmpeg süreci çalışmasını garantiler.
    """
    import os
    import shutil
    import tempfile
    import uuid as _uuid

    from app.database import AsyncSessionLocal
    from app.models.message import DirectMessage
    from app.services import storage_service as storage
    from app.services.dm_broadcast import broadcast_dm

    try:
        key = storage.dm_url_to_key(video_url)
        vid_ext = key.rsplit(".", 1)[-1] if "." in key else "mp4"

        with tempfile.TemporaryDirectory() as tmp_dir:
            src_path = os.path.join(tmp_dir, f"vid_{_uuid.uuid4().hex}.{vid_ext}")
            await storage.download_dm_to_file(key, src_path)

            if not shutil.which("ffmpeg"):
                logger.warning("[DM_THUMB] ffmpeg bulunamadı | dm_id=%s", dm_message_id)
                return

            thumb_path = os.path.join(tmp_dir, f"{_uuid.uuid4().hex}_thumb.jpg")
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-y",
                "-i",
                src_path,
                "-ss",
                "0",
                "-frames:v",
                "1",
                "-q:v",
                "2",
                thumb_path,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(proc.communicate(), timeout=20)
            except TimeoutError:
                proc.kill()
                logger.warning("[DM_THUMB] FFmpeg timeout | dm_id=%s", dm_message_id)
                return

            if not os.path.exists(thumb_path):
                logger.warning("[DM_THUMB] Thumbnail dosyası oluşmadı | dm_id=%s", dm_message_id)
                return

            with open(thumb_path, "rb") as tf:
                thumb_bytes = tf.read()

        thumb_key = f"messages/vid/{_uuid.uuid4().hex}_thumb.jpg"
        thumb_url = await storage.upload_bytes_dm(thumb_key, thumb_bytes, "image/jpeg")

        async with AsyncSessionLocal() as db:
            msg = await db.get(DirectMessage, dm_message_id)
            if not msg:
                logger.warning("[DM_THUMB] Mesaj bulunamadı | dm_id=%s", dm_message_id)
                return
            msg.thumbnail_url = thumb_url
            sender_id = msg.sender_id
            receiver_id = msg.receiver_id
            await db.commit()

        update_payload = {"type": "message_update", "id": dm_message_id, "thumbnail_url": thumb_url}
        await broadcast_dm(sender_id, update_payload)
        await broadcast_dm(receiver_id, update_payload)

        logger.info("[DM_THUMB] Başarılı | dm_id=%s", dm_message_id)
    except Exception as exc:
        logger.error("[DM_THUMB] Başarısız | dm_id=%s | %s", dm_message_id, str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Redis Interaction Kuyruğunu DB'ye Yaz ──────────────────────────────


async def flush_interactions_to_db(ctx: dict) -> None:
    """
    Her 5 dakikada çalışır; Redis'teki interaction_queue kuyruğunu
    toplu okur ve user_interactions tablosuna bulk-insert yapar.

    Atomic kuyruk tüketimi için LRANGE + DEL yerine pipeline kullanılır.
    """
    import json
    from datetime import datetime

    from app.database import AsyncSessionLocal
    from app.utils.redis_client import get_redis

    QUEUE_KEY = "interaction_queue"
    BATCH_LIMIT = 2000

    try:
        redis = await get_redis()

        # LRANGE önce, LTRIM PG commit'ten sonra — önce trim edersek PG başarısız
        # olduğunda o batch kalıcı olarak kaybolur.
        raw_items: list[str] = await redis.lrange(QUEUE_KEY, 0, BATCH_LIMIT - 1)
        if not raw_items:
            await _agent_ok(ctx, "flush_interactions_to_db")
            return

        now = datetime.now(UTC)
        rows = []
        for item in raw_items:
            try:
                data = json.loads(item)

                created_dt = now
                if "timestamp" in data:
                    with contextlib.suppress(Exception):
                        created_dt = datetime.fromisoformat(data["timestamp"])

                rows.append(
                    {
                        "user_id": data.get("user_id"),
                        "item_id": int(data["item_id"]),
                        "item_type": str(data["item_type"])[:20],
                        "interaction_type": str(data["interaction_type"])[:30],
                        "duration_seconds": float(data["duration_seconds"])
                        if data.get("duration_seconds") is not None
                        else None,
                        "metadata": json.dumps(data["metadata"]) if data.get("metadata") else "",
                        "subcategory": str(data.get("subcategory", "") or "")[:50],
                        "created_at": created_dt,
                    }
                )
            except Exception:
                continue

        if not rows:
            await _agent_ok(ctx, "flush_interactions_to_db")
            return

        # ── PostgreSQL insert ──────────────────────────────────────────────────
        from sqlalchemy import insert as sa_insert

        from app.models.analytics import UserInteraction

        pg_rows = []
        for r in rows:
            pg_rows.append(
                {
                    "user_id": r["user_id"],
                    "item_id": r["item_id"],
                    "item_type": r["item_type"],
                    "interaction_type": r["interaction_type"],
                    "duration_seconds": r["duration_seconds"],
                    "created_at": r["created_at"],
                }
            )

        async with AsyncSessionLocal() as db:
            await db.execute(sa_insert(UserInteraction), pg_rows)
            await db.commit()

        # PG commit başarılı — yalnızca DB'ye yazılan eleman sayısı kadar trim et.
        # BATCH_LIMIT sabit kullanımı: liste <2000 ise tüm kuyruğu silerdi (Redis LTRIM spek).
        await redis.ltrim(QUEUE_KEY, len(raw_items), -1)

        # CH insert kaldırıldı — gece sync_pg_to_clickhouse_task PG→CH aktarımını yapar.

        logger.info("[Worker] flush_interactions_to_db tamamlandı | kayıt=%d", len(rows))

        # Listing etkileşimi olan her kullanıcı için preference_embedding'i güncelle
        # _job_id ile deduplication — aynı kullanıcı için çakışan job'lar atlanır
        listing_user_ids = {r["user_id"] for r in rows if r["user_id"] is not None and r["item_type"] == "listing"}
        if listing_user_ids:
            from app.core.task_queue import get_pool

            pool = get_pool()
            if pool:
                for uid in listing_user_ids:
                    await pool.enqueue_job(
                        "update_user_preference_embedding",
                        uid,
                        _job_id=f"pref_emb:{uid}",
                    )

        # Thompson Sampling: kategori Beta parametrelerini toplu güncelle
        try:
            from sqlalchemy import text as _sql_text

            from app.database import AsyncSessionLocal
            from app.services.ml.thompson_sampling import record_events_batch

            listing_events = [
                r
                for r in rows
                if r["user_id"] is not None
                and r["item_type"] == "listing"
                and r["interaction_type"]
                in (
                    "listing_offer_submit",
                    "listing_chat_open",
                    "listing_favorite",
                    "listing_share",
                    "listing_like",
                    "detail_dwell",
                    "listing_view",
                    "listing_impression",
                    "listing_skip",
                    "listing_unfavorite",
                    "hesitated_shelf_tap",
                )
            ]
            if listing_events:
                item_ids = list({r["item_id"] for r in listing_events})
                async with AsyncSessionLocal() as _db:
                    cat_rows = await _db.execute(
                        _sql_text("SELECT id, category FROM listings WHERE id = ANY(:ids)"),
                        {"ids": item_ids},
                    )
                    cat_map = {r[0]: r[1] for r in cat_rows if r[1]}

                ts_events = [
                    (r["user_id"], cat_map.get(r["item_id"], ""), r["interaction_type"])
                    for r in listing_events
                    if cat_map.get(r["item_id"])
                ]
                if ts_events:
                    await record_events_batch(ts_events)
        except Exception as _ts_exc:
            logger.debug("[Worker] Thompson Sampling güncelleme atlandı: %s", _ts_exc)

        await _agent_ok(ctx, "flush_interactions_to_db")
    except Exception as exc:
        logger.error("[Worker] flush_interactions_to_db başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: SwipeLive → user_interests köprüsü ─────────────────────────────────


async def sync_swipelive_interests_task(ctx: dict) -> None:
    """
    Her 20 dakikada bir çalışır.
    Son 22 dakikadaki swipe_live_events (PG analytics_events buffer) → swipelive_dwell aggregation.

    ingest_swipe_live_events endpoint'i olayları PG analytics_events'e yazar (event_type='swipelive_raw').
    Bu task PG'den okur — ClickHouse gerektirmez.
    listing_category önceliği; yoksa stream_category kullanılır.
    Yazılan event_type='swipelive_dwell', compute_user_interests_task bu sinyali işler.
    """
    import math
    from datetime import datetime

    from sqlalchemy import text as _sql_text

    from app.database import AsyncSessionLocal
    from app.models.analytics import AnalyticsEvent

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                _sql_text("""
                SELECT
                    user_id,
                    CASE WHEN event_metadata->>'listing_category' != ''
                         THEN event_metadata->>'listing_category'
                         ELSE event_metadata->>'stream_category'
                    END AS category,
                    COUNT(*) FILTER (WHERE event_metadata->>'swipe_event_type' = 'dwell')                         AS dwells,
                    AVG((event_metadata->>'dwell_ms')::int)
                        FILTER (WHERE event_metadata->>'swipe_event_type' = 'dwell')                              AS avg_dwell_ms,
                    COUNT(*) FILTER (WHERE event_metadata->>'swipe_event_type' = 'stream_heart')                  AS hearts,
                    COUNT(*) FILTER (WHERE event_metadata->>'swipe_event_type' IN ('stream_gift', 'stream_bid'))  AS strong_eng,
                    COUNT(*) FILTER (WHERE event_metadata->>'swipe_event_type' = 'listing_tap')                   AS listing_taps
                FROM analytics_events
                WHERE event_type = 'swipelive_raw'
                  AND created_at >= NOW() - INTERVAL '22 minutes'
                  AND user_id IS NOT NULL AND user_id > 0
                  AND (
                      event_metadata->>'listing_category' != ''
                      OR event_metadata->>'stream_category' != ''
                  )
                GROUP BY user_id, category
                HAVING (
                    COUNT(*) FILTER (WHERE event_metadata->>'swipe_event_type' = 'dwell') +
                    COUNT(*) FILTER (WHERE event_metadata->>'swipe_event_type' = 'stream_heart') +
                    COUNT(*) FILTER (WHERE event_metadata->>'swipe_event_type' IN ('stream_gift', 'stream_bid')) +
                    COUNT(*) FILTER (WHERE event_metadata->>'swipe_event_type' = 'listing_tap')
                ) > 0
            """)
            )
            rows = result.all()

        if not rows:
            await _agent_ok(ctx, "sync_swipelive_interests_task")
            return

        now = datetime.now(UTC)
        events = []
        for row in rows:
            try:
                uid = int(row.user_id)
                category = row.category
                if not category:
                    continue
                f_avg_dwell = float(row.avg_dwell_ms or 0)
                if math.isnan(f_avg_dwell):
                    f_avg_dwell = 0.0
                events.append(
                    AnalyticsEvent(
                        session_id=f"worker_{uid}_{int(now.timestamp())}",
                        user_id=uid,
                        event_type="swipelive_dwell",
                        event_metadata={
                            "category": str(category),
                            "dwells": int(row.dwells or 0),
                            "avg_dwell_ms": f_avg_dwell,
                            "hearts": int(row.hearts or 0),
                            "strong_eng": int(row.strong_eng or 0),
                            "listing_taps": int(row.listing_taps or 0),
                        },
                        created_at=now,
                    )
                )
            except (ValueError, TypeError):
                continue

        if not events:
            await _agent_ok(ctx, "sync_swipelive_interests_task")
            return

        async with AsyncSessionLocal() as db:
            db.add_all(events)
            await db.commit()

        logger.info("[Worker] sync_swipelive_interests_task: %d kayıt yazıldı", len(events))
        await _agent_ok(ctx, "sync_swipelive_interests_task")

    except Exception as exc:
        logger.error("[Worker] sync_swipelive_interests_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)


# ── Task: Kullanıcı İlgi Skorlarını Güncelle ─────────────────────────────────


async def compute_user_interests_task(ctx: dict) -> None:
    """
    Her gece 03:40'da çalışır; son 30 günün analytics_events + like/favorite/message
    sinyallerinden kullanıcı başına kategori ilgi skorlarını hesaplar ve
    user_interests tablosunu günceller. Redis interests:{uid} cache'ini invalidate eder.

    Ağırlıklar:
      mesaj gönderdi   × 10
      favoriledi       × 5
      beğendi          × 3
      foto kaydırdı    × 2
      uzun izledi      × 2  (dwell_seconds >= 10)
      video %80 izledi × 3
      video %30 izledi × 1
      kısa baktı       × 1  (dwell_seconds < 10)
      atladı           × -1

    Zaman ağırlığı:
      son 7 gün   → 1.0×
      7-14 gün    → 0.7×
      14-30 gün   → 0.4×

    Skor normalize edilir → [0, 1]
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal
        from app.utils.redis_client import get_redis

        async with AsyncSessionLocal() as db:
            # Tüm aktif kullanıcılar için skor hesapla
            # Sadece son 30 günde sinyal veren kullanıcıları işle
            result = await db.execute(
                text("""
                WITH time_weight AS (
                    SELECT
                        user_id,
                        event_metadata->>'category' AS category,
                        event_type,
                        (event_metadata->>'dwell_seconds')::float AS dwell_sec,
                        (event_metadata->>'watch_pct')::float AS watch_pct,
                        (event_metadata->>'swipe_count')::int AS swipe_count,
                        CASE
                            WHEN created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                            WHEN created_at > NOW() - INTERVAL '14 days' THEN 0.7
                            ELSE 0.4
                        END AS time_w
                    FROM analytics_events
                    WHERE user_id IS NOT NULL
                      AND created_at > NOW() - INTERVAL '30 days'
                      AND event_type IN (
                          'listing_view', 'listing_skip',
                          'listing_photo_swipe', 'listing_video_watch',
                          'listing_offer_submit', 'listing_share',
                          'listing_favorite', 'listing_unfavorite',
                          'listing_chat_open', 'listing_like',
                          'detail_dwell', 'listing_photo_fullscreen',
                          'listing_impression'
                      )
                      AND event_metadata->>'category' IS NOT NULL
                ),
                analytics_scores AS (
                    SELECT
                        user_id,
                        category,
                        SUM(time_w * CASE
                            WHEN event_type = 'listing_offer_submit'   THEN 5.0
                            WHEN event_type = 'listing_share'          THEN 4.0
                            WHEN event_type = 'listing_favorite'       THEN 3.0
                            WHEN event_type = 'listing_chat_open'      THEN 3.0
                            WHEN event_type = 'listing_like'           THEN 1.5
                            WHEN event_type = 'listing_photo_fullscreen' THEN 1.5
                            WHEN event_type = 'listing_unfavorite'     THEN -1.0
                            WHEN event_type = 'listing_skip'           THEN -1.0
                            WHEN event_type = 'listing_photo_swipe'    THEN 2.0 * COALESCE(swipe_count, 1)
                            WHEN event_type = 'listing_video_watch' AND watch_pct >= 80 THEN 3.0
                            WHEN event_type = 'listing_video_watch' AND watch_pct >= 30 THEN 1.0
                            WHEN event_type = 'detail_dwell'           THEN 2.5
                            WHEN event_type = 'listing_view' AND dwell_sec >= 10 THEN 2.0
                            WHEN event_type = 'listing_view'           THEN 1.0
                            WHEN event_type = 'listing_impression'     THEN 0.3
                            ELSE 0.0
                        END) AS raw_score
                    FROM time_weight
                    GROUP BY user_id, category
                ),
                like_scores AS (
                    SELECT
                        ll.user_id,
                        l.category,
                        SUM(
                            CASE
                                WHEN ll.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN ll.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * 3.0
                        ) AS raw_score
                    FROM listing_likes ll
                    INNER JOIN listings l ON l.id = ll.listing_id
                    WHERE ll.created_at > NOW() - INTERVAL '30 days'
                      AND l.category IS NOT NULL
                    GROUP BY ll.user_id, l.category
                ),
                fav_scores AS (
                    SELECT
                        f.user_id,
                        l.category,
                        SUM(
                            CASE
                                WHEN f.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN f.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * 5.0
                        ) AS raw_score
                    FROM favorites f
                    INNER JOIN listings l ON l.id = f.listing_id
                    WHERE f.created_at > NOW() - INTERVAL '30 days'
                      AND l.category IS NOT NULL
                    GROUP BY f.user_id, l.category
                ),
                msg_scores AS (
                    SELECT
                        dm.sender_id AS user_id,
                        l.category,
                        SUM(
                            CASE
                                WHEN dm.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN dm.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * 10.0
                        ) AS raw_score
                    FROM direct_messages dm
                    INNER JOIN listings l ON l.id = dm.listing_id
                    WHERE dm.created_at > NOW() - INTERVAL '30 days'
                      AND l.category IS NOT NULL
                    GROUP BY dm.sender_id, l.category
                ),
                -- Arama sinyali: kullanıcının kategori bazlı arama geçmişi
                search_scores AS (
                    SELECT
                        ae.user_id,
                        ae.event_metadata->>'category' AS category,
                        SUM(
                            CASE
                                WHEN ae.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN ae.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * CASE
                                WHEN (ae.event_metadata->>'result_count')::int > 0 THEN 2.0
                                ELSE 1.0
                            END
                        ) AS raw_score
                    FROM analytics_events ae
                    WHERE ae.user_id IS NOT NULL
                      AND ae.created_at > NOW() - INTERVAL '30 days'
                      AND ae.event_type = 'search'
                      AND ae.event_metadata->>'category' IS NOT NULL
                      AND ae.event_metadata->>'category' != ''
                    GROUP BY ae.user_id, ae.event_metadata->>'category'
                ),
                -- SwipeLive sinyali: canlı yayın izlerken gösterilen kategori tercihleri
                swipelive_scores AS (
                    SELECT
                        ae.user_id,
                        ae.event_metadata->>'category' AS category,
                        SUM(
                            CASE
                                WHEN ae.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN ae.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * (
                                COALESCE((ae.event_metadata->>'strong_eng')::float, 0) * 4.0
                                + COALESCE((ae.event_metadata->>'hearts')::float, 0) * 2.0
                                + COALESCE((ae.event_metadata->>'listing_taps')::float, 0) * 3.0
                                + LEAST(COALESCE((ae.event_metadata->>'avg_dwell_ms')::float, 0) / 5000.0, 2.0)
                                + COALESCE((ae.event_metadata->>'dwells')::float, 0) * 0.5
                                + 1.0
                            )
                        ) AS raw_score
                    FROM analytics_events ae
                    WHERE ae.user_id IS NOT NULL
                      AND ae.created_at > NOW() - INTERVAL '30 days'
                      AND ae.event_type = 'swipelive_dwell'
                      AND ae.event_metadata->>'category' IS NOT NULL
                    GROUP BY ae.user_id, ae.event_metadata->>'category'
                ),
                combined AS (
                    SELECT user_id, category, raw_score FROM analytics_scores WHERE raw_score > 0
                    UNION ALL
                    SELECT user_id, category, raw_score FROM like_scores
                    UNION ALL
                    SELECT user_id, category, raw_score FROM fav_scores
                    UNION ALL
                    SELECT user_id, category, raw_score FROM msg_scores
                    UNION ALL
                    SELECT user_id, category, raw_score FROM search_scores WHERE raw_score > 0
                    UNION ALL
                    SELECT user_id, category, raw_score FROM swipelive_scores WHERE raw_score > 0
                ),
                summed AS (
                    SELECT user_id, category, SUM(raw_score) AS total_score
                    FROM combined
                    GROUP BY user_id, category
                ),
                normalized AS (
                    SELECT
                        user_id,
                        category,
                        total_score,
                        total_score / NULLIF(MAX(total_score) OVER (PARTITION BY user_id), 0) AS score
                    FROM summed
                )
                SELECT user_id, category, GREATEST(score, 0) AS score,
                       total_score AS raw
                FROM normalized
                WHERE score IS NOT NULL
            """)
            )

            rows = result.all()
            if not rows:
                logger.info("[Worker] compute_user_interests: sinyal yok, atlanıyor")
                await _agent_ok(ctx, "compute_user_interests_task")
                return

            # Toplu upsert — executemany tek round-trip
            upsert_sql = text("""
                INSERT INTO user_interests (user_id, category, subcategory, score, raw_signals, updated_at)
                VALUES (:uid, :cat, :subcat, :score, :raw, NOW())
                ON CONFLICT ON CONSTRAINT uq_user_interest
                DO UPDATE SET score = EXCLUDED.score,
                              raw_signals = EXCLUDED.raw_signals,
                              updated_at = NOW()
            """)

            updated_users: set[int] = set()
            params = []
            for row in rows:
                params.append(
                    {
                        "uid": row.user_id,
                        "cat": row.category,
                        "subcat": "",
                        "score": float(row.score),
                        "raw": json.dumps({"raw_total": float(row.raw)}),
                    }
                )
                updated_users.add(row.user_id)

            await db.execute(upsert_sql, params)
            await db.commit()

            # Redis cache invalidation — pipeline, SADD ile takip edilen feed key'leri
            redis = await get_redis()
            invalidation_keys = []
            for uid in updated_users:
                invalidation_keys.append(f"interests:{uid}")
                # feed:recent ve foryou listelerini temizle (SCAN'siz)
                invalidation_keys.append(f"feed:foryou:{uid}")
                invalidation_keys.append(f"feed:{uid}:personalized")
            if invalidation_keys:
                await redis.delete(*invalidation_keys)

            logger.info(
                "[Worker] compute_user_interests tamamlandı | kullanıcı=%d | kayıt=%d", len(updated_users), len(rows)
            )
            await _agent_ok(ctx, "compute_user_interests_task")

    except Exception as exc:
        logger.error("[Worker] compute_user_interests başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


# ── Task: Kullanıcı Condition Tercihlerini Hesapla ───────────────────────────


async def compute_user_condition_preferences_task(ctx: dict) -> None:
    """
    Her 15 dakikada çalışır; son 30 günün etkileşim sinyallerinden
    kullanıcı başına condition tercih skorlarını hesaplar ve
    Redis'te condition_pref:{uid} olarak JSON formatında saklar (TTL: 25 dk).

    Sinyal kaynakları (ağırlıklı):
      mesaj gönderdi   × 10
      favoriledi       × 5
      beğendi          × 3
      view/impression  × 1

    Zaman ağırlığı:
      son 7 gün   → 1.0×
      7-14 gün    → 0.7×
      14-30 gün   → 0.4×

    Çıktı: {"new": 0.8, "like_new": 0.6, "used": 0.2, "damaged": 0.0}
    Normalize edilmez — feed algoritması ham skoru okur.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal
        from app.utils.redis_client import get_redis

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text("""
                WITH like_signals AS (
                    SELECT
                        ll.user_id,
                        l.condition,
                        SUM(
                            CASE
                                WHEN ll.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN ll.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * 3.0
                        ) AS score
                    FROM listing_likes ll
                    INNER JOIN listings l ON l.id = ll.listing_id
                    WHERE ll.created_at > NOW() - INTERVAL '30 days'
                      AND l.condition IS NOT NULL
                    GROUP BY ll.user_id, l.condition
                ),
                fav_signals AS (
                    SELECT
                        f.user_id,
                        l.condition,
                        SUM(
                            CASE
                                WHEN f.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN f.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * 5.0
                        ) AS score
                    FROM favorites f
                    INNER JOIN listings l ON l.id = f.listing_id
                    WHERE f.created_at > NOW() - INTERVAL '30 days'
                      AND l.condition IS NOT NULL
                    GROUP BY f.user_id, l.condition
                ),
                msg_signals AS (
                    SELECT
                        dm.sender_id AS user_id,
                        l.condition,
                        SUM(
                            CASE
                                WHEN dm.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN dm.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * 10.0
                        ) AS score
                    FROM direct_messages dm
                    INNER JOIN listings l ON l.id = dm.listing_id
                    WHERE dm.created_at > NOW() - INTERVAL '30 days'
                      AND l.condition IS NOT NULL
                    GROUP BY dm.sender_id, l.condition
                ),
                view_signals AS (
                    SELECT
                        ae.user_id,
                        l.condition,
                        SUM(
                            CASE
                                WHEN ae.created_at > NOW() - INTERVAL '7 days'  THEN 1.0
                                WHEN ae.created_at > NOW() - INTERVAL '14 days' THEN 0.7
                                ELSE 0.4
                            END * CASE
                                WHEN ae.event_type IN ('listing_offer_submit', 'listing_chat_open') THEN 5.0
                                WHEN ae.event_type IN ('listing_favorite', 'listing_share')         THEN 3.0
                                WHEN ae.event_type = 'listing_like'                                 THEN 1.5
                                WHEN ae.event_type = 'detail_dwell'                                 THEN 2.0
                                WHEN ae.event_type = 'listing_view'                                 THEN 1.0
                                WHEN ae.event_type = 'listing_impression'                           THEN 0.3
                                ELSE 0.0
                            END
                        ) AS score
                    FROM analytics_events ae
                    INNER JOIN listings l ON l.id = (ae.event_metadata->>'listing_id')::int
                    WHERE ae.user_id IS NOT NULL
                      AND ae.created_at > NOW() - INTERVAL '30 days'
                      AND ae.event_type IN (
                          'listing_view', 'listing_impression', 'listing_offer_submit',
                          'listing_chat_open', 'listing_favorite', 'listing_share',
                          'listing_like', 'detail_dwell'
                      )
                      AND ae.event_metadata->>'listing_id' IS NOT NULL
                      AND l.condition IS NOT NULL
                    GROUP BY ae.user_id, l.condition
                ),
                combined AS (
                    SELECT user_id, condition, score FROM like_signals
                    UNION ALL
                    SELECT user_id, condition, score FROM fav_signals
                    UNION ALL
                    SELECT user_id, condition, score FROM msg_signals
                    UNION ALL
                    SELECT user_id, condition, score FROM view_signals WHERE score > 0
                )
                SELECT user_id, condition, SUM(score) AS total_score
                FROM combined
                GROUP BY user_id, condition
                HAVING SUM(score) > 0
            """)
            )
            rows = result.all()

        if not rows:
            logger.info("[Worker] compute_user_condition_preferences: sinyal yok, atlanıyor")
            await _agent_ok(ctx, "compute_user_condition_preferences_task")
            return

        # Kullanıcı bazlı dict oluştur
        user_map: dict[int, dict[str, float]] = {}
        for row in rows:
            uid = row.user_id
            cond = row.condition
            score = float(row.total_score)
            if uid not in user_map:
                user_map[uid] = {}
            user_map[uid][cond] = score

        redis = await get_redis()
        pipe = redis.pipeline()
        for uid, scores in user_map.items():
            pipe.set(f"condition_pref:{uid}", json.dumps(scores), ex=21600)  # 6 saat TTL
        await pipe.execute()

        logger.info(
            "[Worker] compute_user_condition_preferences tamamlandı | kullanıcı=%d",
            len(user_map),
        )
        await _agent_ok(ctx, "compute_user_condition_preferences_task")

    except Exception as exc:
        logger.error("[Worker] compute_user_condition_preferences başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)


# ── Task: Trend İlanları Velocity (30 dk) ────────────────────────────────────


async def compute_trending_listings_task(ctx: dict) -> None:
    """
    Her 30 dakikada çalışır.
    Son 2 saatteki etkileşim (like + analytics impression/view) sayısını
    önceki 2 saatle karşılaştırır. Velocity oranı yüksek ilanları
    'trending:listings:velocity' Redis set'ine yazar; TTL: 30 dk.
    """
    try:

        from sqlalchemy import text as sql_text

        from app.database import AsyncSessionLocal
        from app.utils.redis_client import get_redis

        async with AsyncSessionLocal() as db:
            rows = await db.execute(
                sql_text("""
                WITH
                    recent AS (
                        SELECT ui.item_id                                        AS listing_id,
                               COUNT(*)                                           AS cnt
                        FROM user_interactions ui
                        WHERE ui.item_type       = 'listing'
                          AND ui.interaction_type IN ('listing_view', 'listing_like',
                                                      'listing_impression', 'detail_dwell')
                          AND ui.created_at >= NOW() - INTERVAL '2 hours'
                        GROUP BY ui.item_id
                    ),
                    prev AS (
                        SELECT ui.item_id                                        AS listing_id,
                               COUNT(*)                                           AS cnt
                        FROM user_interactions ui
                        WHERE ui.item_type       = 'listing'
                          AND ui.interaction_type IN ('listing_view', 'listing_like',
                                                      'listing_impression', 'detail_dwell')
                          AND ui.created_at >= NOW() - INTERVAL '4 hours'
                          AND ui.created_at <  NOW() - INTERVAL '2 hours'
                        GROUP BY ui.item_id
                    ),
                    like_recent AS (
                        SELECT listing_id, COUNT(*) AS cnt
                        FROM listing_likes
                        WHERE created_at >= NOW() - INTERVAL '2 hours'
                        GROUP BY listing_id
                    ),
                    like_prev AS (
                        SELECT listing_id, COUNT(*) AS cnt
                        FROM listing_likes
                        WHERE created_at >= NOW() - INTERVAL '4 hours'
                          AND created_at < NOW()  - INTERVAL '2 hours'
                        GROUP BY listing_id
                    )
                SELECT r.listing_id
                FROM recent r
                INNER JOIN listings l ON l.id = r.listing_id AND l.status = 'active'
                LEFT JOIN prev p ON p.listing_id = r.listing_id
                LEFT JOIN like_recent lr ON lr.listing_id = r.listing_id
                LEFT JOIN like_prev lp ON lp.listing_id = r.listing_id
                WHERE r.cnt >= 3
                  AND (
                      p.listing_id IS NULL
                      OR (r.cnt + COALESCE(lr.cnt, 0)) > (p.cnt + COALESCE(lp.cnt, 0)) * 2.0
                  )
                ORDER BY (r.cnt + COALESCE(lr.cnt, 0) * 2) DESC
                LIMIT 50
            """)
            )
            trending_ids = [row[0] for row in rows.fetchall()]

        redis = await get_redis()
        pipe = redis.pipeline()
        pipe.delete("trending:listings:velocity")
        if trending_ids:
            pipe.sadd("trending:listings:velocity", *trending_ids)
        pipe.expire("trending:listings:velocity", 21600)  # 6 saat
        await pipe.execute()

        logger.info("[Worker] compute_trending_listings: %d trending ilan bulundu", len(trending_ids))
        await _agent_ok(ctx, "compute_trending_listings_task")
    except Exception as exc:
        logger.warning("[Worker] compute_trending_listings başarısız: %s", exc)


# ── Task: Kullanıcı Tercih Embedding'i Güncelle ──────────────────────────────


async def update_user_preference_embedding(ctx: dict, user_id: int) -> None:
    """
    Belirtilen kullanıcının preference_embedding'ini günceller.

    Sinyal kaynakları (birleşik ağırlıklı ortalama):
      1. PostgreSQL UserInteraction — explicit etkileşimler (tıklama, teklif, satın alma)
         - auction_won × 20, offer × 5, click × 2, diğer × 1
         - duration_seconds ağırlığı (maks 60s kırpılır)
      2. ClickHouse feed_analytics — implicit sinyal (son 7 gün)
         - click → × 3.0
         - impression + dwell > 8000ms → × 1.5
         - impression + dwell > 3000ms → × 0.8
         ClickHouse erişilemezse sadece PostgreSQL sinyali kullanılır.
    """
    try:
        import numpy as np
        from sqlalchemy import select
        from sqlalchemy import update as sa_update

        from app.database import AsyncSessionLocal
        from app.models.analytics import UserInteraction
        from app.models.listing import Listing
        from app.models.user import User

        async with AsyncSessionLocal() as db:
            # ── 1. PostgreSQL explicit sinyaller ─────────────────────────────
            interactions = list(
                await db.scalars(
                    select(UserInteraction)
                    .where(
                        UserInteraction.user_id == user_id,
                        UserInteraction.item_type == "listing",
                    )
                    .order_by(
                        UserInteraction.duration_seconds.desc().nullslast(),
                        UserInteraction.created_at.desc(),
                    )
                    .limit(50)
                )
            )

            # ── 2. Feed implicit sinyaller — PG analytics_events buffer (son 7 gün) ──
            ch_signals: dict[int, float] = {}
            try:
                from sqlalchemy import text as _sql_text

                feed_result = await db.execute(
                    _sql_text("""
                    SELECT
                        event_metadata->>'listing_id' AS listing_id,
                        SUM(
                            CASE
                                WHEN event_type = 'feed_click' THEN 3.0
                                WHEN event_type = 'feed_impression'
                                     AND (event_metadata->>'dwell_time_ms')::int > 8000 THEN 1.5
                                WHEN event_type = 'feed_impression'
                                     AND (event_metadata->>'dwell_time_ms')::int > 3000 THEN 0.8
                                ELSE 0
                            END
                        ) AS signal
                    FROM analytics_events
                    WHERE user_id = :uid
                      AND event_type IN ('feed_impression', 'feed_click', 'feed_skip')
                      AND created_at >= NOW() - INTERVAL '7 days'
                      AND event_metadata->>'listing_id' IS NOT NULL
                    GROUP BY event_metadata->>'listing_id'
                    HAVING SUM(
                        CASE
                            WHEN event_type = 'feed_click' THEN 3.0
                            WHEN event_type = 'feed_impression'
                                 AND (event_metadata->>'dwell_time_ms')::int > 8000 THEN 1.5
                            WHEN event_type = 'feed_impression'
                                 AND (event_metadata->>'dwell_time_ms')::int > 3000 THEN 0.8
                            ELSE 0
                        END
                    ) > 0
                    LIMIT 100
                """),
                    {"uid": user_id},
                )
                for lid_str, signal in feed_result.all():
                    try:
                        ch_signals[int(lid_str)] = float(signal)
                    except (ValueError, TypeError):
                        continue
            except Exception as feed_exc:
                logger.debug("[Worker] feed sinyali PG'den alınamadı, atlanıyor: %s", feed_exc)

            # ── 3. Tüm listing ID'lerini topla ───────────────────────────────
            pg_item_ids = [i.item_id for i in interactions]
            ch_item_ids = list(ch_signals.keys())
            all_item_ids = list(set(pg_item_ids) | set(ch_item_ids))

            if not all_item_ids:
                return

            emb_rows = await db.execute(
                select(Listing.id, Listing.embedding).where(Listing.id.in_(all_item_ids), Listing.embedding.isnot(None))
            )
            emb_map = {r.id: r.embedding for r in emb_rows}

            if not emb_map:
                return

            vecs: list = []
            ws: list = []

            # PostgreSQL sinyalleri
            for inter in interactions:
                emb = emb_map.get(inter.item_id)
                if emb is None:
                    continue
                w = min(float(inter.duration_seconds or 1.0), 60.0)
                if inter.interaction_type == "auction_won":
                    w *= 20.0
                elif inter.interaction_type == "offer":
                    w *= 5.0
                elif inter.interaction_type == "click":
                    w *= 2.0
                vecs.append(np.array(emb, dtype=np.float32))
                ws.append(max(w, 0.1))

            # ClickHouse sinyalleri (PostgreSQL'de olmayan listing'ler)
            pg_ids_set = set(pg_item_ids)
            for lid, signal in ch_signals.items():
                if lid in pg_ids_set:
                    continue  # PostgreSQL'de zaten var, çift sayma
                emb = emb_map.get(lid)
                if emb is None:
                    continue
                vecs.append(np.array(emb, dtype=np.float32))
                ws.append(max(signal, 0.1))

            if not vecs:
                return

            ws_arr = np.array(ws, dtype=np.float32)
            ws_arr /= ws_arr.sum()
            mean_vec = np.average(vecs, axis=0, weights=ws_arr)
            norm = np.linalg.norm(mean_vec)
            if norm > 0:
                mean_vec = mean_vec / norm

            await db.execute(sa_update(User).where(User.id == user_id).values(preference_embedding=mean_vec.tolist()))
            await db.commit()

        logger.info(
            "[Worker] preference_embedding güncellendi | user_id=%d pg_signals=%d ch_signals=%d",
            user_id,
            len(interactions),
            len(ch_signals),
        )

        # For-you feed cache'ini temizle
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        await redis.delete(f"feed:foryou:{user_id}")

    except Exception as exc:
        logger.error(
            "[Worker] update_user_preference_embedding başarısız | user_id=%d | %s",
            user_id,
            str(exc),
            exc_info=True,
        )
        capture_exception(exc)
        raise


# ── Task: İlan Embedding Üretimi ─────────────────────────────────────────────


async def generate_listing_embedding_task(ctx: dict, listing_id: int) -> None:
    """
    Yeni/güncellenen ilan için sentence-transformer ile 384 boyutlu embedding üretir
    ve listings.embedding kolonuna yazar.

    Tetiklenir: ilan oluşturulduğunda veya başlık/açıklama/kategori değiştiğinde.
    Model ilk çağrıda yüklenir, sonraki çağrılarda önbellekten kullanılır.
    """
    try:
        from sqlalchemy import select
        from sqlalchemy import update as sa_update

        from app.database import AsyncSessionLocal
        from app.models.listing import Listing
        from app.services.ml.ml_service import generate_embedding

        async with AsyncSessionLocal() as db:
            listing = await db.scalar(select(Listing).where(Listing.id == listing_id))
            if not listing:
                logger.warning("[Worker] generate_listing_embedding: listing bulunamadı | id=%d", listing_id)
                return

            text = _listing_embed_text(listing)
            embedding = generate_embedding(text)

            await db.execute(sa_update(Listing).where(Listing.id == listing_id).values(embedding=embedding))
            await db.commit()

        logger.info("[Worker] İlan embedding güncellendi | listing_id=%d | dim=%d", listing_id, len(embedding))

    except Exception as exc:
        logger.error(
            "[Worker] generate_listing_embedding başarısız | listing_id=%d | %s", listing_id, str(exc), exc_info=True
        )
        capture_exception(exc)
        raise


# ── Task: Embedding Backfill ─────────────────────────────────────────────────


async def train_kmeans_cold_start_task(ctx: dict) -> None:
    """
    Her Pazar 05:00'da çalışır.
    Aktif ilan embedding'lerinden K-Means (50 cluster) modeli eğitir.
    Yeni kullanıcılara onboarding kategorilerine göre cold-start embedding verir.
    """
    try:
        from app.database import AsyncSessionLocal
        from app.services.ml.kmeans_service import train_kmeans

        async with AsyncSessionLocal() as db:
            n = await train_kmeans(db)

        logger.info("[Worker] train_kmeans_cold_start tamamlandı | ilan=%d", n)
        await _agent_ok(ctx, "train_kmeans_cold_start_task")
        await _sync_models_to_target()
    except Exception as exc:
        logger.error("[Worker] train_kmeans_cold_start başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


async def train_bpr_task(ctx: dict) -> None:
    """
    Her Cumartesi 03:00'da çalışır.
    Son 120 günlük etkileşim verisinden BPR collaborative filtering modeli eğitir.
    Eğitim bitti → tüm aktif kullanıcıların top-20 önerisi Redis'e yazılır (TTL 7 gün).
    """
    try:
        from app.database import AsyncSessionLocal
        from app.services.ml.bpr_service import train_bpr

        async with AsyncSessionLocal() as db:
            cached = await train_bpr(db)

        logger.info("[Worker] train_bpr tamamlandı | önbelleklenen_kullanıcı=%d", cached)
        await _agent_ok(ctx, "train_bpr_task")
        await _sync_models_to_target()
    except Exception as exc:
        logger.error("[Worker] train_bpr başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


async def train_item2vec_task(ctx: dict) -> None:
    """
    Her Pazar 04:00'da çalışır.
    Son 90 günlük kullanıcı oturumlarından Item2Vec modeli eğitir.
    Eğitim bitti → top-20 benzerlik Redis'e yazılır (TTL 7 gün).
    """
    try:
        from app.database import AsyncSessionLocal
        from app.services.ml.item2vec_service import train_item2vec

        async with AsyncSessionLocal() as db:
            n = await train_item2vec(db)

        logger.info("[Worker] train_item2vec tamamlandı | oturum=%d", n)
        await _agent_ok(ctx, "train_item2vec_task")
    except Exception as exc:
        logger.error("[Worker] train_item2vec başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


async def compute_listing_quality_score_task(ctx: dict, listing_id: int) -> None:
    """
    İlan oluşturulduğunda/güncellendiğinde anında rule-based quality_score atar.
    ML modeli varsa onu kullanır; yoksa kural tabanlı skora döner (~1ms).
    """
    try:
        from sqlalchemy import select
        from sqlalchemy import update as sa_update

        from app.database import AsyncSessionLocal
        from app.models.listing import Listing
        from app.services.ml.quality_service import predict_quality

        async with AsyncSessionLocal() as db:
            listing = await db.scalar(select(Listing).where(Listing.id == listing_id))
            if not listing:
                return
            score = predict_quality(listing)
            await db.execute(sa_update(Listing).where(Listing.id == listing_id).values(quality_score=score))
            await db.commit()
        logger.info("[Worker] quality_score güncellendi | listing_id=%d score=%.4f", listing_id, score)
    except Exception as exc:
        logger.error("[Worker] compute_listing_quality_score başarısız | id=%d | %s", listing_id, exc, exc_info=True)
        capture_exception(exc)
        raise


async def backfill_listing_quality_scores_task(ctx: dict) -> None:
    """
    Her saat çalışır; quality_score'u NULL olan aktif ilanlar için rule-based skor üretir.
    Batch 50 ilan — ML modeli yokken başlangıç doldurması için.
    """
    try:
        from sqlalchemy import select
        from sqlalchemy import update as sa_update

        from app.database import AsyncSessionLocal
        from app.models.listing import Listing
        from app.services.ml.quality_service import predict_quality

        async with AsyncSessionLocal() as db:
            rows = (
                await db.scalars(
                    select(Listing)
                    .where(Listing.quality_score.is_(None), Listing.status != "deleted")
                    .order_by(Listing.id)
                    .limit(50)
                )
            ).all()

            if not rows:
                await _agent_ok(ctx, "backfill_listing_quality_scores_task")
                return

            count = 0
            for listing in rows:
                try:
                    score = predict_quality(listing)
                    await db.execute(sa_update(Listing).where(Listing.id == listing.id).values(quality_score=score))
                    count += 1
                except Exception as e:
                    logger.warning("[Worker] backfill_quality_score: id=%d hata: %s", listing.id, e)

            await db.commit()
            if count:
                logger.info("[Worker] backfill_listing_quality_scores: %d ilan skorlandı", count)
        await _agent_ok(ctx, "backfill_listing_quality_scores_task")

    except Exception as exc:
        logger.error("[Worker] backfill_listing_quality_scores başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)


async def train_listing_quality_model_task(ctx: dict) -> None:
    """
    Her Pazar 02:30'da çalışır.
    Son 3+ günlük engagement verisiyle GradientBoostingRegressor eğitir.
    Eğitim tamamlanınca tüm aktif ilanları yeni modelle yeniden skorlar (batch 200).
    """
    try:
        from sqlalchemy import select
        from sqlalchemy import update as sa_update

        from app.database import AsyncSessionLocal
        from app.models.listing import Listing
        from app.services.ml.quality_service import predict_quality, train_quality_model

        async with AsyncSessionLocal() as db:
            n = await train_quality_model(db)

        if n < 50:
            logger.warning("[Worker] train_listing_quality_model: yetersiz veri (%d), yeniden skorlama atlandı", n)
            await _agent_ok(ctx, "train_listing_quality_model_task")
            return

        # Tüm aktif ilanları yeni modelle yeniden skorla (200'er batch)
        async with AsyncSessionLocal() as db:
            offset = 0
            total = 0
            while True:
                rows = (
                    await db.scalars(
                        select(Listing)
                        .where(Listing.status != "deleted")
                        .order_by(Listing.id)
                        .limit(200)
                        .offset(offset)
                    )
                ).all()
                if not rows:
                    break
                for listing in rows:
                    try:
                        score = predict_quality(listing)
                        await db.execute(sa_update(Listing).where(Listing.id == listing.id).values(quality_score=score))
                        total += 1
                    except Exception:
                        pass
                await db.commit()
                offset += 200
                if len(rows) < 200:
                    break

        logger.info(
            "[Worker] train_listing_quality_model tamamlandı | eğitim=%d yeniden_skorlanan=%d",
            n,
            total,
        )
        await _agent_ok(ctx, "train_listing_quality_model_task")
    except Exception as exc:
        logger.error("[Worker] train_listing_quality_model başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


async def reembed_condition_listings_task(ctx: dict) -> None:
    """
    Tek seferlik görev: condition set edilmiş ama embedding'i eski (condition'sız)
    olan aktif ilanları yeniden embed eder.
    Batch 30, her çalışmada bir sonraki sayfaya geçer (Redis cursor ile).
    """
    try:
        from sqlalchemy import select
        from sqlalchemy import update as sa_update

        from app.database import AsyncSessionLocal
        from app.models.listing import Listing
        from app.services.ml.ml_service import generate_embedding
        from app.utils.redis_client import get_redis

        CURSOR_KEY = "reembed_condition:last_id"
        BATCH = 30

        redis = await get_redis()
        last_id_raw = await redis.get(CURSOR_KEY)
        last_id = int(last_id_raw) if last_id_raw else 0

        async with AsyncSessionLocal() as db:
            rows = (
                await db.scalars(
                    select(Listing)
                    .where(
                        Listing.condition.isnot(None),
                        Listing.status != "deleted",
                        Listing.id > last_id,
                    )
                    .order_by(Listing.id)
                    .limit(BATCH)
                )
            ).all()

            if not rows:
                await redis.delete(CURSOR_KEY)
                logger.info("[Worker] reembed_condition_listings: tamamlandı, cursor sıfırlandı")
                return

            count = 0
            for listing in rows:
                text = _listing_embed_text(listing)
                if not text:
                    continue
                try:
                    emb = generate_embedding(text)
                    await db.execute(sa_update(Listing).where(Listing.id == listing.id).values(embedding=emb))
                    count += 1
                except Exception as e:
                    logger.warning("[Worker] reembed_condition: id=%d hata: %s", listing.id, e)

            await db.commit()
            await redis.set(CURSOR_KEY, rows[-1].id, ex=7 * 24 * 3600)
            logger.info(
                "[Worker] reembed_condition_listings: %d ilan yeniden embed edildi | son_id=%d", count, rows[-1].id
            )

    except Exception as exc:
        logger.error("[Worker] reembed_condition_listings başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)


async def backfill_listing_embeddings_task(ctx: dict) -> None:
    """
    Her 30 dakikada çalışır; embedding'i NULL olan aktif ilanlar için
    sentence-transformer embedding üretir ve kaydeder.
    Batch 100 ilan — saatte 200 ilan, büyük deployment'larda 3 saat içinde tamamlanır.
    """
    try:
        from sqlalchemy import select
        from sqlalchemy import update as sa_update

        from app.database import AsyncSessionLocal
        from app.models.listing import Listing
        from app.services.ml.ml_service import generate_embedding

        async with AsyncSessionLocal() as db:
            rows = (
                await db.scalars(
                    select(Listing)
                    .where(Listing.embedding.is_(None), Listing.status != "deleted")
                    .order_by(Listing.id)
                    .limit(100)
                )
            ).all()

            if not rows:
                await _agent_ok(ctx, "backfill_listing_embeddings_task")
                return

            count = 0
            for listing in rows:
                text = _listing_embed_text(listing)
                if not text:
                    continue
                try:
                    emb = generate_embedding(text)
                    await db.execute(sa_update(Listing).where(Listing.id == listing.id).values(embedding=emb))
                    count += 1
                except Exception as e:
                    logger.warning("[Worker] backfill_listing_embeddings: id=%d hata: %s", listing.id, e)

            await db.commit()
            if count:
                logger.info("[Worker] backfill_listing_embeddings: %d ilan embedding üretildi", count)
        await _agent_ok(ctx, "backfill_listing_embeddings_task")

    except Exception as exc:
        logger.error("[Worker] backfill_listing_embeddings başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)


# ── Task: Eski İmpressionları Temizle ────────────────────────────────────────


async def cleanup_old_impressions_task(ctx: dict) -> None:
    """
    Her gün 05:00'da çalışır; 30 günden eski listing_impressions kayıtlarını 5.000'lik
    batch'ler halinde siler. VACUUM autovacuum daemon'ına bırakılır.
    """
    try:
        from sqlalchemy import text

        from app.database import AsyncSessionLocal

        total = 0
        async with AsyncSessionLocal() as db:
            while True:
                result = await db.execute(
                    text("""
                    DELETE FROM listing_impressions
                    WHERE (user_id, listing_id) IN (
                        SELECT user_id, listing_id FROM listing_impressions
                        WHERE seen_at < NOW() - INTERVAL '30 days'
                        LIMIT 5000
                    )
                """)
                )
                await db.commit()
                total += result.rowcount
                if result.rowcount == 0:
                    break
        logger.info("[Worker] Impression cleanup tamamlandı | silinen=%d", total)
        await _agent_ok(ctx, "cleanup_old_impressions_task")
    except Exception as exc:
        logger.error("[Worker] Impression cleanup başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)
        raise


async def cleanup_stale_streams_task(ctx: dict) -> None:
    """Her 2 dk: LiveKit'te odası kapanmış ama DB'de is_live=True olan hayalet yayınları kapat."""
    try:
        from datetime import datetime, timedelta

        import aiohttp
        from livekit.api.room_service import ListParticipantsRequest, RoomService
        from sqlalchemy import or_, select

        from app.config import settings
        from app.database import AsyncSessionLocal
        from app.models.stream import LiveStream, StreamStatus

        # Ağ dalgalanması sırasında LiveKit 0 katılımcı anlık gösterebilir; 7 dk grace ver.
        cutoff = datetime.now(UTC) - timedelta(minutes=7)

        async with AsyncSessionLocal() as db:
            # is_live=True normal durum; status='live' AND is_live=False webhook eksikliği nedeniyle oluşabilir
            streams = (
                (
                    await db.execute(
                        select(LiveStream).where(
                            LiveStream.started_at <= cutoff,
                            or_(
                                LiveStream.is_live,
                                LiveStream.status == StreamStatus.LIVE,
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )

            if not streams:
                await _agent_ok(ctx, "cleanup_stale_streams_task")
                return

            try:
                from app.services.livekit_service import lk_list_all_rooms_with_participants as _lk_rooms_p

                active_rooms = await _lk_rooms_p()
            except Exception as lk_exc:
                logger.warning("[Worker] Stale stream cleanup: LiveKit API erişilemedi | %s", lk_exc)
                return

            import time as _time

            from app.use_cases.streams.commands.force_close_stream import force_close_stream as _close_stream
            from app.utils.redis_client import get_redis as _get_redis

            _redis = await _get_redis()

            for stream in streams:
                num_participants = active_rooms.get(stream.room_name)
                # Oda yok VEYA boş → kapat
                if num_participants is None or num_participants == 0:
                    # Host yakın zamanda yeniden bağlandıysa (ağ dalgalanması) kapatma
                    try:
                        reconnect_raw = await _redis.get(f"live:host_reconnect:{stream.id}")
                        if reconnect_raw and (_time.time() - float(reconnect_raw)) < 300:
                            logger.info(
                                "[Worker] Stale check: host yakın zamanda bağlandı, kapatma iptal | stream_id=%s",
                                stream.id,
                            )
                            continue
                    except Exception:
                        pass
                    should_close = True
                else:
                    # Oda var ve katılımcı var — host hâlâ orada mı?
                    should_close = False
                    try:
                        node = await orchestrator.allocate_node(ServiceType.MEDIA)
                        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as _sess:
                            svc = RoomService(
                                _sess,
                                node["livekit_url"],
                                settings.livekit_api_key,
                                settings.livekit_api_secret,
                            )
                            part_res = await svc.list_participants(ListParticipantsRequest(room=stream.room_name))
                        host_identity = str(stream.host_id)
                        host_present = any(p.identity == host_identity for p in part_res.participants)
                        should_close = not host_present
                    except Exception as _pe:
                        logger.warning("[Worker] Host presence check failed for room=%s: %s", stream.room_name, _pe)
                        should_close = False  # API hatasında güvenli taraf: kapatma

                if should_close:
                    elapsed = int(
                        (datetime.now(UTC) - stream.started_at.replace(tzinfo=UTC)).total_seconds() // 60
                        if stream.started_at.tzinfo is None
                        else (datetime.now(UTC) - stream.started_at).total_seconds() // 60
                    )
                    logger.warning(
                        "[Worker] Hayalet yayın kapatılıyor | stream_id=%s room=%s participants=%s elapsed=%d dk",
                        stream.id,
                        stream.room_name,
                        num_participants,
                        elapsed,
                    )
                    await _close_stream(db, stream.room_name)

        await _agent_ok(ctx, "cleanup_stale_streams_task")
    except Exception as exc:
        logger.error("[Worker] cleanup_stale_streams başarısız | %s", str(exc), exc_info=True)
        capture_exception(exc)


async def auto_close_stream_if_host_absent_task(
    ctx: dict,
    stream_id: int,
    room_name: str,
    disconnected_at: float,
) -> None:
    """
    Host ayrıldıktan sonra grace period dolduktan çalışır (ARQ defer).
    Host bu sürede geri dönmüşse iptal eder, dönmemişse yayını ve açık artırmayı kapatır.
    Restart-safe: ARQ job Redis'te saklandığı için VPS yeniden başlasa bile çalışır.
    """
    try:
        from app.database import AsyncSessionLocal
        from app.use_cases.streams.commands.force_close_stream import force_close_stream
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        reconnect_raw = await redis.get(f"live:host_reconnect:{stream_id}")
        if reconnect_raw and float(reconnect_raw) > disconnected_at:
            logger.info(
                "[Worker] Host grace period içinde geri döndü — kapatma iptal | stream_id=%s",
                stream_id,
            )
            return

        async with AsyncSessionLocal() as db:
            from sqlalchemy import select

            from app.models.stream import LiveStream

            result = await db.execute(
                select(LiveStream).where(
                    LiveStream.id == stream_id,
                    LiveStream.is_live,
                )
            )
            if not result.scalar_one_or_none():
                return  # Yayın zaten kapatılmış
            logger.warning(
                "[Worker] Host görüntü göndermedi — yayın otomatik kapatılıyor | stream_id=%s",
                stream_id,
            )
            await force_close_stream(db, room_name)

    except Exception as exc:
        logger.error(
            "[Worker] auto_close_stream_if_host_absent hatası | stream_id=%s | %s",
            stream_id,
            exc,
            exc_info=True,
        )
        capture_exception(exc)
        raise


async def auto_close_if_host_still_bg_task(
    ctx: dict,
    stream_id: int,
    bg_started_at: float,
) -> None:
    """
    Host arka plana geçtikten 2 dk sonra çalışır.
    Redis'te live:host_bg_at:{stream_id} anahtarı hâlâ varsa ve bg_started_at eşleşiyorsa
    yayını kapatır. Host ön plana dönmüşse endpoint bu anahtarı silmiş olur → iptal eder.
    """
    try:
        from app.database import AsyncSessionLocal
        from app.use_cases.streams.commands.force_close_stream import force_close_stream
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        stored_raw = await redis.get(f"live:host_bg_at:{stream_id}")
        if not stored_raw:
            logger.info(
                "[Worker] Host arka plandan döndü — otomatik kapatma iptal | stream_id=%s",
                stream_id,
            )
            return

        # Aynı arka-plan oturumu mu?  (host tekrar giripse farklı timestamp olur)
        if abs(float(stored_raw) - bg_started_at) > 5:
            logger.info(
                "[Worker] Farklı arka-plan oturumu — kapatma iptal | stream_id=%s", stream_id
            )
            return

        async with AsyncSessionLocal() as db:
            from sqlalchemy import select

            from app.models.stream import LiveStream

            result = await db.execute(
                select(LiveStream).where(LiveStream.id == stream_id, LiveStream.is_live)
            )
            stream = result.scalar_one_or_none()
            if not stream:
                return

            logger.warning(
                "[Worker] Host 2 dk arka planda kaldı — yayın otomatik kapatılıyor | stream_id=%s",
                stream_id,
            )
            await force_close_stream(db, stream.room_name)
            await redis.delete(f"live:host_bg_at:{stream_id}")

    except Exception as exc:
        logger.error(
            "[Worker] auto_close_if_host_still_bg hatası | stream_id=%s | %s",
            stream_id,
            exc,
            exc_info=True,
        )
        capture_exception(exc)
        raise


async def invite_timeout_task(ctx: dict, call_id: int, invitee_id: int, participant_id: int) -> None:
    """
    30 saniye sonra hâlâ 'invited' durumundaysa participant'ı 'timeout' yapar
    ve daveti başlatana WS call_participant_timeout mesajı gönderir.
    """
    try:
        from datetime import datetime

        from sqlalchemy import select

        from app.constants import ws_types
        from app.database import AsyncSessionLocal
        from app.models.call import CallParticipant
        from app.models.user import User
        from app.services.call_ws import send_to_user
        from app.utils.call_redis import release_invite_lock

        logger.info(
            "[CALL_GROUP][TIMEOUT] invite_timeout_task ENTER | call_id=%d invitee=%d cp_id=%d",
            call_id,
            invitee_id,
            participant_id,
        )

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(CallParticipant).where(
                    CallParticipant.id == participant_id,
                    CallParticipant.status == "invited",
                )
            )
            cp = result.scalar_one_or_none()

            if not cp:
                logger.info(
                    "[CALL_GROUP][TIMEOUT] invite_timeout_task SKIPPED | cp_id=%d (already resolved)",
                    participant_id,
                )
                return

            invited_by = cp.invited_by
            cp.status = "timeout"
            cp.left_at = datetime.now(UTC)
            await db.commit()

            await release_invite_lock(call_id, invitee_id)

            invitee = await db.get(User, invitee_id)
            username = invitee.username if invitee else str(invitee_id)

            if invited_by:
                await send_to_user(
                    invited_by,
                    {
                        "type": ws_types.CALL_PARTICIPANT_TIMEOUT,
                        "call_id": call_id,
                        "user_id": invitee_id,
                        "username": username,
                    },
                )

            logger.info(
                "[CALL_GROUP][TIMEOUT] invite_timeout_task DONE | call_id=%d invitee=%d invited_by=%s",
                call_id,
                invitee_id,
                invited_by,
            )

    except Exception as exc:
        logger.error(
            "[CALL_GROUP][TIMEOUT] invite_timeout_task ERROR | call_id=%d invitee=%d | %s",
            call_id,
            invitee_id,
            exc,
            exc_info=True,
        )
        capture_exception(exc)
        raise


async def delayed_call_timeout_task(ctx: dict, call_id: int, caller_id: int, callee_id: int) -> None:
    """
    POST /start ile başlayan ancak 35-40sn içinde 'accept', 'reject', 'end'
    olmayan aramaları (calling) timeout edip missed'e çeker.
    Localized bildirim gönderir.
    """
    try:
        from datetime import datetime

        from sqlalchemy import select

        from app.core.ws_manager import ws_manager
        from app.database import AsyncSessionLocal
        from app.models.call import Call
        from app.models.notification import Notification
        from app.models.user import User
        from app.services.firebase_service import send_push
        from app.utils.i18n import _get_t, get_locale

        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Call).where(Call.id == call_id))
            call = result.scalar_one_or_none()

            if not call or call.status != "calling":
                logger.info(
                    "[CALL_PROCESS][END] delayed_call_timeout_task SKIPPED | call_id=%d status=%s (already resolved)",
                    call_id,
                    call.status if call else "NOT_FOUND",
                )
                return  # Zaten kabul edilmiş veya sonlanmış

            room_name = call.room_name
            room_lk_url = call.livekit_url
            logger.info(
                "[CALL_PROCESS][END] delayed_call_timeout_task FIRING | call_id=%d caller_id=%d callee_id=%d room=%s",
                call_id,
                caller_id,
                callee_id,
                room_name,
            )
            call.status = "missed"
            call.ended_at = datetime.now(UTC)

            # Kullanıcıları getir
            caller = await db.get(User, caller_id)
            callee = await db.get(User, callee_id)

            # Başlık/gövde varsayılanlarla başlat — caller/callee None ise NameError olmaz
            title: str = "Cevapsız Arama"
            body: str = "Size ulaşmaya çalıştı."

            if caller and callee:
                locale = get_locale(callee)
                t = _get_t(locale)

                title_raw = t.get("notifCallMissed", "")
                body_raw = t.get("notifCallMissedBody", "")

                try:
                    title = title_raw.format_map({"username": caller.username})
                    body = body_raw.format_map({"username": caller.username})
                except (KeyError, ValueError):
                    title = title_raw
                    body = body_raw

                # DB'ye bildirim kaydet
                n = Notification(user_id=callee.id, type="call_missed", title=title, body=body, related_id=caller.id)
                db.add(n)

            await db.commit()

            try:
                from app.utils.call_redis import clear_call_redis as _clear_redis

                await _clear_redis(call_id)
            except Exception as _re:
                logger.warning(
                    "[CALL_PROCESS][ARQ] delayed_call_timeout_task: clear_call_redis FAILED | call_id=%d %s",
                    call_id,
                    _re,
                )

            try:
                from app.services.call_presence import clear_presence as _clear_presence

                await _clear_presence(caller_id)
                await _clear_presence(callee_id)
            except Exception as _pe:
                logger.warning(
                    "[CALL_PROCESS][ARQ] delayed_call_timeout_task: clear_presence FAILED | call_id=%d %s", call_id, _pe
                )

            # İki tarafa da missed event'i at
            await ws_manager.publish("dm_broadcast", f"dm:{caller_id}", {"type": "call_missed", "call_id": call_id})
            await ws_manager.publish("dm_broadcast", f"dm:{callee_id}", {"type": "call_missed", "call_id": call_id})
            logger.info(
                "[CALL_PROCESS][ARQ] delayed_call_timeout_task: WS call_missed sent | caller=%d callee=%d call_id=%d",
                caller_id,
                callee_id,
                call_id,
            )

            # Push bildirimi — title/body her zaman tanımlı, güvenli
            if caller and callee and callee.fcm_token:
                await send_push(
                    token=callee.fcm_token,
                    title=title,
                    body=body,
                    notif_type="call_missed",
                    extra_data={
                        "caller_username": caller.username,
                        "related_id": str(caller.id),
                        "call_id": str(call_id),
                    },
                )

            # LK oda sil — timeout-missed çağrılar cleanup_ghost_calls'a düşmez
            # (o task status=calling/active arar; biz zaten missed'e çektik).
            # Room silinmezse LK'da ghost oda birikir.
            logger.info(
                "[CALL_PROCESS][END] delayed_call_timeout_task: deleting LK room | room=%s call_id=%d",
                room_name,
                call_id,
            )
            from app.services.livekit_service import lk_broadcast_delete as _lk_del

            await _lk_del(room_name, livekit_url=room_lk_url)

            logger.info(
                "[CALL_PROCESS][END] delayed_call_timeout_task DONE | call_id=%d status=missed room=%s",
                call_id,
                room_name,
            )

    except Exception as exc:
        logger.error(
            "[CALL_PROCESS][END] delayed_call_timeout_task ERROR | call_id=%s err=%s",
            call_id, exc, exc_info=True,
        )
        from sentry_sdk import capture_exception

        capture_exception(exc)
        raise


async def cleanup_ghost_calls_task(ctx: dict) -> None:
    """
    Cron Job (Her 15dk): Çok eski olan calling ve active çağrıları bulup temizler.
    Sunucu kapanıp açıldığında vs kaybolan calling ve active call'ları toparlar.
    """
    logger.info("[CALL_PROCESS][END] cleanup_ghost_calls_task START")
    try:
        from datetime import datetime, timedelta

        from sqlalchemy import or_, select

        from app.core.ws_manager import ws_manager
        from app.database import AsyncSessionLocal
        from app.models.call import Call

        now = datetime.now(UTC)
        calling_threshold = now - timedelta(minutes=5)
        active_threshold = now - timedelta(hours=1)

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(Call).where(
                    or_(
                        (Call.status == "calling") & (Call.started_at < calling_threshold),
                        (Call.status == "active") & (Call.started_at < active_threshold),
                    )
                )
            )
            ghost_calls = result.scalars().all()

            if not ghost_calls:
                logger.info("[CALL_PROCESS][END] cleanup_ghost_calls_task: no ghost calls found")
                await _agent_ok(ctx, "cleanup_ghost_calls_task")
                return
            logger.info("[CALL_PROCESS][END] cleanup_ghost_calls_task: found %d ghost call(s)", len(ghost_calls))

            # Tüm LK node'larından oda listesi — HATA DURUMUNDA active aramalara dokunma
            # lk_rooms = None → en az bir node'a erişilemedi (güvenli taraf: dokunma)
            # lk_rooms = set() → tüm node'lar başarılı ama hiç oda yok
            lk_rooms: set[str] | None = None
            try:
                from app.services.livekit_service import lk_list_all_rooms as _lk_list

                lk_rooms = await _lk_list()
            except Exception as e:
                logger.error("LiveKit lk_list_all_rooms failed in cleanup_ghost_calls_task: %s", e)
                # lk_rooms = None kalır → aktif aramalara dokunulmaz

            rooms_to_delete = []

            from app.services.call_presence import clear_presence as _clear_presence_ghost

            for call in ghost_calls:
                if call.status == "calling":
                    logger.warning("Ghost call cleaned up: %d changed from calling to missed", call.id)
                    call.status = "missed"
                    call.ended_at = now  # FIX: ended_at eksikti
                    rooms_to_delete.append(call.room_name)
                    try:
                        await _clear_presence_ghost(call.caller_id)
                        await _clear_presence_ghost(call.callee_id)
                    except Exception as _gpe:
                        logger.warning("[CALL_PROCESS][GHOST] clear_presence FAILED call_id=%d %s", call.id, _gpe)
                    # FIX: WS bildirimi — kullanıcılar ekranda takılı kalmasın
                    try:
                        await ws_manager.publish(
                            "dm_broadcast", f"dm:{call.caller_id}", {"type": "call_missed", "call_id": call.id}
                        )
                        await ws_manager.publish(
                            "dm_broadcast", f"dm:{call.callee_id}", {"type": "call_missed", "call_id": call.id}
                        )
                        logger.info(
                            "[CALL_PROCESS][GHOST] WS call_missed sent | caller=%d callee=%d call_id=%d",
                            call.caller_id,
                            call.callee_id,
                            call.id,
                        )
                    except Exception as ws_err:
                        logger.warning("Ghost call WS notify failed for %d: %s", call.id, ws_err)

                elif call.status == "active":
                    # FIX: lk_rooms None ise (API hatası) aktif aramalara dokunma
                    if lk_rooms is None:
                        logger.warning("Ghost call check skipped for %d: LiveKit API unavailable", call.id)
                        continue
                    if call.room_name not in lk_rooms:
                        logger.warning("Ghost call cleaned up: %d changed from active to ended (no room)", call.id)
                        call.status = "ended"
                        call.ended_at = now
                        rooms_to_delete.append(call.room_name)
                        try:
                            await _clear_presence_ghost(call.caller_id)
                            await _clear_presence_ghost(call.callee_id)
                        except Exception as _gpe:
                            logger.warning("[CALL_PROCESS][GHOST] clear_presence FAILED call_id=%d %s", call.id, _gpe)
                        # FIX: WS bildirimi
                        try:
                            await ws_manager.publish(
                                "dm_broadcast", f"dm:{call.caller_id}", {"type": "call_ended", "call_id": call.id}
                            )
                            await ws_manager.publish(
                                "dm_broadcast", f"dm:{call.callee_id}", {"type": "call_ended", "call_id": call.id}
                            )
                            logger.info(
                                "[CALL_PROCESS][GHOST] WS call_ended sent | caller=%d callee=%d call_id=%d",
                                call.caller_id,
                                call.callee_id,
                                call.id,
                            )
                        except Exception as ws_err:
                            logger.warning("Ghost call WS notify failed for %d: %s", call.id, ws_err)

            await db.commit()

            # Ghost call room'larını tüm LK node'larından sil
            from app.services.livekit_service import lk_broadcast_delete as _lk_del_ghost

            for room_name in rooms_to_delete:
                await _lk_del_ghost(room_name)

        logger.info("[CALL_PROCESS][END] cleanup_ghost_calls_task DONE")
        await _agent_ok(ctx, "cleanup_ghost_calls_task")
    except Exception as exc:
        logger.error("[CALL_PROCESS][END] cleanup_ghost_calls_task ERROR | %s", exc, exc_info=True)
        from sentry_sdk import capture_exception

        capture_exception(exc)
        raise


# apns_feedback_cleanup_task silindi.
# Apple legacy binary APNs Feedback Service (feedback.push.apple.com:2196) Kasım 2020'de kapatıldı.
# Geçersiz VoIP token temizliği artık send_voip_push() → (success, bad_token) dönüşü üzerinden
# anlık olarak calls.py/_try_voip() içinde yapılıyor (Unregistered / BadDeviceToken / ExpiredToken).


async def delayed_close_stream_task(ctx: dict, room_name: str) -> None:
    """
    room_finished webhook'tan 60sn sonra oda hâlâ aktifse yayını kapatır (ARQ defer).
    Restart-safe: ARQ job Redis'te saklandığı için VPS yeniden başlasa bile çalışır.
    """
    try:
        from sqlalchemy import select

        from app.database import AsyncSessionLocal
        from app.models.stream import LiveStream
        from app.use_cases.streams.commands.force_close_stream import force_close_stream

        # 1. DB-first: yetkili kayıt yoksa zaten kapatılmış
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(LiveStream).where(
                        LiveStream.room_name == room_name,
                        LiveStream.is_live,
                    )
                )
                stream = result.scalar_one_or_none()
        except Exception as exc:
            logger.warning("[Worker] DB sorgusu başarısız, kapatma iptal | room=%s | %s", room_name, exc)
            return

        if stream is None:
            logger.debug("[Worker] DB'de aktif kayıt yok | room=%s", room_name)
            return

        auth_url = stream.livekit_url or (settings.edge_livekit_urls[0] if settings.edge_livekit_urls else "")
        if not auth_url:
            logger.warning("[Worker] Yetkili node URL yok, kapatma iptal | room=%s", room_name)
            return

        # 2. Yalnızca yetkili node'a hedefli sorgu — Redis/edge:metrics bağımlılığı yok
        try:
            import aiohttp
            from livekit.api.room_service import ListRoomsRequest as _LRR
            from livekit.api.room_service import RoomService

            _timeout = aiohttp.ClientTimeout(total=5.0)
            async with aiohttp.ClientSession(timeout=_timeout) as session:
                svc = RoomService(session, auth_url, settings.livekit_api_key, settings.livekit_api_secret)
                res = await svc.list_rooms(_LRR(names=[room_name]))
                if any(r.name == room_name for r in res.rooms):
                    logger.info(
                        "[Worker] LiveKit odası hâlâ aktif, kapatma iptal | room=%s url=%s", room_name, auth_url
                    )
                    return
        except Exception as exc:
            # Fail-safe: yetkili node'a erişilemedi → aktif yayını kapatma
            logger.warning(
                "[Worker] Yetkili node erişilemedi, fail-safe → kapatma iptal | room=%s | %s", room_name, exc
            )
            return

        # 3. Yetkili node'da oda yok → kapat
        async with AsyncSessionLocal() as db:
            await force_close_stream(db, room_name)

    except Exception as exc:
        logger.error(
            "[Worker] delayed_close_stream_task hatası | room=%s | %s",
            room_name,
            exc,
            exc_info=True,
        )
        capture_exception(exc)
        raise


async def send_smart_auction_alerts(ctx: dict, stream_id: int) -> None:
    """
    Yeni yayın başladığında ilgili kitlenin FCM tokenlarına akıllı bildirim gönderir.

    Algoritma:
      1. Stream + aktif auction + listing (embedding, start_price) çek
      2. listing.embedding varsa →
            preference_embedding <=> listing_vec < 0.4 (cosine distance)
            AND (max_budget IS NULL OR max_budget * 1.2 >= start_price)
      3. Embedding yoksa → user_interests kategori eşleşmesi (fallback)
      4. Max 200 kullanıcı, 10'luk batch'ler hâlinde, host hariç
      5. pref_key="stream_started" kontrolü push_notification içinde yapılır
    """
    import asyncio as _asyncio

    from sqlalchemy import text as sa_text

    from app.database import AsyncSessionLocal
    from app.models.auction import Auction
    from app.models.listing import Listing
    from app.models.stream import LiveStream
    from app.services.notification_service import push_notification

    COSINE_THRESHOLD = 0.40
    MAX_USERS = 200
    BATCH_SIZE = 10

    try:
        async with AsyncSessionLocal() as db:
            # ── 1. Yayını getir ───────────────────────────────────────────────
            from sqlalchemy import select

            stream = await db.scalar(select(LiveStream).where(LiveStream.id == stream_id))
            if stream is None:
                logger.warning("[SmartAlert] stream_id=%s bulunamadı, atlanıyor.", stream_id)
                return

            host_id = stream.host_id
            stream_title = stream.title
            stream_category = stream.category
            thumbnail = stream.thumbnail_url

            # ── 2. Aktif auction + listing çek (opsiyonel) ───────────────────
            auction = await db.scalar(
                select(Auction)
                .where(
                    Auction.stream_id == stream_id,
                    Auction.status == "active",
                )
                .order_by(Auction.id.desc())
            )

            listing_embedding: list | None = None
            start_price: float | None = None
            listing_title: str | None = None

            if auction:
                start_price = auction.start_price
                if auction.listing_id:
                    listing = await db.scalar(select(Listing).where(Listing.id == auction.listing_id))
                    if listing:
                        listing_embedding = listing.embedding
                        listing_title = listing.title

            # ── 3. Kullanıcıları çek ─────────────────────────────────────────
            budget_clause = (
                "AND (u.max_budget IS NULL OR u.max_budget * 1.2 >= :start_price)" if start_price is not None else ""
            )
            params: dict = {"host_id": host_id, "lim": MAX_USERS}

            if listing_embedding is not None:
                # pgvector cosine distance — embedding'e yakın kullanıcılar
                vec_str = "[" + ",".join(f"{x:.8f}" for x in listing_embedding) + "]"
                params["vec"] = vec_str
                params["threshold"] = COSINE_THRESHOLD
                if start_price is not None:
                    params["start_price"] = start_price
                rows = await db.execute(
                    sa_text(f"""
                    SELECT u.id, u.fcm_token, u.notification_prefs, u.username
                    FROM users u
                    WHERE u.status = 'active'
                      AND u.fcm_token IS NOT NULL
                      AND u.preference_embedding IS NOT NULL
                      AND u.id != :host_id
                      AND NOT EXISTS (
                          SELECT 1 FROM follows f 
                          WHERE f.follower_id = u.id AND f.followed_id = :host_id
                      )
                      AND u.preference_embedding <=> CAST(:vec AS vector) < :threshold
                      {budget_clause}
                    ORDER BY u.preference_embedding <=> CAST(:vec AS vector) ASC
                    LIMIT :lim
                """),
                    params,
                )
            else:
                # Fallback: kategori ilgisine göre kullanıcılar
                if start_price is not None:
                    params["start_price"] = start_price
                params["category"] = stream_category
                rows = await db.execute(
                    sa_text(f"""
                    SELECT u.id, u.fcm_token, u.notification_prefs, u.username
                    FROM users u
                    INNER JOIN user_interests ui
                        ON ui.user_id = u.id AND ui.category = :category
                    WHERE u.status = 'active'
                      AND u.fcm_token IS NOT NULL
                      AND u.id != :host_id
                      AND NOT EXISTS (
                          SELECT 1 FROM follows f 
                          WHERE f.follower_id = u.id AND f.followed_id = :host_id
                      )
                      {budget_clause}
                    ORDER BY ui.score DESC
                    LIMIT :lim
                """),
                    params,
                )

            users = rows.fetchall()

        if not users:
            logger.info("[SmartAlert] stream_id=%s için uygun kullanıcı bulunamadı.", stream_id)
            return

        logger.info("[SmartAlert] stream_id=%s → %d kullanıcıya bildirim gönderiliyor.", stream_id, len(users))

        # ── 4. Kişiselleştirilmiş bildirim metni ─────────────────────────────
        display_title = listing_title or stream_title
        price_str = f" ({int(start_price):,} ₺'den başlayan fiyatlarla)".replace(",", ".") if start_price else ""
        notif_body = f"{display_title}{price_str}"

        # ── 5. Batch FCM gönderimi ────────────────────────────────────────────
        async def _notify(user_row) -> None:
            try:
                await push_notification(
                    user_id=user_row.id,
                    notif={
                        "type": "smart_auction_alert",
                        "i18n": {"title_key": "notifSmartAuctionAlert"},
                        "body": notif_body,
                        "related_id": stream_id,
                        "stream_id": stream_id,  # FCM data: deep link için
                        "sender_image_url": thumbnail or "",
                    },
                    pref_key="smart_alert",
                )
            except Exception as e:
                logger.warning("[SmartAlert] user_id=%s bildirim hatası: %s", user_row.id, e)

        for i in range(0, len(users), BATCH_SIZE):
            batch = users[i : i + BATCH_SIZE]
            await _asyncio.gather(*[_notify(u) for u in batch])

        logger.info("[SmartAlert] stream_id=%s bildirim tamamlandı | gönderilen=%d", stream_id, len(users))

    except Exception as exc:
        logger.error(
            "[Worker] send_smart_auction_alerts başarısız | stream_id=%s | %s", stream_id, str(exc), exc_info=True
        )
        capture_exception(exc)
        raise


async def compute_seller_badges_task(ctx: dict) -> None:
    """
    Her gün 01:30'da çalışır.
    Son 30 gündeki auction_won / (auction_won + auction_ended) oranından
    satıcı rozetlerini hesaplar ve Redis'e yazar (25 saat TTL).

    Rozetler:
      trusted_seller  → conv_rate >= 0.65 VE en az 3 tamamlanan açık artırma
      active_seller   → en az 5 tamamlanan açık artırma (conv_rate sınırı yok)
    """
    try:
        from app.database_clickhouse import get_clickhouse_client
        from app.utils.redis_client import get_redis

        ch = await get_clickhouse_client()

        result = await ch.query("""
            SELECT
                user_id,
                countIf(event_type IN ('auction_won', 'listing_sold', 'order_completed', 'offer_accepted')) AS won,
                countIf(event_type IN ('auction_won', 'auction_ended', 'listing_sold', 'order_completed', 'offer_accepted', 'listing_offer_submit')) AS total
            FROM user_events
            WHERE timestamp >= now() - INTERVAL 30 DAY
              AND event_type IN ('auction_won', 'auction_ended', 'listing_sold', 'order_completed', 'offer_accepted', 'listing_offer_submit')
              AND user_id != 0
            GROUP BY user_id
            HAVING total >= 2
        """)

        # Dinamik eşikler: p75 conv_rate + p50 total — Python'da hesapla (tek CH sorgusu)
        rows = result.result_rows
        if rows:
            convs = sorted(r[1] / r[2] for r in rows if r[2] > 0)
            totals = sorted(int(r[2]) for r in rows)
            trusted_threshold = max(convs[int(len(convs) * 0.75)], 0.50)
            active_threshold = max(totals[len(totals) // 2], 3)
        else:
            trusted_threshold, active_threshold = 0.65, 5

        redis = await get_redis()
        pipe = redis.pipeline()
        badge_count = 0
        for row in result.result_rows:
            uid, won, total = row
            conv = won / total if total > 0 else 0.0
            if conv >= trusted_threshold:
                badge = "trusted_seller"
            elif total >= active_threshold:
                badge = "active_seller"
            else:
                continue
            pipe.setex(f"seller:badge:{uid}", 90_000, badge)  # 25 saat
            badge_count += 1
        await pipe.execute()
        logger.info("[Worker] compute_seller_badges_task tamamlandı | rozet=%d", badge_count)
        await _agent_ok(ctx, "compute_seller_badges_task")
    except Exception as exc:
        logger.error("[Worker] compute_seller_badges_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def compute_trending_categories_task(ctx: dict) -> None:
    """
    Her 6 saatte çalışır.
    Son 7 gündeki auction_won sayısını önceki 7 günle karşılaştırır.
    %30'dan fazla artış gösteren kategorileri 'trending:categories' Redis setine yazar.
    """
    try:
        from app.database_clickhouse import get_clickhouse_client
        from app.utils.redis_client import get_redis

        ch = await get_clickhouse_client()
        # user_events'te item_type='listing' olan auction_won event'lerini kategoriye göre say
        # listing kategorisini bilmediğimiz için feed_analytics'teki stream_category alanını kullanıyoruz
        # Alternatif: PostgreSQL'den son 7/14 günün auction kazanma sayısını kategori bazlı çekelim
        from sqlalchemy import text as sql_text

        from app.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            rows = await db.execute(
                sql_text("""
                WITH
                    recent AS (
                        SELECT s.category, COUNT(*) AS cnt
                        FROM auctions a
                        JOIN live_streams s ON s.id = a.stream_id
                        WHERE a.ended_at >= NOW() - INTERVAL '7 days'
                          AND a.winner_id IS NOT NULL
                          AND s.category IS NOT NULL AND s.category != ''
                        GROUP BY s.category
                    ),
                    prev AS (
                        SELECT s.category, COUNT(*) AS cnt
                        FROM auctions a
                        JOIN live_streams s ON s.id = a.stream_id
                        WHERE a.ended_at >= NOW() - INTERVAL '14 days'
                          AND a.ended_at <  NOW() - INTERVAL '7 days'
                          AND a.winner_id IS NOT NULL
                          AND s.category IS NOT NULL AND s.category != ''
                        GROUP BY s.category
                    )
                SELECT r.category
                FROM recent r
                LEFT JOIN prev p ON p.category = r.category
                WHERE r.cnt >= 1
                  AND (p.cnt IS NULL OR r.cnt > p.cnt * 1.1)
            """)
            )
            trending = [row[0] for row in rows.fetchall()]

            # Fallback: auction verisi yoksa en çok active listing'e sahip top-3 kategoriyi al
            if not trending:
                fallback_rows = await db.execute(
                    sql_text("""
                    SELECT category, COUNT(*) AS cnt
                    FROM listings
                    WHERE status = 'active' AND category IS NOT NULL
                    GROUP BY category
                    ORDER BY cnt DESC
                    LIMIT 3
                """)
                )
                trending = [row[0] for row in fallback_rows.fetchall()]

        # Per-listing trending: ağırlıklı engagement skoru + zaman çürümesi
        # Sinyal ağırlıkları: view×1, like×2, bid_hesitation×3, bid×5
        # Skor = ham_puan / (saat + 2)^1.5  — Hacker News benzeri decay
        # Trending: ham_puan >= 5 VE skor >= ortalama + 1.5×std_sapma
        trending_listing_ids: list[int] = []
        try:
            ch = await get_clickhouse_client()
            if ch is not None:
                ch_rows = await ch.query("""
                    SELECT
                        item_id,
                        countIf(event_type = 'view')                                   AS views,
                        countIf(event_type = 'bid_hesitation')                         AS hesitations,
                        uniqIf(user_id, event_type = 'bid_placed')                     AS bids,
                        date_diff('hour', max(timestamp), now())                        AS hours_since_last
                    FROM user_events
                    WHERE item_type = 'listing'
                      AND timestamp >= now() - INTERVAL 48 HOUR
                    GROUP BY item_id
                    HAVING (views + hesitations + bids) > 0
                """)
                ch_signals: dict[int, dict] = {}
                for item_id, views, hesitations, bids, hours_since_last in ch_rows.result_rows:
                    ch_signals[int(item_id)] = {
                        "views": int(views),
                        "hesitations": int(hesitations),
                        "bids": int(bids),
                        "hours_since_last": max(float(hours_since_last), 0.1),
                    }

                if ch_signals:
                    import math

                    from sqlalchemy import text as sql_text

                    # PostgreSQL'den son 48s like sayılarını çek
                    from app.database import AsyncSessionLocal

                    async with AsyncSessionLocal() as db:
                        like_rows = await db.execute(
                            sql_text("""
                            SELECT listing_id, COUNT(*) AS cnt
                            FROM listing_likes
                            WHERE created_at >= NOW() - INTERVAL '48 hours'
                              AND listing_id = ANY(:ids)
                            GROUP BY listing_id
                        """),
                            {"ids": list(ch_signals.keys())},
                        )
                        like_map: dict[int, int] = {row[0]: row[1] for row in like_rows.fetchall()}

                    scores: dict[int, float] = {}
                    for lid, s in ch_signals.items():
                        raw = s["views"] * 1 + like_map.get(lid, 0) * 2 + s["hesitations"] * 3 + s["bids"] * 5
                        if raw < 5:
                            continue
                        scores[lid] = raw / math.pow(s["hours_since_last"] + 2, 1.5)

                    if scores:
                        vals = list(scores.values())
                        mean = sum(vals) / len(vals)
                        variance = sum((v - mean) ** 2 for v in vals) / len(vals)
                        std = math.sqrt(variance) if variance > 0 else 0
                        threshold = mean + 1.5 * std
                        trending_listing_ids = [lid for lid, sc in scores.items() if sc >= threshold]
        except Exception as ch_exc:
            logger.warning("[Worker] trending_listings başarısız: %s", ch_exc)

        redis = await get_redis()
        pipe = redis.pipeline()

        key = "trending:categories"
        pipe.delete(key)
        if trending:
            pipe.sadd(key, *trending)
        pipe.expire(key, 21_600)  # 6 saat

        lkey = "trending:listings"
        pipe.delete(lkey)
        if trending_listing_ids:
            pipe.sadd(lkey, *trending_listing_ids)
        pipe.expire(lkey, 21_600)  # 6 saat

        await pipe.execute()
        logger.info(
            "[Worker] compute_trending_categories_task | cats=%s listings=%d", trending, len(trending_listing_ids)
        )
        await _agent_ok(ctx, "compute_trending_categories_task")
    except Exception as exc:
        logger.error("[Worker] compute_trending_categories_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def send_budget_match_notifications_task(ctx: dict, listing_id: int) -> None:
    """
    Yeni ilan oluşturulduğunda bütçesi + tercihleri uyumlu kullanıcılara bildirim gönderir.
    listing_service.create_listing() tarafından 3 dakika gecikmeli enqueue edilir
    (embedding worker'ının çalışması için yeterli süre tanınır).
    """
    try:
        from sqlalchemy import select
        from sqlalchemy import text as sql_text

        from app.database import AsyncSessionLocal
        from app.models.listing import Listing

        async with AsyncSessionLocal() as db:
            res = await db.execute(select(Listing).where(Listing.id == listing_id))
            listing = res.scalar_one_or_none()
            if not listing or listing.status != ListingStatus.ACTIVE:
                return

            min_price = listing.price * 0.7

            if listing.embedding is not None:
                emb_str = "[" + ",".join(str(x) for x in listing.embedding) + "]"
                rows = await db.execute(
                    sql_text(f"""
                        SELECT id FROM users
                        WHERE max_budget >= :min_price
                          AND id != :owner_id
                          AND status = 'active'
                          AND preference_embedding IS NOT NULL
                          AND preference_embedding <=> '{emb_str}'::vector < 0.45
                        ORDER BY preference_embedding <=> '{emb_str}'::vector
                        LIMIT 100
                    """),
                    {"min_price": min_price, "owner_id": listing.user_id},
                )
            else:
                rows = await db.execute(
                    sql_text("""
                        SELECT id FROM users
                        WHERE max_budget >= :min_price AND id != :owner_id AND status = 'active'
                        ORDER BY max_budget DESC LIMIT 60
                    """),
                    {"min_price": min_price, "owner_id": listing.user_id},
                )

            recipient_ids = [r[0] for r in rows.fetchall()]
            title_val = listing.title
            price_val = listing.price

        if not recipient_ids:
            return

        import asyncio as _asyncio

        from app.services.notification_service import push_notification

        async def _notify(uid: int) -> None:
            with contextlib.suppress(Exception):
                await push_notification(
                    user_id=uid,
                    notif={
                        "type": "budget_match",
                        "i18n": {
                            "title_key": "notifBudgetMatch",
                            "body_key": "notifBudgetMatchBody",
                            "body_params": {"item": title_val, "price": f"{price_val:.0f} ₺"},
                        },
                        "related_id": listing_id,
                    },
                    pref_key="budget_match",
                )

        for i in range(0, len(recipient_ids), 20):
            await _asyncio.gather(*[_notify(uid) for uid in recipient_ids[i : i + 20]])

        logger.info("[BudgetMatch] listing_id=%s → %d kullanıcıya bildirim", listing_id, len(recipient_ids))
    except Exception as exc:
        logger.error("[BudgetMatch] Başarısız | listing_id=%s | %s", listing_id, exc, exc_info=True)
        capture_exception(exc)
        raise


async def calculate_user_budgets_task(ctx: dict) -> None:
    """
    Her gece 02:00'da çalışır.
    ClickHouse'daki son 7 günün etkileşim verisinden her kullanıcı için
    p90 price_point değerini hesaplar ve PostgreSQL User.max_budget'ı günceller.
    """
    try:
        from app.services.analytics_processor import calculate_user_budgets

        updated = await calculate_user_budgets()
        logger.info("[Worker] calculate_user_budgets_task tamamlandı | güncellenen=%d", updated)
        await _agent_ok(ctx, "calculate_user_budgets_task")
    except Exception as exc:
        logger.error("[Worker] calculate_user_budgets_task başarısız | %s", str(exc), exc_info=True)
        # ClickHouse erişilemezse sessizce geçilebilir (kritik değil)


async def sync_ad_campaigns_task(ctx: dict) -> None:
    """
    Her 10 dakikada çalışır.
    PostgreSQL'deki aktif reklam kampanyalarını Redis'e yükler.
    Yeni eklenen kampanyaları Redis'e tanıtır ve PostgreSQL-Redis
    bütçe sapmasını düzeltir.
    """
    try:
        from app.services.ad_service import load_active_campaigns_to_redis

        count = await load_active_campaigns_to_redis()
        logger.info("[Worker] sync_ad_campaigns_task tamamlandı | kampanya=%d", count)
        await _agent_ok(ctx, "sync_ad_campaigns_task")
    except Exception as exc:
        logger.error("[Worker] sync_ad_campaigns_task başarısız | %s", str(exc), exc_info=True)


async def train_swipe_live_als_task(ctx: dict) -> None:
    """
    Her gece 03:15'te çalışır.
    30 günlük swipe_live_events verisinden ALS collaborative filtering modeli eğitir.
    Kullanıcı ve stream vektörlerini Redis'e yazar (25 saat TTL).
    """
    try:
        from app.services.ml.swipe_live_ml import train_swipe_live_als

        await train_swipe_live_als()
        logger.info("[Worker] train_swipe_live_als_task tamamlandı")
        await _agent_ok(ctx, "train_swipe_live_als_task")
    except Exception as exc:
        logger.error("[Worker] train_swipe_live_als_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def train_feed_als_task(ctx: dict) -> None:
    """
    Her gece 03:45'te çalışır.
    30 günlük feed_analytics verisinden ilan feed'i ALS collaborative filtering modeli eğitir.
    Kullanıcı ve ilan vektörlerini Redis'e yazar (25 saat TTL).
    SwipeLive ALS'den 30 dk sonra çalışır — yük çakışmasını önler.
    """
    try:
        from app.services.ml.feed_als_ml import train_feed_als

        await train_feed_als()
        logger.info("[Worker] train_feed_als_task tamamlandı")
        await _agent_ok(ctx, "train_feed_als_task")
    except Exception as exc:
        logger.error("[Worker] train_feed_als_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def _catchup_ml_pipeline_if_missed(ctx: dict) -> None:
    """Worker startup'ta haftalık ML pipeline'ının kaçırılıp kaçırılmadığını kontrol eder.

    Son çalışma zamanı 7 günden eskiyse pipeline'ı hemen kuyruğa ekler.
    Dağıtık kilit mevcutsa (pipeline zaten çalışıyorsa) sessizce çıkar.
    Amaç: deployment race condition veya worker crash sonrası otomatik kurtarma.
    """
    _THRESHOLD_DAYS = 7
    _PIPELINE_JOB_KEY = "run_ml_training_pipeline_task"
    try:
        from datetime import datetime, timedelta

        from app.core.task_queue import get_pool
        from app.utils.redis_client import get_redis

        redis = await get_redis()
        raw = await redis.hget("teqlif:agent:job_ok", _PIPELINE_JOB_KEY)
        if raw:
            last_ok = datetime.fromisoformat(raw if isinstance(raw, str) else raw.decode())
            age = datetime.now(UTC) - last_ok
            if age <= timedelta(days=_THRESHOLD_DAYS):
                return  # Son çalışma taze, catch-up gerekmez

        # 7+ gün geçmiş veya hiç çalışmamış → pipeline'ı kuyruğa ekle
        # Kilit mevcutsa (zaten çalışıyor) run_ml_training_pipeline_task kendi içinde çıkar
        pool = get_pool()
        if pool is None:
            logger.warning("[Catchup] ARQ pool hazır değil, catch-up atlandı")
            return
        await pool.enqueue_job("run_ml_training_pipeline_task")
        logger.warning(
            "[Catchup] ML pipeline %s gündür çalışmamış — catch-up kuyruğa eklendi",
            (raw
            and (datetime.now(UTC) - datetime.fromisoformat(raw if isinstance(raw, str) else raw.decode())).days)
            or "?",
        )
    except Exception as exc:
        logger.warning("[Catchup] ML pipeline catch-up kontrolü başarısız: %s", exc)


async def _sync_models_to_target() -> None:
    """
    ML eğitim sonrası model dosyalarını MODEL_SYNC_TARGET'a rsync eder.

    Hedef settings.model_sync_target (env: MODEL_SYNC_TARGET) boşsa no-op.
    Her node kendi env'inde hangi hedefe sync edeceğini tanımlar — node-bağımlı
    kod yoktur; nodeData için 10.10.0.1, farklı topolojilerde farklı değer.
    Script: deploy/scale/V2.1/nodeData/resources/scripts/model_sync.sh
    """
    import asyncio
    import os

    target = settings.model_sync_target
    if not target:
        return

    script = "/var/www/teqlif.com/deploy/scale/V2.1/nodeData/resources/scripts/model_sync.sh"
    env = {**os.environ, "MODEL_SYNC_TARGET": target}
    try:
        proc = await asyncio.create_subprocess_exec(
            script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=300)
        if proc.returncode != 0:
            logger.error("[ModelSync] rsync başarısız | target=%s rc=%d | %s", target, proc.returncode, stdout.decode())
        else:
            logger.info("[ModelSync] Model dosyaları %s'a aktarıldı", target)
    except asyncio.TimeoutError:
        logger.error("[ModelSync] rsync 5 dakikada tamamlanamadı (target=%s)", target)
    except Exception as exc:
        logger.error("[ModelSync] model_sync.sh çalıştırılamadı (target=%s): %s", target, exc)


async def run_ml_training_pipeline_task(ctx: dict) -> None:
    """
    Her Pazar 05:00 UTC — Haftalık ML eğitim pipeline'ı (ardışık adımlar).

    Bağımsız Pazar cron'larının yerini alır: SwipeLive ALS → Item2Vec →
    FeedALS → KMeans → ListingQuality → InfluenceScores. Her adım kendi
    try/except bloğuyla sarılır; bir adımın başarısızlığı sonrakini engellemez.
    Dağıtık kilit (lock:ml:run_ml_training_pipeline) ile aynı anda tek örnek çalışır.
    """
    from app.utils.redis_client import get_redis

    _pipeline_lock = "lock:ml:run_ml_training_pipeline"
    _pipeline_lock_ttl = 21_600  # 6 saat — tam pipeline süresi
    _redis = await get_redis()
    if not await _redis.set(_pipeline_lock, "1", nx=True, ex=_pipeline_lock_ttl):
        logger.warning("[MLPipeline] Kilit alınamadı — başka bir pipeline çalışıyor, atlandı")
        return
    try:
        await _do_ml_training_pipeline(ctx)
    finally:
        await _redis.delete(_pipeline_lock)


async def _do_ml_training_pipeline(ctx: dict) -> None:
    """ML pipeline uygulaması — kilidi alan run_ml_training_pipeline_task tarafından çağrılır."""
    steps_ok: list[str] = []
    steps_fail: list[str] = []

    # ── 1. SwipeLive ALS ──────────────────────────────────────────────────────
    try:
        from app.services.ml.swipe_live_ml import train_swipe_live_als

        await train_swipe_live_als()
        steps_ok.append("swipe_live_als")
        await _agent_ok(ctx, "train_swipe_live_als_task")
        logger.info("[MLPipeline] 1/6 swipe_live_als tamamlandı")
    except Exception as exc:
        logger.error("[MLPipeline] 1/6 swipe_live_als başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        steps_fail.append("swipe_live_als")

    # ── 2. Item2Vec ────────────────────────────────────────────────────────────
    try:
        from app.database import AsyncSessionLocal
        from app.services.ml.item2vec_service import train_item2vec

        async with AsyncSessionLocal() as db:
            n = await train_item2vec(db)
        steps_ok.append("item2vec")
        await _agent_ok(ctx, "train_item2vec_task")
        logger.info("[MLPipeline] 2/6 item2vec tamamlandı | oturum=%d", n)
    except Exception as exc:
        logger.error("[MLPipeline] 2/6 item2vec başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        steps_fail.append("item2vec")

    # ── 3. Feed ALS ────────────────────────────────────────────────────────────
    try:
        from app.database import AsyncSessionLocal
        from app.services.ml.feed_als_ml import train_feed_als

        async with AsyncSessionLocal() as db:
            await train_feed_als(db)
        steps_ok.append("feed_als")
        await _agent_ok(ctx, "train_feed_als_task")
        logger.info("[MLPipeline] 3/6 feed_als tamamlandı")
    except Exception as exc:
        logger.error("[MLPipeline] 3/6 feed_als başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        steps_fail.append("feed_als")

    # ── 4. KMeans cold start ───────────────────────────────────────────────────
    try:
        from app.database import AsyncSessionLocal
        from app.services.ml.kmeans_service import train_kmeans

        async with AsyncSessionLocal() as db:
            n = await train_kmeans(db)
        steps_ok.append("kmeans")
        await _agent_ok(ctx, "train_kmeans_cold_start_task")
        logger.info("[MLPipeline] 4/6 kmeans tamamlandı | ilan=%d", n)
    except Exception as exc:
        logger.error("[MLPipeline] 4/6 kmeans başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        steps_fail.append("kmeans")

    # ── 5. Listing quality model ───────────────────────────────────────────────
    try:
        await train_listing_quality_model_task(ctx)
        steps_ok.append("listing_quality")
        logger.info("[MLPipeline] 5/6 listing_quality tamamlandı")
    except Exception as exc:
        logger.error("[MLPipeline] 5/6 listing_quality başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        steps_fail.append("listing_quality")

    # ── 6. Influence scores (PageRank) ─────────────────────────────────────────
    try:
        from app.services.influence_service import compute_influence_scores

        count = await compute_influence_scores()
        steps_ok.append("influence_scores")
        await _agent_ok(ctx, "compute_influence_scores_task")
        logger.info("[MLPipeline] 6/6 influence_scores tamamlandı | kullanıcı=%d", count)
    except ImportError:
        logger.warning("[MLPipeline] 6/6 networkx yüklü değil, influence_scores atlandı")
        steps_ok.append("influence_scores")
        await _agent_ok(ctx, "compute_influence_scores_task")
    except Exception as exc:
        logger.error("[MLPipeline] 6/6 influence_scores başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        steps_fail.append("influence_scores")

    logger.info(
        "[MLPipeline] Haftalık ML pipeline tamamlandı | başarılı=%s başarısız=%s",
        steps_ok,
        steps_fail,
    )
    await _agent_ok(ctx, "run_ml_training_pipeline_task")
    await _sync_models_to_target()


# ── Task: Bildirim Zaman Optimizasyonu ────────────────────────────────────────


async def optimize_notification_timing_task(ctx: dict) -> None:
    """
    Her gece 04:00'da çalışır.
    Son 14 günün feed_analytics verisiyle kullanıcı başına günün hangi saatlerinde
    en çok etkileşim yaptığını hesaplar ve Redis'e yazar (25 saat TTL).

    Pazarlama bildirimleri bu veriyi kullanarak doğru saate denk getirilir.
    Açık artırma / gerçek zamanlı bildirimler bu filtreden geçmez.

    Redis key: notif:peak_hours:{uid}  → JSON "[8,20,21]"
    """
    try:
        import json

        from app.database_clickhouse import get_clickhouse_client
        from app.utils.redis_client import get_redis

        ch = await get_clickhouse_client()
        if ch is None:
            logger.warning("[NotifTiming] ClickHouse yok, atlanıyor")
            return

        result = await ch.query("""
            SELECT
                user_id,
                toHour(timestamp)     AS hour_of_day,
                count()               AS event_cnt
            FROM feed_analytics
            WHERE timestamp >= now() - INTERVAL 14 DAY
              AND user_id != 0
              AND event_type IN ('click', 'impression')
            GROUP BY user_id, hour_of_day
            HAVING event_cnt >= 2
            ORDER BY user_id, event_cnt DESC
        """)

        rows = result.result_rows
        if not rows:
            logger.info("[NotifTiming] Yeterli veri yok, atlanıyor")
            await _agent_ok(ctx, "optimize_notification_timing_task")
            return

        from collections import defaultdict

        user_hours: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for uid_s, hour, cnt in rows:
            try:
                uid = int(uid_s)
                user_hours[uid].append((int(hour), int(cnt)))
            except (ValueError, TypeError):
                continue

        redis = await get_redis()
        pipe = redis.pipeline()
        _TTL = 90_000  # 25 saat
        written = 0
        for uid, hour_counts in user_hours.items():
            sorted_hours = sorted(hour_counts, key=lambda x: x[1], reverse=True)
            peak = [h for h, _ in sorted_hours[:3]]
            pipe.setex(f"notif:peak_hours:{uid}", _TTL, json.dumps(peak))
            written += 1

        await pipe.execute()
        logger.info("[NotifTiming] Tamamlandı | kullanıcı=%d", written)
        await _agent_ok(ctx, "optimize_notification_timing_task")

    except Exception as exc:
        logger.error("[NotifTiming] optimize_notification_timing_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)


async def nsfw_check_task(ctx: dict, listing_id: int) -> None:
    """Tek ilanın tüm görsellerini NSFW için kontrol et."""
    try:
        from app.services.ml.nsfw_service import check_listing_nsfw

        await check_listing_nsfw(listing_id)
    except Exception as exc:
        logger.error("[Worker] nsfw_check_task başarısız | listing_id=%s | %s", listing_id, exc, exc_info=True)
        capture_exception(exc)


async def nsfw_backfill_task(ctx: dict) -> None:
    """nsfw_checked_at NULL olan ilanlar için toplu NSFW kontrolü (20 ilan/çalıştırma)."""
    try:
        from app.services.ml.nsfw_service import nsfw_backfill

        count = await nsfw_backfill(batch_size=20)
        logger.info("[Worker] nsfw_backfill_task tamamlandı | işlenen=%d", count)
        await _agent_ok(ctx, "nsfw_backfill_task")
    except Exception as exc:
        logger.error("[Worker] nsfw_backfill_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)


async def rebuild_faiss_index_task(ctx: dict) -> None:
    """Tüm aktif listing embedding'lerinden FAISS IVFFlat index yeniden kur."""
    try:
        from app.services.ml.faiss_service import rebuild_index

        await rebuild_index()
        await _agent_ok(ctx, "rebuild_faiss_index_task")
    except Exception as exc:
        logger.error("[Worker] rebuild_faiss_index_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)


async def invalidate_swipe_live_configs_task(ctx: dict) -> None:
    """
    Her 15 dakikada bir: ClickHouse'daki yeni SwipeLive etkileşim verisini
    kullanıcı config cache'lerine yansıtmak için ilgili Redis anahtarlarını temizler.
    Bir sonraki /swipe-live-config isteğinde konfigürasyon yeniden hesaplanır.
    Tüm keyler değil — sadece son 15 dakikada event gönderen kullanıcılarınki.
    """
    try:
        from app.database_clickhouse import get_clickhouse_client
        from app.utils.redis_client import get_redis

        ch = await get_clickhouse_client()
        result = await ch.query(
            """
            SELECT DISTINCT user_id
            FROM swipe_live_events
            WHERE timestamp >= now() - INTERVAL 15 MINUTE
              AND user_id > 0
            """
        )
        if not result.result_rows:
            await _agent_ok(ctx, "invalidate_swipe_live_configs_task")
            return

        redis = await get_redis()
        keys = [f"swivelive_cfg:{row[0]}" for row in result.result_rows]
        if keys:
            await redis.delete(*keys)
            logger.info("[Worker] invalidate_swipe_live_configs: %d kullanıcı cache sıfırlandı", len(keys))
        await _agent_ok(ctx, "invalidate_swipe_live_configs_task")
    except Exception as exc:
        logger.warning("[Worker] invalidate_swipe_live_configs başarısız | %s", exc)


# ── A3b: Sıcak İlan Anlık Satıcı Bildirimi ───────────────────────────────────


async def notify_hot_listing_task(ctx: dict, listing_id: int, hesitation_count: int) -> None:
    """
    24 saat içinde 3. bid_hesitation event'i geldiğinde tetiklenir.
    İlan sahibine "ilanın ilgi görüyor" push bildirimi gönderir.
    _job_id deduplication sayesinde 24h içinde yalnızca bir kez çalışır.
    """
    try:
        from sqlalchemy import text as sql_text

        from app.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            row = await db.execute(
                sql_text("""
                SELECT l.title, u.fcm_token, u.id AS owner_id
                FROM listings l
                JOIN users u ON u.id = l.user_id
                WHERE l.id = :lid AND l.status = 'active'
            """),
                {"lid": listing_id},
            )
            r = row.fetchone()

        if r is None or not r.fcm_token:
            return

        title = r.title or "İlanın"
        from app.services.firebase_service import send_push

        await send_push(
            r.fcm_token,
            title="🔥 İlanın ilgi görüyor!",
            body=f'"{title}" için bugün {hesitation_count} kişi teklif vermek üzereydi. Fiyatını kontrol et.',
            notif_type="hot_listing",
            extra_data={"listing_id": str(listing_id)},
        )
        logger.info("[Worker] notify_hot_listing_task | listing=%d count=%d", listing_id, hesitation_count)
    except Exception as exc:
        logger.warning("[Worker] notify_hot_listing_task başarısız | listing=%d | %s", listing_id, exc)


# ── A4: Fiyat Esnekliği Retargeting ──────────────────────────────────────────


async def hesitation_retarget_task(ctx: dict) -> None:
    """
    Her gün 06:00'da çalışır.
    Son 7 günde bid_hesitation olayı kaydedilen kullanıcıları bulur;
    o ilanın fiyatı hesitation fiyatına göre ≥%8 düşmüşse price_drop_alert bildirimi gönderir.
    Redis dedup: retarget:hes:{user_id}:{listing_id} — 7 gün TTL.
    """
    try:
        from sqlalchemy import text as sql_text

        from app.database import AsyncSessionLocal
        from app.database_clickhouse import get_clickhouse_client
        from app.utils.redis_client import get_redis

        ch = await get_clickhouse_client()
        if ch is None:
            logger.warning("[HesitationRetarget] ClickHouse yok, atlanıyor")
            await _agent_ok(ctx, "hesitation_retarget_task")
            return

        result = await ch.query("""
            SELECT
                user_id,
                item_id                      AS listing_id,
                AVG(price_point)             AS avg_hesitation_price,
                MAX(timestamp)               AS last_event
            FROM user_events
            WHERE event_type  = 'bid_hesitation'
              AND item_type   = 'listing'
              AND timestamp  >= now() - INTERVAL 14 DAY
              AND user_id != 0
              AND price_point IS NOT NULL
            GROUP BY user_id, item_id
            HAVING avg_hesitation_price > 0
        """)

        if not result.result_rows:
            logger.info("[HesitationRetarget] Hesitation verisi yok, atlanıyor")
            await _agent_ok(ctx, "hesitation_retarget_task")
            return

        # listing_id → (user_id, hesitation_price) haritası
        from collections import defaultdict

        listing_user_map: dict[int, list[tuple[int, float]]] = defaultdict(list)
        for uid, lid, avg_price, _ in result.result_rows:
            if uid and lid and avg_price:
                listing_user_map[int(lid)].append((int(uid), float(avg_price)))

        listing_ids = list(listing_user_map.keys())
        if not listing_ids:
            await _agent_ok(ctx, "hesitation_retarget_task")
            return

        redis = await get_redis()
        from app.services.notification_service import push_notification

        async with AsyncSessionLocal() as db:
            rows = await db.execute(
                sql_text("""
                SELECT id, title, price, status
                FROM listings
                WHERE id = ANY(:ids) AND status = 'active'
            """),
                {"ids": listing_ids},
            )
            listings = {row[0]: {"title": row[1], "price": row[2]} for row in rows.fetchall()}

        sent = 0
        for lid, user_entries in listing_user_map.items():
            listing = listings.get(lid)
            if not listing or listing["price"] is None:
                continue
            current_price = float(listing["price"])

            for uid, hes_price in user_entries:
                if current_price > hes_price * 0.92:
                    continue  # %8'den az düşüş, atla

                dedup_key = f"retarget:hes:{uid}:{lid}"
                if await redis.exists(dedup_key):
                    continue

                try:
                    await push_notification(
                        user_id=uid,
                        notif={
                            "type": "price_drop_alert",
                            "i18n": {
                                "title_key": "notifPriceDrop",
                                "body_key": "notifPriceDropBody",
                                "body_params": {
                                    "item": listing["title"],
                                    "price": f"{int(current_price):,} TL".replace(",", "."),
                                },
                            },
                            "related_id": lid,
                        },
                        pref_key="new_bid",
                    )
                    await redis.setex(dedup_key, 14 * 86400, "1")  # 14 gün — pencere ile eşit
                    sent += 1
                except Exception as exc:
                    logger.warning("[HesitationRetarget] Push gönderilemedi uid=%d lid=%d: %s", uid, lid, exc)

        logger.info("[HesitationRetarget] Tamamlandı | gönderilen=%d", sent)
        await _agent_ok(ctx, "hesitation_retarget_task")
    except Exception as exc:
        logger.error("[HesitationRetarget] Görev başarısız: %s", exc, exc_info=True)
        capture_exception(exc)


# ── A7: Güven Skoru ───────────────────────────────────────────────────────────


async def compute_trust_scores_task(ctx: dict) -> None:
    """
    Her gün 02:15'te çalışır.
    ClickHouse + PostgreSQL verilerinden çok sinyalli kullanıcı güven skoru (0–100) hesaplar.
    Redis: trust_score:{uid} = int  (TTL 25 saat)

    Sinyaller:
      - Tamamlanan açık artırma sayısı (max +30)
      - Kazanım oranı (max +25)
      - Aktif ilan sürümlülüğü (max +20)
      - Hesap yaşı — max 365 gün (max +15)
      - Düşük hesitation/bid oranı (max +10)
    """
    try:
        from sqlalchemy import text as sql_text

        from app.database import AsyncSessionLocal
        from app.database_clickhouse import get_clickhouse_client
        from app.utils.redis_client import get_redis

        ch = await get_clickhouse_client()
        redis = await get_redis()

        # p90 normalizasyon eşiği: sabit 10 yerine gerçek dağılımdan
        p90_auctions = 10.0
        if ch:
            try:
                stats_r = await ch.query("""
                    SELECT quantile(0.9)(total_auctions)
                    FROM (
                        SELECT user_id,
                               countIf(event_type IN ('auction_won', 'auction_ended')) AS total_auctions
                        FROM user_events
                        WHERE timestamp >= now() - INTERVAL 90 DAY AND user_id != 0
                        GROUP BY user_id HAVING total_auctions >= 1
                    )
                """)
                if stats_r.result_rows and stats_r.result_rows[0][0]:
                    p90_auctions = max(float(stats_r.result_rows[0][0]), 5.0)
            except Exception:
                pass

        ch_result = None
        if ch:
            ch_task = ch.query("""
                SELECT
                    user_id,
                    countIf(event_type = 'auction_won')                      AS wins,
                    countIf(event_type IN ('auction_won', 'auction_ended'))   AS total_auctions,
                    countIf(event_type = 'bid_hesitation')                    AS hesitations,
                    countIf(event_type = 'bid_placed')                        AS bids,
                    countIf(event_type = 'bid_fraud_mute')                    AS fraud_mutes,
                    countIf(event_type = 'bid_fraud_warn')                    AS fraud_warns
                FROM user_events
                WHERE timestamp >= now() - INTERVAL 90 DAY
                  AND user_id != 0
                GROUP BY user_id
            """)
            ch_result, _hes_result = await asyncio.gather(ch_task, asyncio.sleep(0))
            ch_result = ch_result

        async with AsyncSessionLocal() as db:
            pg_rows = await db.execute(
                sql_text("""
                SELECT
                    u.id,
                    EXTRACT(DAY FROM (NOW() - u.created_at))::int  AS account_age_days,
                    COUNT(l.id) FILTER (WHERE l.status = 'active') AS active_listings,
                    COUNT(l.id) FILTER (WHERE l.status = 'deleted') AS deleted_listings,
                    COUNT(l.id)                                    AS total_listings
                FROM users u
                LEFT JOIN listings l ON l.user_id = u.id
                GROUP BY u.id
            """)
            )
            pg_data = {
                row[0]: {
                    "age_days": row[1] or 0,
                    "active": row[2] or 0,
                    "deleted": row[3] or 0,
                    "total": row[4] or 0,
                }
                for row in pg_rows.fetchall()
            }

        ch_data: dict[int, dict] = {}
        if ch_result and ch_result.result_rows:
            for uid, wins, total, hes, bids, fraud_mutes, fraud_warns in ch_result.result_rows:
                if uid:
                    ch_data[int(uid)] = {
                        "wins": int(wins),
                        "total": int(total),
                        "hes": int(hes),
                        "bids": int(bids),
                        "fraud_mutes": int(fraud_mutes),
                        "fraud_warns": int(fraud_warns),
                    }

        all_uids = set(pg_data.keys()) | set(ch_data.keys())
        pipe = redis.pipeline()
        _TTL = 90_000  # 25 saat

        import math

        def _safe(v: float) -> float:
            """NaN/Inf değerleri 0.0'a dönüştür."""
            return 0.0 if (math.isnan(v) or math.isinf(v)) else v

        for uid in all_uids:
            pg = pg_data.get(uid, {"age_days": 0, "active": 0, "deleted": 0, "total": 0})
            ch = ch_data.get(uid, {"wins": 0, "total": 0, "hes": 0, "bids": 0, "fraud_mutes": 0, "fraud_warns": 0})

            # Sinyal 1: tamamlanan artırma (+30 max) — p90 ile normalize edilir
            auction_score = min(ch["total"] / max(p90_auctions, 1.0), 1.0) * 30

            # Sinyal 2: kazanım oranı (+25 max)
            win_rate = ch["wins"] / max(ch["total"], 1)
            win_score = win_rate * 25

            # Sinyal 3: aktif ilan sürümlülüğü (+20 max)
            del_ratio = pg["deleted"] / max(pg["total"], 1)
            listing_score = (1.0 - min(del_ratio, 1.0)) * 20 if pg["total"] > 0 else 10.0

            # Sinyal 4: hesap yaşı (max 365 gün = +15)
            age_score = min(pg["age_days"] / 365, 1.0) * 15

            # Sinyal 5: düşük hesitation/bid oranı (+10 max)
            hes_ratio = ch["hes"] / max(ch["bids"], 1) if ch["bids"] > 0 else 0.5
            hes_score = max(0.0, 1.0 - min(hes_ratio, 1.0)) * 10

            # Sinyal 6: fraud cezası (max -15) — 1-2 mute false positive için ceza yok
            fraud_penalty = min(max(0, ch["fraud_mutes"] - 2) * 5, 15)

            # NaN/Inf koruma — herhangi bir sinyal bozuksa 0 yap
            total = (
                _safe(auction_score)
                + _safe(win_score)
                + _safe(listing_score)
                + _safe(age_score)
                + _safe(hes_score)
                - _safe(fraud_penalty)
            )
            trust = round(total)
            trust = max(0, min(100, trust))
            pipe.setex(f"trust_score:{uid}", _TTL, str(trust))

        await pipe.execute()
        logger.info("[TrustScore] Tamamlandı | kullanıcı=%d", len(all_uids))
        await _agent_ok(ctx, "compute_trust_scores_task")
    except Exception as exc:
        logger.error("[TrustScore] compute_trust_scores_task başarısız: %s", exc, exc_info=True)
        capture_exception(exc)


# ── B1: ML Churn Eğitimi ─────────────────────────────────────────────────────


async def train_churn_model_task(ctx: dict) -> None:
    """
    Her Pazartesi 05:00'de çalışır.
    ClickHouse'daki son 90 günlük kullanıcı davranışından GradientBoosting churn modeli eğitir.
    Model pickle → /var/www/teqlif.com/models/churn_model.pkl
    Model yoksa mevcut heuristik çalışmaya devam eder.
    """
    try:
        from app.services.ml.churn_ml_service import train_churn_model

        trained = await train_churn_model()
        if trained:
            logger.info("[ChurnML] Model başarıyla eğitildi")
            await _sync_models_to_target()
        else:
            logger.info("[ChurnML] Yetersiz veri, model eğitilmedi")
        await _agent_ok(ctx, "train_churn_model_task")
    except ImportError:
        logger.warning("[ChurnML] scikit-learn yüklü değil, atlanıyor")
    except Exception as exc:
        logger.error("[ChurnML] train_churn_model_task başarısız: %s", exc, exc_info=True)
        capture_exception(exc)


# ── B3: Sosyal Graf Influence Scoring ────────────────────────────────────────


async def compute_influence_scores_task(ctx: dict) -> None:
    """
    Her Pazar 05:30'da çalışır.
    follows tablosundan NetworkX directed graph kurarak PageRank hesaplar.
    Redis: influence_rank:{uid} = int (0–100, yüksek = etkili)  TTL 7 gün
    """
    try:
        from app.services.influence_service import compute_influence_scores

        count = await compute_influence_scores()
        logger.info("[Influence] PageRank tamamlandı | kullanıcı=%d", count)
        await _agent_ok(ctx, "compute_influence_scores_task")
    except ImportError:
        logger.warning("[Influence] networkx yüklü değil, atlanıyor")
    except Exception as exc:
        logger.error("[Influence] compute_influence_scores_task başarısız: %s", exc, exc_info=True)
        capture_exception(exc)


# ── Task: Outbid Bildirimi (ARQ — durable) ───────────────────────────────────


async def notify_outbid_task(
    ctx: dict,
    prev_bidder_id: int,
    stream_id: int,
    item_name: str,
    new_amount: float,
) -> None:
    """
    Teklifini geçilen kullanıcıya ARQ üzerinden bildirim gönderir.
    asyncio.create_task yerine doğrudan ARQ job olarak enqueue edilir — process
    restart'ında kaybolmaz.
    """
    try:
        from app.services.notification_service import push_notification

        _price_str = f"₺{new_amount:,.0f}".replace(",", ".")
        await push_notification(
            user_id=prev_bidder_id,
            notif={
                "type": "outbid",
                "i18n": {
                    "title_key": "notifOutbid",
                    "body_key": "notifOutbidBody" if item_name else "notifOutbidBodyNoItem",
                    "body_params": ({"item": item_name, "price": _price_str} if item_name else {"price": _price_str}),
                },
                "related_id": stream_id,
                "stream_id": stream_id,
            },
            pref_key="outbid",
        )
    except Exception as exc:
        logger.error(
            "[Worker] notify_outbid_task başarısız | prev_bidder_id=%s stream_id=%s | %s",
            prev_bidder_id,
            stream_id,
            exc,
            exc_info=True,
        )
        capture_exception(exc)
        raise


# ── Task: Artırma Kaybedenleri Bildirimi ─────────────────────────────────────


async def notify_auction_losers_task(
    ctx: dict,
    stream_id: int,
    winner_id: int | None,
    item_name: str,
    final_price: float | None,
    was_accepted: bool,
    bidder_ids: list[int] | None = None,
) -> None:
    """
    Artırma sona erdiğinde (accept_bid / end_auction / accept_buy_it_now)
    teklif verip kaybeden tüm kullanıcılara bildirim gönderir.

    was_accepted=True  → kazanan var, diğerleri kaybetti
    was_accepted=False → artırma iptal edildi / teklif kabul edilmedi
    """
    try:
        from app.services.notification_service import push_notification

        if bidder_ids is None:
            from sqlalchemy import select

            from app.database import AsyncSessionLocal
            from app.models.bid import Bid

            async with AsyncSessionLocal() as db:
                rows = await db.execute(select(Bid.bidder_id).where(Bid.stream_id == stream_id).distinct())
                bidder_ids = [r[0] for r in rows.fetchall()]

        losers = [bid for bid in bidder_ids if bid != winner_id]
        if not losers:
            return

        if was_accepted and final_price is not None:
            _price_str = f"₺{final_price:,.0f}".replace(",", ".")
            _i18n = {
                "title_key": "notifAuctionEnded",
                "body_key": "notifAuctionEndedBody" if item_name else "notifAuctionEndedBodyNoItem",
                "body_params": ({"item": item_name, "price": _price_str} if item_name else {"price": _price_str}),
            }
        else:
            _i18n = {
                "title_key": "notifAuctionCancelled",
                "body_key": "notifAuctionCancelledBody" if item_name else "notifAuctionCancelledBodyNoItem",
                "body_params": ({"item": item_name} if item_name else {}),
            }

        for loser_id in losers:
            try:
                await push_notification(
                    user_id=loser_id,
                    notif={
                        "type": "auction_lost",
                        "i18n": _i18n,
                        "related_id": stream_id,
                        "stream_id": stream_id,
                    },
                    pref_key="outbid",
                )
            except Exception as exc:
                logger.warning(
                    "[Worker] notify_auction_losers: user_id=%s bildirimi başarısız | %s",
                    loser_id,
                    exc,
                )

        logger.info(
            "[Worker] notify_auction_losers_task tamamlandı | stream_id=%s loser_count=%s",
            stream_id,
            len(losers),
        )

    except Exception as exc:
        logger.error(
            "[Worker] notify_auction_losers_task başarısız | stream_id=%s | %s",
            stream_id,
            exc,
            exc_info=True,
        )
        capture_exception(exc)
        raise


async def check_search_alerts_task(ctx: dict) -> None:
    """Son 15 dakikada eklenen ilanları aktif search_alert'larla eşleştirir ve bildirim gönderir."""
    from datetime import datetime, timedelta

    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.models.enums import SearchAlertStatus
    from app.models.listing import Listing
    from app.models.search_alert import SearchAlert
    from app.services.notification_service import push_notification

    async with AsyncSessionLocal() as db:
        since = datetime.now(UTC) - timedelta(minutes=15)
        listings = (
            (
                await db.execute(
                    select(Listing).where(
                        Listing.status == ListingStatus.ACTIVE,
                        Listing.created_at >= since,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not listings:
            await _agent_ok(ctx, "check_search_alerts_task")
            return

        alerts = (
            (await db.execute(select(SearchAlert).where(SearchAlert.status == SearchAlertStatus.ACTIVE)))
            .scalars()
            .all()
        )

        sent = 0
        for listing in listings:
            for alert in alerts:
                if alert.user_id == listing.user_id:
                    continue
                if alert.category and alert.category != listing.category:
                    continue
                if alert.max_price and listing.price and listing.price > alert.max_price:
                    continue
                if alert.query and alert.query.lower() not in (listing.title or "").lower():
                    continue
                await push_notification(
                    alert.user_id,
                    {
                        "type": "search_alert",
                        "listing_id": listing.id,
                        "listing_title": listing.title,
                        "listing_price": float(listing.price) if listing.price else None,
                        "alert_query": alert.query or alert.category,
                    },
                    pref_key="search_alert",
                )
                sent += 1

        if sent:
            logger.info(
                "[SearchAlert] %d bildirim gönderildi | ilan_sayısı=%d alert_sayısı=%d",
                sent,
                len(listings),
                len(alerts),
            )
        await _agent_ok(ctx, "check_search_alerts_task")


# ── Task: Gece Analitik Cache Ön-Hesaplama ────────────────────────────────────


async def sync_pg_to_clickhouse_task(ctx: dict) -> None:
    """
    Her gece 01:50 UTC'de çalışır (node2 CH backup 01:30'da biter).
    Son sync'ten bu yana PG'deki birikmiş veriyi CH'a toplu olarak yazar.

    3 kaynak:
      1. user_interactions → CH user_events
      2. analytics_events (feed_impression/click/skip) → CH feed_analytics
      3. analytics_events (swipelive_raw) → CH swipe_live_events

    Cursor pagination: (created_at, id) çiftiyle sayfa sayfa ilerler; LIMIT dolunca
    kayıt kaybolmaz. ch:last_sync_at yalnız tüm sayfalar başarıyla işlendikten sonra
    güncellenir. Buffer cleanup 5000'lik batch + 48h güvence şartıyla çalışır.
    """
    from datetime import datetime, timedelta

    from sqlalchemy import text as _sql_text

    from app.database import AsyncSessionLocal
    from app.database_clickhouse import get_clickhouse_client
    from app.utils.redis_client import get_redis

    _PAGE = 10_000  # sayfa başına kayıt
    _DEL_BATCH = 5_000  # batch silme boyutu

    try:
        redis = await get_redis()
        ch = await get_clickhouse_client()
        if ch is None:
            logger.warning("[SyncCH] ClickHouse bağlantısı yok, atlıyor")
            return

        # Son sync zamanını al — ilk çalışmada 25 saat öncesini al
        last_sync_str = await redis.get("ch:last_sync_at")
        if last_sync_str:
            last_sync = datetime.fromisoformat(
                last_sync_str.decode() if isinstance(last_sync_str, bytes) else last_sync_str
            )
        else:
            last_sync = datetime.now(UTC) - timedelta(hours=25)
        now = datetime.now(UTC)

        total_inserted = 0

        # ── 1. user_interactions → CH user_events (cursor pagination) ─────────
        cur_ts, cur_id = last_sync, 0
        ui_total = 0
        while True:
            async with AsyncSessionLocal() as db:
                ui_result = await db.execute(
                    _sql_text("""
                    SELECT id, user_id, item_id, item_type, interaction_type,
                           duration_seconds, created_at
                    FROM user_interactions
                    WHERE (created_at > :lts OR (created_at = :lts AND id > :lid))
                      AND created_at <= :now
                    ORDER BY created_at, id
                    LIMIT :page
                """),
                    {"lts": cur_ts, "lid": cur_id, "now": now, "page": _PAGE},
                )
                ui_rows = ui_result.all()

            if not ui_rows:
                break

            ch_data = [
                [
                    r.user_id or 0,
                    r.item_id or 0,
                    r.item_type or "",
                    r.interaction_type or "",
                    None,  # price_point — PG kolonundan kaldırıldı, CH default kullanılır
                    r.duration_seconds or 0,
                    "",  # metadata
                    "",  # subcategory — user_interactions PG tablosunda yok
                    r.created_at.replace(tzinfo=None),
                ]
                for r in ui_rows
            ]
            await ch.insert(
                "user_events",
                ch_data,
                column_names=[
                    "user_id",
                    "item_id",
                    "item_type",
                    "event_type",
                    "price_point",
                    "duration_seconds",
                    "metadata",
                    "subcategory",
                    "timestamp",
                ],
            )
            ui_total += len(ch_data)
            cur_ts = ui_rows[-1].created_at
            cur_id = ui_rows[-1].id

        if ui_total:
            logger.info("[SyncCH] user_events: %d kayıt CH'a yazıldı", ui_total)
        total_inserted += ui_total

        # ── 2. analytics_events (feed + swipe) → CH (cursor pagination) ───────
        cur_ts, cur_id = last_sync, 0
        ae_total_feed = ae_total_swipe = 0
        while True:
            async with AsyncSessionLocal() as db:
                ae_result = await db.execute(
                    _sql_text("""
                    SELECT id, user_id, event_type, event_metadata, created_at
                    FROM analytics_events
                    WHERE event_type IN ('feed_impression', 'feed_click', 'feed_skip', 'swipelive_raw')
                      AND (created_at > :lts OR (created_at = :lts AND id > :lid))
                      AND created_at <= :now
                    ORDER BY created_at, id
                    LIMIT :page
                """),
                    {"lts": cur_ts, "lid": cur_id, "now": now, "page": _PAGE},
                )
                ae_rows = ae_result.all()

            if not ae_rows:
                break

            feed_rows = []
            swipe_rows = []
            for row in ae_rows:
                m = row.event_metadata or {}
                if row.event_type in ("feed_impression", "feed_click", "feed_skip"):
                    feed_rows.append(
                        [
                            row.created_at.replace(tzinfo=None),
                            row.user_id or 0,
                            int(m.get("listing_id") or 0),
                            row.event_type.replace("feed_", ""),  # 'impression', 'click', 'skip'
                            int(m.get("dwell_time_ms") or 0),
                            str(m.get("content_type") or ""),
                            int(m.get("slot_index") or 0),
                            str(m.get("stream_category") or ""),
                            str(m.get("listing_condition") or ""),
                            str(m.get("listing_subcategory") or ""),
                        ]
                    )
                elif row.event_type == "swipelive_raw":
                    swipe_rows.append(
                        [
                            row.user_id or 0,
                            int(m.get("stream_id") or 0),
                            int(m.get("listing_id") or 0),
                            str(m.get("swipe_event_type") or ""),
                            int(m.get("dwell_ms") or 0),
                            str(m.get("stream_category") or ""),
                            str(m.get("listing_category") or ""),
                            str(m.get("listing_condition") or ""),
                            int(m.get("listings_seen") or 0),
                            int(m.get("slot_index") or 0),
                            str(m.get("session_id") or ""),
                            str(m.get("stream_subcategory") or ""),
                            str(m.get("listing_subcategory") or ""),
                            row.created_at.replace(tzinfo=None),
                        ]
                    )

            if feed_rows:
                await ch.insert(
                    "feed_analytics",
                    feed_rows,
                    column_names=[
                        "timestamp",
                        "user_id",
                        "listing_id",
                        "event_type",
                        "dwell_time_ms",
                        "content_type",
                        "slot_index",
                        "stream_category",
                        "listing_condition",
                        "listing_subcategory",
                    ],
                )
                ae_total_feed += len(feed_rows)

            if swipe_rows:
                await ch.insert(
                    "swipe_live_events",
                    swipe_rows,
                    column_names=[
                        "user_id",
                        "stream_id",
                        "listing_id",
                        "event_type",
                        "dwell_ms",
                        "stream_category",
                        "listing_category",
                        "listing_condition",
                        "listings_seen",
                        "slot_index",
                        "session_id",
                        "stream_subcategory",
                        "listing_subcategory",
                        "timestamp",
                    ],
                )
                ae_total_swipe += len(swipe_rows)

            cur_ts = ae_rows[-1].created_at
            cur_id = ae_rows[-1].id

        if ae_total_feed:
            logger.info("[SyncCH] feed_analytics: %d kayıt CH'a yazıldı", ae_total_feed)
        if ae_total_swipe:
            logger.info("[SyncCH] swipe_live_events: %d kayıt CH'a yazıldı", ae_total_swipe)
        total_inserted += ae_total_feed + ae_total_swipe

        # Tüm insertler başarılı → sync zamanını güncelle
        await redis.set("ch:last_sync_at", now.isoformat())

        # ── Buffer cleanup — 5000'lik batch, CH'a gitmemiş satır asla silinmez ─
        # Güvence: created_at < now - 48h (ch:last_sync_at = now, 48h < sync_at)
        safe_before = now - timedelta(hours=48)
        deleted_total = 0
        while True:
            async with AsyncSessionLocal() as db:
                del_result = await db.execute(
                    _sql_text("""
                    DELETE FROM analytics_events
                    WHERE id IN (
                        SELECT id FROM analytics_events
                        WHERE event_type IN ('feed_impression', 'feed_click', 'feed_skip', 'swipelive_raw')
                          AND created_at < :safe_before
                        LIMIT :batch
                    )
                """),
                    {"safe_before": safe_before, "batch": _DEL_BATCH},
                )
                await db.commit()
            if del_result.rowcount == 0:
                break
            deleted_total += del_result.rowcount

        if deleted_total:
            logger.info("[SyncCH] buffer cleanup: %d eski raw event silindi", deleted_total)

        logger.info(
            "[SyncCH] sync_pg_to_clickhouse tamamlandı | toplam=%d | pencere=%s→%s",
            total_inserted,
            last_sync.strftime("%H:%M"),
            now.strftime("%H:%M"),
        )
        await _agent_ok(ctx, "sync_pg_to_clickhouse_task")

    except Exception as exc:
        logger.error("[SyncCH] sync_pg_to_clickhouse_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise  # ch:last_sync_at güncellenmez, yarın yeniden dener


async def compute_analytics_cache_task(ctx: dict) -> None:
    """
    Her gece 02:30 UTC'de çalışır.
    market_trends ve demand_radar global sorgularını CH/PG'den hesaplar,
    sonuçları Redis'te 25 saat (90000s) TTL ile önbelleğe alır.
    Bu sayede gün boyunca kullanıcı istekleri doğrudan Redis'ten döner,
    CH sorgularına yük bindirmez.
    """
    import decimal as _decimal
    import json as _json

    from sqlalchemy import text as _sql_text

    from app.database import AsyncSessionLocal
    from app.database_clickhouse import get_clickhouse_client
    from app.utils.redis_client import get_redis

    def _json_dumps_safe(obj: object) -> str:
        return _json.dumps(obj, default=lambda o: float(o) if isinstance(o, _decimal.Decimal) else str(o))

    _SUPPORTED_LOCALES = ["tr", "en", "ru", "ar", "de"]
    _DEMAND_PERIODS = [7, 30, 90]
    TTL = 90000

    try:
        redis = await get_redis()
        ch = await get_clickhouse_client()

        # ── market_trends ─────────────────────────────────────────────────────
        peak_hours: list[dict] = []
        trending_categories: list[dict] = []
        avg_spend_growth = None
        try:
            if ch:
                ch_result = await ch.query("""
                    SELECT toHour(toTimeZone(timestamp, 'Europe/Istanbul')) AS hr, COUNT(*) AS cnt
                    FROM user_events
                    WHERE timestamp >= now() - INTERVAL 30 DAY
                    GROUP BY hr ORDER BY cnt DESC LIMIT 3
                """)
                for row in ch_result.result_rows:
                    hr = int(row[0])
                    peak_hours.append({"hour": hr, "label": f"{hr:02d}:00–{hr:02d}:59", "count": int(row[1])})
        except Exception as e:
            logger.warning("[AnalyticsCache] market_trends peak_hours CH hatası: %s", e)

        try:
            async with AsyncSessionLocal() as db:
                cat_q = _sql_text("""
                    WITH recent AS (
                        SELECT l.category, COUNT(*) AS cnt
                        FROM listing_offers lo JOIN listings l ON l.id = lo.listing_id
                        WHERE lo.created_at >= NOW() - INTERVAL '30 days' AND l.category IS NOT NULL
                        GROUP BY l.category
                    ), prev AS (
                        SELECT l.category, COUNT(*) AS cnt
                        FROM listing_offers lo JOIN listings l ON l.id = lo.listing_id
                        WHERE lo.created_at >= NOW() - INTERVAL '60 days'
                          AND lo.created_at <  NOW() - INTERVAL '30 days' AND l.category IS NOT NULL
                        GROUP BY l.category
                    )
                    SELECT r.category, r.cnt AS recent_cnt,
                           COALESCE(p.cnt, 0) AS prev_cnt,
                           CASE WHEN COALESCE(p.cnt, 0) > 0
                                THEN round((r.cnt - p.cnt)::numeric / p.cnt * 100, 1)
                                ELSE 100.0 END AS growth_pct
                    FROM recent r LEFT JOIN prev p ON p.category = r.category
                    WHERE r.cnt >= 3
                    ORDER BY growth_pct DESC LIMIT 3
                """)
                rows = (await db.execute(cat_q)).all()
                for row in rows:
                    trending_categories.append(
                        {
                            "category": row.category,
                            "recent_count": row.recent_cnt,
                            "growth_pct": float(row.growth_pct),
                        }
                    )
                spend_q = _sql_text("""
                    SELECT
                        AVG(price) FILTER (WHERE created_at >= NOW() - INTERVAL '30 days') AS recent_avg,
                        AVG(price) FILTER (WHERE created_at >= NOW() - INTERVAL '60 days'
                                           AND  created_at <  NOW() - INTERVAL '30 days') AS prev_avg
                    FROM purchases
                """)
                spend_row = (await db.execute(spend_q)).one_or_none()
                if spend_row and spend_row.recent_avg and spend_row.prev_avg and spend_row.prev_avg > 0:
                    avg_spend_growth = float(
                        round((spend_row.recent_avg - spend_row.prev_avg) / spend_row.prev_avg * 100, 1)
                    )
                elif spend_row and spend_row.recent_avg:
                    avg_spend_growth = 0.0
        except Exception as e:
            logger.warning("[AnalyticsCache] market_trends PG hatası: %s", e)

        market_data = {
            "peak_hours": peak_hours,
            "trending_categories": trending_categories,
            "average_spend_growth": avg_spend_growth,
        }
        pipe = redis.pipeline()
        for locale in _SUPPORTED_LOCALES:
            pipe.setex(f"cache:market_trends_global_{locale}", TTL, _json_dumps_safe(market_data))
        await pipe.execute()
        logger.info("[AnalyticsCache] market_trends önbelleğe alındı (%d locale)", len(_SUPPORTED_LOCALES))

        # ── demand_radar ──────────────────────────────────────────────────────
        if ch:
            for days in _DEMAND_PERIODS:
                try:
                    tq_result = await ch.query(f"""
                        SELECT query, COUNT(*) AS cnt
                        FROM search_events
                        WHERE timestamp >= now() - INTERVAL {days} DAY AND query != ''
                        GROUP BY query ORDER BY cnt DESC LIMIT 20
                    """)
                    top_queries = [{"query": row[0], "count": int(row[1])} for row in tq_result.result_rows]
                    demand_data = {"top_queries": top_queries, "by_category": [], "daily_volume": []}
                    await redis.setex(f"cache:demand_radar:{days}:", TTL, _json.dumps(demand_data))
                except Exception as e:
                    logger.warning("[AnalyticsCache] demand_radar days=%d CH hatası: %s", days, e)
            logger.info("[AnalyticsCache] demand_radar önbelleğe alındı (%d periyot)", len(_DEMAND_PERIODS))

        await _agent_ok(ctx, "compute_analytics_cache_task")

    except Exception as exc:
        logger.error("[AnalyticsCache] compute_analytics_cache_task başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def precompute_premium_user_analytics_task(ctx: dict) -> None:
    """
    Her gece 02:45 UTC'de çalışır.  T-1 analitik pipeline — node2 CH gecenin batch
    window'unda sorgulanır, sonuçlar node1 Redis'e yazılır; gün boyunca CH'a dokunulmaz.

    Her PRO kullanıcı için:
      - cache:sub_insights:{uid}:{locale}::   (SubInsightsUseCase — CH + PG)
      - cache:sub_metrics:{uid}              (SubMetricsUseCase  — CH + PG)
      - cache:best_stream_time:{uid}:{locale} (PG only, 90 gün geçmiş)
    Tüm keyler TTL=90000s (25 saat) → bir sonraki gece batch'e kadar geçerli.

    Yaşam döngüsü / stale key cleanup:
      Döngü sonunda artık PRO olmayan kullanıcıların key'leri Redis SCAN ile bulunur
      ve silinir — hafıza kirliliği önlenir.
    """
    import decimal as _decimal
    import json as _json

    def _json_dumps_safe(obj: object) -> str:
        return _json.dumps(obj, default=lambda o: float(o) if isinstance(o, _decimal.Decimal) else str(o))

    from sqlalchemy import select as _select
    from sqlalchemy import text as _sql_text

    from app.database import AsyncSessionLocal
    from app.models.user import User as _User
    from app.use_cases.analytics.sub_insights_use_case import SubInsightsUseCase
    from app.use_cases.analytics.sub_metrics_use_case import SubMetricsUseCase
    from app.utils.i18n import _get_t
    from app.utils.redis_client import get_redis

    TTL = 90000
    _LOCALES = ("tr", "en", "ru", "ar", "de")
    _DAYS_TR = ["Pazar", "Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi"]

    try:
        redis = await get_redis()

        async with AsyncSessionLocal() as db:
            from app.services.subscription.tier import SUBSCRIPTION_TIERS

            premium_rows = (
                await db.execute(_select(_User.id, _User.locale).where(_User.user_type.in_(SUBSCRIPTION_TIERS)))
            ).all()

        if not premium_rows:
            logger.info("[AnalyticsCache] premium kullanıcı yok, atlıyor")
            await _agent_ok(ctx, "precompute_premium_user_analytics_task")
            return

        premium_uids: set[int] = {uid for uid, _ in premium_rows}
        insights_ok = 0
        metrics_ok = 0
        bst_ok = 0

        for uid, user_locale in premium_rows:
            locale = user_locale if user_locale in _LOCALES else "tr"

            # ── pro_insights ──────────────────────────────────────────────────
            try:
                async with AsyncSessionLocal() as db:
                    t = _get_t(locale)
                    data = await SubInsightsUseCase(db=db, uid=uid, t=t, sd=None, ed=None).execute()
                await redis.setex(f"cache:sub_insights:{uid}:{locale}::", TTL, _json_dumps_safe(data))
                insights_ok += 1
            except Exception as e:
                logger.warning("[AnalyticsCache] pro_insights uid=%d başarısız: %s", uid, e)

            # ── pro_metrics ───────────────────────────────────────────────────
            try:
                async with AsyncSessionLocal() as db:
                    metrics = await SubMetricsUseCase(db=db, uid=uid).execute()
                await redis.setex(f"cache:sub_metrics:{uid}", TTL, _json_dumps_safe(metrics))
                metrics_ok += 1
            except Exception as e:
                logger.warning("[AnalyticsCache] pro_metrics uid=%d başarısız: %s", uid, e)

            # ── best_stream_time (PG only, tüm locale'ler) ────────────────────
            for loc in _LOCALES:
                try:
                    t_bst = _get_t(loc)
                    days_labels = [t_bst.get(f"day{i}", _DAYS_TR[i]) for i in range(7)]
                    async with AsyncSessionLocal() as db:
                        result = await db.execute(
                            _sql_text("""
                            WITH stream_auctions AS (
                                SELECT
                                    EXTRACT(DOW FROM ls.started_at AT TIME ZONE 'UTC')::int         AS utc_dow,
                                    FLOOR(EXTRACT(HOUR FROM ls.started_at AT TIME ZONE 'UTC')/3)*3  AS utc_hour,
                                    COUNT(a.id)                                                      AS total_auctions,
                                    COUNT(a.winner_id)                                               AS won_auctions
                                FROM live_streams ls
                                LEFT JOIN auctions a ON a.stream_id = ls.id
                                WHERE ls.host_id = :uid
                                  AND ls.started_at >= NOW() - INTERVAL '90 days'
                                  AND ls.ended_at IS NOT NULL
                                GROUP BY ls.id, ls.started_at
                            )
                            SELECT utc_dow, utc_hour::int,
                                   COUNT(*)                                                              AS stream_count,
                                   COALESCE(SUM(won_auctions)::float/NULLIF(SUM(total_auctions),0), 0)  AS conv_rate,
                                   SUM(won_auctions)                                                     AS total_wins
                            FROM stream_auctions
                            GROUP BY utc_dow, utc_hour
                            HAVING COUNT(*) >= 2
                            ORDER BY conv_rate DESC, total_wins DESC
                            LIMIT 5
                        """),
                            {"uid": uid},
                        )
                        rows_bst = result.fetchall()

                    slots = []
                    for r in rows_bst:
                        utc_dow = int(r.utc_dow)
                        utc_hour = int(r.utc_hour)
                        tr_hour = (utc_hour + 3) % 24
                        tr_dow = (utc_dow + 1) % 7 if utc_hour + 3 >= 24 else utc_dow
                        slots.append(
                            {
                                "day": days_labels[tr_dow],
                                "hour_range": f"{tr_hour:02d}:00 - {tr_hour + 3:02d}:00",
                                "utc_day_of_week": utc_dow,
                                "utc_hour_start": utc_hour,
                                "stream_count": int(r.stream_count),
                                "conversion_rate": round(float(r.conv_rate) * 100, 1),
                                "total_wins": int(r.total_wins),
                                "confidence": "high"
                                if int(r.stream_count) >= 5
                                else ("medium" if int(r.stream_count) >= 3 else "low"),
                            }
                        )

                    if slots:
                        best = slots[0]
                        rec = (
                            t_bst.get(
                                "proBestStreamRec",
                                "{day} {hours} saatlerinde %{rate} dönüşüm oranıyla en iyi performansı gösteriyorsunuz.",
                            )
                            .replace("{day}", best["day"])
                            .replace("{hours}", best["hour_range"])
                            .replace("{rate}", f"{best['conversion_rate']:.1f}")
                        )
                        bst_data = {"slots": slots, "recommendation": rec}
                    else:
                        bst_data = {"slots": [], "recommendation": t_bst.get("proNotEnoughStreamData", "")}

                    await redis.setex(f"cache:best_stream_time:{uid}:{loc}", TTL, _json_dumps_safe(bst_data))
                    bst_ok += 1
                except Exception as e:
                    logger.warning("[AnalyticsCache] best_stream_time uid=%d locale=%s başarısız: %s", uid, loc, e)

        logger.info(
            "[AnalyticsCache] precompute tamamlandı | kullanıcı=%d insights=%d metrics=%d bst=%d",
            len(premium_rows),
            insights_ok,
            metrics_ok,
            bst_ok,
        )

        # ── Stale key cleanup — PRO olmayan kullanıcıların key'lerini sil ─────
        # Pattern: cache:sub_insights:*, cache:sub_metrics:*, cache:best_stream_time:*
        stale_deleted = 0
        for pattern in ("cache:sub_insights:*", "cache:sub_metrics:*", "cache:best_stream_time:*"):
            try:
                cursor = 0
                while True:
                    cursor, keys = await redis.scan(cursor, match=pattern, count=100)
                    for key in keys:
                        # Key formatından uid çıkar: cache:sub_metrics:{uid}
                        parts = key.split(":")
                        try:
                            uid_str = parts[2]
                            key_uid = int(uid_str)
                        except (IndexError, ValueError):
                            continue
                        if key_uid not in premium_uids:
                            await redis.delete(key)
                            stale_deleted += 1
                    if cursor == 0:
                        break
            except Exception as e:
                logger.warning("[AnalyticsCache] stale key cleanup pattern=%s başarısız: %s", pattern, e)

        if stale_deleted:
            logger.info("[AnalyticsCache] stale key temizlendi: %d adet", stale_deleted)

        await _agent_ok(ctx, "precompute_premium_user_analytics_task")

    except Exception as exc:
        logger.error("[AnalyticsCache] precompute_premium_user_analytics başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


# ── nodeData Lambda Architecture ─────────────────────────────────────────────
# Aşağıdaki 6 task yalnızca nodeData'da çalışır (EDGE_NODE_ID=nodeData).
# Her gece 00:05–00:50 UTC: CH → Redis ön-hesaplama.
# node1 API'si bu key'leri okur; CH'a canlı sorgu gitmez.


async def precompute_lambda_hesitations_task(ctx: dict) -> None:
    """00:05 — Son 24s hesitation sayılarını listing başına Redis'e yazar."""
    import json as _json

    from app.database_clickhouse import get_clickhouse_client
    from app.utils.redis_client import get_redis

    TTL = 90000  # 25 saat
    try:
        ch = await get_clickhouse_client()
        redis = await get_redis()
        if ch is None:
            logger.warning("[Lambda] hesitations: CH circuit open, atlanıyor")
            return

        result = await ch.query("""
            SELECT item_id, countIf(event_type = 'bid_hesitation') AS cnt
            FROM user_events
            WHERE timestamp >= now() - INTERVAL 1 DAY
              AND item_type = 'listing'
            GROUP BY item_id
            HAVING cnt > 0
        """)
        pipe = redis.pipeline()
        for row in result.result_rows:
            item_id, cnt = int(row[0]), int(row[1])
            pipe.setex(
                f"lambda:hesitations:{item_id}",
                TTL,
                _json.dumps({"count": cnt, "ts": __import__("time").time()}),
            )
        await pipe.execute()
        logger.info("[Lambda] hesitations: %d listing yazıldı", len(result.result_rows))
        await _agent_ok(ctx, "precompute_lambda_hesitations_task")
    except Exception as exc:
        logger.error("[Lambda] hesitations başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def precompute_lambda_engagement_task(ctx: dict) -> None:
    """00:10 — Son 24s engagement (view/like/bid/share) listing başına Redis'e yazar."""
    import json as _json
    import time as _time

    from app.database_clickhouse import get_clickhouse_client
    from app.utils.redis_client import get_redis

    TTL = 90000
    try:
        ch = await get_clickhouse_client()
        redis = await get_redis()
        if ch is None:
            logger.warning("[Lambda] engagement: CH circuit open, atlanıyor")
            return

        result = await ch.query("""
            SELECT
                item_id,
                countIf(event_type = 'view')           AS views,
                countIf(event_type = 'like')           AS likes,
                countIf(event_type = 'listing_bid')    AS bids,
                countIf(event_type = 'share')          AS shares
            FROM user_events
            WHERE timestamp >= now() - INTERVAL 1 DAY
              AND item_type = 'listing'
            GROUP BY item_id
        """)
        pipe = redis.pipeline()
        for row in result.result_rows:
            item_id = int(row[0])
            views, likes, bids, shares = int(row[1]), int(row[2]), int(row[3]), int(row[4])
            score = views + likes * 3 + bids * 5 + shares * 2
            pipe.setex(
                f"lambda:engagement:{item_id}",
                TTL,
                _json.dumps({
                    "views": views, "likes": likes, "bids": bids,
                    "shares": shares, "score": score,
                    "ts": _time.time(),
                }),
            )
        await pipe.execute()
        logger.info("[Lambda] engagement: %d listing yazıldı", len(result.result_rows))
        await _agent_ok(ctx, "precompute_lambda_engagement_task")
    except Exception as exc:
        logger.error("[Lambda] engagement başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def precompute_lambda_audience_task(ctx: dict) -> None:
    """00:20 — Son 24s kategori affinite skorlarını user başına Redis'e yazar."""
    import json as _json
    import time as _time

    from app.database_clickhouse import get_clickhouse_client
    from app.utils.redis_client import get_redis

    TTL = 90000
    try:
        ch = await get_clickhouse_client()
        redis = await get_redis()
        if ch is None:
            logger.warning("[Lambda] audience: CH circuit open, atlanıyor")
            return

        result = await ch.query("""
            SELECT user_id, category, count() AS cnt
            FROM search_events
            WHERE timestamp >= now() - INTERVAL 1 DAY
              AND category != ''
            GROUP BY user_id, category
            ORDER BY user_id, cnt DESC
        """)

        # Kullanıcı başına max 10 kategori
        from collections import defaultdict
        user_cats: dict[int, list[dict]] = defaultdict(list)
        for row in result.result_rows:
            uid, cat, cnt = int(row[0]), str(row[1]), int(row[2])
            if len(user_cats[uid]) < 10:
                user_cats[uid].append({"id": cat, "score": cnt})

        pipe = redis.pipeline()
        ts = _time.time()
        for uid, cats in user_cats.items():
            pipe.setex(
                f"lambda:audience:{uid}",
                TTL,
                _json.dumps({"categories": cats, "ts": ts}),
            )
        await pipe.execute()
        logger.info("[Lambda] audience: %d user yazıldı", len(user_cats))
        await _agent_ok(ctx, "precompute_lambda_audience_task")
    except Exception as exc:
        logger.error("[Lambda] audience başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def precompute_lambda_seller_stats_task(ctx: dict) -> None:
    """00:30 — Son 7 günlük seller etkileşim istatistiklerini Redis'e yazar."""
    import json as _json
    import time as _time

    from app.database_clickhouse import get_clickhouse_client
    from app.utils.redis_client import get_redis

    TTL = 90000
    try:
        ch = await get_clickhouse_client()
        redis = await get_redis()
        if ch is None:
            logger.warning("[Lambda] seller_stats: CH circuit open, atlanıyor")
            return

        # feed_analytics'te seller olarak listing sahibini user_id'den proxy yapamayız,
        # bu nedenle direct_sale_events'teki user_id'yi satıcı proxy olarak kullanıyoruz.
        result = await ch.query("""
            SELECT
                user_id,
                countIf(event_type = 'view')        AS views,
                countIf(event_type IN ('like','listing_bid','share')) AS engagements,
                countDistinctIf(item_id, event_type = 'listing_bid') AS active_listings
            FROM user_events
            WHERE timestamp >= now() - INTERVAL 7 DAY
              AND item_type = 'listing'
            GROUP BY user_id
        """)

        ds_result = await ch.query("""
            SELECT user_id,
                   countIf(event_type = 'completed') AS sales,
                   count() AS total_bids
            FROM direct_sale_events
            WHERE created_at >= now() - INTERVAL 7 DAY
            GROUP BY user_id
        """)
        ds_map: dict[int, dict] = {}
        for row in ds_result.result_rows:
            uid = int(row[0])
            ds_map[uid] = {"sales": int(row[1]), "total_bids": int(row[2])}

        pipe = redis.pipeline()
        ts = _time.time()
        for row in result.result_rows:
            uid = int(row[0])
            views, engagements, active = int(row[1]), int(row[2]), int(row[3])
            ds = ds_map.get(uid, {"sales": 0, "total_bids": 0})
            conversion = round(ds["sales"] / ds["total_bids"], 3) if ds["total_bids"] > 0 else 0.0
            pipe.setex(
                f"lambda:seller:{uid}",
                TTL,
                _json.dumps({
                    "views": views, "engagements": engagements,
                    "listings_active": active,
                    "conversion_rate": conversion,
                    "ts": ts,
                }),
            )
        await pipe.execute()
        logger.info("[Lambda] seller_stats: %d user yazıldı", len(result.result_rows))
        await _agent_ok(ctx, "precompute_lambda_seller_stats_task")
    except Exception as exc:
        logger.error("[Lambda] seller_stats başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def precompute_lambda_hot_leads_task(ctx: dict) -> None:
    """00:40 — Son 4 saatte yüksek hesitation+view gösteren listing'leri Redis'e yazar."""
    import json as _json
    import time as _time

    from app.database_clickhouse import get_clickhouse_client
    from app.utils.redis_client import get_redis

    TTL = 18000  # 5 saat — kısa pencere, daha hızlı bayat olur
    MAX_RESULTS = 500
    try:
        ch = await get_clickhouse_client()
        redis = await get_redis()
        if ch is None:
            logger.warning("[Lambda] hot_leads: CH circuit open, atlanıyor")
            return

        result = await ch.query(f"""
            SELECT
                item_id,
                countIf(event_type = 'bid_hesitation') AS hesitations,
                countIf(event_type = 'view')           AS views,
                (hesitations * 3 + views)              AS score
            FROM user_events
            WHERE timestamp >= now() - INTERVAL 4 HOUR
              AND item_type = 'listing'
            GROUP BY item_id
            HAVING hesitations >= 1
            ORDER BY score DESC
            LIMIT {MAX_RESULTS}
        """)

        hot_list = [
            {"listing_id": int(row[0]), "score": int(row[3])}
            for row in result.result_rows
        ]
        await redis.setex(
            "lambda:hot_leads",
            TTL,
            _json.dumps({"items": hot_list, "ts": _time.time()}),
        )
        logger.info("[Lambda] hot_leads: %d listing yazıldı", len(hot_list))
        await _agent_ok(ctx, "precompute_lambda_hot_leads_task")
    except Exception as exc:
        logger.error("[Lambda] hot_leads başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


async def precompute_lambda_ds_suggestions_task(ctx: dict) -> None:
    """00:50 — Son 7 günlük co-view pattern'ından benzer listing öneri listesi yazar."""
    import json as _json
    import time as _time

    from app.database_clickhouse import get_clickhouse_client
    from app.utils.redis_client import get_redis

    TTL = 90000
    MAX_SIMILAR = 20
    try:
        ch = await get_clickhouse_client()
        redis = await get_redis()
        if ch is None:
            logger.warning("[Lambda] ds_suggestions: CH circuit open, atlanıyor")
            return

        # Aynı kullanıcının 7 günde görüntülediği listing çiftleri → co-view skoru
        result = await ch.query(f"""
            SELECT
                a.item_id  AS item_a,
                b.item_id  AS item_b,
                count()    AS co_views
            FROM user_events AS a
            JOIN user_events AS b
              ON a.user_id = b.user_id
             AND a.item_id != b.item_id
             AND a.event_type = 'view'
             AND b.event_type = 'view'
             AND abs(dateDiff('minute', a.timestamp, b.timestamp)) <= 60
            WHERE a.timestamp >= now() - INTERVAL 7 DAY
              AND a.item_type = 'listing'
              AND b.item_type = 'listing'
            GROUP BY item_a, item_b
            HAVING co_views >= 2
            ORDER BY item_a, co_views DESC
            LIMIT 100000
        """)

        from collections import defaultdict
        similar: dict[int, list[int]] = defaultdict(list)
        for row in result.result_rows:
            item_a, item_b = int(row[0]), int(row[1])
            if len(similar[item_a]) < MAX_SIMILAR:
                similar[item_a].append(item_b)

        pipe = redis.pipeline()
        ts = _time.time()
        for item_id, sim_list in similar.items():
            pipe.setex(
                f"lambda:similar:{item_id}",
                TTL,
                _json.dumps({"similar": sim_list, "ts": ts}),
            )
        await pipe.execute()
        logger.info("[Lambda] ds_suggestions: %d listing yazıldı", len(similar))
        await _agent_ok(ctx, "precompute_lambda_ds_suggestions_task")
    except Exception as exc:
        logger.error("[Lambda] ds_suggestions başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


# ── Worker Ayarları ──────────────────────────────────────────────────────────

# schedule.yaml'daki batch job isimleri → fonksiyon eşlemesi
# Sürekli görevler (flush_interactions, cleanup_stale_streams, vb.) buraya girmez
_SCHEDULE_FUNCTIONS = {
    "cleanup_old_notifications_task": cleanup_old_notifications_task,
    "cleanup_old_stream_likes_task": cleanup_old_stream_likes_task,
    "compute_seller_badges_task": compute_seller_badges_task,
    "calculate_user_budgets_task": calculate_user_budgets_task,
    "compute_trust_scores_task": compute_trust_scores_task,
    "compute_user_interests_task": compute_user_interests_task,
    "compute_trending_categories_task": compute_trending_categories_task,
    "compute_user_condition_preferences_task": compute_user_condition_preferences_task,
    "sync_pg_to_clickhouse_task": sync_pg_to_clickhouse_task,
    "compute_analytics_cache_task": compute_analytics_cache_task,
    "precompute_premium_user_analytics_task": precompute_premium_user_analytics_task,
    "populate_foryou_feed_task": populate_foryou_feed_task,
    "compute_trending_listings_task": compute_trending_listings_task,
    "process_churn_and_airdrop": process_churn_and_airdrop,
    "optimize_notification_timing_task": optimize_notification_timing_task,
    "deactivate_expired_listings_task": deactivate_expired_listings_task,
    "delete_expired_inactive_listings_task": delete_expired_inactive_listings_task,
    "notify_listing_expiry_task": notify_listing_expiry_task,
    "notify_post_sale_rating_task": notify_post_sale_rating_task,
    "cleanup_old_impressions_task": cleanup_old_impressions_task,
    "rebuild_faiss_index_task": rebuild_faiss_index_task,
    "nsfw_backfill_task": nsfw_backfill_task,
    "backfill_listing_embeddings_task": backfill_listing_embeddings_task,
    "hesitation_retarget_task": hesitation_retarget_task,
    "cleanup_old_media_messages_task": cleanup_old_media_messages_task,
    "cleanup_hidden_messages_task": cleanup_hidden_messages_task,
    "cleanup_old_analytics_task": cleanup_old_analytics_task,
    "cleanup_old_user_interactions_task": cleanup_old_user_interactions_task,
    "cleanup_old_stream_viewers_task": cleanup_old_stream_viewers_task,
    "cleanup_old_calls_task": cleanup_old_calls_task,
    "cleanup_old_listing_offers_task": cleanup_old_listing_offers_task,
    "cleanup_empty_message_threads_task": cleanup_empty_message_threads_task,
    "cleanup_inactive_search_alerts_task": cleanup_inactive_search_alerts_task,
    "compute_influence_scores_task": compute_influence_scores_task,
    "update_tcmb_rates_task": update_tcmb_rates_task,
    "cleanup_old_exchange_rates_task": cleanup_old_exchange_rates_task,
    "cleanup_old_streams_task": cleanup_old_streams_task,
    "archive_old_dm_task": archive_old_dm_task,
    # ── Wallet görevleri ─────────────────────────────────────────────────────
    "daily_financial_reconciliation_task": daily_financial_reconciliation_task,
    "reset_monthly_withdrawal_quota_task": reset_monthly_withdrawal_quota_task,
    "release_pending_earnings_task": release_pending_earnings_task,
    "check_expired_pro_users_task": check_expired_pro_users_task,
    "notify_subscription_expiry_task": notify_subscription_expiry_task,
    "notify_pending_referral_bonuses_task": notify_pending_referral_bonuses_task,
    "cleanup_old_stream_chat_messages_task": cleanup_old_stream_chat_messages_task,
    # NOT: ML eğitim, lambda precompute ve compute batch görevleri nodeData
    # WorkerSettingsNodeData'da tanımlıdır — bu worker'dan kaldırıldı.
}


async def refresh_i18n_cache_task(ctx: dict) -> None:
    """Periyodik i18n bellek önbelleği yenileme — WorkerSettings cron'u tarafından her 4 dakikada çağrılır."""
    from app.utils.i18n import preload_i18n_cache

    await preload_i18n_cache()
    await _agent_ok(ctx, "refresh_i18n_cache_task")


async def flush_clickhouse_buffers_task(ctx: dict) -> None:
    """ClickHouse Redis buffer'larını diske yazar — her 30sn'de bir, tek worker (SRE-12)."""
    from app.database_clickhouse import flush_all_buffers

    await flush_all_buffers()
    await _agent_ok(ctx, "flush_clickhouse_buffers_task")


async def direct_sale_overdue_check_task(ctx: dict) -> None:
    """Süresi dolmuş sold_out satışları ended'a geçirir — her 10sn'de bir, tek worker (SRE-12)."""
    from app.use_cases.direct_sales.direct_sale_scheduler import _process_overdue_sales

    await _process_overdue_sales()
    await _agent_ok(ctx, "direct_sale_overdue_check_task")


# ── Task: Admin Toplu Push Bildirimi (SRE-77) ────────────────────────────────


async def admin_broadcast_push_task(
    ctx: dict,
    title: str,
    body: str,
) -> None:
    """
    Admin toplu push bildirimi — HTTP handler'dan ayrılmış ARQ worker görevi.

    Aktif kullanıcıların FCM token'larını çekip Firebase multicast API'si ile
    500'lük batch'ler halinde gönderir. 10.000 token için Uvicorn'ı bloke etmek
    yerine ~3-5 saniyede tamamlanır.
    """
    from sqlalchemy import select as _select

    from app.core.di import container
    from app.core.ports.push_notification_port import PushNotificationPort
    from app.database import AsyncSessionLocal
    from app.models.enums import UserStatus
    from app.models.user import User

    try:
        async with AsyncSessionLocal() as db:
            res = await db.execute(
                _select(User.fcm_token.distinct()).where(
                    User.fcm_token.isnot(None),
                    User.status == UserStatus.ACTIVE,
                )
            )
            tokens = [r[0] for r in res.all() if r[0]]

        if not tokens:
            logger.info("[AdminBroadcast] Push token yok — atlandı")
            return

        BATCH = 500
        push_port = container.resolve(PushNotificationPort)
        total_success = 0
        total_failure = 0

        for i in range(0, len(tokens), BATCH):
            batch = tokens[i : i + BATCH]
            result = await push_port.send_multicast(
                tokens=batch,
                title=title,
                body=body,
                data={"type": "admin_broadcast"},
            )
            total_success += result.get("success", 0)
            total_failure += result.get("failure", 0)

        logger.info(
            "[AdminBroadcast] Toplu push tamamlandı | total=%d success=%d failure=%d",
            len(tokens),
            total_success,
            total_failure,
        )
    except Exception as exc:
        logger.error("[AdminBroadcast] Toplu push başarısız | %s", exc, exc_info=True)
        capture_exception(exc)
        raise


class WorkerSettings:
    """
    `arq app.worker.WorkerSettings` komutuyla başlatılır.

    Redis bağlantısı projenin REDIS_URL config'inden alınır.
    max_jobs: Aynı anda çalışabilecek maksimum task sayısı.
    job_timeout: Tek bir task'ın zaman aşımı (saniye).
    keep_result: Tamamlanan task sonuçlarının Redis'te tutulma süresi.
    """

    functions: ClassVar[list] = [
        send_verification_email_task,
        send_welcome_email_task,
        send_push_notification_task,
        process_lead_blast_task,
        batch_delete_minio_objects_task,
        cleanup_expired_stories_task,
        cleanup_old_notifications_task,
        cleanup_old_analytics_task,
        cleanup_old_stream_likes_task,
        cleanup_old_stream_chat_messages_task,
        cleanup_old_stream_viewers_task,
        cleanup_hidden_messages_task,
        cleanup_old_media_messages_task,
        compute_user_interests_task,
        compute_user_condition_preferences_task,
        cleanup_old_impressions_task,
        generate_listing_embedding_task,
        flush_interactions_to_db,
        update_user_preference_embedding,
        calculate_user_budgets_task,
        send_smart_auction_alerts,
        sync_ad_campaigns_task,
        process_churn_and_airdrop,
        cleanup_hype_highlights_task,
        cleanup_old_user_interactions_task,
        deactivate_expired_listings_task,
        delete_expired_inactive_listings_task,
        notify_listing_expiry_task,
        notify_post_sale_rating_task,
        compute_seller_badges_task,
        compute_trending_categories_task,
        send_budget_match_notifications_task,
        invalidate_swipe_live_configs_task,
        sync_swipelive_interests_task,
        backfill_listing_embeddings_task,
        reembed_condition_listings_task,
        compute_listing_quality_score_task,
        backfill_listing_quality_scores_task,
        optimize_notification_timing_task,
        nsfw_check_task,
        nsfw_backfill_task,
        rebuild_faiss_index_task,
        cleanup_stale_streams_task,
        retry_failed_chat_dumps_task,
        auto_close_stream_if_host_absent_task,
        auto_close_if_host_still_bg_task,
        delayed_close_stream_task,
        delayed_call_timeout_task,
        invite_timeout_task,
        cleanup_ghost_calls_task,
        send_telegram_notification_task,
        hesitation_retarget_task,
        notify_hot_listing_task,
        compute_trust_scores_task,
        compute_influence_scores_task,
        notify_outbid_task,
        notify_auction_losers_task,
        populate_foryou_feed_task,
        expire_recordings_task,
        archive_recordings_task,
        notify_new_recordings_task,
        archive_old_dm_task,
        compute_analytics_cache_task,
        precompute_premium_user_analytics_task,
        sync_pg_to_clickhouse_task,
        # ── Wallet görevleri ─────────────────────────────────────────────
        release_pending_earnings_task,
        daily_financial_reconciliation_task,
        reset_monthly_withdrawal_quota_task,
        check_expired_pro_users_task,
        process_store_notification_task,
        notify_pending_referral_bonuses_task,
        # ── i18n bellek yenileme ──────────────────────────────────────
        refresh_i18n_cache_task,
        # ── Scheduler görevleri (main.py'dan taşındı — SRE-12) ───────────────
        flush_clickhouse_buffers_task,
        direct_sale_overdue_check_task,
        # ── Toplu bildirim (critical değil — SRE-93) ─────────────────────────
        send_stream_started_notifications,
        admin_broadcast_push_task,
    ]
    # NOT: Lambda precompute, ML eğitim görevleri WorkerSettingsNodeData'dadır.

    cron_jobs: ClassVar[list] = [
        # ── Sürekli görevler (schedule.yaml dışında, sabit) ──────────────────
        # Her saat başında
        cron(cleanup_expired_stories_task, minute=0),
        cron(cleanup_hype_highlights_task, minute=0),
        # Her saat :45
        cron(backfill_listing_quality_scores_task, minute=45),
        # Her 15 dakikada
        cron(cleanup_ghost_calls_task, minute={0, 15, 30, 45}),
        cron(invalidate_swipe_live_configs_task, minute={5, 20, 35, 50}),
        cron(check_search_alerts_task, minute={0, 15, 30, 45}),
        # Her 20 dakikada
        cron(sync_swipelive_interests_task, minute={0, 20, 40}),
        # Her 10 dakikada
        cron(sync_ad_campaigns_task, minute={0, 10, 20, 30, 40, 50}),
        # Her 30 saniyede — ClickHouse buffer flush (main.py'dan taşındı — SRE-12)
        cron(flush_clickhouse_buffers_task, second={0, 30}),
        # Her 10 saniyede — direct sale overdue geçiş (main.py'dan taşındı — SRE-12)
        cron(direct_sale_overdue_check_task, second=set(range(0, 60, 10))),
        # Her 5 dakikada
        cron(flush_interactions_to_db, minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55}),
        # Her 4 dakikada — i18n bellek önbelleği yenileme (ARQ worker süreci)
        cron(refresh_i18n_cache_task, minute=set(range(0, 60, 4))),
        # Her 2 dakikada
        cron(cleanup_stale_streams_task, minute=set(range(0, 60, 2))),
        # Her 30 dakikada — stream kayıt yaşam döngüsü
        cron(expire_recordings_task, minute={0, 30}),
        cron(archive_recordings_task, minute={15, 45}),
        # minio_backup (05:30) biter, 05:45'te bildirim gönder — günde 1 kez
        cron(notify_new_recordings_task, hour=5, minute=45),
        # Her 30 dakikada — finalize sırasında başarısız olan chat dump'larını yeniden dene
        cron(retry_failed_chat_dumps_task, minute={0, 30}),
        # ── Batch görevler — schedule.yaml'dan okunur ─────────────────────────
        *build_cron_jobs(_SCHEDULE_FUNCTIONS),
    ]

    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    queue_name = "default"

    max_jobs = 20
    job_timeout = 300  # 5 dakika — bulk delete sorguları için artırıldı
    keep_result = 3600  # 1 saat — hata ayıklama için sonuçlar saklı tutulur
    max_tries = 3  # başarısız task'lar 3 kez yeniden denenir

    @staticmethod
    async def on_startup(ctx: dict) -> None:

        from app.core.di import init_di
        from app.core.task_queue import set_pool
        from app.logging_config import setup_logging
        from app.utils.i18n import preload_i18n_cache

        setup_logging()
        init_di()
        set_pool(ctx["redis"])
        await preload_i18n_cache()

    @staticmethod
    async def on_shutdown(_ctx: dict) -> None:
        from app.database import engine
        from app.database_clickhouse import close_clickhouse

        await close_clickhouse()
        if engine is not None:
            await engine.dispose()


class WorkerSettingsCritical:
    """
    Bulkhead — Kritik görev worker'ı.

    Sadece kullanıcıya doğrudan dokunan görevleri işler:
    push bildirimleri, outbid, loser cascade.

    Başlatmak için ayrı bir process:
        arq app.worker.WorkerSettingsCritical

    Systemd örneği: /etc/systemd/system/teqlif-worker-critical.service
    """

    functions: ClassVar[list] = [
        send_push_notification_task,
        notify_outbid_task,
        notify_auction_losers_task,
        send_smart_auction_alerts,
        send_budget_match_notifications_task,
        send_telegram_notification_task,
        notify_hot_listing_task,
    ]

    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    queue_name = "critical"

    max_jobs = 50  # Push notification'lar I/O bound — 50 concurrent güvenli
    job_timeout = 30  # 30sn — push gönderimi uzun sürmez
    keep_result = 600
    max_tries = 5  # Kritik task'lar daha fazla retry

    @staticmethod
    async def on_startup(ctx: dict) -> None:
        from app.core.di import init_di
        from app.core.task_queue import set_pool
        from app.logging_config import setup_logging
        from app.utils.i18n import preload_i18n_cache

        setup_logging()
        init_di()
        set_pool(ctx["redis"])
        await preload_i18n_cache()

    @staticmethod
    async def on_shutdown(_ctx: dict) -> None:
        from app.database import engine

        await engine.dispose()


class WorkerSettingsVideo:
    """
    Bulkhead — Video işleme worker'ı.

    CPU-yoğun FFmpeg concat görevlerini default worker'dan izole eder.
    max_jobs=2 ile aynı anda en fazla 2 FFmpeg süreci çalışır; sunucu CPU'su boğulmaz.
    job_timeout=1800 (30 dk) ile uzun yayın concat işlemleri zamanında tamamlanır.

    Başlatmak için ayrı bir process:
        arq app.worker.WorkerSettingsVideo

    Systemd: deploy/scale/V2.1/node1/systemd/teqlif-worker-video.service
    """

    functions: ClassVar[list] = [
        stream_concat_task,
        capture_hype_highlight,
        process_listing_video_task,
        process_story_video_task,
        generate_dm_video_thumbnail_task,
    ]

    cron_jobs: ClassVar[list] = [
        cron(stream_concat_task, minute=set(range(0, 60, 2))),
    ]

    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    queue_name = "video"

    max_jobs = 2  # FFmpeg CPU'yu boğmasın — aynı anda maks 2 concat
    job_timeout = 1800  # 30 dakika — uzun yayın concat için yeterli
    keep_result = 3600
    max_tries = 2  # 1 retry yeterli; pahalı işlemi üçüncü kez denemek anlamsız

    @staticmethod
    async def on_startup(ctx: dict) -> None:
        from app.core.di import init_di
        from app.core.task_queue import set_pool
        from app.logging_config import setup_logging
        from app.utils.i18n import preload_i18n_cache

        setup_logging()
        init_di()
        set_pool(ctx["redis"])
        await preload_i18n_cache()

    @staticmethod
    async def on_shutdown(_ctx: dict) -> None:
        from app.database import engine

        await engine.dispose()


class WorkerSettingsNodeData:
    """
    nodeData — Data Plane worker.

    Maintenance window sırası (UTC):
      PHASE 0  00:05-00:50  Lambda precompute × 6      (CH → Redis)
      PHASE 1  02:30-02:45  Analytics CH cache × 2     (CH+PG → Redis)
      PHASE 2  03:20-04:20  PG compute batch × 9       (PG → Redis)
      PHASE 3  05:00-06:30  ML eğitim × 4              (CH+PG → model → rsync → node1)

    Bağlantılar:
      ClickHouse : 127.0.0.1:8123 (lokal)
      Redis      : 10.10.0.1:6379 (node1 WireGuard)
      PostgreSQL : 10.10.0.1:5432 (node1 WireGuard, DATABASE_URL env'den)

    Başlatmak için:
        arq app.worker.WorkerSettingsNodeData

    Systemd: deploy/scale/V2.1/nodeData/systemd/teqlif-worker.service
    """

    # ── PHASE 0: Lambda precompute (CH → Redis) ──────────────────────────────
    _LAMBDA_FUNCTIONS: ClassVar[dict] = {
        "precompute_lambda_hesitations_task":    precompute_lambda_hesitations_task,
        "precompute_lambda_engagement_task":     precompute_lambda_engagement_task,
        "precompute_lambda_audience_task":       precompute_lambda_audience_task,
        "precompute_lambda_seller_stats_task":   precompute_lambda_seller_stats_task,
        "precompute_lambda_hot_leads_task":      precompute_lambda_hot_leads_task,
        "precompute_lambda_ds_suggestions_task": precompute_lambda_ds_suggestions_task,
    }

    # ── PHASE 1-2: Analytics + PG compute batch (CH+PG → Redis) ─────────────
    _COMPUTE_FUNCTIONS: ClassVar[dict] = {
        "compute_analytics_cache_task":              compute_analytics_cache_task,
        "precompute_premium_user_analytics_task":    precompute_premium_user_analytics_task,
        "compute_seller_badges_task":                compute_seller_badges_task,
        "calculate_user_budgets_task":               calculate_user_budgets_task,
        "compute_trust_scores_task":                 compute_trust_scores_task,
        "compute_user_interests_task":               compute_user_interests_task,
        "compute_trending_categories_task":          compute_trending_categories_task,
        "compute_user_condition_preferences_task":   compute_user_condition_preferences_task,
        "compute_trending_listings_task":            compute_trending_listings_task,
        "optimize_notification_timing_task":         optimize_notification_timing_task,
    }

    # ── PHASE 3: ML eğitim (CH+PG → model → rsync → node1) ──────────────────
    _ML_FUNCTIONS: ClassVar[dict] = {
        "run_ml_training_pipeline_task":    run_ml_training_pipeline_task,
        "train_bpr_task":                   train_bpr_task,
        "train_item2vec_task":              train_item2vec_task,
        "train_feed_als_task":              train_feed_als_task,
        "train_swipe_live_als_task":        train_swipe_live_als_task,
        "train_kmeans_cold_start_task":     train_kmeans_cold_start_task,
        "train_churn_model_task":           train_churn_model_task,
        "train_listing_quality_model_task": train_listing_quality_model_task,
    }

    functions: ClassVar[list] = [
        *_LAMBDA_FUNCTIONS.values(),
        *_COMPUTE_FUNCTIONS.values(),
        *_ML_FUNCTIONS.values(),
        flush_clickhouse_buffers_task,
        refresh_i18n_cache_task,
    ]

    cron_jobs: ClassVar[list] = [
        cron(flush_clickhouse_buffers_task, second={0, 30}),
        cron(refresh_i18n_cache_task, minute=set(range(0, 60, 4))),
        *build_cron_jobs(_LAMBDA_FUNCTIONS),
        *build_cron_jobs({**_COMPUTE_FUNCTIONS, **_ML_FUNCTIONS}),
    ]

    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    queue_name = "nodedata"

    max_jobs = 6        # I/O-bound compute batch'ler için 4'ten 6'ya çıkarıldı;
    job_timeout = 7200  # ML pipeline ~6 saat — 2 saat yeterli değil
    keep_result = 3600
    max_tries = 2

    @staticmethod
    async def on_startup(ctx: dict) -> None:
        from app.core.task_queue import set_pool
        from app.logging_config import setup_logging
        from app.utils.i18n import preload_i18n_cache

        setup_logging()
        set_pool(ctx["redis"])
        await preload_i18n_cache()
        # ML catchup buraya ait: run_ml_training_pipeline_task bu queue'da (nodedata) kayıtlı.
        # WorkerSettings (default queue) içinde çağrılıyordu → "not found" hatasına yol açıyordu.
        fire_and_forget(_catchup_ml_pipeline_if_missed(ctx))

    @staticmethod
    async def on_shutdown(_ctx: dict) -> None:
        from app.database_clickhouse import close_clickhouse

        await close_clickhouse()
