import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/models/paywall_decline_offer.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// The decline-moment test (`product/experiments/paywall-decline-offer.md`): what a free reader is
/// offered after backing out of the yearly checkout. The server enrolls and assigns the arm
/// (`backend/utils/paywall_decline_offer.py`); the app shows that arm's sheet and records the exposure.
abstract final class PaywallDeclineExperiment {
  /// The Omi flag store rule and the exposure's flag name.
  static const flagKey = 'paywall-decline-offer';

  static (String, PaywallDeclineArm)? _lastExposure;
  static VoidCallback? _stopWaiting;

  /// Preserves the time the sheet was shown while analytics settles on the reader's account.
  static void recordExposure(String uid, PaywallDeclineArm arm) {
    final consent = AnalyticsManager.trackingConsent;
    if (uid.isEmpty || !consent.value || _lastExposure == (uid, arm)) return;
    _stopWaiting?.call();
    final identity = debugIdentity ?? AnalyticsManager.settledIdentity;
    final occurredAt = clock.now();
    void deliver() {
      final settled = identity.value;
      if (settled == null) return;
      _stopWaiting?.call();
      if (settled != uid) return;
      final sent = debugRecordExposure?.call(flagKey, arm.wireName) ??
          AnalyticsManager().recordFeatureFlagExposure(flagKey, arm.wireName, occurredAt: occurredAt);
      if (sent) _lastExposure = (uid, arm);
    }

    void cancelIfOptedOut() {
      if (!consent.value) _stopWaiting?.call();
    }

    _stopWaiting = () {
      consent.removeListener(cancelIfOptedOut);
      identity.removeListener(deliver);
      _stopWaiting = null;
    };
    consent.addListener(cancelIfOptedOut);
    identity.addListener(deliver);
    deliver();
  }

  @visibleForTesting
  static ValueListenable<String?>? debugIdentity;

  @visibleForTesting
  static bool Function(String key, String variant)? debugRecordExposure;

  @visibleForTesting
  static void resetForTesting() {
    _stopWaiting?.call();
    _lastExposure = null;
    _armOfferShown = false;
    debugIdentity = null;
    debugRecordExposure = null;
  }

  static bool _armOfferShown = false;

  /// The long-trial or first-year sheet was shown at the decline moment: it was this paywall's one
  /// offer after a decline, so the close offer (the onboarding 30-day downsell) does not follow it.
  static void markArmOfferShown() => _armOfferShown = true;

  /// True once after [markArmOfferShown]; the next paywall starts clean.
  static bool takeArmOfferShown() {
    final shown = _armOfferShown;
    _armOfferShown = false;
    return shown;
  }
}
