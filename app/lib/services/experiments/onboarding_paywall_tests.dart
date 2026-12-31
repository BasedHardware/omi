import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/payment.dart' as payment_api;
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/services/experiments/onboarding_paywall_hard_position.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// The onboarding paywall experiments the server assigns (`backend/utils/onboarding_paywall_tests.py`,
/// `product/experiments/paywall-trial-yearly-only.md`, `product/experiments/onboarding-trial-paywall-after-connect.md`,
/// `product/experiments/onboarding-paywall-hard-position.md`).
/// The server enrolls, splits and stores each arm; the app only shows it and records the exposure. An
/// empty answer means the shipped terms. A failed read leaves monthly Stripe terms unknown.
@immutable
class OnboardingPaywallArms {
  const OnboardingPaywallArms({this.trialTerms, this.placement, this.hardPosition});

  /// Test 1: [TrialTerms.control] or [TrialTerms.yearlyOnly]; null outside the test.
  final String? trialTerms;

  /// Test 3: `signup`, `after_connect` or `both`; null outside the test.
  final String? placement;

  /// Hard or soft, start or end: where the onboarding paywall goes and whether it can be closed;
  /// null outside the test. The server sends no [placement] with it.
  final OnboardingPaywallPlan? hardPosition;

  bool get yearlyOnly => trialTerms == TrialTerms.yearlyOnly;

  static OnboardingPaywallArms fromWire(
    wire.GeneratedOnboardingPaywallTestsResponse response, {
    OnboardingPaywallPlan? hardPosition,
  }) {
    final terms = response.trialTerms;
    final placement = response.placement;
    return OnboardingPaywallArms(
      trialTerms: TrialTerms.arms.contains(terms) ? terms : null,
      placement: placement != null && placement.isNotEmpty ? placement : null,
      hardPosition: hardPosition,
    );
  }

  static OnboardingPaywallArms fromAnswer(payment_api.OnboardingPaywallTestsAnswer answer) => fromWire(
        answer.arms,
        hardPosition: OnboardingPaywallPlan.fromWire(
          arm: answer.hardPosition,
          position: answer.paywallPosition,
          dismissible: answer.paywallDismissible,
        ),
      );
}

/// Test 1: the 7-day free trial on both plans (control) or on yearly only.
abstract final class TrialTerms {
  /// The Omi flag store rule and the exposure's flag name.
  static const enabledFlag = 'paywall-trial-yearly-only';
  static const control = 'control';
  static const yearlyOnly = 'yearly_only';
  static const arms = {control, yearlyOnly};

  /// `$feature_flag_called` once per identity and arm, when the trial paywall shows its offer.
  static bool recordExposure(String arm) =>
      (debugRecordExposure ?? AnalyticsManager().recordFeatureFlagExposure)(enabledFlag, arm);

  /// Test seam: replaces the analytics exposure.
  @visibleForTesting
  static bool Function(String key, String variant)? debugRecordExposure;
}

abstract final class OnboardingPaywallTests {
  /// Asks the server. [assign] (onboarding only) lets an active rule enroll an eligible reader; without
  /// it only a stored arm comes back. Null when it cannot be read.
  static Future<OnboardingPaywallArms?> read({required bool assign}) async {
    final override = debugRead;
    if (override != null) return override(assign: assign);
    // Both arms need the same Connect-first cohort. A later rollback must still let an
    // already paired reader check their hold without enrolling again.
    final answer = await payment_api.getOnboardingPaywallTests(
      assign: assign,
      afterConnect: !assign || RetentionTuning.picks(RetentionKnob.onboardingConnectFirst),
    );
    return answer == null ? null : OnboardingPaywallArms.fromAnswer(answer);
  }

  /// Test seam: replaces the server read.
  @visibleForTesting
  static Future<OnboardingPaywallArms?> Function({required bool assign})? debugRead;

  /// A test replaced the server read; pages with a pinned offer read arms only then.
  static bool get overridden => debugRead != null;
}
