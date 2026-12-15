"""
Auto-Highlights — Hype skoru 90'ı aştığında canlı yayından 15 saniyelik kesit kaydeder.

Akış:
  1. DB'den odanın yetkili LiveKit URL'ini al (live_streams.livekit_url)
  2. livekit_subscriber.py'yi /opt/teqlif-agent/venv/bin/python ile subprocess olarak çalıştır
     — --stop-after 15 ile 15 saniye VP8+Opus MKV üretir
  3. FFmpeg ile MKV → libx264+AAC+faststart MP4 encode
  4. MinIO'ya yükle, geçici dosyaları sil
  5. Listings tablosuna geçici highlight kaydı ekle (expires_at = +2 saat)

ARQ video kuyruğunda çalışır (WorkerSettingsVideo, node1).
Tüm hatalar yumuşak yakalanır — yayın hiçbir zaman bu görev yüzünden etkilenmez.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core.logger import get_logger

logger = get_logger(__name__)

_CAPTURE_SECONDS = 15
_SUBSCRIBER_TIMEOUT = _CAPTURE_SECONDS + 45  # bağlanma + kayıt + kapanış payı
_ENCODE_TIMEOUT = 120
# teqlif-agent venv — livekit.rtc + av + numpy burada kurulu
_SUBSCRIBER_PYTHON = "/opt/teqlif-agent/venv/bin/python"
_SUBSCRIBER_SCRIPT = Path("/var/www/teqlif.com/deploy/scale/V2.1/teqlif-agent/livekit_subscriber.py")


async def _get_stream_livekit_url(room_id: int) -> str | None:
    """DB'den odanın yetkili LiveKit node URL'ini döner (live_streams.livekit_url)."""
    from sqlalchemy import text

    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        row = await db.execute(
            text("SELECT livekit_url FROM live_streams WHERE id = :id"),
            {"id": room_id},
        )
        r = row.fetchone()
        return r[0] if r else None


async def _run_livekit_subscriber(
    ws_url: str,
    room_name: str,
    room_id: int,
    mkv_path: str,
) -> bool:
    """livekit_subscriber.py'yi teqlif-agent venv ile subprocess olarak çalıştırır."""
    from app.config import settings

    if not _SUBSCRIBER_SCRIPT.is_file():
        logger.warning("[Highlight] livekit_subscriber.py bulunamadı: %s", _SUBSCRIBER_SCRIPT)
        return False

    identity = f"hl-{room_id}-{os.urandom(3).hex()}"
    cmd = [
        _SUBSCRIBER_PYTHON,
        str(_SUBSCRIBER_SCRIPT),
        "--room",
        room_name,
        "--ws-url",
        ws_url,
        "--api-key",
        settings.livekit_api_key,
        "--api-secret",
        settings.livekit_api_secret,
        "--output",
        mkv_path,
        "--stop-after",
        str(_CAPTURE_SECONDS),
        "--identity",
        identity,
    ]

    logger.info("[Highlight] Subscriber başlatılıyor | room_id=%s ws=%s", room_id, ws_url)
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=_SUBSCRIBER_TIMEOUT)
        if proc.returncode != 0:
            err = (stderr or b"").decode(errors="replace")[-500:]
            logger.warning(
                "[Highlight] Subscriber başarısız | room_id=%s rc=%s | %s",
                room_id,
                proc.returncode,
                err,
            )
            return False
    except TimeoutError:
        logger.warning("[Highlight] Subscriber timeout | room_id=%s", room_id)
        with contextlib.suppress(Exception):
            proc.kill()
        return False
    except Exception as exc:
        logger.warning("[Highlight] Subscriber hata | room_id=%s | %s", room_id, exc)
        return False

    if not Path(mkv_path).exists() or Path(mkv_path).stat().st_size < 1024:
        logger.warning("[Highlight] MKV dosyası boş veya yok | room_id=%s", room_id)
        return False

    logger.info("[Highlight] MKV kaydedildi | room_id=%s", room_id)
    return True


async def _encode_highlight(mkv_path: str, mp4_path: str, room_id: int) -> bool:
    """VP8+Opus MKV → libx264+AAC+faststart MP4 encode."""
    cmd = [
        "nice",
        "-n",
        "19",
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-i",
        mkv_path,
        "-vf",
        "scale=-2:720",
        "-c:v",
        "libx264",
        "-crf",
        "23",
        "-preset",
        "fast",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        "-y",
        mp4_path,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=_ENCODE_TIMEOUT)
        if proc.returncode != 0:
            err = (stderr or b"").decode(errors="replace")[-300:]
            logger.warning(
                "[Highlight] FFmpeg encode başarısız | room_id=%s rc=%s | %s",
                room_id,
                proc.returncode,
                err,
            )
            return False
    except TimeoutError:
        logger.warning("[Highlight] FFmpeg encode timeout | room_id=%s", room_id)
        with contextlib.suppress(Exception):
            proc.kill()
        return False
    except Exception as exc:
        logger.warning("[Highlight] FFmpeg encode hata | room_id=%s | %s", room_id, exc)
        return False

    logger.info("[Highlight] MP4 encode tamam | room_id=%s", room_id)
    return True


async def _upload_highlight(local_path: str, room_id: int) -> str:
    """Yerel MP4 dosyasını MinIO'ya yükler ve public URL döner."""
    from app.services import storage_service as storage

    key = f"highlights/highlight_{room_id}.mp4"
    url = await storage.upload_file(key, local_path, "video/mp4")
    logger.info("[Highlight] MinIO'ya yüklendi | room_id=%s key=%s", room_id, key)
    return url


async def _insert_highlight_record(room_id: int, host_id: int, video_url: str) -> None:
    """Listings tablosuna geçici highlight satırı ekler."""
    from sqlalchemy import text

    from app.database import AsyncSessionLocal

    expires = datetime.now(UTC) + timedelta(hours=2)
    async with AsyncSessionLocal() as db:
        await db.execute(
            text("""
                INSERT INTO listings
                    (user_id, title, video_url, status,
                     is_highlight, active_room_id, expires_at, created_at)
                VALUES
                    (:uid, :title, :vurl, 'active',
                     TRUE, :rid, :exp, NOW())
                ON CONFLICT DO NOTHING
            """),
            {
                "uid": host_id,
                "title": f"Live Stream Highlight — Room {room_id}",
                "vurl": video_url,
                "rid": room_id,
                "exp": expires,
            },
        )
        await db.commit()
    logger.info("[Highlight] DB kaydı eklendi | room_id=%s expires=%s", room_id, expires)


async def process_listing_video_task(ctx: dict, video_key: str) -> None:
    """
    Ham ilan videosunu ARQ arka planında işler.

    Adımlar: MinIO indir → FFmpeg remux+AAC+faststart+60s → thumbnail →
    aynı key'e yeniden yükle → thumbnail key'e yükle →
    listings.thumbnail_url best-effort güncelle.

    ARQ video kuyruğunda çalışır (WorkerSettingsVideo, node1).
    """
    import os
    import shutil

    from app.constants.media_limits import LISTING_VIDEO_MAX_SECS
    from app.services import storage_service as storage

    logger.info("[VideoTask] İşleniyor | key=%s", video_key)

    raw_bytes = await storage.get_object_bytes(video_key)
    if not raw_bytes:
        logger.warning("[VideoTask] MinIO'da bulunamadı | key=%s", video_key)
        return

    import tempfile

    with tempfile.TemporaryDirectory() as tmp_dir:
        raw_path = os.path.join(tmp_dir, "src.mp4")
        with open(raw_path, "wb") as f:
            f.write(raw_bytes)
        del raw_bytes

        out_path = os.path.join(tmp_dir, "out.mp4")
        thumb_path = os.path.join(tmp_dir, "thumb.jpg")

        if not shutil.which("ffmpeg"):
            logger.warning("[VideoTask] ffmpeg bulunamadı | key=%s", video_key)
            return

        compress_cmd = [
            "nice",
            "-n",
            "10",
            "ffmpeg",
            "-y",
            "-i",
            raw_path,
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            "-t",
            str(int(LISTING_VIDEO_MAX_SECS)),
            out_path,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *compress_cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.communicate(), timeout=120)
            if proc.returncode != 0 or not os.path.exists(out_path):
                logger.warning("[VideoTask] FFmpeg remux başarısız | key=%s rc=%s", video_key, proc.returncode)
                return
        except Exception as exc:
            logger.warning("[VideoTask] FFmpeg remux hata | key=%s | %s", video_key, exc)
            return

        thumb_cmd = [
            "ffmpeg",
            "-y",
            "-i",
            out_path,
            "-ss",
            "0",
            "-frames:v",
            "1",
            "-q:v",
            "2",
            thumb_path,
        ]
        thumb_ok = False
        try:
            proc = await asyncio.create_subprocess_exec(
                *thumb_cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.communicate(), timeout=30)
            thumb_ok = os.path.exists(thumb_path)
        except Exception:
            pass

        try:
            await storage.upload_file(video_key, out_path, "video/mp4")
            logger.info("[VideoTask] İşlenmiş video yüklendi | key=%s", video_key)
        except Exception as exc:
            logger.error("[VideoTask] İşlenmiş video yüklenemedi | key=%s | %s", video_key, exc)
            return

        thumb_url = None
        if thumb_ok:
            key_stem = video_key.rsplit(".", 1)[0]
            thumb_key = f"{key_stem}_vthumb.jpg"
            try:
                thumb_url = await storage.upload_file(thumb_key, thumb_path, "image/jpeg")
                logger.info("[VideoTask] Thumbnail yüklendi | key=%s", thumb_key)
            except Exception as exc:
                logger.warning("[VideoTask] Thumbnail yüklenemedi | key=%s | %s", thumb_key, exc)

        # listings.video_thumbnail_url best-effort güncelle (listing henüz oluşturulmamışsa 0 satır etkilenir)
        # upload endpoint sync thumbnail döndürdüğü için bu sadece fallback — remuxed video'nun frame'i daha doğru
        if thumb_url:
            video_uuid = os.path.basename(video_key).split(".")[0]
            try:
                from sqlalchemy import text

                from app.database import AsyncSessionLocal

                async with AsyncSessionLocal() as db:
                    result = await db.execute(
                        text(
                            "UPDATE listings "
                            "SET video_thumbnail_url = :thumb "
                            "WHERE video_url LIKE :pattern "
                            "AND video_thumbnail_url IS NULL"
                        ),
                        {"thumb": thumb_url, "pattern": f"%{video_uuid}%"},
                    )
                    await db.commit()
                    logger.info(
                        "[VideoTask] video_thumbnail_url güncellendi | listings=%d | key=%s",
                        result.rowcount,
                        video_key,
                    )
            except Exception as exc:
                logger.warning("[VideoTask] video_thumbnail_url güncellenemedi | key=%s | %s", video_key, exc)

    logger.info("[VideoTask] Tamamlandı | key=%s", video_key)


async def capture_hype_highlight(ctx: dict, room_name: str, room_id: int, host_id: int) -> None:
    """
    LiveKit odasından 15 saniyelik kesit çeker, MinIO'ya yükler ve DB'ye kaydeder.

    ARQ video kuyruğunda (WorkerSettingsVideo, node1) çalışır.
    Herhangi bir adımda hata olursa sadece log bırakır, exception fırlatmaz.
    """
    from app.config import settings

    try:
        lk_url = await _get_stream_livekit_url(room_id)
        if not lk_url:
            lk_url = settings.edge_livekit_urls[0] if settings.edge_livekit_urls else ""
            logger.warning(
                "[Highlight] DB'de livekit_url yok, fallback | room_id=%s url=%s",
                room_id,
                lk_url,
            )
        if not lk_url:
            logger.warning("[Highlight] Yetkili LiveKit URL bulunamadı | room_id=%s", room_id)
            return
    except Exception as exc:
        logger.warning("[Highlight] URL elde edilemedi | room_id=%s | %s", room_id, exc)
        return

    mkv_fd, mkv_path = tempfile.mkstemp(suffix=".mkv", prefix=f"highlight_{room_id}_")
    os.close(mkv_fd)
    mp4_fd, mp4_path = tempfile.mkstemp(suffix=".mp4", prefix=f"highlight_{room_id}_")
    os.close(mp4_fd)

    try:
        if not await _run_livekit_subscriber(lk_url, room_name, room_id, mkv_path):
            return

        if not await _encode_highlight(mkv_path, mp4_path, room_id):
            return

        try:
            video_url = await _upload_highlight(mp4_path, room_id)
        except Exception as exc:
            logger.warning("[Highlight] MinIO yükleme başarısız | room_id=%s | %s", room_id, exc)
            return

        try:
            await _insert_highlight_record(room_id, host_id, video_url)
        except Exception as exc:
            logger.warning("[Highlight] DB kaydı başarısız | room_id=%s | %s", room_id, exc)
            try:
                from app.services import storage_service as storage

                await storage.delete_object(video_url)
            except Exception:
                pass
    finally:
        mkv_log = str(Path(mkv_path).with_suffix(".log"))
        for p in (mkv_path, mp4_path, mkv_log):
            with contextlib.suppress(OSError):
                os.unlink(p)


async def process_story_video_task(ctx: dict, story_id: int, raw_minio_key: str) -> None:
    """
    Ham story videosunu ARQ arka planında sıkıştırır.

    Adımlar:
      1. MinIO'dan ham videoyu indir
      2. FFmpeg: scale=-2:720, libx264, CRF 28, AAC 128k (nice -n 10)
      3. Thumbnail çıkar (0. kare, JPEG)
      4. Sıkıştırılmış videoyu aynı MinIO key'ine yeniden yükle
      5. Thumbnail'ı {stem}_thumb.jpg key'ine yükle
      6. stories tablosunu: thumbnail_url, status='ready' olarak güncelle

    ARQ video kuyruğunda çalışır (WorkerSettingsVideo, node1).
    Herhangi bir adımda hata olursa story silinmez; status='processing' kalır
    (cleanup_expired_stories 24 saatte temizler).
    """
    import shutil as _shutil

    from sqlalchemy import text

    from app.database import AsyncSessionLocal
    from app.services import storage_service as storage

    logger.info("[StoryTask] İşleniyor | story_id=%s key=%s", story_id, raw_minio_key)

    raw_bytes = await storage.get_object_bytes(raw_minio_key)
    if not raw_bytes:
        logger.warning("[StoryTask] MinIO'da bulunamadı | key=%s", raw_minio_key)
        return

    import tempfile

    with tempfile.TemporaryDirectory() as tmp_dir:
        raw_path = os.path.join(tmp_dir, "src.mp4")
        out_path = os.path.join(tmp_dir, "out.mp4")
        thumb_path = os.path.join(tmp_dir, "thumb.jpg")

        with open(raw_path, "wb") as f:
            f.write(raw_bytes)
        del raw_bytes

        if not _shutil.which("ffmpeg"):
            logger.warning("[StoryTask] ffmpeg bulunamadı | story_id=%s", story_id)
            return

        compress_cmd = [
            "nice",
            "-n",
            "10",
            "ffmpeg",
            "-y",
            "-i",
            raw_path,
            "-vf",
            "scale=-2:720",
            "-c:v",
            "libx264",
            "-crf",
            "28",
            "-preset",
            "fast",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            out_path,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *compress_cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.communicate(), timeout=120)
            if proc.returncode != 0 or not os.path.exists(out_path):
                logger.warning(
                    "[StoryTask] FFmpeg sıkıştırma başarısız | story_id=%s rc=%s",
                    story_id,
                    proc.returncode,
                )
                return
        except Exception as exc:
            logger.warning("[StoryTask] FFmpeg hata | story_id=%s | %s", story_id, exc)
            return

        thumb_cmd = [
            "ffmpeg",
            "-y",
            "-i",
            out_path,
            "-ss",
            "0",
            "-frames:v",
            "1",
            "-q:v",
            "2",
            thumb_path,
        ]
        thumb_ok = False
        try:
            proc = await asyncio.create_subprocess_exec(
                *thumb_cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.communicate(), timeout=30)
            thumb_ok = os.path.exists(thumb_path)
        except Exception:
            pass

        try:
            await storage.upload_file(raw_minio_key, out_path, "video/mp4")
            logger.info("[StoryTask] Sıkıştırılmış video yüklendi | story_id=%s key=%s", story_id, raw_minio_key)
        except Exception as exc:
            logger.error("[StoryTask] Video yüklenemedi | story_id=%s | %s", story_id, exc)
            return

        thumb_url = None
        if thumb_ok:
            key_stem = raw_minio_key.rsplit(".", 1)[0]
            thumb_key = f"{key_stem}_thumb.jpg"
            try:
                thumb_url = await storage.upload_file(thumb_key, thumb_path, "image/jpeg")
                logger.info("[StoryTask] Thumbnail yüklendi | story_id=%s key=%s", story_id, thumb_key)
            except Exception as exc:
                logger.warning("[StoryTask] Thumbnail yüklenemedi | story_id=%s | %s", story_id, exc)

        story_user_id: int | None = None
        story_expires_at: str | None = None
        try:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    text(
                        "UPDATE stories SET status = 'ready'"
                        + (", thumbnail_url = :thumb" if thumb_url else "")
                        + " WHERE id = :sid"
                    ),
                    {"sid": story_id, **({"thumb": thumb_url} if thumb_url else {})},
                )
                await db.commit()
                row = (await db.execute(
                    text("SELECT user_id, expires_at FROM stories WHERE id = :sid"),
                    {"sid": story_id},
                )).one_or_none()
                if row:
                    story_user_id = row[0]
                    story_expires_at = row[1].isoformat() if row[1] else None
            logger.info("[StoryTask] DB güncellendi | story_id=%s status=ready", story_id)
        except Exception as exc:
            logger.error("[StoryTask] DB güncellenemedi | story_id=%s | %s", story_id, exc)

        # Avatar durum cache + takipçi push
        if story_user_id and story_expires_at:
            try:
                from app.services.user_status_cache import on_story_ready

                await on_story_ready(story_user_id, story_expires_at)
            except Exception as exc:
                logger.warning("[StoryTask] user_status_cache push başarısız | story_id=%s | %s", story_id, exc)

    logger.info("[StoryTask] Tamamlandı | story_id=%s", story_id)
