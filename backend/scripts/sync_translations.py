"""
ARB dosyalarını ve opt_* option key'lerini translations tablosuna sync'ler.

Kullanım (VPS'te):
    cd /var/www/teqlif.com/backend
    source /var/www/teqlif.com/venv/bin/activate
    python scripts/sync_translations.py

Ne yapar:
  - documents/language/app_{tr,en,ar,ru}.arb dosyalarını okur
  - @-annotation ve @@locale satırlarını atlar
  - ARB'de bulunmayan opt_* option label'larını statik dict'ten ekler
  - translations tablosuna UPSERT eder (key, lang, value)
  - Redis i18n cache'ini invalidate eder ve hemen yeniden ısıtır (warm-up)
  - Kaç key sync'lendiğini raporlar
"""
import asyncio
import hashlib
import json
import os
import sys

from dotenv import load_dotenv

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(backend_dir)
_env_file = os.environ.get("TEQLIF_ENV_FILE", "")
load_dotenv(_env_file, override=False)

import sqlalchemy as sa
from sqlalchemy import ARRAY, Text, bindparam

from app.database import AsyncSessionLocal
from app.utils.redis_client import get_redis

_LANGS = ["tr", "en", "ar", "ru", "de"]
_ARB_DIR = os.path.join(backend_dir, "..", "documents", "language")




def _read_arb(lang: str) -> dict[str, str]:
    path = os.path.join(_ARB_DIR, f"app_{lang}.arb")
    with open(path, encoding="utf-8") as f:
        raw: dict = json.load(f)
    return {
        k: v
        for k, v in raw.items()
        if not k.startswith("@") and isinstance(v, str)
    }


async def sync() -> None:
    totals: dict[str, int] = {}
    packs: dict[str, dict[str, str]] = {}

    async with AsyncSessionLocal() as session:
        for lang in _LANGS:
            pack = _read_arb(lang)
            if not pack:
                print(f"[sync_translations] WARN: {lang} ARB boş, atlandı")
                continue
            packs[lang] = pack



            await session.execute(
                sa.text(
                    "INSERT INTO translations (key, lang, value) "
                    "SELECT unnest(:keys), :lang, unnest(:values) "
                    "ON CONFLICT (key, lang) DO UPDATE SET value = EXCLUDED.value"
                ).bindparams(
                    bindparam("keys", type_=ARRAY(Text)),
                    bindparam("values", type_=ARRAY(Text)),
                ),
                {
                    "keys": list(pack.keys()),
                    "lang": lang,
                    "values": list(pack.values()),
                },
            )
            await session.execute(
                sa.text(
                    "DELETE FROM translations WHERE lang = :lang AND key LIKE 'opt_%' AND NOT (key = ANY(:keys))"
                ).bindparams(
                    bindparam("keys", type_=ARRAY(Text)),
                ),
                {
                    "lang": lang,
                    "keys": list(pack.keys()),
                },
            )
            totals[lang] = len(pack)

        await session.commit()

    # Redis cache'i invalidate et, ardından hemen warm-up yap
    try:
        redis = await get_redis()
        for lang in _LANGS:
            await redis.delete(f"i18n:{lang}")
            await redis.delete(f"i18n:{lang}:version")
        # Catalog cache'ini de temizle (fastapi_cache keys)
        catalog_keys = await redis.keys("fastapi-cache*catalog*")
        if catalog_keys:
            await redis.delete(*catalog_keys)
            print(f"[sync_translations] Catalog cache temizlendi ({len(catalog_keys)} key)")
        print("[sync_translations] Redis i18n cache temizlendi")

        # Warm-up: pack'leri hemen Redis'e yaz — lazy rebuild beklenmez
        # i18n.py lazy rebuild ile aynı TTL (90000s ≈ 25h); 3600 kullanmak
        # hiç aktif olmayan dillerin (ör. de) 1 saatte silinmesine yol açıyor
        _CACHE_TTL = 90000
        warmed: list[str] = []
        for lang, pack in packs.items():
            packed = json.dumps(pack, ensure_ascii=False)
            digest = hashlib.md5(
                json.dumps(pack, sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest()
            await redis.set(f"i18n:{lang}", packed, ex=_CACHE_TTL)
            await redis.set(f"i18n:{lang}:version", digest, ex=_CACHE_TTL)
            warmed.append(lang)
        print(f"[sync_translations] i18n warm-up tamamlandı: {', '.join(warmed)}")
    except Exception as exc:
        print(f"[sync_translations] WARN: Redis cache temizlenemedi: {exc}")

    for lang, count in totals.items():
        print(f"[sync_translations] {lang}: {count} key sync'lendi")

    total = sum(totals.values())
    print(f"[sync_translations] Toplam: {total} satır upsert edildi")


if __name__ == "__main__":
    asyncio.run(sync())
