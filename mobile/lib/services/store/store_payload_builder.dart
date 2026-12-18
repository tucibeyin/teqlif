import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:in_app_purchase/in_app_purchase.dart';
import '../../core/constants/app_identifiers.dart';

/// Backend IAP doğrulama payload sözleşmesini (backend/app/services/store/base.py) Flutter
/// tarafında uygular. Her platform kendi Verifier'ına uygun payload üretir; IAPService
/// platform farklılıklarını bilmez.
///
/// Apple  → signedTransactionInfo JWS string  (AppleVerifier)
/// Google → JSON {"purchase_token","product_id","package_name"} (GooglePlayVerifier)
abstract class StorePayloadBuilder {
  /// Backend'e gönderilecek `platform` alanı. ('apple' | 'google')
  String get platformId;

  /// Purchase nesnesinden platform-spesifik doğrulama payload'u üretir.
  String build(PurchaseDetails purchase);

  factory StorePayloadBuilder.forCurrentPlatform() {
    return defaultTargetPlatform == TargetPlatform.iOS
        ? const _AppleStorePayloadBuilder()
        : const _GoogleStorePayloadBuilder();
  }
}

class _AppleStorePayloadBuilder implements StorePayloadBuilder {
  const _AppleStorePayloadBuilder();

  @override
  String get platformId => 'apple';

  @override
  String build(PurchaseDetails purchase) =>
      purchase.verificationData.serverVerificationData;
}

class _GoogleStorePayloadBuilder implements StorePayloadBuilder {
  const _GoogleStorePayloadBuilder();

  @override
  String get platformId => 'google';

  @override
  String build(PurchaseDetails purchase) => jsonEncode({
        'purchase_token': purchase.verificationData.serverVerificationData,
        'product_id': purchase.productID,
        'package_name': kAndroidPackageName,
      });
}
