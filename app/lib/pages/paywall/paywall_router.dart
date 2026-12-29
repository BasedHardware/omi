import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/services/experiments/first_hour_session.dart';
import 'package:omi/pages/paywall/code_check_page.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/outline_paywall_page.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/web_paywall_page.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/billing/superwall_session.dart';
import 'package:omi/services/experiments/superwall_gate.dart';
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
  /// [hold] (onboarding's hard arms, `PaywallHold`): while it is true the trial page, or Superwall's
  /// paywall, has no close control and no back. [onSignOut] is how its "Account" control signs out.
  static Future<bool> openVariant(
    BuildContext context, {
    required String source,
    bool trackOpen = true,
    PaywallExperimentConfig? config,
    bool Function(String key, String variant)? record,
    void Function(Object? result)? onResult,
    Future<bool?> Function()? firstPresentation,
    VoidCallback? onOfferPresented,
    ValueListenable<bool>? hold,
    Future<void> Function()? onSignOut,
  }) async {
    final usage = context.read<UsageProvider>();
    if (!usage.showSubscriptionUI) return false;
    if (usage.subscription?.subscription.plan.isPaid == true) return false;
    // A sent code still has no answer. Setup goes on without an offer; a reader who asked for one sees the check.
    if (source == 'onboarding' && usage.codePending) return false;
    if (await CodeCheckPage.holdsOffer(context)) return true;
    if (!context.mounted) return false;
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
    // An account the `superwall-paywalls` flag enrolls gets Superwall's paywall for this opener,
    // whatever its arm above. Everyone else, and an enrolled reader Superwall has nothing for,
    // gets exactly today's paywall below.
    final superwall = await (superwallForTesting ?? _superwallShows)(context, source);
    if (!context.mounted) return false;
    var counted = true;
    if ((opensPage || superwall) && firstPresentation != null) {
      final first = await firstPresentation();
      if (first == null || !context.mounted) return false;
      counted = first;
    }
    if (superwall) {
      SuperwallGate.recordExposure(record: record);
      void onPresented() {
        if (!counted) return;
        const TypedEvents()
            .emit(PaywallVariantShown(variant: PaywallVariantShownVariant.superwall, source: sourceWire(source)));
        if (trackOpen) {
          final plan = usage.subscription?.subscription.plan.wireName ?? 'unknown';
          PlatformManager.instance.analytics.paywallOpened(source, currentPlan: plan);
        }
      }

      final testPage = superwallPageForTesting;
      final result = await routeToPage(
        context,
        testPage != null
            ? testPage(source: source, onOfferPresented: onOfferPresented, onPresented: onPresented)
            : SuperwallPaywallPage(
                source: source,
                onOfferPresented: onOfferPresented,
                onPresented: onPresented,
                hold: hold,
                onSignOut: onSignOut,
              ),
        fullWindow: true,
      );
      if (result != SuperwallPaywallPage.notShown) {
        onResult?.call(result);
        // The same close offer today's trial page is followed by.
        if (resolved.variant == PaywallVariant.trial && result != true && source != 'onboarding' && context.mounted) {
          await NewOwnerCloseOffer.showAfterClose(context, source: source);
        }
        return true;
      }
      if (!context.mounted) return false;
    }
    if (counted) {
      const TypedEvents().emit(PaywallVariantShown(variant: variantWire(resolved.variant), source: sourceWire(source)));
    }
    if (!opensPage) return false;
    FirstHourSession.presented(source, resolved.variant.name);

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
      PaywallVariant.trial =>
        TrialPaywallPage(source: source, onOfferPresented: onOfferPresented, hold: hold, onSignOut: onSignOut),
      PaywallVariant.control => null,
    };
    if (page == null) return false;
    final result = await routeToPage(context, page, fullWindow: true);
    onResult?.call(result);
    // Closed without buying: the one-time new-owner price, once the page has fully closed. Onboarding
    // places it itself, in the slot of its 30-day trial downsell (`OnboardingWrapper`).
    if (resolved.variant == PaywallVariant.trial && result != true && source != 'onboarding' && context.mounted) {
      await NewOwnerCloseOffer.showAfterClose(context, source: source);
    }
    return true;
  }

  /// For openers that go straight to the trial page (the Settings upgrade row, the home
  /// next-launch sheet): an account the `superwall-paywalls` flag enrolls gets Superwall's paywall
  /// there too, followed by the same close offer. True when it was shown; the opener then does
  /// nothing else. Otherwise the opener shows its trial page as before.
  /// [record] replaces the exposure sink for tests.
  /// [beforeOpen] lets an automatic opener recheck visibility after the asynchronous decision.
  static Future<bool> openSuperwallInstead(
    BuildContext context, {
    required String source,
    bool Function()? beforeOpen,
    bool Function(String key, String variant)? record,
  }) async {
    final usage = context.read<UsageProvider>();
    if (!await (superwallForTesting ?? _superwallShows)(context, source)) return false;
    if (!context.mounted || (beforeOpen != null && !beforeOpen())) return false;
    SuperwallGate.recordExposure(record: record);
    final result = await routeToPage(
      context,
      (superwallPageForTesting ?? SuperwallPaywallPage.new)(
        source: source,
        onPresented: () {
          const TypedEvents()
              .emit(PaywallVariantShown(variant: PaywallVariantShownVariant.superwall, source: sourceWire(source)));
          final plan = usage.subscription?.subscription.plan.wireName ?? 'unknown';
          PlatformManager.instance.analytics.paywallOpened(source, currentPlan: plan);
        },
      ),
      fullWindow: true,
    );
    if (result == SuperwallPaywallPage.notShown) return false;
    if (result != true && context.mounted) await NewOwnerCloseOffer.showAfterClose(context, source: source);
    return true;
  }

  /// How long the decision to open a Pro moment, and then Superwall's paywall, may each take.
  static const proMomentWait = Duration(milliseconds: 1500);

  /// Superwall opened for a Pro moment and showed nothing in time: this session's next ones use the
  /// app's own page.
  static bool _proMomentSuperwallMissed = false;

  @visibleForTesting
  static void resetProMoments() => _proMomentSuperwallMissed = false;

  /// A Pro moment's paywall (`ValueMomentPaywall.proMoment`, which checks who may see it):
  /// Superwall's for its own placement, else the app's trial page (the placement is off, or its
  /// paywall did not load in time), whatever the `paywall-variant` arm. No close offer follows,
  /// because the reader's own action does. Completes when the paywall is gone, or without one when
  /// prices or the decision are late.
  /// [stillAllowed] is asked again after the wait, right before Superwall's paywall appears (its
  /// loading page is then on top: `covered`), and before the trial page that replaces it (`holding`).
  /// [onShown] runs when a paywall has appeared.
  /// [hasOmi] and [omiRecording] (at that moment) go to analytics.
  static Future<void> openProMoment(
    BuildContext context, {
    required String source,
    required bool Function({bool holding, bool covered}) stillAllowed,
    required VoidCallback onShown,
    required bool hasOmi,
    required bool Function() omiRecording,
  }) async {
    final usage = context.read<UsageProvider>();
    Future<bool> decide() async {
      final prices = PaywallOffer.forUsage(usage) == null ? usage.loadAvailablePlans() : null;
      final superwall =
          !_proMomentSuperwallMissed && await (superwallForTesting ?? _proMomentSuperwallShows)(context, source);
      await prices;
      return superwall;
    }

    final superwall = await decide().timeout(proMomentWait);
    if (!context.mounted || !stillAllowed() || PaywallOffer.forUsage(usage) == null) return;
    void count(PaywallVariantShownVariant variant) {
      const TypedEvents().emit(PaywallVariantShown(variant: variant, source: sourceWire(source)));
      final plan = usage.subscription?.subscription.plan.wireName ?? 'unknown';
      PlatformManager.instance.analytics
          .proMomentPaywallOpened(source, currentPlan: plan, hasOmi: hasOmi, omiRecording: omiRecording());
    }

    await PaywallPacing.present(onShown: onShown, () async {
      if (superwall) {
        SuperwallGate.recordExposure();
        void onPresented() => count(PaywallVariantShownVariant.superwall);
        final testPage = superwallPageForTesting;
        final page = SuperwallPaywallPage(
          source: source,
          placement: SuperwallService.proMomentPlacement,
          loadTimeout: proMomentWait,
          onPresented: onPresented,
          mayPresent: () => stillAllowed(covered: true),
        );
        final result = await routeToPage(
          context,
          testPage != null
              ? testPage(source: source, onPresented: onPresented)
              : proMomentPageForTesting?.call(page) ?? page,
        );
        if (result != SuperwallPaywallPage.notShown) return;
        // A recording, a call or a pendant update may have started while Superwall's page loaded.
        if (!context.mounted || !stillAllowed(holding: true)) return;
        _proMomentSuperwallMissed = true;
      }
      count(PaywallVariantShownVariant.trial);
      // Its own messenger: the message of what the reader just did ("Renamed 1 line") stays on their
      // screen instead of covering the price and the button.
      await routeToPage(context, ScaffoldMessenger(child: TrialPaywallPage(source: source)));
    });
  }

  /// Nobody waits for an SDK that is still starting: the trial page is ready now.
  static Future<bool> _proMomentSuperwallShows(BuildContext context, String source) async =>
      SuperwallService.ready && await _superwallShows(context, source, placement: SuperwallService.proMomentPlacement);

  /// Test seams: replace the Superwall decision and the Superwall page.
  @visibleForTesting
  static Future<bool> Function(BuildContext context, String source)? superwallForTesting;
  @visibleForTesting
  static Widget Function({required String source, VoidCallback? onPresented, VoidCallback? onOfferPresented})?
      superwallPageForTesting;

  /// Test seam: a Pro moment's real Superwall page, rebuilt around a fake SDK.
  @visibleForTesting
  static SuperwallPaywallPage Function(SuperwallPaywallPage page)? proMomentPageForTesting;

  /// Whether this opener's paywall comes from Superwall. Eligibility is checked before any flag
  /// read, and an account the cached flag leaves out is answered at once. An enrolled reader whose
  /// SDK is ready is asked whether the placement has a paywall for them (answered on the phone), so
  /// a holdout or an audience that leaves them out opens today's paywall with no page in between.
  /// When the SDK is still starting, the Superwall page waits for it behind its spinner.
  static Future<bool> _superwallShows(BuildContext context, String source, {String? placement}) async {
    final usage = context.read<UsageProvider>();
    final eligible = SuperwallGate.eligible(
      showSubscriptionUI: usage.showSubscriptionUI,
      paid: usage.subscription?.subscription.plan.isPaid == true,
      trialEligible: usage.subscription?.trialEligible == true,
      buysThroughPlay: usage.buysThroughPlay,
      playBilledPurchaser: usage.playBilledPurchaser,
      billingProviderUnknown: usage.billingProviderUnknown,
      platformSupported: SuperwallService.platformSupported,
    );
    if (!eligible) return false;
    if (!await SuperwallGate.enrolled(SharedPreferencesUtil().uid)) return false;
    if (!context.mounted) return false;
    if (!SuperwallService.ready) return true;
    var reason = SuperwallPaywallFallbackReason.notReady;
    if (await SuperwallSession.readyForPaywall(context)) {
      if (await SuperwallService.wouldPresent(placement ?? SuperwallService.placementFor(source), {'source': source})) {
        return true;
      }
      reason = SuperwallPaywallFallbackReason.skipped;
    }
    const TypedEvents().emit(SuperwallPaywallFallback(reason: reason));
    return false;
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
