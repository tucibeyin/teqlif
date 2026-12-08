"""
lambda_cache.py — nodeData lambda precompute Redis key'lerinin read-side'ı.

nodeData worker her gece 00:05-00:50 UTC arasında 6 CH sorgusu çalıştırıp
sonuçları node1 Redis'ine yazar. Bu modül o key'leri okur.

Tüm okumalar best-effort'tır: key yoksa (ilk gece, TTL dolmuş, CH hatası)
sessizce None / boş dict döner, caller'ı bozmaz.

Key'ler ve TTL'lar:
  lambda:hesitations:{item_id}  25 saat  — listing başına bid_hesitation sayısı (24h)
  lambda:engagement:{item_id}   25 saat  — views/likes/bids/shares + composite score (24h)
  lambda:audience:{uid}         25 saat  — kullanıcının search_events kategori affinite (24h)
  lambda:seller:{uid}           25 saat  — satıcı views/engagements/conversion (7d)
  lambda:hot_leads              5 saat   — 4h penceresinde en sıcak 500 ilan
  lambda:similar:{item_id}      25 saat  — co-view pattern'ından benzer ilanlar (7d)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from app.utils.redis_client import get_redis

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class EngagementData:
    views: int
    likes: int
    bids: int
    shares: int
    score: float  # views + likes*3 + bids*5 + shares*2


@dataclass(slots=True)
class SellerLambdaStats:
    views: int
    engagements: int
    listings_active: int
    conversion_rate: float  # 0.0–1.0, 7 günlük direct_sale tamamlanma oranı


class LambdaCache:
    """
    Lambda precompute Redis key'lerini okuyan servis.
    Tüm metotlar async, tüm hatalar sessizce yutulur.
    """

    # ── Engagement ─────────────────────────────────────────────────────────────

    async def get_listing_engagement_bulk(
        self, item_ids: list[int]
    ) -> dict[int, EngagementData]:
        """
        lambda:engagement:{item_id} key'lerini batch mget ile okur.
        Eksik key'ler sonuç dict'ine dahil edilmez.
        """
        if not item_ids:
            return {}
        try:
            redis = await get_redis()
            keys = [f"lambda:engagement:{iid}" for iid in item_ids]
            values = await redis.mget(*keys)
            result: dict[int, EngagementData] = {}
            for iid, raw in zip(item_ids, values, strict=False):
                if raw is None:
                    continue
                d = json.loads(raw)
                result[iid] = EngagementData(
                    views=d.get("views", 0),
                    likes=d.get("likes", 0),
                    bids=d.get("bids", 0),
                    shares=d.get("shares", 0),
                    score=float(d.get("score", 0.0)),
                )
            return result
        except Exception as exc:
            logger.debug("[LambdaCache] engagement_bulk error: %s", exc)
            return {}

    # ── Hesitations ────────────────────────────────────────────────────────────

    async def get_listing_hesitations_bulk(
        self, item_ids: list[int]
    ) -> dict[int, int]:
        """
        lambda:hesitations:{item_id} key'lerini batch mget ile okur.
        Eksik key'ler 0 sayılır (çağıran varsayılan davranışı korur).
        """
        if not item_ids:
            return {}
        try:
            redis = await get_redis()
            keys = [f"lambda:hesitations:{iid}" for iid in item_ids]
            values = await redis.mget(*keys)
            result: dict[int, int] = {}
            for iid, raw in zip(item_ids, values, strict=False):
                if raw is None:
                    continue
                d = json.loads(raw)
                cnt = d.get("count", 0)
                if cnt > 0:
                    result[iid] = cnt
            return result
        except Exception as exc:
            logger.debug("[LambdaCache] hesitations_bulk error: %s", exc)
            return {}

    # ── Audience ───────────────────────────────────────────────────────────────

    async def get_user_audience(self, user_id: int) -> list[dict] | None:
        """
        lambda:audience:{uid} → [{id: category, score: count}, ...]
        None döner key yoksa.
        """
        try:
            redis = await get_redis()
            raw = await redis.get(f"lambda:audience:{user_id}")
            if raw is None:
                return None
            d = json.loads(raw)
            return d.get("categories") or None
        except Exception as exc:
            logger.debug("[LambdaCache] audience error uid=%s: %s", user_id, exc)
            return None

    # ── Hot Leads ──────────────────────────────────────────────────────────────

    async def get_hot_leads(self, limit: int = 500) -> list[int]:
        """
        lambda:hot_leads → score'a göre sıralı listing ID listesi.
        TTL 5 saat — 00:40–05:40 UTC arası geçerli.
        """
        try:
            redis = await get_redis()
            raw = await redis.get("lambda:hot_leads")
            if raw is None:
                return []
            d = json.loads(raw)
            return [item["listing_id"] for item in d.get("items", [])[:limit]]
        except Exception as exc:
            logger.debug("[LambdaCache] hot_leads error: %s", exc)
            return []

    # ── Similar Listings ───────────────────────────────────────────────────────

    async def get_similar_listings(self, item_id: int) -> list[int]:
        """
        lambda:similar:{item_id} → co-view pattern'ına dayalı benzer ilan ID'leri (top-20).
        item2vec:sim:{item_id} key'i ile örtüşür; bu co-view tabanlı alternatiftir.
        """
        try:
            redis = await get_redis()
            raw = await redis.get(f"lambda:similar:{item_id}")
            if raw is None:
                return []
            d = json.loads(raw)
            return d.get("similar", [])
        except Exception as exc:
            logger.debug("[LambdaCache] similar error id=%s: %s", item_id, exc)
            return []

    # ── Seller Stats ───────────────────────────────────────────────────────────

    async def get_seller_stats_bulk(
        self, user_ids: list[int]
    ) -> dict[int, SellerLambdaStats]:
        """
        lambda:seller:{uid} key'lerini batch mget ile okur.
        Eksik key'ler sonuç dict'ine dahil edilmez.
        """
        if not user_ids:
            return {}
        try:
            redis = await get_redis()
            keys = [f"lambda:seller:{uid}" for uid in user_ids]
            values = await redis.mget(*keys)
            result: dict[int, SellerLambdaStats] = {}
            for uid, raw in zip(user_ids, values, strict=False):
                if raw is None:
                    continue
                d = json.loads(raw)
                result[uid] = SellerLambdaStats(
                    views=d.get("views", 0),
                    engagements=d.get("engagements", 0),
                    listings_active=d.get("listings_active", 0),
                    conversion_rate=float(d.get("conversion_rate", 0.0)),
                )
            return result
        except Exception as exc:
            logger.debug("[LambdaCache] seller_stats_bulk error: %s", exc)
            return {}


# Modül düzeyinde singleton — import eden her modül aynı instance'ı kullanır.
lambda_cache = LambdaCache()
