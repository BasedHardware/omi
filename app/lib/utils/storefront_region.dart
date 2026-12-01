import 'dart:async';
import 'dart:io' show Platform;

import 'package:flutter/foundation.dart';

import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/utils/logger.dart';

/// Sent on API calls so the server can price a new buyer's offer in their local
/// currency (backend/utils/local_currency.py). Builds without it keep today's catalog.
const storefrontRegionHeader = 'X-Omi-Storefront-Region';

final _region = RegExp(r'^[A-Z]{2}$');

String? _playRegion;
Future<void>? _playLoad;

/// The device region (ISO 3166-1 alpha-2) from the system locale, or null when it names none.
String? deviceStorefrontRegion([String? countryCode]) {
  final code = (countryCode ?? PlatformDispatcher.instance.locale.countryCode)?.trim().toUpperCase();
  return code != null && _region.hasMatch(code) ? code : null;
}

/// The region sent to the server: on Android, Google Play's billing country for this account once
/// [loadPlayStorefrontRegion] has read it (the market Play itself prices in, and the one a store
/// reviewer's account reports even when the phone's locale names another country); otherwise the
/// device locale's region.
String? storefrontRegion() => _playRegion ?? deviceStorefrontRegion();

/// Reads Play's billing country once, before the first price screen loads. Not at startup: creating
/// the Play client connects to Play (see [PlayBilling.androidPlayPlatform]). Bounded and best-effort:
/// on any failure or timeout the locale region stays in use.
Future<void> loadPlayStorefrontRegion({Future<String> Function()? read}) {
  if (read == null && (kIsWeb || !Platform.isAndroid)) return Future.value();
  return _playLoad ??= () async {
    try {
      final code =
          await (read ?? () => PlayBilling.androidPlayPlatform().countryCode())().timeout(const Duration(seconds: 3));
      final region = deviceStorefrontRegion(code);
      if (region != null) _playRegion = region;
    } catch (e) {
      Logger.debug('Play billing country unavailable, using the locale region: $e');
    }
  }();
}

@visibleForTesting
void resetPlayStorefrontRegion() {
  _playRegion = null;
  _playLoad = null;
}
