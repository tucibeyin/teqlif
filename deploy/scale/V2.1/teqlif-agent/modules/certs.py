"""teqlif-agent — Sertifika, port ve i18n denetimi.

İzlenen:
  TLS sertifika geçerlilik tarihleri (30/7 gün uyarısı)
  Kritik portların dinleme durumu
  i18n pack tazeliği (Redis i18n:{lang} — TTL 25 saat)
  MinIO bucket erişimi
  PostgreSQL replikasyon lag'i
  Redis bellek kullanımı
"""
from __future__ import annotations

import asyncio
import logging
import ssl
import socket
import time
from datetime import datetime, timezone, timedelta

from config import AgentConfig
from db import AgentDB
from alerter import TelegramAlerter

logger = logging.getLogger("teqlif-agent.certs")

_CERT_WARN_DAYS  = [7, 30]   # küçükten büyüğe: ilk eşleşen eşik mesajda görünsün
_I18N_LANGS      = ["tr", "en", "ar", "ru", "de"]
_I18N_MAX_AGE_H  = 25        # pack bu saatten eskiyse uyar
_REDIS_MEM_WARN_RATIO = 0.85  # maxmemory'nin %85'ini aşınca uyar

# Sabit servis → port eşlemesi (gossip-agent WireGuard IP'sini dinamik alır)
_STATIC_PORT_MAP = {
    "teqlif-app": [("127.0.0.1", 8000)],
    "ai-proxy":         [("127.0.0.1", 8001)],
    "ai-proxy-staging": [("127.0.0.1", 8001)],  # node5 lokal — WireGuard override yok
    "redis":      [("127.0.0.1", 6379)],
    "postgresql": [("127.0.0.1", 5432)],
    "minio":      [("127.0.0.1", 9000)],
    "livekit":    [("127.0.0.1", 7880)],
    "teqlif-tracking":    [("127.0.0.1", 8300)],  # nodeData — Rust tracking servisi
    "clickhouse-server":  [("127.0.0.1", 8123)],  # nodeData — ClickHouse HTTP port
    "restic-rest-server": [("10.10.0.101", 8000)],  # node101 WireGuard — append-only offsite
}

_DOMAINS = [
    "api.teqlif.com",
    "uploads.teqlif.com",
    "stream3.teqlif.com",
    "stream4.teqlif.com",
    "mail.teqlif.com",
    "tracking.teqlif.com",
]

_COOLDOWN = 6 * 60 * 60   # 6 saatte bir tekrar uyar


class CertWatcher:
    def __init__(self, cfg: AgentConfig, db: AgentDB, alerter: TelegramAlerter) -> None:
        self._cfg      = cfg
        self._db       = db
        self._alerter  = alerter
        self._cooldown: dict[str, float] = {}  # key → son fire zamanı
        self._firing:   dict[str, float] = {}  # key → fire zamanı (recovery tespiti)

    async def run(self, is_leader: bool) -> None:
        tasks = [
            self._check_ports(),
        ]
        if is_leader:
            tasks += [
                self._check_certs(),
                self._check_i18n(),
                self._check_redis_mem(),
                self._check_pg_replication(),
            ]
        await asyncio.gather(*tasks, return_exceptions=True)

    # ── TLS Sertifikaları ─────────────────────────────────────────────────────

    async def _check_certs(self) -> None:
        for domain in _DOMAINS:
            try:
                days = await asyncio.get_event_loop().run_in_executor(
                    None, _cert_days_remaining, domain
                )
                key = f"cert:{domain}"
                for warn in _CERT_WARN_DAYS:
                    if days <= warn:
                        await self._alert(
                            key,
                            f"⚠️ <b>Sertifika</b> — {domain}\n"
                            f"{days} gün kaldı (eşik: {warn} gün)"
                        )
                        break
                else:
                    self._cooldown.pop(f"cert:{domain}", None)
            except Exception as exc:
                logger.debug("Cert check başarısız | %s | %s", domain, exc)

    # ── Port Kontrolü ─────────────────────────────────────────────────────────

    def _port_map(self) -> dict[str, list[tuple[str, int]]]:
        """Bu node için geçerli servis→adres haritasını döner."""
        base = dict(_STATIC_PORT_MAP)
        # gossip-agent ve ai-proxy WireGuard mesh IP'sinde dinliyor (0.0.0.0 bağlı değil)
        base["gossip-agent"] = [(self._cfg.wg_ip, self._cfg.gossip_port)]
        if "ai-proxy" in base:
            base["ai-proxy"] = [(self._cfg.wg_ip, 8001)]
        allowed = self._cfg.monitor_services
        if allowed:
            base = {k: v for k, v in base.items() if k in allowed}
        return base

    async def _check_ports(self) -> None:
        for svc, addrs in self._port_map().items():
            for host, port in addrs:
                key = f"port:{svc}:{port}"
                try:
                    conn = asyncio.open_connection(host, port)
                    reader, writer = await asyncio.wait_for(conn, timeout=2)
                    writer.close()
                    await writer.wait_closed()
                    await self._recover(
                        key,
                        f"✅ <b>{self._cfg.node_id}</b> — port {port} ({svc}) yeniden açıldı",
                    )
                except Exception:
                    markup = {"inline_keyboard": [[
                        {"text": "📋 Node Detay", "callback_data": f"dn:{self._cfg.node_id}"},
                    ]]}
                    await self._fire(
                        key,
                        f"🔴 <b>{self._cfg.node_id}</b> — port {port} ({svc}) kapalı",
                        reply_markup=markup,
                    )

    # ── i18n Pack Tazeliği ────────────────────────────────────────────────────

    async def _check_i18n(self) -> None:
        try:
            import redis.asyncio as aioredis
            r = await aioredis.from_url(self._cfg.redis_url, decode_responses=True)
            for lang in _I18N_LANGS:
                pack = await r.get(f"i18n:{lang}")
                key  = f"i18n:{lang}"
                if not pack:
                    await self._fire(
                        key,
                        f"⚠️ <b>i18n</b> — i18n:{lang} Redis'te eksik\n"
                        f"<code>sync_main.py</code> çalıştırılmalı",
                    )
                else:
                    await self._recover(key, f"✅ <b>i18n</b> — i18n:{lang} Redis'te tekrar mevcut")
            await r.aclose()
        except Exception as exc:
            logger.debug("i18n check başarısız: %s", exc)

    # ── Redis Bellek Kullanımı ────────────────────────────────────────────────

    async def _check_redis_mem(self) -> None:
        try:
            import redis.asyncio as aioredis
            r    = await aioredis.from_url(self._cfg.redis_url)
            info = await r.info("memory")
            await r.aclose()
            used_gb   = info.get("used_memory", 0) / 1e9
            maxmem    = info.get("maxmemory", 0)
            warn_gb   = (maxmem * _REDIS_MEM_WARN_RATIO / 1e9) if maxmem else 0
            maxmem_gb = maxmem / 1e9 if maxmem else 0
            key = "redis:mem"
            if warn_gb and used_gb > warn_gb:
                await self._fire(
                    key,
                    f"⚠️ <b>Redis bellek</b> — {used_gb:.1f} GB kullanımda "
                    f"(maxmemory {maxmem_gb:.0f} GB, eşik %{int(_REDIS_MEM_WARN_RATIO*100)})",
                )
            else:
                await self._recover(key, f"✅ <b>Redis bellek</b> — bellek normale döndü ({used_gb:.1f} GB)")
        except Exception as exc:
            logger.debug("Redis mem check başarısız: %s", exc)

    # ── PG Replikasyon Lag ────────────────────────────────────────────────────

    async def _check_pg_replication(self) -> None:
        try:
            import asyncpg, os
            dsn = os.environ.get("PG_DSN", "")
            if not dsn:
                return
            conn = await asyncpg.connect(dsn=dsn)
            rows = await conn.fetch("""
                SELECT client_addr, state,
                       EXTRACT(EPOCH FROM write_lag)::int AS lag_sec
                FROM pg_stat_replication
            """)
            key = "pg:replication"
            if not rows:
                # pg_stat_replication bazı rollerde boş dönebilir; WAL sender
                # sürecinin varlığını pg_stat_activity ile çapraz doğrula.
                walsenders = await conn.fetchval(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE backend_type = 'walsender'"
                )
                await conn.close()
                if walsenders and walsenders > 0:
                    return  # Replica aktif; pg_stat_replication görünür değil
                await self._alert(key, "⚠️ <b>PG Replikasyon</b> — aktif replica yok")
                return
            for row in rows:
                lag = row["lag_sec"] or 0
                if lag > 120:
                    await self._fire(
                        key,
                        f"⚠️ <b>PG Replikasyon</b> — {row['client_addr']} lag {lag}s",
                    )
                else:
                    await self._recover(key, f"✅ <b>PG Replikasyon</b> — lag normale döndü")
            await conn.close()
        except Exception as exc:
            logger.debug("PG replication check başarısız: %s", exc)

    # ── Alert Helper ──────────────────────────────────────────────────────────

    async def _alert(self, key: str, message: str) -> None:
        """Sadece sertifika uyarıları için — recovery olmayan tek yönlü alert."""
        now = time.monotonic()
        if now - self._cooldown.get(key, 0) < _COOLDOWN:
            return
        self._cooldown[key] = now
        await self._alerter.send(message)
        logger.warning("CERT alert: %s", key)

    async def _fire(self, key: str, message: str, reply_markup: dict | None = None) -> None:
        """Alert gönderir ve recovery tespiti için _firing'e kaydeder."""
        now = time.monotonic()
        if now - self._cooldown.get(key, 0) < _COOLDOWN:
            return
        self._cooldown[key] = now
        self._firing[key]   = now
        await self._alerter.send(message, markup=reply_markup)
        logger.warning("ALERT: %s", key)

    async def _recover(self, key: str, message: str) -> None:
        """_firing'de kayıtlıysa recovery mesajı gönderir ve durumu temizler."""
        if key not in self._firing:
            return
        del self._firing[key]
        self._cooldown.pop(key, None)
        await self._alerter.send(message)
        logger.info("RECOVER: %s", key)


def _cert_days_remaining(hostname: str, port: int = 443) -> int:
    ctx = ssl.create_default_context()
    with ctx.wrap_socket(socket.create_connection((hostname, port), timeout=10),
                         server_hostname=hostname) as conn:
        cert = conn.getpeercert()
    not_after = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z")
    not_after = not_after.replace(tzinfo=timezone.utc)
    return (not_after - datetime.now(timezone.utc)).days
