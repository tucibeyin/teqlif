import 'dart:math' show Random;

/// WS yeniden bağlanma gecikmesini hesaplayan politika sınıfı.
///
/// Exponential backoff + %25 jitter: 1→2→4→8→16→30s max.
/// Her iki WS servisi ([WsService], [NotifWsService]) bu sınıfı kullanır.
///
/// ADR §61: DmWS ve NotifWS, [StreamCommerceNotifier] pattern'ine paralel olarak
/// aynı reconnect mantığını barındırıyordu. Tekrarlı kod yerine bu policy sınıfı
/// çıkarıldı (DRY + test edilebilirlik).
class WsReconnectPolicy {
  static const _kMaxDelayMs = 30000;

  int _attempts = 0;

  /// Bir sonraki bekleme süresini hesaplar ve attempt sayacını artırır.
  /// 1s→2s→4s→8s→16s→30s max, her adıma %25 rastgele jitter eklenir.
  /// Jitter: sunucu bakımında tüm istemcilerin aynı anda bağlanmasını önler.
  Duration next() {
    final base = (1000 * (1 << _attempts.clamp(0, 5))).clamp(1000, _kMaxDelayMs);
    final jitter = (base * 0.25 * Random().nextDouble()).round();
    _attempts++;
    return Duration(milliseconds: base + jitter);
  }

  /// Başarılı bağlantıda sayacı sıfırlar.
  void reset() => _attempts = 0;

  int get attempts => _attempts;
}
