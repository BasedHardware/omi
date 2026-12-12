import 'package:flutter/foundation.dart';

import 'package:omi/models/paywall_decline_offer.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// The decline-moment test (`product/experiments/paywall-decline-offer.md`): what a free reader is
/// offered after backing out of the yearly checkout. The server enrolls and assigns the arm
/// (`backend/utils/paywall_decline_offer.py`); the app shows that arm's sheet and records the exposure.
abstract final class PaywallDeclineExperiment {
  /// The Omi flag store rule and the exposure's flag name.
  static const flagKey = 'paywall-decline-offer';

  /// `$feature_flag_called` once per identity and arm, and `$feature/paywall-decline-offer` on every
  /// later event. True when an exposure was sent.
  static bool recordExposure(PaywallDeclineArm arm) =>
      (debugRecordExposure ?? AnalyticsManager().recordFeatureFlagExposure)(flagKey, arm.wireName);

  /// Test seam: replaces the analytics exposure.
  @visibleForTesting
  static bool Function(String key, String variant)? debugRecordExposure;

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
