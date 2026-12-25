// Resolves the Omi store gate for the quiet-Omi Home row shown to owners who are not paying monthly,
// and splits each enrolled account independently for PostHog. PostHog records exposures only.
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class HomeQuietOwnerRowGate {
  /// v2 carries the server-held audio and recent-connection guards. Builds before it read
  /// `mobile-home-quiet-owner-row`, which is retired and must never be enabled.
  static const enabledFlag = 'mobile-home-quiet-owner-row-v2';
  static const _debugForced = String.fromEnvironment('OMI_HOME_QUIET_OWNER_ROW') == '1';

  /// True when the rule enrolls this account, false when it is off, null when the read failed or ran late.
  static Future<bool?> read() async {
    if (kDebugMode && _debugForced) return true;
    if (!AnalyticsManager.trackingEnabled) return false;
    final analytics = AnalyticsManager();
    try {
      if (!await analytics.reloadFeatureFlags().timeout(const Duration(seconds: 5))) return null;
      return analytics.isBooleanFeatureEnabledCached(enabledFlag);
    } catch (_) {
      return null;
    }
  }

  static String arm(String uid) => kDebugMode && _debugForced ? 'test' : split(uid);

  /// The account's half: the first byte of SHA-256 over `<key>.arm.v1.<uid>`, below 128 is `control`.
  @visibleForTesting
  static String split(String uid) =>
      sha256.convert(utf8.encode('$enabledFlag.arm.v1.$uid')).bytes.first < 128 ? 'control' : 'test';

  static void record(String arm) => AnalyticsManager().recordFeatureFlagExposure(enabledFlag, arm);
}
