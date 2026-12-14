import 'user_tier.dart';

/// Teqlif Araçları erişim politikası — TEK KAYNAK.
///
/// Her araç için gereken minimum tier burada tanımlanır.
/// Backend: analytics.py / leads.py / streams.py ile senkron tutulmalı.
/// Araç eklenirken hem burayı hem de ilgili backend route guard'ını güncelle.
abstract class ToolAccessPolicy {
  // ── Araç Anahtarları ─────────────────────────────────────────────────────
  static const subInsights        = 'subInsights';
  static const listingAnalytics   = 'listingAnalytics';
  static const conversionBreakdown = 'conversionBreakdown';
  static const marketIntelligence  = 'marketIntelligence';
  static const demandTrends        = 'demandTrends';
  static const competitorRadar     = 'competitorRadar';
  static const bestStreamTime      = 'bestStreamTime';
  static const streamAnalytics     = 'streamAnalytics';
  static const retargeting         = 'retargeting';
  static const myRecordings        = 'myRecordings';

  // ── Erişim Tablosu ───────────────────────────────────────────────────────
  // Backend karşılığı: has_subscription → tier1+,  require_premium → tier3+
  static const _policy = <String, String>{
    subInsights:         UserTier.tier1,  // /api/analytics/sub-insights     → has_subscription
    listingAnalytics:    UserTier.tier1,  // /api/analytics/listing-analytics → has_subscription
    conversionBreakdown: UserTier.tier3,  // /api/analytics/pro/conversion-breakdown → require_premium
    marketIntelligence:  UserTier.tier3,  // /api/analytics/market-trends     → require_premium
    demandTrends:        UserTier.tier3,  // /api/analytics/demand-trends     → require_premium
    competitorRadar:     UserTier.tier3,  // /api/analytics/competitor-radar  → require_premium
    bestStreamTime:      UserTier.tier3,  // /api/analytics/pro/best-stream-time → require_premium
    streamAnalytics:     UserTier.tier3,  // /api/analytics/stream-history    → require_premium
    retargeting:         UserTier.tier3,  // /api/leads/retargeting-audience  → require_premium
    myRecordings:        UserTier.tier3,  // /api/streams/{id}/recording      → require_premium
  };

  /// Araç için gereken minimum tier'ı döner.
  /// Bilinmeyen anahtar için varsayılan: [UserTier.tier3].
  static String requiredTierFor(String toolKey) =>
      _policy[toolKey] ?? UserTier.tier3;

  /// Kullanıcının verilen araca erişimi var mı?
  static bool canAccess(String toolKey, String userType) =>
      UserTier.tierLevel(userType) >= UserTier.tierLevel(requiredTierFor(toolKey));
}
