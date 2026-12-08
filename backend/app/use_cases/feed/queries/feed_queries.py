"""
Feed Service — Kişiselleştirilmiş ilan akışı.

Algoritma:
  1. Kullanıcının category affinity skorları user_interests tablosundan okunur
     (ARQ worker tarafından her 15 dakikada güncellenir)
  2. ~400 aday ilan oluşturulur: affinity pool + social pool + exploration pool
  3. Her aday formülle skorlanır (pure SQL)
  4. Top-N ilan döndürülür, listing_impressions'a yazılır
  5. Sonuç Redis'te 5 dk önbelleklenir

Cold start: user_interests boşsa global popüler ilanlar gösterilir.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import random
from datetime import UTC, datetime
from typing import ClassVar

import numpy as np
from sqlalchemy import select, text

from app.core.read_cache import raw_get_or_compute
from app.core.uow import AbstractUnitOfWork
from app.models.ad_campaign import AdCampaign
from app.models.enums import ListingStatus
from app.models.listing import Listing
from app.models.user import User
from app.services.lambda_cache import lambda_cache
from app.services.like_service import LikeService
from app.services.ml.feed_als_ml import get_als_scores
from app.use_cases.listings.queries.listing_utils import _card_dict, _fetch_seller_meta
from app.utils.redis_client import get_redis

logger = logging.getLogger(__name__)

PAGE_SIZE = 20
FEED_CACHE_TTL = 300  # 5 dakika
INTEREST_CACHE_TTL = 900  # 15 dakika

# Sponsored ilan pozisyonları (0-indexed) — 3., 8., 13. slot
AD_SLOTS = [2, 7, 12]


# ── Kategori ağırlık hesabı ───────────────────────────────────────────────────


async def _fetch_lambda_engagement(
    item_ids: list[int],
) -> tuple[dict, dict]:
    """
    Verilen ilan ID listesi için lambda:engagement ve lambda:hesitations key'lerini
    tek seferinde okur. FeedQueries._score_and_rank post-SQL re-rank adımında kullanılır.
    """
    eng_map, hes_map = await lambda_cache.get_listing_engagement_bulk(item_ids), {}
    hes_map = await lambda_cache.get_listing_hesitations_bulk(item_ids)
    return eng_map, hes_map


class FeedQueries:
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def get_user_interests(
        self,
        user_id: int,
    ) -> dict[str, float]:
        """
        Kullanıcının category → score sözlüğünü döndürür.

        İki sinyal birleştirilir:
          1. user_interests (PG) — tıklama/etkileşim tabanlı, ARQ her 15dk günceller
          2. lambda:audience (CH/Redis) — arama davranışı tabanlı, nodeData her gece 00:20 yazar

        lambda:audience yoksa (key süresi dolmuş, ilk gece) base döner — fallback doğaldır.
        """
        async def _fetch() -> dict[str, float]:
            rows = await self.uow.session.execute(
                text(
                    "SELECT category, score FROM user_interests WHERE user_id = :uid AND subcategory IS NULL ORDER BY score DESC"
                ),
                {"uid": user_id},
            )
            return {row.category: row.score for row in rows}

        base: dict[str, float] = await raw_get_or_compute(f"interests:{user_id}", _fetch, ttl=INTEREST_CACHE_TTL) or {}

        # lambda:audience — search_events kategori affinite sinyalini karıştır
        audience = await lambda_cache.get_user_audience(user_id)
        if not audience:
            return base

        max_cnt = max((item["score"] for item in audience), default=1) or 1
        merged = dict(base)
        for item in audience:
            cat = item.get("id", "")
            if not cat:
                continue
            normalized = item["score"] / max_cnt  # 0.0–1.0
            if cat in merged:
                # Mevcut kategoriye search sinyali boost'u (+%30 katkı)
                merged[cat] = merged[cat] + normalized * 0.3
            else:
                # Yeni kategori: keşif sinyali olarak küçük ağırlıkla ekle
                merged[cat] = normalized * 0.2

        return merged

    async def get_user_subcategory_interests(self, user_id: int) -> dict[str, float]:
        """Kullanıcının 'category|subcategory' → score sözlüğünü döndürür. Redis'ten okur, yoksa DB'den."""
        async def _fetch() -> dict[str, float]:
            rows = await self.uow.session.execute(
                text(
                    "SELECT category, subcategory, score FROM user_interests "
                    "WHERE user_id = :uid AND subcategory IS NOT NULL ORDER BY score DESC"
                ),
                {"uid": user_id},
            )
            return {f"{row.category}|{row.subcategory}": row.score for row in rows}

        return await raw_get_or_compute(f"subcat_interests:{user_id}", _fetch, ttl=INTEREST_CACHE_TTL) or {}

    async def _get_condition_pref_expr(self, user_id: int) -> str:
        """
        Redis'teki condition_pref:{uid} verisinden normalize edilmiş SQL CASE ifadesi üretir.
        Veri yoksa veya hata olursa '0.0' döner — feed skoru etkilenmez.
        Normalize: max_score = 1.0, diğerleri orantılı [0, 1].
        """
        try:
            redis = await get_redis()
            raw = await redis.get(f"condition_pref:{user_id}")
            if not raw:
                return "0.0"
            prefs: dict[str, float] = json.loads(raw)
            max_score = max(prefs.values(), default=0.0)
            if max_score <= 0.0:
                return "0.0"
            # Sadece bilinen condition değerlerine izin ver (SQL injection koruması)
            allowed = {"new", "like_new", "used", "damaged"}
            cases = " ".join(
                f"WHEN l.condition = '{cond}' THEN {min(score / max_score, 1.0):.4f}"
                for cond, score in prefs.items()
                if score > 0 and cond in allowed
            )
            return f"CASE {cases} ELSE 0.0 END" if cases else "0.0"
        except Exception:
            return "0.0"

    # ── Ana feed sorgusu ──────────────────────────────────────────────────────────

    async def get_personalized_feed(
        self,
        user_id: int | None,
        page: int,
        seed: str,
    ) -> list[dict]:
        """
        Kişiselleştirilmiş feed döndürür.

        - user_id None ise (misafir): popüler ilanlar
        - page: 0-tabanlı sayfa numarası
        - seed: oturum başına üretilen rastgele string (tutarlı sıralama için)
        """
        if user_id:
            cache_key = f"feed:{user_id}:{seed}:{page}"
            redis = await get_redis()
            cached = await redis.get(cache_key)
            if cached:
                return json.loads(cached)

        offset = page * PAGE_SIZE

        if user_id:
            interests = await self.get_user_interests(user_id)
            # "İlgilenmiyorum" listesini Redis'ten çek
            redis = await get_redis()
            excluded_raw = await redis.smembers(f"not_interested:{user_id}")
            excluded_ids = [int(x) for x in excluded_raw] if excluded_raw else []
            # Kullanıcı embedding ve max_budget'ı al (pgvector scoring + bütçe filtresi için)
            _user = await self.uow.session.scalar(select(User).where(User.id == user_id))
            user_embedding = _user.preference_embedding if _user else None
            max_budget = _user.max_budget if _user else None
            listing_ids = await self._score_and_rank(
                user_id,
                interests,
                offset,
                PAGE_SIZE,
                seed,
                excluded_ids=excluded_ids,
                user_embedding=user_embedding,
                max_budget=max_budget,
            )
        else:
            listing_ids = await self._popular_feed(
                offset,
                PAGE_SIZE,
            )

        if not listing_ids:
            return []

        # İlanları + kullanıcı bilgilerini çek
        where_clause = [Listing.id.in_(listing_ids), Listing.status == ListingStatus.ACTIVE]
        if user_id:
            where_clause.append(Listing.user_id != user_id)
        rows_result = await self.uow.session.execute(
            select(Listing, User).join(User, User.id == Listing.user_id).where(*where_clause)
        )
        rows = {listing.id: (listing, user) for listing, user in rows_result.all()}

        counts, liked_set = await LikeService.batch_listing_likes(self.uow.session, listing_ids, user_id)

        # Sıralamayı koru (scoring'den gelen sıra)
        all_uids = list({rows[lid][1].id for lid in listing_ids if lid in rows})
        badge_map, _trending_cats, trending_lids, _trust_map, _influence_map = await _fetch_seller_meta(all_uids)

        result = []
        for lid in listing_ids:
            if lid not in rows:
                continue
            listing, user = rows[lid]
            result.append(
                _card_dict(
                    listing,
                    user,
                    counts.get(lid, 0),
                    lid in liked_set,
                    seller_badge=badge_map.get(user.id),
                    is_trending=listing.id in trending_lids,
                )
            )

        # Görüldü olarak işaretle (arka planda, hata olursa sessizce geç)
        if user_id and result:
            try:
                await self._mark_impressions(user_id, [r["id"] for r in result])
            except Exception as exc:
                logger.warning("[Feed] Impression yazılamadı: %s", exc)

        # Önbelleğe al
        if user_id and result:
            redis = await get_redis()
            await redis.setex(cache_key, FEED_CACHE_TTL, json.dumps(result))

        return result

    async def _score_and_rank(
        self,
        user_id: int,
        interests: dict[str, float],
        offset: int,
        limit: int,
        seed: str,
        excluded_ids: list[int] | None = None,
        user_embedding: list[float] | None = None,
        max_budget: float | None = None,
    ) -> list[int]:
        """
        Aday ilanları puanlar ve sıralı ID listesi döndürür.

        Embedding varsa:
          pgvector_similarity × 0.20  (cosine similarity, 0–1)
          category_affinity   × 0.30
          listing_quality     × 0.20  (log-normalize beğeni)
          freshness           × 0.22/0.15  (saat dilimine göre)
          social_signal       × 0.12/0.08
          exploration         × 0.04
          random_jitter       × 0.02
          host_quality        × 0.04
          seller_conv         × 0.06
          seen_penalty        × -0.25

        Embedding yoksa: pgvector terimi = 0, ağırlıklar orijinal değerlere döner.
        max_budget varsa: price <= max_budget × 1.2 filtresi tüm candidate pool'lara uygulanır.
        """
        if not interests:
            return await self._popular_feed(offset, limit, exclude_user_id=user_id)

        subcat_interests = await self.get_user_subcategory_interests(user_id)

        # Hesitation sinyali: kullanıcının teklif tereddüdü olan ilanlar
        # Bu ilanlar için seen_decay cezası sıfırlanır (tekrar göster)
        redis = await get_redis()
        hes_raw = await redis.smembers(f"hesitated:{user_id}")
        hesitated_ids: set[int] = {int(x) for x in hes_raw} if hes_raw else set()

        # ── Saat dilimi bağlam sinyali ────────────────────────────────────────────
        hour = datetime.now(UTC).hour
        if user_embedding is not None and len(user_embedding) > 0:
            freshness_w = 0.22 if 6 <= hour <= 10 else 0.15
            social_w = 0.12 if 19 <= hour <= 23 else 0.08
            cat_w, quality_w, content_quality_w, explore_w, host_w, conv_w, seen_w = (
                0.22,
                0.15,
                0.08,
                0.04,
                0.04,
                0.06,
                0.25,
            )
        else:
            freshness_w = 0.28 if 6 <= hour <= 10 else 0.20
            social_w = 0.14 if 19 <= hour <= 23 else 0.10
            cat_w, quality_w, content_quality_w, explore_w, host_w, conv_w, seen_w = (
                0.32,
                0.18,
                0.08,
                0.05,
                0.05,
                0.08,
                0.30,
            )
        subcat_w = 0.08

        # Condition tercih terimi (Redis → normalize edilmiş SQL CASE)
        cond_expr = await self._get_condition_pref_expr(user_id)
        cond_w = 0.05

        # Top-5 kategori ve skorları
        top_cats = sorted(interests.items(), key=lambda x: x[1], reverse=True)[:5]
        top_cat_names = [c for c, _ in top_cats]

        # Affinity skoru için CASE ifadesi
        cat_cases = " ".join(f"WHEN l.category = '{cat}' THEN {score:.4f}" for cat, score in top_cats)
        cat_affinity_expr = f"CASE {cat_cases} ELSE 0.0 END"

        # Subcategory affinity — top-8 (category|subcategory) çifti
        top_subcats = sorted(subcat_interests.items(), key=lambda x: x[1], reverse=True)[:8]
        if top_subcats:
            subcat_cases = " ".join(
                f"WHEN l.category || '|' || COALESCE(l.subcategory, '') = '{key}' THEN {score:.4f}"
                for key, score in top_subcats
            )
            subcat_affinity_expr = f"CASE {subcat_cases} ELSE 0.0 END"
        else:
            subcat_affinity_expr = "0.0"

        # Exploration bonusu — top-5 dışı
        exploration_expr = (
            f"CASE WHEN l.category NOT IN ({','.join(repr(c) for c in top_cat_names)}) THEN 0.3 ELSE 0.0 END"
        )

        influence_w = 0.03

        # Satıcı influence boost — Redis'ten batch okuma
        influence_values_sql = "VALUES (-1, 0.0::float)"
        try:
            redis = await get_redis()
            seller_res = await self.uow.session.execute(
                text(
                    "SELECT DISTINCT l.user_id FROM listings l "
                    "WHERE l.status = 'active' "
                    "AND l.user_id != :uid AND l.category = ANY(:cats) LIMIT 120"
                ),
                {"uid": user_id, "cats": top_cat_names},
            )
            seller_ids = [r[0] for r in seller_res.all()]
            if seller_ids:
                raw_ranks = await redis.mget(*[f"influence_rank:{sid}" for sid in seller_ids])
                pairs = [f"({sid}, {int(rv) / 100.0:.4f})" for sid, rv in zip(seller_ids, raw_ranks, strict=False) if rv is not None]
                if pairs:
                    influence_values_sql = "VALUES " + ", ".join(pairs)
        except Exception:
            pass

        # Filtreler
        ni_filter = f"AND l.id NOT IN ({','.join(str(i) for i in excluded_ids)})" if excluded_ids else ""
        hesitated_sql = f"({','.join(str(i) for i in hesitated_ids)})" if hesitated_ids else "(0)"

        # Python greedy diversity için yeterli aday havuzu çek
        pool_size = min((limit + offset) * 4, 400)

        budget_clause = ""
        params: dict = {
            "uid": user_id,
            "top_cats": tuple(top_cat_names),
            "seed": seed,
            "pool_lim": pool_size,
        }
        if max_budget is not None:
            budget_clause = "AND (l.price IS NULL OR l.price <= :price_ceiling)"
            params["price_ceiling"] = float(max_budget) * 1.2

        # pgvector / FAISS desteği — embedding varsa pool + scoring terimi eklenir
        pgvec_pool_sql = ""
        pgvec_score_term = "0.0"
        if user_embedding:
            vec_str = "[" + ",".join(f"{x:.8f}" for x in user_embedding) + "]"
            params["vec"] = vec_str
            pgvec_score_term = (
                "CASE WHEN l.embedding IS NOT NULL "
                "THEN (1.0 - (l.embedding <=> CAST(:vec AS vector))) * 0.20 ELSE 0.0 END"
            )
            # FAISS → pgvector SQL taramasını bypass et
            _faiss_used = False
            try:
                import numpy as _np

                from app.services.ml.faiss_service import faiss_search

                _fvec = _np.array(user_embedding, dtype=_np.float32)
                faiss_ids_score = await faiss_search(_fvec, k=80)
                if faiss_ids_score:
                    faiss_ids_str = ",".join(str(i) for i in faiss_ids_score)
                    pgvec_pool_sql = f"""
                        UNION
                        -- FAISS pool: in-memory ANN (pgvector taraması bypass)
                        (
                            SELECT l.id
                            FROM listings l
                            WHERE l.id IN ({faiss_ids_str})
                              AND l.status = 'active'
                              AND l.status != 'deleted'
                              AND l.user_id != :uid
                              {ni_filter}
                              {budget_clause}
                        )
                    """
                    _faiss_used = True
            except Exception as _exc:
                logger.debug("[Score&Rank] FAISS atlandı, pgvector fallback: %s", _exc)

            if not _faiss_used:
                pgvec_pool_sql = f"""
                    UNION
                    -- pgvector pool: semantik benzerlik (embedding tabanlı)
                    (
                        SELECT l.id
                        FROM listings l
                        WHERE l.status = 'active'
                          AND l.status != 'deleted'
                          AND l.embedding IS NOT NULL
                          AND l.user_id != :uid
                          {ni_filter}
                          {budget_clause}
                        ORDER BY l.embedding <=> CAST(:vec AS vector)
                        LIMIT 80
                    )
                """

        sql = text(f"""
            WITH candidates AS (
                -- Affinity pool: ilgi kategorilerinden yeni ilanlar
                (
                    SELECT l.id
                    FROM listings l
                    WHERE l.status = 'active'
                      AND l.status != 'deleted'
                      AND l.user_id != :uid
                      AND l.category IN :top_cats
                      {ni_filter}
                      {budget_clause}
                    ORDER BY l.created_at DESC
                    LIMIT 250
                )
                UNION
                -- Social pool: takip edilenlerin son ilanları
                (
                    SELECT l.id
                    FROM listings l
                    INNER JOIN follows f ON f.followed_id = l.user_id AND f.follower_id = :uid
                    WHERE l.status = 'active'
                      AND l.user_id != :uid
                      {ni_filter}
                      {budget_clause}
                    ORDER BY l.created_at DESC
                    LIMIT 50
                )
                UNION
                -- Exploration pool: farklı kategorilerden kaliteli ilanlar
                (
                    SELECT l.id
                    FROM listings l
                    LEFT JOIN listing_likes ll ON ll.listing_id = l.id
                    WHERE l.status = 'active'
                      AND l.status != 'deleted'
                      AND l.user_id != :uid
                      AND l.category NOT IN :top_cats
                      {ni_filter}
                      {budget_clause}
                    GROUP BY l.id
                    HAVING COUNT(ll.id) >= 1
                    ORDER BY l.created_at DESC
                    LIMIT 100
                )
                {pgvec_pool_sql}
            ),
            -- Host kalitesi: son 30 gündeki ortalama yayın süresi (2 saat = tam puan)
            host_quality AS (
                SELECT host_id,
                       LEAST(
                           AVG(EXTRACT(EPOCH FROM (ended_at - started_at))),
                           7200
                       ) / 7200.0 AS quality
                FROM live_streams
                WHERE ended_at IS NOT NULL
                  AND started_at IS NOT NULL
                  AND started_at > NOW() - INTERVAL '30 days'
                GROUP BY host_id
            ),
            -- Satıcı conversion oranı: son 30 gündeki kazanılan / toplam açık artırma
            seller_conv AS (
                SELECT li.user_id AS seller_id,
                       COUNT(CASE WHEN a.winner_id IS NOT NULL THEN 1 END)::float /
                       NULLIF(COUNT(*), 0) AS conv_rate
                FROM auctions a
                INNER JOIN listings li ON li.id = a.listing_id
                WHERE a.ended_at > NOW() - INTERVAL '30 days'
                GROUP BY li.user_id
            ),
            seller_influence AS (
                SELECT seller_id, boost FROM ({influence_values_sql}) AS t(seller_id bigint, boost float)
            ),
            scored AS (
                SELECT
                    l.id,
                    l.category,
                    l.subcategory,
                    (
                        ({cat_affinity_expr}) * {cat_w}
                        + ({subcat_affinity_expr}) * {subcat_w}
                        + {pgvec_score_term}
                        + LEAST(LOG(1.0 + COALESCE(lk.like_count, 0)) / 5.0, 1.0) * {quality_w}
                        + COALESCE(l.quality_score, 0.5) * {content_quality_w}
                        + EXP(-EXTRACT(EPOCH FROM (NOW() - l.created_at)) / 604800.0) * {freshness_w}
                        + COALESCE(soc.is_followed, 0.0) * {social_w}
                        + ({exploration_expr}) * {explore_w}
                        + (ABS(HASHTEXT(l.id::text || :seed)::float / 2147483647.0)) * 0.02
                        - (CASE WHEN l.id IN {hesitated_sql} THEN 0.0
                               ELSE COALESCE(imp.seen_decay, 0.0)
                           END) * {seen_w}
                        + COALESCE(hq.quality, 0.0) * {host_w}
                        + COALESCE(sc.conv_rate, 0.0) * {conv_w}
                        + COALESCE(si.boost, 0.0) * {influence_w}
                        + ({cond_expr}) * {cond_w}
                    ) AS feed_score
                FROM candidates c
                INNER JOIN listings l ON l.id = c.id
                LEFT JOIN (
                    SELECT listing_id, COUNT(*) AS like_count
                    FROM listing_likes
                    GROUP BY listing_id
                ) lk ON lk.listing_id = l.id
                LEFT JOIN (
                    SELECT l2.id, 1.0 AS is_followed
                    FROM listings l2
                    INNER JOIN follows f ON f.followed_id = l2.user_id AND f.follower_id = :uid
                ) soc ON soc.id = l.id
                LEFT JOIN (
                    SELECT listing_id,
                           GREATEST(0.0, 1.0 - EXTRACT(EPOCH FROM (NOW() - seen_at)) / (30.0 * 86400)) AS seen_decay
                    FROM listing_impressions
                    WHERE user_id = :uid
                      AND seen_at > NOW() - INTERVAL '30 days'
                ) imp ON imp.listing_id = l.id
                LEFT JOIN host_quality hq ON hq.host_id = l.user_id
                LEFT JOIN seller_conv sc ON sc.seller_id = l.user_id
                LEFT JOIN seller_influence si ON si.seller_id = l.user_id
            )
            SELECT id, category, subcategory, feed_score
            FROM scored
            ORDER BY feed_score DESC
            LIMIT :pool_lim
        """)

        rows = (await self.uow.session.execute(sql, params)).all()

        # ── Lambda engagement + hesitation re-rank ────────────────────────────
        # nodeData'nın 00:05-00:50 UTC precompute'u: CH 24h penceresi → Redis.
        # Sinyaller mevcut feed_score'a eklenir; key yoksa rows sıralaması korunur.
        # Ağırlıklar küçük tutuldu — SQL sinyallerini (affinity, freshness, seen) bozmaz.
        _LAMBDA_ENG_W = 0.05   # engagement composite score (views+likes*3+bids*5+shares*2)
        _LAMBDA_HES_W = 0.03   # global hesitation sayısı (sosyal kanıt sinyali)
        _LAMBDA_ENG_NORM = 1000.0   # normalizasyon tavanı (score birimi)
        _LAMBDA_HES_NORM = 50.0     # normalizasyon tavanı (hesitation sayısı)

        row_ids = [row.id for row in rows]
        eng_map, hes_map = await _fetch_lambda_engagement(row_ids)

        if eng_map or hes_map:
            boosted_scores: dict[int, float] = {
                row.id: row.feed_score
                + min((eng_map[row.id].score / _LAMBDA_ENG_NORM), 1.0) * _LAMBDA_ENG_W
                + min((hes_map.get(row.id, 0) / _LAMBDA_HES_NORM), 1.0) * _LAMBDA_HES_W
                for row in rows
                if row.id in eng_map or row.id in hes_map
            }
            if boosted_scores:
                rows = sorted(
                    rows,
                    key=lambda r: boosted_scores.get(r.id, r.feed_score),
                    reverse=True,
                )
        # ─────────────────────────────────────────────────────────────────────

        # Greedy kategori + subcategory çeşitliliği
        MAX_PER_CAT = 4
        MAX_PER_SUBCAT = 2
        cat_counts: dict[str, int] = {}
        subcat_counts: dict[str, int] = {}
        diverse_ids: list[int] = []
        overflow_ids: list[int] = []
        for row in rows:
            cat = row.category or ""
            subcat = row.subcategory or ""
            subcat_key = f"{cat}|{subcat}" if subcat else ""
            cat_ok = cat_counts.get(cat, 0) < MAX_PER_CAT
            subcat_ok = not subcat_key or subcat_counts.get(subcat_key, 0) < MAX_PER_SUBCAT
            if cat_ok and subcat_ok:
                diverse_ids.append(row.id)
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
                if subcat_key:
                    subcat_counts[subcat_key] = subcat_counts.get(subcat_key, 0) + 1
            else:
                overflow_ids.append(row.id)
            if len(diverse_ids) >= limit + offset:
                break

        if len(diverse_ids) < limit + offset:
            diverse_ids.extend(overflow_ids[: limit + offset - len(diverse_ids)])

        return diverse_ids[offset : offset + limit]

    async def _popular_feed(self, offset: int, limit: int, exclude_user_id: int | None = None) -> list[int]:
        """
        Cold start ve misafir kullanıcılar için en popüler ilanlar.

        Sıralama: PG likes+quality skoru.
        lambda:hot_leads key'i varsa (00:40–05:40 UTC) bu ilanlar havuzun önüne eklenir.
        Önce son 180 günde dener; sonuç boşsa tüm zamanlara genişler.
        """
        uid_filter = "AND l.user_id != :uid" if exclude_user_id else ""
        params: dict = {"lim": limit, "off": offset}
        if exclude_user_id:
            params["uid"] = exclude_user_id

        for interval in ("180 days", None):
            date_filter = f"AND l.created_at > NOW() - INTERVAL '{interval}'" if interval else ""
            result = await self.uow.session.execute(
                text(f"""
                    SELECT l.id
                    FROM listings l
                    LEFT JOIN listing_likes ll ON ll.listing_id = l.id
                    WHERE l.status = 'active'
                      AND l.status != 'deleted'
                      {date_filter}
                      {uid_filter}
                    GROUP BY l.id
                    ORDER BY (COUNT(ll.id) * 1.5 + COALESCE(l.quality_score, 0.5) * 4.0) DESC, l.created_at DESC
                    LIMIT :lim OFFSET :off
                """),
                params,
            )
            ids = [row.id for row in result]
            if not ids:
                continue

            # lambda:hot_leads — 4h penceresindeki sıcak ilanları öne al (TTL 5h)
            hot = await lambda_cache.get_hot_leads(limit=limit)
            if hot:
                exclude_set = {exclude_user_id} if exclude_user_id else set()
                hot_filtered = [lid for lid in hot if lid not in exclude_set and lid in set(ids)]
                remaining = [lid for lid in ids if lid not in set(hot_filtered)]
                ids = (hot_filtered + remaining)[:limit]

            return ids
        return []

    async def _mark_impressions(
        self,
        user_id: int,
        listing_ids: list[int],
    ) -> None:
        """Gösterilen ilanları listing_impressions tablosuna yazar (upsert)."""
        if not listing_ids:
            return

        # 1. DEADLOCK ÇÖZÜMÜ: ID'leri benzersiz yapıp küçükten büyüğe sıralıyoruz.
        # Böylece Postgres kilitleri her zaman aynı sırayla (örn: 1 -> 2 -> 3) alır ve kilitlenme olmaz.
        sorted_lids = sorted(list(set(listing_ids)))

        try:
            await self.uow.session.execute(
                text("""
                    INSERT INTO listing_impressions (user_id, listing_id)
                    VALUES (:uid, :lid)
                    ON CONFLICT (user_id, listing_id) DO UPDATE SET seen_at = NOW()
                """),
                [{"uid": user_id, "lid": lid} for lid in sorted_lids],
            )
            await self.uow.session.commit()
        except Exception as exc:
            # 2. ZOMBİ İŞLEM ÇÖZÜMÜ: Olası bir hatada kilitli kalan oturumu temizliyoruz.
            await self.uow.session.rollback()
            logger.warning("[Feed] Impression yazılamadı, rollback yapıldı: %s", exc)

    # ── For-You Feed (pgvector cosine distance) ──────────────────────────────────

    FORYOU_CACHE_TTL = 900  # 15 dakika — yeni etkileşimler daha hızlı yansısın
    FORYOU_POOL_SIZE = 500  # Önceden hesaplanan ID havuzu (25 sayfa x 20 ilan)

    async def get_foryou_feed(
        self,
        user_id: int,
        page: int,
    ) -> list[dict]:
        """
        Embedding tabanlı 'Sana Özel' akışı.

        - user.preference_embedding yoksa → cold start (popüler ilanlar)
        - varsa → pgvector cosine distance ile en yakın ilanlar
        - user.max_budget varsa price <= max_budget * 1.2 filtresi uygulanır
        - Tüm ID havuzu Redis'te 5 dk önbelleklenir; sayfalama Redis'ten yapılır
        """
        all_ids = await raw_get_or_compute(
            f"feed:foryou:{user_id}",
            compute_fn=lambda: self._compute_foryou_ids(user_id, limit=self.FORYOU_POOL_SIZE),
            ttl=self.FORYOU_CACHE_TTL,
        ) or []

        start = page * PAGE_SIZE
        listing_ids = all_ids[start : start + PAGE_SIZE]

        if not listing_ids:
            return []

        rows_result = await self.uow.session.execute(
            select(Listing, User)
            .join(User, User.id == Listing.user_id)
            .where(
                Listing.id.in_(listing_ids),
                Listing.status == ListingStatus.ACTIVE,
                Listing.status != ListingStatus.DELETED,
                Listing.user_id != user_id,
            )
        )
        rows = {listing.id: (listing, user) for listing, user in rows_result.all()}
        counts, liked_set = await LikeService.batch_listing_likes(self.uow.session, listing_ids, user_id)

        foryou_uids = list({rows[lid][1].id for lid in listing_ids if lid in rows})
        badge_map_fy, _trending_cats_fy, trending_lids_fy, _trust_map_fy, _influence_map_fy = await _fetch_seller_meta(
            foryou_uids
        )

        result = []
        for lid in listing_ids:
            if lid not in rows:
                continue
            listing, user = rows[lid]
            result.append(
                _card_dict(
                    listing,
                    user,
                    counts.get(lid, 0),
                    lid in liked_set,
                    seller_badge=badge_map_fy.get(user.id),
                    is_trending=listing.id in trending_lids_fy,
                )
            )

        # Organik ilanları listing_impressions'a yaz (sponsored hariç)
        organic_ids = [r["id"] for r in result]
        if organic_ids:
            try:
                await self._mark_impressions(user_id, organic_ids)
            except Exception as exc:
                logger.warning("[ForYou] Impression yazılamadı: %s", exc)

        # Sponsored ilan enjeksiyonu — sadece ilk sayfa
        if page == 0:
            try:
                ad_items = await self._get_sponsored_listings(user_id=user_id, exclude_user_id=user_id)
                result = self._inject_ads(result, ad_items)
            except Exception as exc:
                logger.warning("[Feed] Sponsored enjeksiyonu atlandı: %s", exc)

        return result

    async def _compute_foryou_ids(self, user_id: int, limit: int) -> list[int]:
        """
        Kullanıcının preference_embedding'ine en yakın ilan ID'lerini döndürür.

        Strateji:
          - pgvector pool (semantic, limit*2 aday) + sosyal pool (takip edilen satıcılar, 30 aday)
          - SQL re-ranking: pgvec_sim × 0.45 + freshness × 0.15 + social × 0.12 + quality × 0.10 − seen × 0.20
          - Python ALS blending: sql_score × 0.80 + als_score × 0.20 (ALS vektörü varsa)
          - 'not_interested' Redis seti hariç tutulur.
          - max_budget varsa price <= max_budget × 1.2 filtresi uygulanır.
          - Son 3 günde görülen ilanlar yumuşak cezalandırılır (hard filter değil).
          - Embedding yoksa cold start (popüler ilanlar).
        """
        redis = await get_redis()
        user = await self.uow.session.scalar(select(User).where(User.id == user_id))

        try:
            session_b64 = await redis.get(f"feed:session:{user_id}")
        except Exception:
            session_b64 = None
            await redis.delete(f"feed:session:{user_id}")
        sess_vec = np.array([], dtype=np.float32)
        if session_b64:
            try:
                sess_vec = np.frombuffer(base64.b64decode(session_b64), dtype=np.float32)
            except Exception:
                sess_vec = np.array([], dtype=np.float32)

        if user is None or user.preference_embedding is None:
            # K-Means cold start: onboarding kategorilerinden başlangıç embedding
            cold_start_vec = None
            try:
                from app.services.ml.kmeans_service import get_cold_start_embedding

                interests = await self.get_user_interests(user_id)
                if interests:
                    cold_start_vec = get_cold_start_embedding(interests)
            except Exception as _exc:
                logger.debug("[ForYou] K-Means cold start atlandı: %s", _exc)

            if cold_start_vec is not None:
                try:
                    from sqlalchemy import update as _sa_update

                    await self.uow.session.execute(
                        _sa_update(User).where(User.id == user_id).values(preference_embedding=cold_start_vec)
                    )
                    await self.uow.session.commit()
                except Exception:
                    pass
                pref_vec = np.array(cold_start_vec, dtype=np.float32)
            elif sess_vec.size > 0:
                # Zero-Latency In-Session drift: DB embedding yoksa bile oturum içi tıklama vektörüyle semantik arama yap
                pref_vec = sess_vec
                logger.debug("[ForYou] DB embedding yok, in-session drift vektörü kullanıldı (user_id=%s)", user_id)
            else:
                return await self._popular_feed(0, limit, exclude_user_id=user_id)
        else:
            pref_vec = np.array(user.preference_embedding, dtype=np.float32)
            if sess_vec.size > 0 and sess_vec.shape == pref_vec.shape:
                blended = pref_vec * 0.70 + sess_vec * 0.30
                bn = np.linalg.norm(blended)
                if bn > 0:
                    blended /= bn
                pref_vec = blended

        vec_str = "[" + ",".join(f"{x:.8f}" for x in pref_vec.tolist()) + "]"

        # Condition tercih terimi (Redis → normalize edilmiş SQL CASE)
        cond_expr_fy = await self._get_condition_pref_expr(user_id)

        # not_interested filtresi (Redis)
        excluded_raw = await redis.smembers(f"not_interested:{user_id}")
        excluded_ids = [int(x) for x in excluded_raw] if excluded_raw else []
        ni_filter = f"AND l.id NOT IN ({','.join(str(i) for i in excluded_ids)})" if excluded_ids else ""

        # Bütçe filtresi (max_budget × 1.2 tolerans)
        budget_clause = ""
        params: dict = {
            "uid": user_id,
            "vec": vec_str,
            "lim": limit,
            "pgvec_lim": limit * 2,
        }
        if user.max_budget is not None:
            budget_clause = "AND (l.price IS NULL OR l.price <= :price_ceiling)"
            params["price_ceiling"] = float(user.max_budget) * 1.2

        # Item2Vec benzer ilanlar — kullanıcının son görüntülemelerinden
        # NOT: item_id kolonu user_interactions'da, analytics_events'te değil
        item2vec_pool_sql = ""
        try:
            from app.services.ml.item2vec_service import get_similar_from_redis

            recent_rows = await self.uow.session.execute(
                text("""
                    SELECT item_id FROM user_interactions
                    WHERE user_id = :uid
                      AND item_type = 'listing'
                      AND interaction_type IN ('listing_view', 'detail_dwell')
                      AND created_at > NOW() - INTERVAL '7 days'
                    GROUP BY item_id
                    ORDER BY MAX(created_at) DESC
                    LIMIT 5
                """),
                {"uid": user_id},
            )
            recent_viewed = [r[0] for r in recent_rows]
            excl_set = set(excluded_ids)
            i2v_ids: list[int] = []
            seen_i2v: set[int] = set()
            if recent_viewed:
                from app.utils.redis_client import get_redis as _get_redis
                _redis = await _get_redis()
                raw_sims = await _redis.mget(*[f"item2vec:sim:{lid}" for lid in recent_viewed])
                import json as _json
                for raw in raw_sims:
                    if raw is None:
                        continue
                    for sid in _json.loads(raw):
                        if sid not in seen_i2v and sid not in excl_set:
                            i2v_ids.append(sid)
                            seen_i2v.add(sid)
                        if len(i2v_ids) >= 40:
                            break
                    if len(i2v_ids) >= 40:
                        break

                # lambda:similar — nodeData'nın gecelik precompute'u (tamamlayıcı kaynak)
                for src_id in recent_viewed:
                    if len(i2v_ids) >= 40:
                        break
                    try:
                        lam_sims = await lambda_cache.get_similar_listings(src_id)
                        for sid in lam_sims:
                            if sid not in seen_i2v and sid not in excl_set:
                                i2v_ids.append(sid)
                                seen_i2v.add(sid)
                            if len(i2v_ids) >= 40:
                                break
                    except Exception:
                        pass
            if i2v_ids:
                # ANY(ARRAY[...]) — IN yerine sabit değer listesi olarak gömülür
                i2v_id_list = ",".join(str(i) for i in i2v_ids)
                item2vec_pool_sql = f"""
                    UNION ALL
                    SELECT l.id, 0.35 AS sim_score
                    FROM listings l
                    WHERE l.id IN ({i2v_id_list})
                      AND l.status = 'active'
                      AND l.status != 'deleted'
                      AND l.user_id != :uid
                      {ni_filter}
                """
        except Exception as exc:
            logger.debug("[ForYou] Item2Vec pool atlandı: %s", exc)

        # BPR collaborative filtering önerileri (Redis önbelleğinden)
        bpr_pool_sql = ""
        try:
            from app.services.ml.bpr_service import get_bpr_recommendations

            bpr_ids_raw = await get_bpr_recommendations(user_id)
            bpr_ids = [i for i in bpr_ids_raw if i not in set(excluded_ids)][:25]
            if bpr_ids:
                bpr_id_list = ",".join(str(i) for i in bpr_ids)
                bpr_pool_sql = f"""
                    UNION ALL
                    SELECT l.id, 0.40 AS sim_score
                    FROM listings l
                    WHERE l.id IN ({bpr_id_list})
                      AND l.status = 'active'
                      AND l.status != 'deleted'
                      AND l.user_id != :uid
                      {ni_filter}
                """
        except Exception as exc:
            logger.debug("[ForYou] BPR pool atlandı: %s", exc)

        # FAISS candidate retrieval — pgvector SQL taramasını bypass eder
        # FAISS: in-memory ANN, ~1ms vs pgvector ~50-200ms for full scan
        pgvec_pool_clause = f"""
            SELECT l.id,
                   (1.0 - (l.embedding <=> CAST(:vec AS vector))) AS sim_score
            FROM listings l
            WHERE l.status = 'active'
              AND l.status != 'deleted'
              AND l.embedding IS NOT NULL
              AND l.user_id != :uid
              {ni_filter}
              {budget_clause}
            ORDER BY l.embedding <=> CAST(:vec AS vector)
            LIMIT :pgvec_lim
        """
        try:
            from app.services.ml.faiss_service import faiss_search

            faiss_ids = await faiss_search(pref_vec, k=limit * 2)
            if faiss_ids:
                faiss_ids_str = ",".join(str(i) for i in faiss_ids)
                # FAISS verdi → pgvec taraması yok, sadece bu ID'ler üzerinde
                # pgvector similarity score hesapla (mevcut scoring formülü bozulmaz)
                pgvec_pool_clause = f"""
                    SELECT l.id,
                           (1.0 - (l.embedding <=> CAST(:vec AS vector))) AS sim_score
                    FROM listings l
                    WHERE l.id IN ({faiss_ids_str})
                      AND l.status = 'active'
                      AND l.status != 'deleted'
                      AND l.user_id != :uid
                      {ni_filter}
                      {budget_clause}
                """
        except Exception as exc:
            logger.debug("[ForYou] FAISS atlandı, pgvector fallback: %s", exc)

        # SQL: candidate pool + temel skorlama — diversity için limit*3 aday çek
        diverse_lim = limit * 3
        params["diverse_lim"] = diverse_lim

        result = await self.uow.session.execute(
            text(f"""
                WITH pgvec_pool AS (
                    {pgvec_pool_clause}
                ),
                social_pool AS (
                    SELECT l.id, 0.0 AS sim_score
                    FROM listings l
                    INNER JOIN follows f ON f.followed_id = l.user_id AND f.follower_id = :uid
                    WHERE l.status = 'active'
                      AND l.user_id != :uid
                      {ni_filter}
                      {budget_clause}
                    ORDER BY l.created_at DESC
                    LIMIT 30
                ),
                all_candidates AS (
                    SELECT id, MAX(sim_score) AS sim_score
                    FROM (
                        SELECT id, sim_score FROM pgvec_pool
                        UNION ALL
                        SELECT id, sim_score FROM social_pool
                        {item2vec_pool_sql}
                        {bpr_pool_sql}
                    ) combined
                    GROUP BY id
                ),
                scored AS (
                    SELECT
                        c.id,
                        l.category,
                        c.sim_score * 0.45
                        + EXP(-EXTRACT(EPOCH FROM (NOW() - l.created_at)) / 1209600.0) * 0.12
                        + COALESCE(soc.social_bonus, 0.0) * 0.12
                        + LEAST(LOG(1.0 + COALESCE(lk.like_count, 0)) / 5.0, 1.0) * 0.07
                        + COALESCE(l.quality_score, 0.5) * 0.08
                        - COALESCE(imp.seen_decay, 0.0) * 0.20
                        + ({cond_expr_fy}) * 0.05
                        AS sql_score
                    FROM all_candidates c
                    INNER JOIN listings l ON l.id = c.id
                    LEFT JOIN (
                        SELECT listing_id, COUNT(*) AS like_count
                        FROM listing_likes GROUP BY listing_id
                    ) lk ON lk.listing_id = c.id
                    LEFT JOIN (
                        SELECT DISTINCT l2.id, 1.0 AS social_bonus
                        FROM listings l2
                        INNER JOIN follows f ON f.followed_id = l2.user_id AND f.follower_id = :uid
                    ) soc ON soc.id = c.id
                    LEFT JOIN (
                        SELECT listing_id,
                               GREATEST(0.0, 1.0 - EXTRACT(EPOCH FROM (NOW() - seen_at)) / (30.0 * 86400)) AS seen_decay
                        FROM listing_impressions
                        WHERE user_id = :uid
                          AND seen_at > NOW() - INTERVAL '30 days'
                    ) imp ON imp.listing_id = c.id
                )
                SELECT id, category, sql_score FROM scored
                ORDER BY sql_score DESC
                LIMIT :diverse_lim
            """),
            params,
        )
        rows = result.all()

        if not rows:
            return await self._popular_feed(0, limit, exclude_user_id=user_id)

        cat_map: dict[int, str] = {r.id: (r.category or "") for r in rows}
        candidate_ids = list(dict.fromkeys(r.id for r in rows))
        sql_scores: dict[int, float] = {r.id: float(r.sql_score) for r in rows}

        # ALS blending — her iki skoru [0,1] normalize et, sonra ağırlıklı topla
        try:
            als_scores = await get_als_scores(user_id, candidate_ids)
        except Exception as exc:
            logger.warning("[ForYou] ALS skorları alınamadı, atlanıyor: %s", exc)
            als_scores = {}

        # Velocity trending boost — Redis'ten 30dk'lık sinyali çek
        try:
            trending_raw = await redis.smembers("trending:listings:velocity")
            trending_velocity_ids: set[int] = {int(x) for x in trending_raw} if trending_raw else set()
        except Exception:
            trending_velocity_ids = set()

        if als_scores:
            sql_vals = list(sql_scores.values())
            sql_min, sql_max = min(sql_vals), max(sql_vals)
            sql_range = sql_max - sql_min or 1.0
            norm_sql = {k: (v - sql_min) / sql_range for k, v in sql_scores.items()}

            als_vals = list(als_scores.values())
            als_min, als_max = min(als_vals), max(als_vals)
            als_range = als_max - als_min or 1.0
            norm_als = {k: (v - als_min) / als_range for k, v in als_scores.items()}

            final_scores = {
                lid: (
                    norm_sql.get(lid, 0.0) * 0.80
                    + norm_als.get(lid, 0.0) * 0.20
                    + (0.10 if lid in trending_velocity_ids else 0.0)
                )
                for lid in candidate_ids
            }
        else:
            final_scores = {
                lid: sql_scores.get(lid, 0.0) + (0.10 if lid in trending_velocity_ids else 0.0) for lid in candidate_ids
            }

        # Thompson Sampling: her kategori için dinamik slot sayısı
        # Keşifçi kategoriler (düşük β) daha az slot, kanıtlanmış kategoriler daha fazla
        all_cats = list({cat_map.get(lid, "") for lid in candidate_ids} - {""})
        ts_scores: dict[str, float] = {}
        try:
            from app.services.ml.thompson_sampling import sample_category_priorities

            ts_scores = await sample_category_priorities(user_id, all_cats)
        except Exception as _ts_exc:
            logger.debug("[ForYou] Thompson Sampling atlandı: %s", _ts_exc)

        # Dinamik MAX_PER_CAT: [2, 6] arasında Thompson Sample'a göre ölçeklenir
        # ts_score yüksek (güvenilir) → 6 slot, düşük (keşif) → 2 slot
        def _max_slots(cat: str) -> int:
            score = ts_scores.get(cat, 0.5)  # varsayılan: belirsiz
            return max(2, min(6, round(2 + score * 4)))

        sorted_ids = sorted(candidate_ids, key=lambda lid: final_scores[lid], reverse=True)
        cat_counts: dict[str, int] = {}
        diverse_ids: list[int] = []
        overflow_ids: list[int] = []
        for lid in sorted_ids:
            cat = cat_map.get(lid, "")
            if cat_counts.get(cat, 0) < _max_slots(cat):
                diverse_ids.append(lid)
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
            else:
                overflow_ids.append(lid)
            if len(diverse_ids) >= limit:
                break
        if len(diverse_ids) < limit:
            diverse_ids.extend(overflow_ids[: limit - len(diverse_ids)])

        return diverse_ids[:limit]

    # ── Sponsored İlan Enjeksiyonu ────────────────────────────────────────────────

    _AD_FREQ_CAP = 3  # bir kullanıcı aynı reklamı 24 saatte max 3 kez görür
    _AD_FREQ_TTL = 86400  # saniye (24 saat)
    _CAT_MATCH_BOOST = 2.5  # kullanıcı ilgi kategorisiyle örtüşen reklama skor çarpanı

    async def _get_user_top_categories(self, user_id: int, n: int = 5) -> list[str]:
        """Kullanıcının son 30 gündeki izlenim geçmişinden en çok ilgi duyduğu kategorileri döndürür.
        Sonuç 1 saat Redis'te önbelleklenir."""
        redis = await get_redis()
        cache_key = f"user_top_cats:{user_id}"
        cached = await redis.get(cache_key)
        if cached:
            return json.loads(cached)

        result = await self.uow.session.execute(
            text("""
                SELECT l.category, COUNT(*) AS cnt
                FROM listing_impressions li
                JOIN listings l ON l.id = li.listing_id
                WHERE li.user_id = :uid
                  AND li.seen_at > NOW() - INTERVAL '30 days'
                  AND l.status != 'deleted'
                GROUP BY l.category
                ORDER BY cnt DESC
                LIMIT :n
            """),
            {"uid": user_id, "n": n},
        )
        cats = [row.category for row in result]
        if cats:
            await redis.set(cache_key, json.dumps(cats), ex=3600)
        return cats

    async def _get_sponsored_listings(
        self,
        user_id: int | None = None,
        exclude_user_id: int | None = None,
    ) -> list[dict]:
        """
        Kullanıcıya özel, frekans-kısıtlı ve kategori-hedefli sponsored ilan seçimi.

        1. Redis'teki aktif kampanyaları tarar.
        2. Aynı kullanıcıya aynı reklamı 24 saatte _AD_FREQ_CAP kereden fazla göstermez.
        3. Kullanıcının son 30 günlük kategori geçmişiyle örtüşen reklamlara _CAT_MATCH_BOOST çarpanı uygular.
        4. 80% exploit (en yüksek skor) + 20% keşif (rastgele) ile slot'ları doldurur.
        """
        redis = await get_redis()

        # "ad_campaigns:active" set'i yalnızca aktif kampanya ID'lerini tutar.
        # Keyspace SCAN yerine O(N) SMEMBERS — kampanya sayısı küçük (~50 max).
        raw_ids = await redis.smembers("ad_campaigns:active")
        all_ids: list[int] = []
        for raw in raw_ids:
            try:
                all_ids.append(int(raw))
            except (ValueError, TypeError):
                continue

        if not all_ids:
            return []

        # Rastgele örnekleme: ölü slotların ilk 50'yi tıklamasını önler.
        campaign_ids = random.sample(all_ids, min(len(all_ids), 50))

        # Kampanya meta verilerini çek
        rows = await self.uow.session.execute(
            select(AdCampaign, Listing, User)
            .join(Listing, Listing.id == AdCampaign.listing_id)
            .join(User, User.id == Listing.user_id)
            .where(
                AdCampaign.id.in_(campaign_ids),
                AdCampaign.status == "active",
                Listing.status == ListingStatus.ACTIVE,
                Listing.status != ListingStatus.DELETED,
                *([Listing.user_id != exclude_user_id] if exclude_user_id else []),
            )
        )
        candidates = rows.all()

        # Self-healing: exclude_user_id veya ilan durum filtreleri nedeniyle
        # candidates'e giremeyen ID'lerin gerçekten pasif olup olmadığını
        # DB'den doğrula — yanlış tahliye (false eviction) önlenir.
        if len(candidates) < len(campaign_ids):
            active_ids = {c.id for c, _, _ in candidates}
            suspect = [cid for cid in campaign_ids if cid not in active_ids]
            if suspect:
                from app.core.logger import fire_and_forget as _fire_and_forget

                async def _purge_stale(ids: list[int]) -> None:
                    try:
                        from sqlalchemy import select as _select

                        from app.database import AsyncSessionLocal
                        from app.models.ad_campaign import AdCampaign as _AC

                        async with AsyncSessionLocal() as db:
                            res = await db.execute(
                                _select(_AC.id).where(
                                    _AC.id.in_(ids),
                                    _AC.status != "active",
                                )
                            )
                            truly_stale = [str(cid) for cid in res.scalars().all()]
                        if truly_stale:
                            r = await get_redis()
                            await r.srem("ad_campaigns:active", *truly_stale)
                    except Exception:
                        pass

                _fire_and_forget(_purge_stale(suspect))

        if not candidates:
            return []

        # ── Frekans kısıtı (frequency cap) ──────────────────────────────────────
        if user_id:
            freq_keys = [f"ad_freq:{user_id}:{c.id}" for c, _, _ in candidates]
            counts = await redis.mget(*freq_keys)
            candidates = [row for row, cnt in zip(candidates, counts, strict=False) if cnt is None or int(cnt) < self._AD_FREQ_CAP]
            if not candidates:
                return []

        # ── Kullanıcı ilgi kategorileri ──────────────────────────────────────────
        user_cats: set[str] = set()
        if user_id:
            with contextlib.suppress(Exception):
                user_cats = set(
                    await self._get_user_top_categories(
                        user_id,
                    )
                )

        # ── Skor hesaplama: cpc_bid × kategori eşleşme çarpanı ──────────────────
        def _ad_score(campaign: AdCampaign, listing: Listing) -> float:
            score = float(campaign.cpc_bid)
            if user_cats and listing.category in user_cats:
                score *= self._CAT_MATCH_BOOST
            return score

        scored = sorted(candidates, key=lambda t: _ad_score(t[0], t[1]), reverse=True)

        # ── 80% exploit + 20% keşif ──────────────────────────────────────────────
        n_slots = len(AD_SLOTS)
        n_exploit = max(1, int(n_slots * 0.8))
        top = scored[:n_exploit]
        rest = scored[n_exploit:]
        n_explore = n_slots - len(top)
        if rest and n_explore > 0:
            explore = random.sample(rest, min(n_explore, len(rest)))
            selected_rows = top + explore
        else:
            selected_rows = top

        sponsor_uids = [user.id for _, _, user in selected_rows[:n_slots]]
        badge_map_sp, _trending_cats_sp, trending_lids_sp, _trust_map_sp, _influence_map_sp = await _fetch_seller_meta(
            sponsor_uids
        )

        return [
            _card_dict(
                listing,
                user,
                0,
                False,
                is_sponsored=True,
                campaign_id=campaign.id,
                seller_badge=badge_map_sp.get(user.id),
                is_trending=listing.id in trending_lids_sp,
            )
            for campaign, listing, user in selected_rows[:n_slots]
        ]

    def _inject_ads(self, organic: list[dict], ads: list[dict]) -> list[dict]:
        """
        Sponsored item'ları organik feed'e AD_SLOTS pozisyonlarına enjekte eder.
        Aynı ilan organik listede zaten varsa önce oradan çıkarılır; böylece ilan
        tek görünür ama is_sponsored=True / campaign_id bilgisiyle (sponsored versiyonu).
        """
        if not ads:
            return organic
        ad_ids = {ad["id"] for ad in ads}
        result = [item for item in organic if item["id"] not in ad_ids]
        for i, ad in enumerate(ads):
            if i >= len(AD_SLOTS):
                break
            pos = min(AD_SLOTS[i] + i, len(result))
            result.insert(pos, ad)
        return result

    # ── Son İlanlar — Karışık Feed ────────────────────────────────────────────────

    _RECENT_PAGE_SIZE = 20
    _INTEREST_SLOTS: ClassVar[list[int]] = [5, 10, 15]  # ilgi enjeksiyonu pozisyonları (0-indexed, insert)

    async def get_mixed_recent_feed(
        self,
        user_id: int | None,
        page: int,
        since_id: int | None = None,
        max_id: int | None = None,
        exclude_ids: list[int] | None = None,
    ) -> list[dict]:
        """
        'Son İlanlar' karışık feed.

        Redis Cache + Delta Fetching Mimarisini kullanır:
          - Delta (since_id): ZREVRANGEBYSCORE feed:recent +inf (since_id
          - Infinite Scroll (max_id): ZREVRANGEBYSCORE feed:recent (max_id -inf LIMIT 0 20
          - Fallback: Eğer Redis'ten yeterli (veya hiç) veri gelmezse SQL'e düşer.
          - Cache Refill: SQL'den veri çekildiğinde lazy olarak Redis'e geri yazılır.
        """

        from app.utils.redis_client import get_redis

        redis = await get_redis()
        base_ids = []
        is_fallback = False

        # -- Backend Seen Tracker --
        seen_key = f"feed:seen:{user_id}" if user_id else None
        if user_id:
            if page == 0 and not since_id:
                await redis.delete(seen_key)
            else:
                seen_raw = await redis.smembers(seen_key)
                if seen_raw:
                    seen_ids = [int(x) for x in seen_raw]
                    exclude_ids = list(set((exclude_ids or []) + seen_ids))

        # 1. Redis'ten çekmeyi dene
        if since_id:
            # Sadece yeni verileri çek (pull-to-refresh)
            # ZREVRANGEBYSCORE key max min -> +inf ile (since_id aralığı
            raw_ids = await redis.zrevrangebyscore(
                "feed:recent", "+inf", f"({since_id}", start=0, num=self._RECENT_PAGE_SIZE
            )
            if raw_ids:
                base_ids = [int(x) for x in raw_ids]
        elif max_id:
            # Eski verilere iniyoruz (scroll down)
            raw_ids = await redis.zrevrangebyscore(
                "feed:recent", f"({max_id}", "-inf", start=0, num=self._RECENT_PAGE_SIZE
            )
            if raw_ids:
                base_ids = [int(x) for x in raw_ids]
        else:
            # İlk yükleme (page 0) - en yüksek score'lu X ilan
            offset = page * self._RECENT_PAGE_SIZE
            raw_ids = await redis.zrevrange("feed:recent", offset, offset + self._RECENT_PAGE_SIZE - 1)
            if raw_ids:
                base_ids = [int(x) for x in raw_ids]

        # Filter excluded ve user's own listings before deciding if we need fallback
        # Aslında excluded_ids user-specific, cache genel. Bu yüzden cache'ten gelen ID'leri filtreleyeceğiz.
        if base_ids and exclude_ids:
            base_ids = [lid for lid in base_ids if lid not in exclude_ids]

        # 2. Redis'te veri yoksa veya yetersizse DB Fallback
        # since_id hariç: Redis sayfa dolduramadıysa da DB'ye düş.
        # feed:recent ZSET eksik olabilir (service layer bypass'lı eklenen ilanlar
        # push_to_recent_feed_cache'i tetiklemez). Lazy refill ZSET'i tamamlar.
        if not base_ids or (not since_id and len(base_ids) < self._RECENT_PAGE_SIZE):
            is_fallback = True

            uid_clause = ""
            params: dict = {"lim": self._RECENT_PAGE_SIZE}
            if user_id:
                params["uid"] = user_id
                uid_clause = "AND l.user_id != :uid"

            excl_clause = ""
            if exclude_ids:
                excl_clause = f"AND l.id NOT IN ({','.join(str(i) for i in exclude_ids)})"

            id_clause = ""
            offset_clause = ""
            if since_id:
                id_clause = "AND l.id > :since_id"
                params["since_id"] = since_id
            elif max_id:
                id_clause = "AND l.id < :max_id"
                params["max_id"] = max_id
            else:
                if not exclude_ids:
                    # Anonymous user, seen tracker yok — page offset gerekli
                    params["off"] = page * self._RECENT_PAGE_SIZE
                    offset_clause = "OFFSET :off"
                # Authenticated: exclude_ids seen pozisyonunu tutuyor, OFFSET gerekmez

            order_clause = "ORDER BY l.id DESC"
            if since_id:
                order_clause = "ORDER BY l.id ASC"  # Yeni ilanları eskiden yeniye alacağız (sonra ters çeviririz)

            sql = f"""
                SELECT l.id
                FROM listings l
                WHERE l.status = 'active'
                  AND l.status != 'deleted'
                  {uid_clause}
                  {excl_clause}
                  {id_clause}
                {order_clause}
                LIMIT :lim
                {offset_clause}
            """

            base_result = await self.uow.session.execute(text(sql), params)
            base_ids = [r.id for r in base_result]

            if since_id:
                base_ids.reverse()  # Arayüze en yeniden eskiye dönsün diye

            if not base_ids:
                return [], None

        # 3. İlan datalarını DB'den (veya data cache'den) al
        rows_result = await self.uow.session.execute(
            select(Listing, User)
            .join(User, User.id == Listing.user_id)
            .where(
                Listing.id.in_(base_ids),
                Listing.status == ListingStatus.ACTIVE,
                Listing.status != ListingStatus.DELETED,
            )
        )
        rows = {listing.id: (listing, user) for listing, user in rows_result.all()}

        # Sadece session'a ait olmayan listing'leri filtrele (DB'den gelse de auth varsa filtrelemek gerekebilir)
        if user_id:
            base_ids = [lid for lid in base_ids if lid in rows and rows[lid][0].user_id != user_id]
        else:
            base_ids = [lid for lid in base_ids if lid in rows]

        # next_cursor: organik minimum ID (interest enjeksiyonundan önce).
        # since_id delta fetch'te cursor güncellenmez (zaten en üste eklenir).
        next_cursor: int | None = min(base_ids) if base_ids and not since_id else None

        counts, liked_set = await LikeService.batch_listing_likes(self.uow.session, base_ids, user_id)

        recent_uids = list({rows[lid][1].id for lid in base_ids if lid in rows})
        badge_map_r, _trending_cats_r, trending_lids_r, _trust_map_r, _influence_map_r = await _fetch_seller_meta(
            recent_uids
        )

        result = [
            _card_dict(
                listing,
                user,
                counts.get(lid, 0),
                lid in liked_set,
                seller_badge=badge_map_r.get(user.id),
                is_trending=listing.id in trending_lids_r,
            )
            for lid in base_ids
            if lid in rows
            for listing, user in [rows[lid]]
        ]

        # 4. Lazy Cache Refill (Sadece Fallback yapıldıysa)
        if is_fallback and result:
            try:
                # Bulduğumuz active ilanları feed:recent'e score=id olarak ekliyoruz
                mapping = {str(r["id"]): r["id"] for r in result}
                if mapping:
                    await redis.zadd("feed:recent", mapping)
            except Exception as e:
                logger.error("[FeedQueries] Lazy Cache Refill hatası: %s", e)

        # ── İlgi enjeksiyonu (since_id=delta fetch hariç) ────────────────────────
        # since_id: yalnızca gerçekten yeni ilanlar isteniyor; interest enjeksiyonu
        # orada anlamsız ve eski ilanları "yeni" gibi gösteriyor.
        if user_id and not since_id:
            interests = await self.get_user_interests(user_id)
            if interests:
                top_cats = list(interests.keys())[:3]
                # next_cursor = min(organic base_ids) backend'den gönderiliyor.
                # Flutter artık kendi hesaplamıyor → min_id kısıtlaması gerekmiyor.
                _all_excl = list(set(base_ids + (exclude_ids or [])))
                interest_items = await self._fetch_interest_items(
                    user_id,
                    top_cats,
                    _all_excl,
                    len(self._INTEREST_SLOTS),
                )
                result = self._inject_at_slots(result, interest_items, self._INTEREST_SLOTS)

        # Organik + interest ilan izlenimlerini kaydet (sponsored hariç)
        if user_id:
            organic_ids = [r["id"] for r in result]
            if organic_ids:
                try:
                    await self._mark_impressions(user_id, organic_ids)
                except Exception as exc:
                    logger.warning("[MixedRecent] Impression yazılamadı: %s", exc)

        # ── Sponsored enjeksiyonu (yalnızca page 0) ───────────────────────────────
        if page == 0:
            try:
                ad_items = await self._get_sponsored_listings(user_id=user_id, exclude_user_id=user_id)
                result = self._inject_ads(result, ad_items)
            except Exception as exc:
                logger.warning("[MixedRecent] Sponsored enjeksiyonu atlandı: %s", exc)

        # -- Track Seen IDs --
        if user_id and result:
            result_ids = [r["id"] for r in result]
            if result_ids:
                try:
                    await redis.sadd(seen_key, *result_ids)
                    await redis.expire(seen_key, 900)
                except Exception as exc:
                    logger.warning("[MixedRecent] Seen tracker hatası: %s", exc)

        return result, next_cursor

    async def _fetch_interest_items(
        self,
        user_id: int,
        categories: list[str],
        exclude_ids: list[int],
        count: int,
        min_id: int = 0,
    ) -> list[dict]:
        """Kullanıcının ilgi kategorilerinden, gösterilmemiş ilanlar.

        min_id: interest item ID'lerini organic minimum ile sınırlar — max_id
        cursor'unu bozan düşük-ID enjeksiyonunu engeller.
        """
        excl = f"AND l.id NOT IN ({','.join(str(i) for i in exclude_ids)})" if exclude_ids else ""
        min_filter = "AND l.id >= :min_id" if min_id > 0 else ""
        res = await self.uow.session.execute(
            text(f"""
                SELECT l.id FROM listings l
                WHERE l.status = 'active'
                  AND l.status != 'deleted'
                  AND l.user_id != :uid
                  AND l.category = ANY(:cats)
                  {excl}
                  {min_filter}
                ORDER BY l.created_at DESC
                LIMIT :lim
            """),
            {"uid": user_id, "cats": categories, "lim": count, "min_id": min_id},
        )
        ids = [r.id for r in res]
        if not ids:
            return []

        rows_result = await self.uow.session.execute(
            select(Listing, User)
            .join(User, User.id == Listing.user_id)
            .where(
                Listing.id.in_(ids),
                Listing.status == ListingStatus.ACTIVE,
                Listing.status != ListingStatus.DELETED,
            )
        )
        rows = {listing.id: (listing, user) for listing, user in rows_result.all()}
        counts, liked_set = await LikeService.batch_listing_likes(self.uow.session, ids, user_id)

        interest_uids = list({rows[lid][1].id for lid in ids if lid in rows})
        badge_map_i, _trending_cats_i, trending_lids_i, _trust_map_i, _influence_map_i = await _fetch_seller_meta(
            interest_uids
        )

        return [
            _card_dict(
                listing,
                user,
                counts.get(lid, 0),
                lid in liked_set,
                seller_badge=badge_map_i.get(user.id),
                is_trending=listing.id in trending_lids_i,
            )
            for lid in ids
            if lid in rows
            for listing, user in [rows[lid]]
        ]

    def _inject_at_slots(self, organic: list[dict], items: list[dict], slots: list[int]) -> list[dict]:
        """items'ı slots pozisyonlarına enjekte eder; önceki insertlerin kaydırmasını hesaba katar."""
        if not items:
            return organic
        result = list(organic)
        for i, item in enumerate(items):
            if i >= len(slots):
                break
            pos = min(slots[i] + i, len(result))
            result.insert(pos, item)
        return result

    # ── Cache invalidation ────────────────────────────────────────────────────────

    async def invalidate_user_feed_cache(self, user_id: int) -> None:
        """Kullanıcı beğeni/favori/mesaj attığında feed cache'ini temizler."""
        try:
            redis = await get_redis()
            keys = [k async for k in redis.scan_iter(f"feed:{user_id}:*")]
            if keys:
                await redis.delete(*keys)
            await redis.delete(f"interests:{user_id}")
        except Exception as exc:
            logger.warning("[Feed] Cache invalidation başarısız: %s", exc)
