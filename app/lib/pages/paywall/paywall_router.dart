import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/outline_paywall_page.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/web_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/paywall_experiment.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Decides which paywall a surface opens. Every opener asks here first; when the arm has a page it
/// is shown and the opener does nothing else. Otherwise the opener shows the `PlansSheet`. Paid
/// readers (the sheet owns upgrades, switches and cancellation) and App Review builds (subscription
/// UI hidden) never get a variant page.
abstract final class PaywallRouter {
  /// True when a variant paywall was shown and the opener must not open the `PlansSheet`.
  /// [record] replaces the exposure sink for tests.
  /// [firstPresentation]: for an offer that is presented once and comes back after the app was
  /// killed on it. Asked when a page is about to open, right where the impression is counted: true
  /// counts it, false is the same presentation coming back (no second impression), null means it
  /// could not be kept and nothing is shown. Openers without it count every open, as before.
  /// [onOfferPresented] (trial page): the page rendered an offer the reader can buy.
  static Future<bool> openVariant(
    BuildContext context, {
    required String source,
    bool trackOpen = true,
    PaywallExperimentConfig? config,
    bool Function(String key, String variant)? record,
    void Function(Object? result)? onResult,
    Future<bool?> Function()? firstPresentation,
    VoidCallback? onOfferPresented,
  }) async {
    final usage = context.read<UsageProvider>();
    if (!usage.showSubscriptionUI) return false;
    if (usage.subscription?.subscription.plan.isPaid == true) return false;
    final resolved = config ?? PaywallExperiment.current;
    if (!context.mounted) return false;
    if (!context.read<UsageProvider>().showSubscriptionUI) return false;
    // The trial page promises a free trial; only a reader the backend says can still get one sees
    // it. Anyone else in that arm (a former subscriber, or a subscription not loaded yet) gets the
    // shipped sheet from the opener, exactly like control.
    final trialBlocked =
        resolved.variant == PaywallVariant.trial && context.read<UsageProvider>().subscription?.trialEligible != true;

    // The reader is about to see a paywall: the variant page below, or the sheet the opener shows
    // right after a false return. Either way they count for their arm.
    PaywallExperiment.recordExposure(resolved, record: record);
    final opensPage = !resolved.isControl && !trialBlocked;
    var counted = true;
    if (opensPage && firstPresentation != null) {
      final first = await firstPresentation();
      if (first == null || !context.mounted) return false;
      counted = first;
    }
    if (counted) {
      const TypedEvents().emit(PaywallVariantShown(variant: variantWire(resolved.variant), source: sourceWire(source)));
    }
    if (!opensPage) return false;

    if (trackOpen && counted) {
      final plan = usage.subscription?.subscription.plan.wireName ?? 'unknown';
      PlatformManager.instance.analytics.paywallOpened(source, currentPlan: plan);
    }
    final page = switch (resolved.variant) {
      PaywallVariant.outline => OutlinePaywallPage(source: source),
      // The hosted page renders its own (Stripe) pricing: never for a Google Play purchaser.
      PaywallVariant.web when usage.playBilledPurchaser || usage.billingProviderUnknown =>
        OutlinePaywallPage(source: source),
      PaywallVariant.web => WebPaywallPage(source: source, url: resolved.webUrl!),
      PaywallVariant.trial => TrialPaywallPage(source: source, onOfferPresented: onOfferPresented),
      PaywallVariant.control => null,
    };
    if (page == null) return false;
    final result = await routeToPage(context, page);
    onResult?.call(result);
    // Closed without buying: the one-time new-owner price, once the page has fully closed. Onboarding
    // places it itself, in the slot of its 30-day trial downsell (`OnboardingWrapper`).
    if (resolved.variant == PaywallVariant.trial && result != true && source != 'onboarding' && context.mounted) {
      await NewOwnerCloseOffer.showAfterClose(context, source: source);
    }
    return true;
  }

  static PaywallVariantShownVariant variantWire(PaywallVariant variant) => switch (variant) {
        PaywallVariant.control => PaywallVariantShownVariant.control,
        PaywallVariant.outline => PaywallVariantShownVariant.outline,
        PaywallVariant.web => PaywallVariantShownVariant.web,
        PaywallVariant.trial => PaywallVariantShownVariant.trial,
      };

  static PaywallVariantShownSource sourceWire(String source) {
    for (final value in PaywallVariantShownSource.values) {
      if (value.wireName == source) return value;
    }
    return PaywallVariantShownSource.unknown;
  }
}
