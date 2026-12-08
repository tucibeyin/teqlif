import 'package:flutter_riverpod/flutter_riverpod.dart';

class AppConfig {
  final String baseHost;
  final String baseUrl;
  final String mediaBaseUrl;
  // Fire-and-forget tracking eventleri için ayrı host (nodeData).
  // Staging'de BASE_HOST ile aynı; production'da tracking.teqlif.com.
  final String trackingUrl;

  AppConfig._({
    required this.baseHost,
    required this.baseUrl,
    required this.mediaBaseUrl,
    required this.trackingUrl,
  });

  factory AppConfig.fromEnvironment() {
    const host = String.fromEnvironment('BASE_HOST');
    if (host.isEmpty) {
      throw AssertionError(
        'BASE_HOST is not defined! Please run with --dart-define-from-file=dart_defines/staging.json or release.json',
      );
    }

    const trackingHost = String.fromEnvironment('TRACKING_HOST');

    // api.teqlif.com -> www.teqlif.com
    // api-staging.teqlif.com -> staging.teqlif.com
    String mediaHost = host.replaceAll('api-staging.', 'staging.').replaceAll('api.', 'www.');

    return AppConfig._(
      baseHost: host,
      baseUrl: '$host/api',
      mediaBaseUrl: mediaHost,
      trackingUrl: '${trackingHost.isNotEmpty ? trackingHost : host}/api',
    );
  }
}

final appConfigProvider = Provider<AppConfig>((ref) => AppConfig.fromEnvironment());
