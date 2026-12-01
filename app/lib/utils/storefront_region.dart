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

/// Android uses Google Play's billing country only; other platforms use the device locale.
@visibleForTesting
bool? debugUsesPlayRegion;

bool get _usesPlayRegion => debugUsesPlayRegion ?? (!kIsWeb && Platform.isAndroid);

/// The region sent to the server. On Android: Google Play's billing country for this account once
/// [loadPlayStorefrontRegion] has read it (the market Play itself prices in, and the one a store
/// reviewer's account reports whatever the phone's locale says), and none until then, so the buyer
/// keeps today's USD rather than a guessed currency. Elsewhere: the device locale's region.
String? storefrontRegion() => _usesPlayRegion ? _playRegion : deviceStorefrontRegion();

/// Reads Play's billing country before a price screen loads. Not at startup: creating the Play client
/// connects to Play (see [PlayBilling.androidPlayPlatform]). Bounded to 3 s; a failure or an empty
/// answer leaves no region and is retried by the next price screen, a success is kept.
Future<void> loadPlayStorefrontRegion({Future<String> Function()? read}) {
  if (!_usesPlayRegion || _playRegion != null) return Future.value();
  return _playLoad ??= () async {
    try {
      final code =
          await (read ?? () => PlayBilling.androidPlayPlatform().countryCode())().timeout(const Duration(seconds: 3));
      _playRegion = deviceStorefrontRegion(code);
    } catch (e) {
      Logger.debug('Play billing country unavailable; no storefront region sent: $e');
    } finally {
      if (_playRegion == null) _playLoad = null;
    }
  }();
}

@visibleForTesting
void resetPlayStorefrontRegion() {
  _playRegion = null;
  _playLoad = null;
  debugUsesPlayRegion = null;
}
