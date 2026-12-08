"""teqlif-agent — Donanım + servis sağlığı izleme.

AlertManager'ın yerini alır. Her node kendi sağlığını ölçer,
gossip ile yayar. Lider tüm node'ları toplayıp alert verir.

İzlenen:
  Donanım : CPU · RAM · Disk · Net RX/TX
  Systemd : teqlif-app · teqlif-worker-* · teqlif-ai-proxy ·
             livekit · postgresql · redis · minio · clickhouse ·
             haproxy · stalwart · teqlif-agent
  Süreçler: uvicorn · arq · livekit-server · minio
  Portlar : 8000(API) · 8001(AI) · 6379(Redis) · 5432(PG) ·
             9000(MinIO) · 7880(LiveKit) · 9000(CH) · 19100(Gossip)
  Yedek   : pg_backup · minio_backup · redis_backup eskimesi
  Redis   : ping · memory · keyspace
  i18n    : pack:tr/en/ar/ru Redis'te taze mi?
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

import aiohttp

from config import AgentConfig
from db import AgentDB
from alerter import TelegramAlerter
from constants import RESTARTABLE_SVCS, STAGING_SERVICES, BACKUP_MAX_MIN

logger = logging.getLogger("teqlif-agent.health")

# ── Eşikler ──────────────────────────────────────────────────────────────────

_HW_THRESHOLDS = {
    "cpu_percent":        85.0,
    "ram_percent":        88.0,
    "disk_percent":       82.0,
    "offsite_disk_percent": 85.0,  # node101 /mnt/data (1TB HDD)
    "net_rx_mbps":        900.0,
    "net_tx_mbps":        900.0,
}

_BACKUP_MAX_MIN = {
    "pg_backup":                  25 * 60,
    "minio_backup":               25 * 60,
    "redis_backup":               25 * 60,
    "loki_backup":                25 * 60,
    "uptime_kuma_backup":         25 * 60,
    "nodemonitor_config_backup":  25 * 60,
    "mail_backup":                25 * 60,
    "clickhouse_backup":          25 * 60,
    "cluster_secrets_backup":     25 * 60,
    "pg_basebackup":               7 * 24 * 60,  # haftalık
    "offsite_sync":               25 * 60,       # günlük daily-full → node101
    "offsite_wal_sync":           90,            # saatlik WAL → node101
    "pg_wal_cleanup":             25 * 60,       # günlük PITR zinciri temizliği
}

# Servisler her node'un rolüne göre farklıdır; her node sadece kendi
# /etc/systemd/system/ içinde bulunanları denetler.
_ALL_SERVICES = [
    "teqlif",
    "teqlif-worker",
    "teqlif-worker-critical",
    "teqlif-worker-video",             # node1 — CPU-yoğun concat bulkhead
    "teqlif-tracking",                 # nodeData — event ingestion API
    "teqlif-ai-proxy",
    "teqlif-ai-proxy-staging",           # node5 — staging izole
    "teqlif-agent",
    "teqlif-livekit",                  # node3/node4 — paket adı "livekit" değil
    "postgresql",
    "teqlif-redis-core",               # node1  — Ubuntu paketi "redis-server" değil
    "teqlif-redis-replica",            # node2
    "teqlif-redis-staging",            # node5
    "teqlif-staging",                  # node5
    "teqlif-worker-staging",           # node5
    "teqlif-worker-critical-staging",  # node5
    "teqlif-worker-video-staging",     # node5
    "minio",
    "clickhouse-server",
    "haproxy",
    "stalwart-mail",
    "restic-rest-server",               # node101 — offsite backup hedef
]

# Cooldown: aynı alert 30 dk içinde tekrar gitmez
_COOLDOWN_SEC = 30 * 60
_FIRING_TTL   = 4 * 60 * 60   # 4 saat — recovery tespiti için


class HealthMonitor:
    def __init__(
        self,
        cfg: AgentConfig,
        db: AgentDB,
        alerter: TelegramAlerter,
        staging_alerter: TelegramAlerter | None = None,
    ) -> None:
        self._cfg             = cfg
        self._db              = db
        self._alerter         = alerter
        self._staging_alerter = staging_alerter or alerter
        self._firing:  dict[str, float] = {}   # key → fired_at
        self._cooldown: dict[str, float] = {}  # key → last_alert_at

    async def run(self, is_leader: bool) -> None:
        metrics  = await _collect_hw_metrics()
        services = await _collect_services(self._cfg.watched_services)

        # Recording disk guard: /var/recordings/ varsa kontrol et
        rec_disk = _recording_disk_status()
        if rec_disk is not None:
            metrics["rec_free_gb"] = rec_disk

        await self._db.upsert_node_state(
            node_id=self._cfg.node_id,
            metrics=metrics,
            services=services,
            is_leader=is_leader,
        )

        # Lider cluster genelinde değerlendirir
        if is_leader:
            all_states = await self._db.get_all_node_states()
            for state in all_states:
                nid = state["node_id"]
                await self._eval_node_seen(nid, state.get("seen_at", ""))
                await self._eval_hw(nid, state["metrics"])
                await self._eval_services(nid, state["services"])
                await self._eval_recording_disk(nid, state["metrics"])
                await self._eval_ntp(nid, state["metrics"])



    # ── Değerlendirme ─────────────────────────────────────────────────────────

    async def _eval_node_seen(self, node_id: str, seen_at: str) -> None:
        """Node'un son gossip sinyali 5 dakikadan eskiyse 'offline' alert atar."""
        if not seen_at:
            return
        try:
            from datetime import datetime, timezone
            last = datetime.fromisoformat(seen_at.replace("Z", "+00:00"))
            age_min = (datetime.now(timezone.utc) - last).total_seconds() / 60
        except Exception:
            return
        fkey = f"{node_id}:gossip_seen"
        if age_min > 5:
            await self._fire(
                fkey,
                f"🔴 <b>{node_id}</b> — gossip sinyali kesildi ({int(age_min)} dk önce)\n"
                f"Node çevrimdışı olabilir.",
            )
        else:
            await self._recover(fkey, f"✅ <b>{node_id}</b> — gossip bağlantısı normale döndü")

    async def _eval_ntp(self, node_id: str, metrics: dict) -> None:
        synced = metrics.get("ntp_synced")
        if synced is None:
            return
        fkey = f"{node_id}:ntp"
        if not synced:
            await self._fire(fkey, f"🕐 <b>{node_id}</b> — NTP senkronizasyonu kesildi")
        else:
            await self._recover(fkey, f"✅ <b>{node_id}</b> — NTP senkronizasyonu normale döndü")

    async def _eval_hw(self, node_id: str, metrics: dict) -> None:
        labels = {
            "cpu_percent":          ("CPU",              "%"),
            "ram_percent":          ("RAM",              "%"),
            "disk_percent":         ("Disk",             "%"),
            "offsite_disk_percent": ("Offsite Veri Disk", "%"),
            "net_rx_mbps":          ("Ağ giriş",         "Mbps"),
            "net_tx_mbps":          ("Ağ çıkış",         "Mbps"),
        }
        effective = {**_HW_THRESHOLDS, **self._cfg.hw_thresholds}
        for key, threshold in effective.items():
            val = metrics.get(key)
            if not isinstance(val, (int, float)):
                continue
            label, unit = labels[key]
            fkey = f"{node_id}:hw:{key}"
            if val > threshold:
                if unit == "%":
                    msg = f"🔴 <b>{node_id}</b> — {label} %{val:.0f} (limit %{threshold:.0f})"
                else:
                    msg = f"🔴 <b>{node_id}</b> — {label} {val:.0f} {unit} (limit {threshold:.0f})"
                await self._fire(fkey, msg)
            else:
                suffix = f" (%{val:.0f})" if unit == "%" else f" ({val:.0f} {unit})"
                await self._recover(fkey, f"✅ <b>{node_id}</b> — {label} normale döndü{suffix}")

    async def _eval_recording_disk(self, node_id: str, metrics: dict) -> None:
        """Recording disk guard: free GB eşiklerine göre uyarı verir."""
        free_gb = metrics.get("rec_free_gb")
        if not isinstance(free_gb, (int, float)):
            return
        from config import load_cluster_config
        rec_cfg      = load_cluster_config().get("recording", {})
        warn_gb      = float(rec_cfg.get("disk_warn_gb", 15))
        emergency_gb = float(rec_cfg.get("disk_emergency_gb", 10))
        fkey = f"{node_id}:rec_disk"
        if free_gb < emergency_gb:
            await self._fire(fkey,
                f"🚨 <b>{node_id}</b> — Recording disk kritik: {free_gb:.1f}GB boş (<{emergency_gb}GB) — acil transfer!")
        elif free_gb < warn_gb:
            await self._fire(fkey,
                f"⚠️ <b>{node_id}</b> — Recording disk düşük: {free_gb:.1f}GB boş (<{warn_gb}GB) — erken transfer aktif")
        else:
            await self._recover(fkey,
                f"✅ <b>{node_id}</b> — Recording disk normale döndü: {free_gb:.1f}GB boş")

    async def _eval_services(self, node_id: str, services: dict) -> None:
        svc_labels = {
            "teqlif":                 "teqlif API",
            "teqlif-worker":          "ARQ Worker (default)",
            "teqlif-worker-critical": "ARQ Worker (critical)",
            "teqlif-worker-video":    "ARQ Worker (video)",
            "teqlif-tracking":        "teqlif Tracking API",
            "teqlif-ai-proxy":         "AI Proxy",
            "teqlif-ai-proxy-staging": "AI Proxy Staging",
            "teqlif-agent":           "teqlif Agent",
            "teqlif-livekit":         "LiveKit",
            "postgresql":             "PostgreSQL",
            "teqlif-redis-core":      "Redis Core",
            "teqlif-redis-replica":   "Redis Replica",
            "teqlif-redis-staging":              "Redis Staging",
            "teqlif-staging":                    "teqlif Staging API",
            "teqlif-worker-staging":             "ARQ Worker Staging (default)",
            "teqlif-worker-critical-staging":    "ARQ Worker Staging (critical)",
            "teqlif-worker-video-staging":       "ARQ Worker Staging (video)",
            "minio":                             "MinIO",
            "clickhouse-server":      "ClickHouse",
            "haproxy":                "HAProxy",
            "stalwart-mail":          "Stalwart Mail",
            "restic-rest-server":     "Restic REST Server (node101)",
        }
        for svc, data in services.items():
            if not isinstance(data, dict):
                continue
            label   = svc_labels.get(svc, svc)
            healthy = data.get("healthy", True)
            fkey    = f"{node_id}:svc:{svc}"
            ch_alerter = (
                self._staging_alerter
                if svc in STAGING_SERVICES
                else self._alerter
            )
            if not healthy:
                err = data.get("error", "")
                msg = f"🔴 <b>{node_id}</b> — {label} çöktü"
                if err:
                    msg += f"\n<code>{err[:120]}</code>"
                markup = None
                if svc in RESTARTABLE_SVCS:
                    cb = f"rs:{node_id}:{svc}"
                    if len(cb.encode()) <= 64:
                        markup = {"inline_keyboard": [
                            [{"text": "📋 Node Detay", "callback_data": f"dn:{node_id}"}],
                            [{"text": "🔄 Restart",    "callback_data": cb}],
                        ]}
                await self._fire(fkey, msg, alerter=ch_alerter, reply_markup=markup)
            else:
                await self._recover(fkey, f"✅ <b>{node_id}</b> — {label} kurtardı", alerter=ch_alerter)

        # Yedek eskimesi
        for bkey, max_min in BACKUP_MAX_MIN.items():
            bdata = services.get(bkey, {})
            mins  = bdata.get("age_min")
            fkey  = f"{node_id}:backup:{bkey}"
            blabel = {
                "pg_backup":                 "PostgreSQL yedeği",
                "minio_backup":              "MinIO yedeği",
                "redis_backup":              "Redis yedeği",
                "loki_backup":               "Loki log yedeği",
                "uptime_kuma_backup":        "Uptime Kuma yedeği",
                "nodemonitor_config_backup": "nodeMonitor config yedeği",
                "mail_backup":               "Mail (Stalwart) yedeği",
                "clickhouse_backup":         "ClickHouse yedeği",
                "cluster_secrets_backup":   "Cluster sırlar yedeği",
                "pg_basebackup":             "PostgreSQL base backup",
                "offsite_sync":              "Offsite Sync (daily)",
                "offsite_wal_sync":          "Offsite WAL Sync (saatlik)",
                "pg_wal_cleanup":            "WAL temizliği (PITR)",
            }.get(bkey, bkey)
            if isinstance(mins, int) and mins > max_min:
                await self._fire(fkey, f"⚠️ <b>{node_id}</b> — {blabel} eski ({_fmt(mins)})")
            elif isinstance(mins, int):
                await self._recover(fkey, f"✅ <b>{node_id}</b> — {blabel} tamamlandı")

    # ── Fire / Recover ────────────────────────────────────────────────────────

    async def _fire(
        self,
        key: str,
        message: str,
        alerter: TelegramAlerter | None = None,
        reply_markup: dict | None = None,
    ) -> None:
        now = time.monotonic()
        if now - self._cooldown.get(key, 0) < _COOLDOWN_SEC:
            return
        self._cooldown[key] = now
        self._firing[key]   = now
        await (alerter or self._alerter).send(message, markup=reply_markup)
        logger.warning("ALERT: %s", message.replace("\n", " "))

    async def _recover(
        self,
        key: str,
        message: str,
        alerter: TelegramAlerter | None = None,
    ) -> None:
        if key not in self._firing:
            return
        del self._firing[key]
        self._cooldown.pop(key, None)
        await (alerter or self._alerter).send(message)
        logger.info("RECOVER: %s", message)


# ── Metrik Toplama ────────────────────────────────────────────────────────────

async def _collect_hw_metrics() -> dict:
    """CPU/RAM/Disk/Net — /proc ve /sys üzerinden, sıfır bağımlılık."""
    metrics = {
        "cpu_percent":  await _cpu_percent(),
        "ram_percent":  _ram_percent(),
        "disk_percent": _disk_percent("/"),
        "ntp_synced":   await _ntp_synced(),
        **_net_mbps(),
    }
    # node101'de /mnt/data HDD varsa ayrıca izle
    if Path("/mnt/data").is_mount():
        metrics["offsite_disk_percent"] = _disk_percent("/mnt/data")
    return metrics


async def _ntp_synced() -> bool:
    try:
        proc = await asyncio.create_subprocess_exec(
            "timedatectl", "show", "--property=NTPSynchronized",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
        return b"NTPSynchronized=yes" in out
    except Exception:
        return True  # erişilemiyorsa alarm verme


async def _cpu_percent() -> float:
    def _read():
        with open("/proc/stat") as f:
            line = f.readline()
        parts = list(map(int, line.split()[1:]))
        idle  = parts[3]
        total = sum(parts)
        return idle, total

    idle1, total1 = _read()
    await asyncio.sleep(0.5)
    idle2, total2 = _read()
    dt = total2 - total1
    if dt == 0:
        return 0.0
    return round((1 - (idle2 - idle1) / dt) * 100, 1)


def _ram_percent() -> float:
    info: dict[str, int] = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            info[k.strip()] = int(v.split()[0])
    total    = info.get("MemTotal", 1)
    free     = info.get("MemAvailable", 0)
    used_pct = (1 - free / total) * 100
    return round(used_pct, 1)


def _disk_percent(mount: str = "/") -> float:
    import shutil
    usage = shutil.disk_usage(mount)
    return round(usage.used / usage.total * 100, 1)


# Önceki ölçüm için modül düzeyinde durum — event loop bloğu olmadan delta hesaplar
_last_net_rx: int = 0
_last_net_tx: int = 0
_last_net_time: float = 0.0


def _net_mbps() -> dict:
    """Delta tabanlı anlık net hızı döndürür; time.sleep içermez."""
    global _last_net_rx, _last_net_tx, _last_net_time

    def _read_iface() -> tuple[int, int]:
        with open("/proc/net/dev") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 10:
                    continue
                iface = parts[0].rstrip(":")
                if iface in ("lo", "wg0") or not iface:
                    continue
                if re.match(r"^(eth|ens|eno|enp|eno)\d", iface):
                    return int(parts[1]), int(parts[9])
        return 0, 0

    now = time.monotonic()
    rx, tx = _read_iface()

    if _last_net_time == 0.0:
        # İlk çağrı — referans değeri kaydet, sıfır döndür
        _last_net_rx, _last_net_tx, _last_net_time = rx, tx, now
        return {"net_rx_mbps": 0.0, "net_tx_mbps": 0.0}

    dt = now - _last_net_time
    if dt <= 0:
        return {"net_rx_mbps": 0.0, "net_tx_mbps": 0.0}

    rx_mbps = round(max(0.0, (rx - _last_net_rx) * 8 / (dt * 1_000_000)), 2)
    tx_mbps = round(max(0.0, (tx - _last_net_tx) * 8 / (dt * 1_000_000)), 2)
    _last_net_rx, _last_net_tx, _last_net_time = rx, tx, now
    return {"net_rx_mbps": rx_mbps, "net_tx_mbps": tx_mbps}


def _is_unit_installed_and_unmasked(
    svc: str,
    etc_dir: Path = Path("/etc/systemd/system"),
    lib_dir: Path = Path("/lib/systemd/system"),
) -> bool:
    """Fallback keşfi için: servisin kurulu ve maskelenmemiş (→ /dev/null değil) olduğunu doğrular."""
    unit_name = f"{svc}.service"
    etc_path = etc_dir / unit_name
    if etc_path.is_symlink():
        try:
            if etc_path.resolve() == Path("/dev/null"):
                return False
        except OSError:
            return False
    if etc_path.exists():
        return True
    lib_path = lib_dir / unit_name
    if lib_path.is_symlink():
        try:
            if lib_path.resolve() == Path("/dev/null"):
                return False
        except OSError:
            return False
    return lib_path.exists()


async def _collect_services(watched_services: list[str] | None = None) -> dict:
    """Bu node'un systemd servislerinin durumunu denetler.

    Deklaratif mod (SSOT): config.yaml'da `watched_services` tanımlıysa yalnızca
    o liste denetlenir (eksik unit dosyası da hata olarak yakalanır, maskelenmiş
    veya DR-standby servisler sahte alarm üretmez).
    Fallback mod (rolling deploy uyumluluğu): `watched_services` boşsa
    `_ALL_SERVICES` içinden kurulu ve maskelenmemiş servisler taranır.
    """
    result: dict = {}

    if watched_services:
        target_services = list(dict.fromkeys(watched_services))
    else:
        target_services = [
            svc for svc in _ALL_SERVICES
            if _is_unit_installed_and_unmasked(svc)
        ]

    for svc in target_services:
        try:
            proc = await asyncio.create_subprocess_exec(
                "systemctl", "is-active", "--quiet", svc,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            healthy = (proc.returncode == 0)
            error   = "" if healthy else await _systemctl_error(svc)
            result[svc] = {"healthy": healthy, "error": error}
        except Exception as exc:
            result[svc] = {"healthy": False, "error": str(exc)[:80]}

    # Yedek yaşları
    result.update(await _backup_ages())

    return result


async def _systemctl_error(svc: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            "systemctl", "status", svc, "--no-pager", "-n", "3",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
        lines = out.decode(errors="replace").strip().splitlines()
        # Son 3 satırı al
        return " | ".join(l.strip() for l in lines[-3:])[:200]
    except Exception:
        return "status alınamadı"


async def _backup_ages() -> dict:
    """node2'deki yedek dizinlerinin yaşını dakika cinsinden döner."""
    backup_dirs = {
        "pg_backup":         "/project/teqlif/backups/pg_dump",
        "redis_backup":      "/project/teqlif/backups/redis",
        "clickhouse_backup": "/project/teqlif/backups/clickhouse",
        "pg_basebackup":     "/project/teqlif/backups/pg_basebackup",
    }
    # Sentinel dosyası (.last_backup_ok) mtime'ı → backup gerçek tamamlanma zamanı.
    # rsync mtime'ı kaynak dosyadan kopyaladığı için dizin taraması yanlış ölçer.
    sentinel_dirs = {
        "loki_backup":               "/project/teqlif/backups/loki/.last_backup_ok",
        "minio_backup":              "/project/teqlif/backups/minio/.last_backup_ok",
        "uptime_kuma_backup":        "/project/teqlif/backups/uptime_kuma/.last_backup_ok",
        "nodemonitor_config_backup": "/project/teqlif/backups/nodemonitor_config/.last_backup_ok",
        "mail_backup":               "/project/teqlif/backups/stalwart/.last_mail_backup_ok",
        "cluster_secrets_backup":    "/project/teqlif/backups/cluster_secrets/.last_backup_ok",
        "offsite_sync":              "/project/teqlif/backups/.last_offsite_sync_ok",
        "offsite_wal_sync":          "/project/teqlif/backups/.last_offsite_wal_ok",
        "pg_wal_cleanup":            "/project/teqlif/backups/pg_wal/.last_wal_cleanup_ok",
    }
    result = {}
    for key, path in backup_dirs.items():
        try:
            p = Path(path)
            if not p.exists():
                continue
            files = sorted(p.iterdir(), key=lambda f: f.stat().st_mtime, reverse=True)
            if files:
                age_sec = time.time() - files[0].stat().st_mtime
                result[key] = {"age_min": int(age_sec / 60)}
        except Exception:
            pass
    for key, path in sentinel_dirs.items():
        try:
            p = Path(path)
            if p.is_file():
                age_sec = time.time() - p.stat().st_mtime
                result[key] = {"age_min": int(age_sec / 60)}
        except Exception:
            pass
    return result


def _recording_disk_status() -> float | None:
    """/var/recordings/ mount noktasının boş alanını GB cinsinden döner."""
    rec_path = Path("/var/recordings")
    if not rec_path.exists():
        return None
    try:
        import shutil
        usage = shutil.disk_usage(str(rec_path))
        return round(usage.free / 1_073_741_824, 2)
    except Exception:
        return None


def _fmt(mins: int) -> str:
    h, m = divmod(mins, 60)
    if h == 0:
        return f"{m} dk"
    if m == 0:
        return f"{h} saat"
    return f"{h} saat {m} dk"
