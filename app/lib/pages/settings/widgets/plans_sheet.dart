import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:collection/collection.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/plan_storefront.dart';
import 'package:omi/backend/http/api/payment.dart' show paymentRefusalMessage, useGooglePlayCode;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/plan_storefront_api.dart';
import 'package:omi/pages/settings/widgets/plans/storefront_plans_content.dart';
import 'package:omi/services/experiments/plan_storefront_gate.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/pages/settings/widgets/plans/plan_cards.dart';
import 'package:omi/pages/settings/widgets/plans/promo_code_field.dart';
import 'package:omi/pages/settings/widgets/plans/plan_display_name.dart';
import 'package:omi/pages/settings/widgets/plans/plans_hero.dart';
import 'package:omi/pages/settings/widgets/plans/play_plans_content.dart';
import 'package:omi/pages/settings/widgets/plans/training_data_option.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/pages/settings/widgets/yearly_switch.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/plan_pricing.dart';
import 'package:omi/utils/cancel_pending_purchase.dart';
import 'package:omi/services/freemium_transcription_service.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';

/// The old sheet keeps "Plans & Billing". "Plans" is only the storefront title, and only while its flag is on.
Future<String> plansSheetTitle(BuildContext context, {Future<bool> Function()? sheetEnabled}) async {
  final enabled = await (sheetEnabled ?? PlanStorefrontGate.sheetEnabled)();
  if (!context.mounted) return '';
  return enabled ? context.l10n.paywallPlans : context.l10n.plansAndBilling;
}

/// Plan picker, upgrade/downgrade and payment management.
///
/// Content for a bottom sheet: present it with `showOmiSheet(context: context, padding:
/// EdgeInsets.zero, builder: (_) => PlansSheet(...))`, which draws the handle, close button and
/// sheet surface.
class PlansSheet extends StatefulWidget {
  final AnimationController waveController;
  final AnimationController notesController;
  final AnimationController arrowController;
  final Animation<double> arrowAnimation;
  final VoidCallback? onCancelSubscription;

  /// Closed paywall `source` for the surface that opened this sheet.
  final String analyticsSource;
  final String storefrontTrigger;
  final PlanStorefront? initialStorefront;
  @visibleForTesting
  final Future<bool> Function()? readStorefrontGate;
  @visibleForTesting
  final PlanStorefrontApi? storefrontApi;

  const PlansSheet({
    super.key,
    required this.waveController,
    required this.notesController,
    required this.arrowController,
    required this.arrowAnimation,
    this.onCancelSubscription,
    this.analyticsSource = 'usage_page',
    this.storefrontTrigger = '',
    this.initialStorefront,
    this.readStorefrontGate,
    this.storefrontApi,
  });

  @override
  State<PlansSheet> createState() => _PlansSheetState();
}

class _PlansSheetState extends State<PlansSheet> {
  bool _storefrontGateResolved = false;
  bool _storefrontEnabled = false;
  bool _storefrontLoading = false;
  bool _storefrontFailed = false;
  PlanStorefront? _storefront;

  String selectedPlan = 'yearly'; // 'yearly' or 'monthly'  (billing period)
  String? selectedTierId; // backend plan_id, e.g. 'unlimited_v2'
  bool _isUpgrading = false;
  final bool _showTrainingDataOptIn = false; // Control visibility of training data opt-in
  bool _isSwitchingToFree = false;
  final _promoCodeController = TextEditingController();
  String? _promoCodeError;
  bool _isRedeemingCode = false;
  bool _promoCodeApplied = false;
  // A discount code typed into "Have a code?" lands here, in today's promo field, for checkout.
  bool _showPromoField = false;
  Timer? _codeRetryTimer;
  bool _cancelSelectionTouched = false;
  String? _renewalConfirmation;
  String? _purchaseError;
  // The offer a free reader's footer showed when Upgrade was tapped, until that checkout ends. While set,
  // the plan and period cannot change and the footer keeps showing this price.
  Map<String, dynamic>? _submittedOffer;
  // A prepaid code request from "Have a code?" is in flight, even after this sheet was dismissed.
  bool get _prepaidRedeeming => context.read<UsageProvider>().prepaidRedemptionInFlight;

  bool get _checkoutPending => _isUpgrading || _submittedOffer != null;

  Future<void> _initializeStorefront() async {
    final enabled = await (widget.readStorefrontGate ?? PlanStorefrontGate.sheetEnabled)();
    if (!mounted) return;
    setState(() {
      _storefrontGateResolved = true;
      _storefrontEnabled = enabled;
      _storefront = enabled ? widget.initialStorefront : null;
      _storefrontLoading = enabled && _storefront == null;
    });
    if (!enabled) return;
    if (_storefront == null) await _loadStorefront();
  }

  Future<void> _loadStorefront() async {
    if (!mounted || !context.read<UsageProvider>().showSubscriptionUI) return;
    setState(() {
      _storefrontLoading = true;
      _storefrontFailed = false;
      _storefront = null;
    });
    final result = await (widget.storefrontApi ?? PlanStorefrontApi())
        .load(source: widget.analyticsSource, trigger: widget.storefrontTrigger, locale: context.l10n.localeName);
    if (!mounted) return;
    setState(() {
      _storefrontLoading = false;
      _storefrontFailed = result is! ApiSuccess<PlanStorefront>;
      _storefront = result is ApiSuccess<PlanStorefront> ? result.data : null;
    });
  }

  StorefrontCheckoutDecision _storefrontDecision(StorefrontTier tier, StorefrontPrice price) {
    final sub = context.read<UsageProvider>().subscription?.subscription;
    return storefrontCheckoutDecision(
      _storefront?.current,
      sub?.plan,
      tier,
      price,
      usageLegacy: _storefront?.usage?.kind == 'transcription',
      cancelScheduled: (sub?.cancelAtPeriodEnd ?? false) || (_storefront?.current?.cancelAtPeriodEnd ?? false),
      showSubscriptionUi: _storefront?.showSubscriptionUi ?? false,
    );
  }

  Future<void> _selectStorefrontPrice(StorefrontTier tier, StorefrontPrice price) async {
    if (_isUpgrading || _isRedeemingCode || !context.read<UsageProvider>().showSubscriptionUI) return;
    if (_storefrontDecision(tier, price) == StorefrontCheckoutDecision.refuse) return;
    setState(() => _isUpgrading = true);
    selectedTierId = tier.planId;
    selectedPlan = price.interval == 'year' ? 'yearly' : 'monthly';
    try {
      await _handleUpgradeWithSelectedPlan(storefrontPrice: price, releaseUpgradingLock: false);
    } finally {
      if (mounted) {
        try {
          await _loadStorefront();
        } finally {
          if (mounted) setState(() => _isUpgrading = false);
        }
      }
    }
  }

  Future<void> _loadAvailablePlans() async {
    final provider = context.read<UsageProvider>();
    await provider.loadAvailablePlans();
  }

  Future<void> _handleTrainingDataOptIn() async {
    final userProvider = context.read<UserProvider>();
    final l10n = context.l10n;
    // Explain the program and ask for an explicit agreement first.
    if (!await showTrainingDataOptInDialog(context)) return;

    try {
      await userProvider.optInForTrainingData();

      // Track the opt-in submission
      PlatformManager.instance.analytics.trainingDataOptInSubmitted();

      if (mounted) OmiFeedback.confirm(context, l10n.thankYouRequestUnderReview);
    } catch (e) {
      if (mounted) OmiFeedback.error(context, l10n.anErrorOccurredTryAgain);
    }
  }

  Future<void> _handleCancelSubscription() async {
    if (_isRedeemingCode) return;
    await CancelSubscriptionFlow.show(context);
  }

  Map<String, dynamic>? _getCurrentPlanDetails() {
    final provider = context.read<UsageProvider>();
    final availablePlans = provider.availablePlans;
    if (availablePlans == null) return null;

    final sub = provider.subscription?.subscription;
    if (sub == null || sub.stripeSubscriptionId?.isEmpty != false) return null;

    try {
      // Find the current plan in available plans based on is_active flag
      final plans = availablePlans['plans'] as List;
      final currentPlan = plans.firstWhere((plan) => plan['is_active'] == true, orElse: () => null);

      return currentPlan;
    } catch (e) {
      Logger.debug('Error getting current plan details: $e');
      return null;
    }
  }

  bool _hasScheduledUpgrade() {
    final provider = context.read<UsageProvider>();
    final availablePlans = provider.availablePlans;
    if (availablePlans == null) return false;

    try {
      final plans = availablePlans['plans'] as List;
      final activePlans = plans.where((plan) => plan['is_active'] == true).toList();

      // If both monthly and annual plans are active, it means there's a scheduled upgrade
      if (activePlans.length == 2) {
        final intervals = activePlans.map((plan) => plan['interval'] as String).toSet();
        return intervals.contains('month') && intervals.contains('year');
      }

      return false;
    } catch (e) {
      Logger.debug('Error checking scheduled upgrade: $e');
      return false;
    }
  }

  Future<void> _handleSwitchToFreePlan() async {
    setState(() => _isSwitchingToFree = true);

    try {
      PlatformManager.instance.analytics.track('Free Plan Selected', properties: {'source': 'plans_sheet'});

      final freemiumService = FreemiumTranscriptionService();
      final readiness = await freemiumService.checkReadiness();

      if (readiness == FreemiumReadiness.ready) {
        final config = freemiumService.getFreemiumConfig();
        if (config != null) {
          await SharedPreferencesUtil().saveCustomSttConfig(config);
          SharedPreferencesUtil().paywallOnDeviceSttConfigId = config.sttConfigId;
          if (!mounted) return;

          final captureProvider = Provider.of<CaptureProvider>(context, listen: false);
          await captureProvider.onRecordProfileSettingChanged();

          if (!mounted) return;
          OmiFeedback.confirm(context, context.l10n.switchedToOnDevice);
          Navigator.of(context).pop(false); // false = switched to free
        }
      } else {
        // Need to set up on-device first
        if (!mounted) return;
        Navigator.of(context).pop();
        routeToPage(context, const TranscriptionSettingsPage());
      }
    } catch (e) {
      Logger.debug('Error switching to free plan: $e');
      if (mounted) OmiFeedback.error(context, context.l10n.couldNotSwitchToFreePlan);
    } finally {
      if (mounted) setState(() => _isSwitchingToFree = false);
    }
  }

  Future<void> _handleDowngradeToFreemium() async {
    // Confirm with the limitations the reader will get.
    final l10n = context.l10n;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => OmiAlertDialog(
        title: l10n.downgradeToFreemiumTitle,
        content: Material(
          type: MaterialType.transparency,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(l10n.downgradeLimitationsHeading, textAlign: TextAlign.start, style: OmiType.subhead),
              const SizedBox(height: OmiSpacing.xs),
              PlanDialogLine(
                icon: FontAwesomeIcons.carBattery,
                text: l10n.downgradeLimitBattery,
                color: OmiColors.danger,
              ),
              PlanDialogLine(
                icon: FontAwesomeIcons.triangleExclamation,
                text: l10n.downgradeLimitQuality,
                color: OmiColors.danger,
              ),
              PlanDialogLine(icon: FontAwesomeIcons.clock, text: l10n.downgradeLimitDelay, color: OmiColors.danger),
              PlanDialogLine(
                icon: FontAwesomeIcons.userSlash,
                text: l10n.downgradeLimitSpeakers,
                color: OmiColors.danger,
              ),
            ],
          ),
        ),
        actions: [
          OmiDialogAction(label: l10n.cancel, isDefault: true, onPressed: () => Navigator.of(ctx).pop(false)),
          OmiDialogAction(
            label: l10n.downgradeAnyway,
            isDestructive: true,
            onPressed: () => Navigator.of(ctx).pop(true),
          ),
        ],
      ),
    );

    if (confirmed != true) return;

    await _handleSwitchToFreePlan();
  }

  Future<void> _handleUpgradeWithSelectedPlan({
    StorefrontPrice? storefrontPrice,
    bool releaseUpgradingLock = true,
    Map<String, dynamic>? shownOffer,
  }) async {
    if (_isRedeemingCode || _prepaidRedeeming) return;
    final bool isYearly = selectedPlan == 'yearly';

    // Get the price ID from the available plans
    final usageProvider = context.read<UsageProvider>();
    final livePlan = usageProvider.subscription?.subscription.plan;
    // The old Continue path is visible until the flag resolves. Neo is not
    // desktop-entitled, so the existing cross-tier hide does not cover it.
    if (storefrontPrice == null &&
        !_storefrontGateResolved &&
        (livePlan == PlanType.unlimited || livePlan?.isUnknown == true)) {
      return;
    }
    StorefrontCheckoutDecision? storefrontDecision;
    if (storefrontPrice != null) {
      final tier = _storefront?.tiers.where((item) => item.planId == selectedTierId).firstOrNull;
      final decision = tier == null ? StorefrontCheckoutDecision.refuse : _storefrontDecision(tier, storefrontPrice);
      if (tier == null || decision == StorefrontCheckoutDecision.refuse) {
        return;
      }
      storefrontDecision = decision;
    }
    final availablePlans = usageProvider.availablePlans;
    if (availablePlans == null) {
      OmiFeedback.error(context, context.l10n.couldNotLoadPlans);
      return;
    }

    final plans = availablePlans['plans'] as List;
    final tierId = selectedTierId;

    final selectedPlanData = planForCheckout(
      plans.cast<Map<String, dynamic>>(),
      interval: isYearly ? 'year' : 'month',
      selectedTierId: tierId,
    );

    // The free footer's Upgrade submits only the offer it showed when tapped.
    if (selectedPlanData == null || (shownOffer != null && !_sameOffer(shownOffer, selectedPlanData))) {
      OmiFeedback.error(context, context.l10n.selectedPlanNotAvailable);
      return;
    }

    final priceId = selectedPlanData['id'] as String;
    final targetTierId = selectedPlanData['plan_id'] as String? ?? tierId ?? 'unknown';
    // A presentation payload cannot silently redirect checkout to a different price.
    if (storefrontPrice != null &&
        (storefrontPrice.id != priceId ||
            storefrontPrice.interval != selectedPlanData['interval'] ||
            storefrontPrice.amountMinor != selectedPlanData['unit_amount'] ||
            storefrontPrice.currency.toLowerCase() !=
                (selectedPlanData['currency'] ?? 'usd').toString().toLowerCase())) {
      OmiFeedback.error(context, context.l10n.selectedPlanNotAvailable);
      return;
    }

    // Check if user is upgrading from monthly to annual
    final provider = context.read<UsageProvider>();
    final currentSub = provider.subscription?.subscription;
    // Pending cancellation rejects every price except the one already on the subscription.
    if (cancelPendingPurchase(
          cancelAtPeriodEnd: currentSub?.cancelAtPeriodEnd == true,
          currentPriceId: currentSub?.currentPriceId,
          priceId: priceId,
        ) ==
        CancelPendingPurchase.blocked) {
      _surfacePurchaseError(context.l10n.resubscribeFirstToChangePlans);
      return;
    }
    // Only show "no charge until renewal" dialog for same-tier monthly→annual switch.
    // Cross-tier changes are immediate+prorated on the backend, not deferred.
    final currentTierName = currentSub?.plan.wireName; // backend plan_id, e.g. 'plus', 'unlimited_v2'
    final isSameTier = currentTierName == targetTierId;
    final isUpgradingFromMonthlyToAnnual =
        isSameTier && (currentSub?.plan.isPaid ?? false) && currentSub?.status == SubscriptionStatus.active && isYearly;

    if (isUpgradingFromMonthlyToAnnual && currentSub?.cancelAtPeriodEnd != true) {
      final l10n = context.l10n;
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => OmiAlertDialog(
          title: storefrontPrice?.formattedConfirmLines.isNotEmpty == true
              ? (storefrontPrice!.formattedCtaLabel ?? l10n.upgradeToAnnualPlan)
              : l10n.upgradeToAnnualPlan,
          content: Material(
            type: MaterialType.transparency,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (storefrontPrice?.formattedConfirmLines.isNotEmpty == true)
                  ...storefrontPrice!.formattedConfirmLines.map((line) => Padding(
                      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
                      child: Text(line, style: OmiType.callout.copyWith(color: OmiColors.textPrimary))))
                else ...[
                  Text(
                    l10n.importantBillingInfo,
                    textAlign: TextAlign.start,
                    style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600),
                  ),
                  const SizedBox(height: OmiSpacing.xxs),
                  PlanDialogLine(icon: FontAwesomeIcons.clock, text: l10n.monthlyPlanContinues),
                  PlanDialogLine(icon: FontAwesomeIcons.creditCard, text: l10n.paymentMethodCharged),
                  PlanDialogLine(icon: FontAwesomeIcons.calendarDay, text: l10n.annualSubscriptionStarts),
                  const SizedBox(height: OmiSpacing.xs),
                  PlanDialogLine(
                    icon: FontAwesomeIcons.circleInfo,
                    text: l10n.thirteenMonthsCoverage,
                    color: OmiColors.success,
                  ),
                ],
              ],
            ),
          ),
          actions: [
            OmiDialogAction(label: l10n.cancel, onPressed: () => Navigator.of(ctx).pop(false)),
            OmiDialogAction(
                label: storefrontPrice?.formattedConfirmLines.isNotEmpty == true
                    ? (storefrontPrice!.formattedCtaLabel ?? l10n.confirmUpgrade)
                    : l10n.confirmUpgrade,
                isDefault: true,
                onPressed: () => Navigator.of(ctx).pop(true)),
          ],
        ),
      );

      if (confirmed != true) {
        return;
      }
    }

    PlatformManager.instance.analytics.upgradePlanSelected(
      plan: targetTierId,
      billingInterval: isYearly ? 'year' : 'month',
      source: widget.analyticsSource,
    );

    await _handleUpgrade(
      priceId,
      targetPlan: targetTierId,
      billingInterval: isYearly ? 'year' : 'month',
      releaseUpgradingLock: releaseUpgradingLock,
      storefrontDecision: storefrontDecision,
      confirmedByStorefront:
          isUpgradingFromMonthlyToAnnual && storefrontPrice?.formattedConfirmLines.isNotEmpty == true,
    );
  }

  Future<void> _handleUpgrade(
    String priceId, {
    required String targetPlan,
    required String billingInterval,
    bool releaseUpgradingLock = true,
    StorefrontCheckoutDecision? storefrontDecision,
    bool confirmedByStorefront = false,
  }) async {
    final provider = context.read<UsageProvider>();
    final l10n = context.l10n;
    final plansRoute = ModalRoute.of(context);

    // Confirm the exact offer rendered by this sheet. The subscription usage
    // response is a separate catalog and older servers may still put USD IDs
    // there for a JPY subscriber.
    PricingOption? selectedPrice;
    Map<String, dynamic>? selectedOffer;
    final plans = provider.subscription?.availablePlans ?? [];
    for (final offer in provider.availablePlans?['plans'] as List? ?? const []) {
      if (offer is Map<String, dynamic> &&
          offer['id'] == priceId &&
          offer['plan_id'] == targetPlan &&
          offer['interval'] == billingInterval) {
        selectedOffer = offer;
        selectedPrice = PricingOption.fromJson(offer);
        break;
      }
    }

    final currentSub = provider.subscription!.subscription;
    final resubscribing = cancelPendingPurchase(
          cancelAtPeriodEnd: currentSub.cancelAtPeriodEnd,
          currentPriceId: currentSub.currentPriceId,
          priceId: priceId,
        ) ==
        CancelPendingPurchase.resubscribe;

    if (selectedPrice == null && !resubscribing) {
      _surfacePurchaseError(l10n.selectedPlanNotAvailable);
      return;
    }

    if (currentSub.plan.isPaid && !resubscribing && !confirmedByStorefront) {
      final confirmed = await showOmiConfirm(
        context,
        title: l10n.confirmPlanChange,
        message:
            '${currentPlanDisplayName(context, provider.subscription)} → ${planDisplayName(PlanType.fromWire(targetPlan), plans, l10n)} (${selectedPrice!.title}: ${planBillingTotal(selectedOffer!)})',
        confirmLabel: l10n.changePlan,
      );
      if (!confirmed) {
        PlatformManager.instance.analytics.upgradeCancelled();
        return;
      }
    }

    setState(() => _isUpgrading = true);
    final promoCode = _promoCodeController.text.trim();
    // A new checkout that was left or that failed. From a source that makes one offer it closes the sheet.
    var checkoutEnded = false;
    try {
      Map<String, dynamic>? result;

      // Resubscribe reactivates through checkout. The sheet payload can already
      // say cancel_at_period_end while UsageProvider is still false; upgrade
      // returns 409 for every price in that state, including the current one.
      final resubscribe = storefrontDecision == StorefrontCheckoutDecision.resubscribe;
      if (currentSub.plan.isPaid &&
          currentSub.status == SubscriptionStatus.active &&
          !currentSub.cancelAtPeriodEnd &&
          !resubscribe) {
        result = await provider.upgradeUserSubscription(
          priceId: priceId,
          promotionCode: promoCode.isNotEmpty ? promoCode : null,
        );
        if (result != null && result['error'] == true && paymentRefusalMessage(result) != null) {
          _surfacePurchaseError(paymentRefusalMessage(result)!);
          if (result['code'] == useGooglePlayCode) await provider.fetchSubscription(fresh: true);
          return;
        } else if (result != null && result['error'] == true) {
          final detail = isUpgradePendingCancelConflict(result['status_code'], detail: result['detail'] as String?)
              ? l10n.resubscribeFirstToChangePlans
              : result['detail'] as String? ?? l10n.invalidPromotionCode;
          if (promoCode.isNotEmpty &&
              !isUpgradePendingCancelConflict(result['status_code'], detail: result['detail'] as String?)) {
            setState(() => _promoCodeError = detail);
          } else {
            _surfacePurchaseError(detail);
          }
          return;
        } else if (result != null) {
          setState(() => _promoCodeError = null);
          _promoCodeController.clear();
          if (mounted) OmiFeedback.confirm(context, l10n.planUpgradeScheduledMessage);
          PlatformManager.instance.analytics.upgradeSucceeded(
            previousPlan: currentSub.plan.wireName,
            newPlan: targetPlan,
            billingInterval: billingInterval,
          );
        } else {
          if (mounted) _surfacePurchaseError(l10n.couldNotSchedulePlanChange);
        }
      } else {
        // New subscription (for basic users or canceled subscriptions)
        final sessionData = await provider.createUserCheckoutSession(
          priceId: priceId,
          promotionCode: promoCode.isNotEmpty ? promoCode : null,
          currency: selectedOffer?['currency'] as String?,
        );
        if (!mounted) return;
        if (sessionData != null && sessionData['error'] == true) {
          checkoutEnded = true;
          // Checkout's 409 is an existing subscription, not a pending cancellation.
          _surfacePurchaseError(
            paymentRefusalMessage(sessionData) ??
                (sessionData['status_code'] == 409
                    ? l10n.checkoutExistingSubscription
                    : sessionData['detail'] as String? ?? l10n.couldNotProcessSubscription),
          );
          // The server now sells this client through Google Play: read the plan again so the sheet shows Play.
          if (sessionData['code'] == useGooglePlayCode) await provider.fetchSubscription(fresh: true);
        } else if (sessionData != null) {
          // Check if this was a reactivation
          if (sessionData.containsKey('status') && sessionData['status'] == 'reactivated') {
            final planName = currentPlanDisplayName(context, provider.subscription);
            final date = billingDateLabel(context, sessionData['next_billing_date']) ??
                billingDateLabel(context, currentSub.currentPeriodEnd);
            final message =
                date == null ? l10n.subscriptionReactivatedDefault : l10n.yourPlanWillRenewOn(planName, date);
            if (mounted) {
              setState(() {
                _renewalConfirmation = message;
                _purchaseError = null;
              });
              OmiFeedback.confirm(context, message);
            }
            PlatformManager.instance.analytics.upgradeSucceeded(
              previousPlan: currentSub.plan.wireName,
              newPlan: targetPlan,
              billingInterval: billingInterval,
            );
            await provider.fetchSubscription(fresh: true);
            await provider.loadAvailablePlans();
          }
          // Otherwise, this is a new subscription requiring checkout
          else if (sessionData.containsKey('url') && sessionData['url'] != null && !provider.buysThroughPlay) {
            final checkoutResult = await routeToPage(context, PaymentWebViewPage(checkoutUrl: sessionData['url']!));

            if (checkoutResult == true) {
              // Checkout completion is not local entitlement proof; refresh the backend-owned state.
              await provider.fetchSubscription(fresh: true);
              if (mounted) OmiFeedback.confirm(context, l10n.subscriptionSuccessfulCharged);
              PlatformManager.instance.analytics.upgradeSucceeded(
                previousPlan: currentSub.plan.wireName,
                newPlan: targetPlan,
                billingInterval: billingInterval,
              );
            } else {
              checkoutEnded = true;
              PlatformManager.instance.analytics.upgradeCancelled();
            }
          } else {
            checkoutEnded = true;
            if (mounted) _surfacePurchaseError(l10n.couldNotProcessSubscription);
          }
        } else {
          checkoutEnded = true;
          if (mounted) _surfacePurchaseError(l10n.couldNotLaunchUpgradePage);
        }
      }
    } catch (e) {
      checkoutEnded = !currentSub.plan.isPaid;
      if (mounted) _surfacePurchaseError(l10n.anErrorOccurredTryAgain);
    } finally {
      // The answer can arrive after the reader closed the plans.
      if (mounted) _loadAvailablePlans();
      if (releaseUpgradingLock && mounted) setState(() => _isUpgrading = false);
    }
    if (checkoutEnded && PaywallCheckout.singleOfferSources.contains(widget.analyticsSource)) {
      _closeOffer(plansRoute);
    }
  }

  /// Closes the route these plans were opened on, and only that one. A page the reader opened over
  /// the plans while the checkout was starting (the code entry) stays where it is, and plans the
  /// reader already closed are left alone.
  void _closeOffer(ModalRoute<dynamic>? route) {
    final navigator = route?.navigator;
    if (route == null || navigator == null || !route.isActive || route.isFirst) return;
    if (route.isCurrent) {
      navigator.pop();
    } else {
      navigator.removeRoute(route);
    }
  }

  /// A paid Stripe plan on a build that sells through Google Play: the plan, its date, and only Cancel, the stay
  /// offer (inside Cancel) or Resubscribe at the same price. Nothing here starts a new Stripe charge.
  Widget _stripePlanOnPlayBuild(UsageProvider provider, Subscription sub) {
    final l10n = context.l10n;
    final planName = currentPlanDisplayName(context, provider.subscription);
    final periodEnd = sub.currentPeriodEnd;
    final periodEndAt =
        periodEnd != null && periodEnd > 0 ? DateTime.fromMillisecondsSinceEpoch(periodEnd * 1000) : null;
    final date = periodEndAt == null ? '—' : OmiDateFormat.of(context).date(periodEndAt);
    final periodEnded = periodEndAt != null && periodEndAt.isBefore(DateTime.now());
    final cancelled = sub.cancelAtPeriodEnd;
    final secondary = OmiType.subhead.copyWith(color: OmiColors.textSecondary);
    final status = _renewalConfirmation ??
        (!cancelled
            ? l10n.planRenewsOn(date)
            : periodEndAt != null
                ? l10n.yourPlanEndsOn(planName, date)
                : l10n.subscriptionSetToCancel);
    return DecoratedBox(
      key: const ValueKey('plans_sheet_stripe_on_play'),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.sheetTop),
      child: SizedBox(
        height: MediaQuery.sizeOf(context).height * 0.85,
        child: ListView(
          padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl),
          children: [
            const SizedBox(height: OmiSpacing.xl),
            Semantics(header: true, child: Text(planName, style: OmiType.title3, textAlign: TextAlign.center)),
            const SizedBox(height: OmiSpacing.xs),
            Text(
              status,
              key: const ValueKey('plans_sheet_stripe_on_play_status'),
              textAlign: TextAlign.center,
              style: cancelled && _renewalConfirmation == null
                  ? OmiType.subhead.copyWith(color: OmiColors.warning)
                  : secondary,
            ),
            const SizedBox(height: OmiSpacing.xs),
            Text(
              // "Cancel here" only where Cancel is the action; next to Resubscribe the plan is already ending.
              cancelled ? l10n.playStripeBilledOnWebShort : l10n.playStripeBilledOnWeb,
              key: const ValueKey('plans_sheet_stripe_on_play_note'),
              textAlign: TextAlign.center,
              style: secondary,
            ),
            const SizedBox(height: OmiSpacing.xl),
            if (_purchaseError != null) ...[
              Text(
                _purchaseError!,
                key: const ValueKey('plans_sheet_purchase_error'),
                textAlign: TextAlign.center,
                style: OmiType.subhead.copyWith(color: OmiColors.danger),
              ),
              const SizedBox(height: OmiSpacing.sm),
            ],
            if (cancelled && !periodEnded && _renewalConfirmation == null)
              OmiButton(
                key: const ValueKey('plans_sheet_resubscribe_button'),
                label: l10n.resubscribe,
                expand: true,
                maxLines: 2,
                isLoading: _isUpgrading,
                onPressed: () {
                  HapticFeedback.mediumImpact();
                  return _resubscribeCurrent();
                },
              )
            else if (!cancelled)
              OmiButton(
                key: const ValueKey('plans_sheet_cancel_button'),
                label: l10n.cancelSubscription,
                variant: OmiButtonVariant.tertiary,
                expand: true,
                // Wraps instead of truncating at the largest text sizes.
                maxLines: 2,
                onPressed: _handleCancelSubscription,
              ),
            const SizedBox(height: OmiSpacing.md),
          ],
        ),
      ),
    );
  }

  void _surfacePurchaseError(String message) {
    if (!mounted) return;
    setState(() => _purchaseError = message);
    OmiFeedback.error(context, message);
  }

  /// Resubscribe always uses the price already on the subscription. The card
  /// the reader highlighted may be a different interval; that must not become
  /// a silent no-op or a 409.
  Future<void> _resubscribeCurrent() async {
    if (_isUpgrading) return;
    final provider = context.read<UsageProvider>();
    final sub = provider.subscription?.subscription;
    final priceId = sub?.currentPriceId;
    if (sub == null || priceId == null || priceId.isEmpty) {
      _surfacePurchaseError(context.l10n.couldNotProcessSubscription);
      return;
    }
    var interval = 'month';
    final catalog = provider.availablePlans?['plans'];
    if (catalog is List) {
      for (final plan in catalog) {
        if (plan is Map && plan['id'] == priceId && plan['interval'] is String) {
          interval = plan['interval'] as String;
        }
      }
    }
    selectedTierId = sub.plan.wireName;
    selectedPlan = interval == 'year' ? 'yearly' : 'monthly';
    await _handleUpgrade(
      priceId,
      targetPlan: sub.plan.wireName,
      billingInterval: interval,
    );
  }

  void _keepCurrentPriceSelected(List<Map<String, dynamic>> plans) {
    if (_cancelSelectionTouched) return;
    final sub = context.read<UsageProvider>().subscription?.subscription;
    if (sub?.cancelAtPeriodEnd != true) return;
    final current = plans.where((plan) => plan['id'] == sub?.currentPriceId).firstOrNull;
    if (current == null) return;
    selectedTierId = current['plan_id'] as String?;
    selectedPlan = current['interval'] == 'year' ? 'yearly' : 'monthly';
  }

  bool _selectionMatchesCurrentPrice(UsageProvider provider) {
    final currentId = provider.subscription?.subscription.currentPriceId;
    if (currentId == null || currentId.isEmpty) return false;
    final raw = provider.availablePlans?['plans'];
    if (raw is! List) return false;
    final interval = selectedPlan == 'yearly' ? 'year' : 'month';
    return raw.whereType<Map>().any(
          (plan) =>
              plan['id'] == currentId &&
              plan['interval'] == interval &&
              (selectedTierId == null || plan['plan_id'] == selectedTierId),
        );
  }

  Future<void> _openPaymentPortal() async {
    if (_isRedeemingCode) return;
    final navigator = Navigator.of(context);
    final provider = context.read<UsageProvider>();
    final l10n = context.l10n;
    final portalData = await provider.openCustomerPortal();
    if (portalData != null && portalData['url'] != null && mounted) {
      await navigator.push(
        omiPageRoute(
          builder: (context) => PaymentWebViewPage(checkoutUrl: portalData['url']!, title: l10n.managePaymentMethod),
        ),
      );
      // The user may have paid an overdue invoice or recovered a canceled plan inside the portal,
      // so refresh subscription state on return instead of leaving the UI showing Free until a
      // manual reload.
      await provider.fetchSubscription(fresh: true);
      await provider.loadAvailablePlans();
    } else if (mounted) {
      OmiFeedback.error(context, l10n.couldNotOpenPaymentSettings);
    }
  }

  @override
  void initState() {
    PaywallPacing.markShown();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      // Reopening the sheet re-reads the plan; the last answer stays on screen while it loads.
      if (mounted) unawaited(context.read<UsageProvider>().fetchSubscription());
      _loadAvailablePlans();
      _initializeStorefront();
    });
    super.initState();
  }

  @override
  void dispose() {
    _codeRetryTimer?.cancel();
    _promoCodeController.dispose();
    super.dispose();
  }

  /// Plan cards, their loading placeholder, or the failure state with Try Again.
  Widget _plansOrPlaceholder(UsageProvider usageProvider, List<Map<String, dynamic>> plans) {
    if (usageProvider.isLoadingPlans) {
      return const Column(children: [PlanOptionShimmer(), SizedBox(height: 18), PlanOptionShimmer()]);
    }
    // An empty catalog has nothing to sell: the same Try Again as a failed load.
    if (plans.isNotEmpty) {
      return _buildTierPlanCards(plans);
    }
    return OmiErrorState(
      title: context.l10n.unableToLoadPlans,
      message: context.l10n.checkConnectionTryAgain,
      onRetry: _loadAvailablePlans,
    );
  }

  /// The main action: Upgrade, Continue or Resubscribe. With [shownOffer] (the free footer), it submits
  /// only that offer and holds the selection until the checkout ends.
  Widget _primaryAction({Key? key, required String label, Map<String, dynamic>? shownOffer}) {
    return OmiButton(
      key: key,
      label: label,
      expand: true,
      isLoading: _isUpgrading,
      onPressed: shownOffer != null && (_prepaidRedeeming || _isRedeemingCode)
          ? null
          : () {
              HapticFeedback.mediumImpact();
              if (shownOffer == null) return _handleUpgradeWithSelectedPlan();
              return _upgradeShownOffer(shownOffer);
            },
    );
  }

  Future<void> _upgradeShownOffer(Map<String, dynamic> shownOffer) async {
    if (_isUpgrading || _isRedeemingCode || _prepaidRedeeming || _submittedOffer != null) return;
    setState(() => _submittedOffer = shownOffer);
    try {
      await _handleUpgradeWithSelectedPlan(shownOffer: shownOffer);
    } finally {
      if (mounted) setState(() => _submittedOffer = null);
    }
  }

  /// The offer Upgrade would submit for the current selection, from the same resolver checkout uses.
  Map<String, dynamic>? _selectedOffer(List<Map<String, dynamic>> plans) {
    return planForCheckout(plans,
        interval: selectedPlan == 'yearly' ? 'year' : 'month', selectedTierId: selectedTierId);
  }

  static bool _sameOffer(Map<String, dynamic> a, Map<String, dynamic> b) =>
      a['id'] == b['id'] &&
      a['plan_id'] == b['plan_id'] &&
      a['interval'] == b['interval'] &&
      a['unit_amount'] == b['unit_amount'] &&
      (a['currency'] ?? 'usd') == (b['currency'] ?? 'usd');

  /// Brings the selection in line with this catalog before the cards and the footer read it, so both show
  /// the same offer in the same frame. Called only while no checkout holds the selection.
  void _resolveSelection(List<Map<String, dynamic>> plans, {required bool free}) {
    _keepCurrentPriceSelected(plans);
    // A free reader cannot pick a period the catalog has no price for: take the period it does have.
    if (free && !plans.any((p) => p['interval'] == (selectedPlan == 'yearly' ? 'year' : 'month'))) {
      selectedPlan = selectedPlan == 'yearly' ? 'monthly' : 'yearly';
    }
    final tierIds = plans.map((p) => p['plan_id'] as String? ?? '').toSet();
    if (tierIds.length <= 1) {
      // A refresh down to one tier: a free reader's selection moves to it, so the footer and Upgrade find it.
      final only = plans.first['plan_id'] as String?;
      if (free && selectedTierId != only) selectedTierId = only;
      return;
    }
    // A tier with no price for this billing period renders no card, so it cannot stay selected.
    // Select the current plan's tier, or the first tier, among those shown for this period.
    final interval = selectedPlan == 'yearly' ? 'year' : 'month';
    final visibleTierIds = _sortedTierIds(tierIds)
        .where((tid) => plans.any((p) => p['plan_id'] == tid && p['interval'] == interval))
        .toList();
    if (visibleTierIds.isNotEmpty && !visibleTierIds.contains(selectedTierId)) {
      final activeTier =
          visibleTierIds.firstWhereOrNull((tid) => plans.any((p) => p['plan_id'] == tid && p['is_active'] == true));
      selectedTierId = activeTier ?? visibleTierIds.first;
    }
  }

  // Omi Pro is the only plan sold; retired tiers appear only for their own subscribers.
  static const _tierOrder = ['unlimited_v2', 'plus', 'unlimited', 'operator', 'architect'];

  static List<String> _sortedTierIds(Iterable<String> tierIds) => tierIds.toList()
    ..sort((a, b) {
      final ai = _tierOrder.indexOf(a);
      final bi = _tierOrder.indexOf(b);
      return (ai == -1 ? 999 : ai).compareTo(bi == -1 ? 999 : bi);
    });

  /// The plan name shown with the footer price, as its card names it.
  String _offerName(Map<String, dynamic> offer) {
    final tierId = offer['plan_id'];
    final subPlans = context.read<UsageProvider>().subscription?.availablePlans ?? [];
    return (tierId is String ? planTitleForTier(tierId, subPlans) : null) ?? offer['title'] as String? ?? '';
  }

  /// Changes the plan or period unless a free checkout is pending for the offer the footer showed.
  void _select(VoidCallback change) {
    if (_submittedOffer != null) return;
    _cancelSelectionTouched = true;
    setState(change);
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<UsageProvider>(
      builder: (context, provider, child) {
        // Pop on build if the server-driven visibility flag is off, in case any
        // caller bypassed the call-site check.
        if (!provider.showSubscriptionUI || (_storefrontEnabled && _storefront?.showSubscriptionUi == false)) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (Navigator.of(context).canPop()) Navigator.of(context).pop();
          });
          return const SizedBox.shrink();
        }
        // Home's free-minutes row is never shown on a build that sells through Google Play, but the
        // phone can hold an older answer when its Upgrade is tapped. Once the read behind these plans
        // says Google Play, they close: Play's Subscribe is never offered from that row.
        if (provider.buysThroughPlay && PaywallCheckout.singleOfferSources.contains(widget.analyticsSource)) {
          final route = ModalRoute.of(context);
          WidgetsBinding.instance.addPostFrameCallback((_) => _closeOffer(route));
          return const SizedBox.shrink();
        }
        if (provider.billingProviderUnknown) return const PlayPlansLoading();
        if (provider.playBilledPurchaser || provider.subscription?.subscription.billedByPlay == true) {
          return PlayPlansContent(analyticsSource: widget.analyticsSource);
        }
        final current = provider.subscription?.subscription;
        if (provider.buysThroughPlay && current != null && current.plan.isPaid && current.prepaid != true) {
          return _stripePlanOnPlayBuild(provider, current);
        }

        // A Play build never shows Stripe's storefront: only a prepaid plan reaches here, for its own body.
        if (_storefrontEnabled && !provider.buysThroughPlay) {
          return StorefrontPlansContent(
            storefront: _storefront,
            loading: _storefrontLoading,
            failed: _storefrontFailed,
            busy: _isUpgrading,
            livePlan: provider.subscription?.subscription.plan,
            cancelScheduled: provider.subscription?.subscription.cancelAtPeriodEnd ?? false,
            onRetry: _loadStorefront,
            onSelect: _selectStorefrontPrice,
            onManage: _openPaymentPortal,
          );
        }

        final l10n = context.l10n;
        final sub = provider.subscription?.subscription;
        final isPaidPlan = sub?.plan.isPaid ?? false;
        final isUnlimited = isPaidPlan; // backward-compat alias for UI branching
        final isCancelled = sub?.cancelAtPeriodEnd ?? false;
        final hasScheduledUpgrade = _hasScheduledUpgrade();
        final plans = (provider.availablePlans?['plans'] as List?)?.cast<Map<String, dynamic>>() ??
            const <Map<String, dynamic>>[];
        final plansLoaded = !provider.isLoadingPlans && plans.isNotEmpty;
        final freeCheckout = !isPaidPlan && !isCancelled;
        // Paid owners on the annual plan or with a scheduled upgrade see a status card, not plan cards.
        final showsPlanCards =
            !(isPaidPlan && !isCancelled && (hasScheduledUpgrade || _getCurrentPlanDetails()?['interval'] == 'year'));
        // While a free checkout is pending its offer holds the selection.
        if (plansLoaded && showsPlanCards && _submittedOffer == null) _resolveSelection(plans, free: freeCheckout);

        String renewalDate = '—';
        final periodEnd = sub?.currentPeriodEnd;
        final DateTime? periodEndAt =
            periodEnd != null && periodEnd > 0 ? DateTime.fromMillisecondsSinceEpoch(periodEnd * 1000) : null;
        if (periodEndAt != null) {
          renewalDate = OmiDateFormat.of(context).date(periodEndAt);
        }
        final periodEnded = periodEndAt != null && periodEndAt.isBefore(DateTime.now());
        final knownFutureEnd = periodEndAt != null && periodEndAt.isAfter(DateTime.now());
        final secondary = OmiType.subhead.copyWith(color: OmiColors.textSecondary);

        // A prepaid no-card plan ends on its own: show when, and nothing to resubscribe, upgrade or cancel.
        if (isPaidPlan && sub?.prepaid == true) {
          final planName = currentPlanDisplayName(context, provider.subscription);
          return DecoratedBox(
            key: const ValueKey('plans_sheet_prepaid'),
            decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.sheetTop),
            child: SizedBox(
              height: MediaQuery.sizeOf(context).height * 0.85,
              child: ListView(
                padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl),
                children: [
                  const SizedBox(height: OmiSpacing.xl),
                  Semantics(
                    header: true,
                    child: Text(planName, style: OmiType.title3, textAlign: TextAlign.center),
                  ),
                  const SizedBox(height: OmiSpacing.xs),
                  Text(
                    l10n.yourPlanEndsOn(planName, renewalDate),
                    key: const ValueKey('plans_sheet_prepaid_ends'),
                    textAlign: TextAlign.center,
                    style: secondary,
                  ),
                ],
              ),
            ),
          );
        }

        final showUpgrade = shouldShowPlanContinueButton(
          isOnAnnualPlan: _getCurrentPlanDetails()?['interval'] == 'year',
          hasScheduledUpgrade: hasScheduledUpgrade,
          isCancelled: isCancelled,
          plansLoaded: plansLoaded,
          selectedTierId: selectedTierId,
          currentTierId: sub?.plan.wireName,
          currentGrantsDesktop: sub?.plan.grantsDesktop ?? false,
          selectedPriceIsCurrent: _selectedPriceIsCurrent(provider.availablePlans),
        );
        final codeLocked = _checkoutPending || _prepaidRedeeming;
        // One code entry: "Have a code?" redeems a prepaid code; a discount code goes to today's
        // promo field for checkout.
        final codeEntry = provider.canRedeemPrepaidCode && !_showPromoField
            ? PrepaidCodeEntry(
                // A pending checkout and a code redemption never run together.
                canOpen: () => !_checkoutPending && !_isRedeemingCode && !_prepaidRedeeming,
                onDiscountCode: (code) {
                  if (_checkoutPending) return;
                  setState(() {
                    _promoCodeController.text = code;
                    _promoCodeError = null;
                    _showPromoField = true;
                  });
                },
              )
            : _buildPromoCodeField(enabled: !codeLocked);
        // Free plan: the price Upgrade charges, the code entry, Upgrade and Terms/Privacy, pinned under
        // the scrolling plans. At accessibility text sizes a pinned block would cover the page, so it
        // scrolls with the body in the same place.
        final pinCheckout = freeCheckout && MediaQuery.textScalerOf(context).scale(1) < 1.6;
        final shownOffer = _submittedOffer ?? (plansLoaded ? _selectedOffer(plans) : null);
        final freeCheckoutChildren = <Widget>[
          codeEntry,
          const SizedBox(height: OmiSpacing.xs),
          if (_purchaseError != null) ...[
            Text(
              _purchaseError!,
              key: const ValueKey('plans_sheet_purchase_error'),
              textAlign: TextAlign.center,
              style: OmiType.subhead.copyWith(color: OmiColors.danger),
            ),
            const SizedBox(height: OmiSpacing.sm),
          ],
          if (showUpgrade && shownOffer != null) ...[
            Text(
              '${_offerName(shownOffer)} · '
              '${l10n.billingRecurringPrice(planBillingTotal(shownOffer), shownOffer['interval'] as String)}',
              key: const ValueKey('plans_sheet_checkout_price'),
              textAlign: TextAlign.center,
              style: OmiType.headline,
            ),
            // A code goes to Stripe, which works out the discount: this is not the amount charged. It follows the
            // field itself, so a pasted or autofilled code (no onChanged) shows it too.
            ValueListenableBuilder<TextEditingValue>(
              valueListenable: _promoCodeController,
              builder: (context, value, _) => value.text.trim().isEmpty
                  ? const SizedBox.shrink()
                  : Padding(
                      padding: const EdgeInsets.only(top: OmiSpacing.xxs),
                      child: Text(
                        l10n.planRegularPriceWithCode,
                        key: const ValueKey('plans_sheet_regular_price_note'),
                        textAlign: TextAlign.center,
                        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                      ),
                    ),
            ),
            const SizedBox(height: OmiSpacing.sm),
            _primaryAction(
              key: const ValueKey('plans_sheet_upgrade_button'),
              label: l10n.upgrade,
              shownOffer: shownOffer,
            ),
          ],
          const PlanLegalLinks(),
        ];

        final list = ListView(
          padding: const EdgeInsets.only(bottom: OmiSpacing.md),
          children: [
            const SizedBox(height: OmiSpacing.xs),
            PlansHero(waveController: widget.waveController, notesController: widget.notesController),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl),
              child: Column(
                children: [
                  const SizedBox(height: OmiSpacing.xl),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Flexible(
                        child: Semantics(
                          header: true,
                          child: Text(
                            hasScheduledUpgrade
                                ? l10n.upgradeScheduled
                                : (isUnlimited ? l10n.changePlan : l10n.upgradeYourPlan),
                            style: OmiType.title3,
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: OmiSpacing.xs),
                  Text(
                    hasScheduledUpgrade
                        ? l10n.upgradeAlreadyScheduled
                        : (isUnlimited ? l10n.youAreOnAPaidPlan : l10n.planSheetChooseYourPlan),
                    textAlign: TextAlign.center,
                    style: secondary,
                  ),
                  if (isUnlimited && isCancelled) ...[
                    const SizedBox(height: OmiSpacing.xs),
                    Text(
                      _renewalConfirmation ??
                          (periodEnded
                              ? l10n.planEndedOn(renewalDate)
                              : knownFutureEnd
                                  ? l10n.yourPlanEndsOn(
                                      currentPlanDisplayName(context, provider.subscription), renewalDate)
                                  : l10n.subscriptionSetToCancel),
                      key: const ValueKey('plans_sheet_cancel_status'),
                      textAlign: TextAlign.center,
                      style: OmiType.subhead.copyWith(
                        color: _renewalConfirmation == null ? OmiColors.warning : OmiColors.success,
                      ),
                    ),
                    if (_renewalConfirmation == null && knownFutureEnd) ...[
                      const SizedBox(height: OmiSpacing.xxs),
                      Text(
                        l10n.resubscribeNowNoChargeUntil(renewalDate),
                        key: const ValueKey('plans_sheet_cancel_reassurance'),
                        textAlign: TextAlign.center,
                        style: OmiType.subhead.copyWith(color: OmiColors.warning),
                      ),
                    ],
                  ] else if (_renewalConfirmation != null) ...[
                    const SizedBox(height: OmiSpacing.xs),
                    Text(
                      _renewalConfirmation!,
                      key: const ValueKey('plans_sheet_renew_confirmation'),
                      textAlign: TextAlign.center,
                      style: OmiType.subhead.copyWith(color: OmiColors.success),
                    ),
                  ] else if (isUnlimited && !isCancelled) ...[
                    const SizedBox(height: OmiSpacing.xs),
                    Text(
                      hasScheduledUpgrade ? l10n.annualPlanStartsAutomatically : l10n.planRenewsOn(renewalDate),
                      textAlign: TextAlign.center,
                      style: secondary,
                    ),
                    if (!hasScheduledUpgrade) const YearlySwitchPlansRow(),
                  ],
                  const SizedBox(height: OmiSpacing.xl),
                  // Features list - shown to all users
                  PlanFeatureItem(icon: FontAwesomeIcons.infinity, text: l10n.unlimitedConversations),
                  const SizedBox(height: OmiSpacing.md),
                  PlanFeatureItem(icon: FontAwesomeIcons.solidComments, text: l10n.askOmiAnything),
                  const SizedBox(height: OmiSpacing.md),
                  PlanFeatureItem(icon: FontAwesomeIcons.brain, text: l10n.unlockOmiInfiniteMemory),
                  const SizedBox(height: OmiSpacing.md),
                  PlanFeatureItem(icon: FontAwesomeIcons.globe, text: l10n.availableOnMacMobileWeb),
                  const SizedBox(height: OmiSpacing.xxl),

                  // Training Data Opt-in Option - only show after plans are loaded
                  if (_showTrainingDataOptIn && plansLoaded)
                    Consumer<UserProvider>(
                      builder: (context, userProvider, child) => Padding(
                        padding: const EdgeInsets.only(top: OmiSpacing.xl, bottom: 18),
                        child: TrainingDataOptionCard(
                          optedIn: userProvider.trainingDataOptedIn,
                          status: userProvider.trainingDataStatus,
                          isLoading: userProvider.isLoading,
                          onOptIn: _handleTrainingDataOptIn,
                        ),
                      ),
                    ),

                  if (isUnlimited && !isCancelled)
                    Builder(
                      builder: (context) {
                        if (hasScheduledUpgrade) {
                          return PlanStatusCard(
                            icon: Icons.schedule,
                            title: l10n.upgradeScheduled,
                            message: l10n.annualPlanStartsAutomatically,
                          );
                        }
                        if (_getCurrentPlanDetails()?['interval'] == 'year') {
                          // Already on the annual plan - only the cancel option applies.
                          return PlanStatusCard(
                            icon: Icons.check_circle_outline,
                            iconColor: OmiColors.success,
                            title: l10n.youreOnAnnualPlan,
                            message: l10n.alreadyBestValuePlan,
                          );
                        }
                        return _plansOrPlaceholder(provider, plans);
                      },
                    )
                  else
                    // Cancelled (resubscribe) or on the free plan (upgrade).
                    _plansOrPlaceholder(provider, plans),

                  const SizedBox(height: OmiSpacing.xl),
                  if (freeCheckout) ...[
                    if (!pinCheckout) ...freeCheckoutChildren,
                  ] else ...[
                    codeEntry,
                    const SizedBox(height: OmiSpacing.md),

                    // Continue/Upgrade — hidden for same-tier annual (nothing to change) and for
                    // desktop-plan → mobile-tier switches.
                    if (showUpgrade)
                      // For basic users, show "Upgrade". For paid users upgrading, show "Continue".
                      _primaryAction(
                        key: const ValueKey('plans_sheet_upgrade_button'),
                        label: isUnlimited ? l10n.continueText : l10n.upgrade,
                      ),
                  ],

                  // Freemium limitations and the downgrade option - basic users only
                  if (!isUnlimited) ...[
                    const SizedBox(height: OmiSpacing.xxl),
                    Text(
                      l10n.freemiumLimitsIntro,
                      textAlign: TextAlign.center,
                      style: secondary.copyWith(fontWeight: FontWeight.w500),
                    ),
                    const SizedBox(height: OmiSpacing.md),
                    PlanFeatureItem(
                      icon: FontAwesomeIcons.carBattery,
                      text: l10n.downgradeLimitBattery,
                      isLimitation: true,
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                    PlanFeatureItem(
                      icon: FontAwesomeIcons.triangleExclamation,
                      text: l10n.downgradeLimitQuality,
                      isLimitation: true,
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                    PlanFeatureItem(
                      icon: FontAwesomeIcons.clock,
                      text: l10n.downgradeLimitDelayNotRealTime,
                      isLimitation: true,
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                    PlanFeatureItem(
                      icon: FontAwesomeIcons.userSlash,
                      text: l10n.downgradeLimitSpeakers,
                      isLimitation: true,
                    ),
                    if (plansLoaded) ...[
                      const SizedBox(height: OmiSpacing.sm),
                      OmiButton.secondary(
                        label: l10n.downgradeToFreemiumAction,
                        expand: true,
                        isLoading: _isSwitchingToFree,
                        onPressed: _handleDowngradeToFreemium,
                      ),
                    ],
                  ],

                  if (isCancelled && plansLoaded && !_selectionMatchesCurrentPrice(provider)) ...[
                    Text(
                      l10n.resubscribeFirstToChangePlans,
                      key: const ValueKey('plans_sheet_resubscribe_first'),
                      textAlign: TextAlign.center,
                      style: OmiType.subhead.copyWith(color: OmiColors.warning),
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                  ],
                  if (_purchaseError != null && !freeCheckout) ...[
                    Text(
                      _purchaseError!,
                      key: const ValueKey('plans_sheet_purchase_error'),
                      textAlign: TextAlign.center,
                      style: OmiType.subhead.copyWith(color: OmiColors.danger),
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                  ],

                  // Resubscribe for cancelled subscriptions. Always the current price.
                  if (isCancelled && plansLoaded)
                    OmiButton(
                      key: const ValueKey('plans_sheet_resubscribe_button'),
                      label: l10n.resubscribe,
                      expand: true,
                      isLoading: _isUpgrading,
                      onPressed: () {
                        HapticFeedback.mediumImpact();
                        return _resubscribeCurrent();
                      },
                    ),
                  const SizedBox(height: OmiSpacing.md),
                  if (isUnlimited || sub?.stripeSubscriptionId?.isNotEmpty == true) ...[
                    OmiButton.secondary(
                      label: l10n.managePaymentMethod,
                      icon: Icons.credit_card,
                      expand: true,
                      onPressed: _openPaymentPortal,
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                    if (isUnlimited && !isCancelled)
                      OmiButton.tertiary(
                        label: l10n.cancelSubscription,
                        expand: true,
                        onPressed: _handleCancelSubscription,
                      ),
                    const SizedBox(height: OmiSpacing.xs),
                  ],
                ],
              ),
            ),
          ],
        );

        return DecoratedBox(
          // Paints the sheet surface itself too, for hosts that present it without showOmiSheet.
          decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.sheetTop),
          child: SizedBox(
            height: MediaQuery.sizeOf(context).height * 0.85,
            child: pinCheckout
                ? LayoutBuilder(
                    // The sheet is shorter than this box when the keyboard is up. The footer takes at most 60% of
                    // the height, and all of it while typing a code, and scrolls inside: the field never moves
                    // to another parent, so it keeps its focus and its code.
                    builder: (context, constraints) => Column(
                      children: [
                        Expanded(child: list),
                        DecoratedBox(
                          key: const ValueKey('plans_sheet_checkout_footer'),
                          decoration:
                              BoxDecoration(border: Border(top: BorderSide(color: OmiColors.border, width: 0.5))),
                          child: ConstrainedBox(
                            constraints: BoxConstraints(
                              maxHeight: MediaQuery.viewInsetsOf(context).bottom > 0
                                  ? constraints.maxHeight
                                  : constraints.maxHeight * 0.6,
                            ),
                            child: SingleChildScrollView(
                              padding:
                                  const EdgeInsets.fromLTRB(OmiSpacing.xl, OmiSpacing.xs, OmiSpacing.xl, OmiSpacing.xs),
                              child: Column(mainAxisSize: MainAxisSize.min, children: freeCheckoutChildren),
                            ),
                          ),
                        ),
                      ],
                    ),
                  )
                : list,
          ),
        );
      },
    );
  }

  Future<void> _applySubscriptionCode() async {
    final provider = context.read<UsageProvider>();
    final code = _promoCodeController.text.trim();
    if (_isRedeemingCode ||
        _isUpgrading ||
        _codeRetryTimer != null ||
        code.isEmpty ||
        !provider.canRedeemSubscriptionCode) {
      return;
    }
    setState(() {
      _isRedeemingCode = true;
      _promoCodeError = null;
      _promoCodeApplied = false;
    });
    try {
      final result = await provider.redeemUserSubscriptionCode(code);
      if (!mounted) return;
      if (result is ApiSuccess<bool> && result.data) {
        setState(() {
          _promoCodeApplied = true;
          _promoCodeController.clear();
        });
      } else {
        final problem = result is ApiFailure<bool> ? result.problem : null;
        final status = problem?.statusCode;
        if (status == 429) {
          _codeRetryTimer = Timer(problem?.retryAfter ?? const Duration(hours: 1), () {
            if (mounted) setState(() => _codeRetryTimer = null);
          });
        }
        setState(() => _promoCodeError = l10n.subscriptionCodeResult(
              status == 400 || status == 422
                  ? 'refused'
                  : status == 409
                      ? 'conflict'
                      : status == 429
                          ? 'rateLimited'
                          : 'error',
            ));
      }
    } catch (_) {
      // No exception text: payment errors may contain codes or identifiers.
      if (mounted) setState(() => _promoCodeError = l10n.subscriptionCodeResult('error'));
    } finally {
      if (mounted) setState(() => _isRedeemingCode = false);
    }
  }

  Widget _buildPromoCodeField({bool enabled = true}) => PlanPromoCodeField(
        controller: _promoCodeController,
        error: _promoCodeError,
        canApply: context.read<UsageProvider>().canRedeemSubscriptionCode,
        busy: _isRedeemingCode,
        applyEnabled: !_isUpgrading && _codeRetryTimer == null,
        applied: _promoCodeApplied,
        initiallyExpanded: _showPromoField,
        enabled: enabled,
        onApply: _applySubscriptionCode,
        onChanged: () => setState(() {
          _promoCodeError = null;
          _promoCodeApplied = false;
        }),
      );

  AppLocalizations get l10n => context.l10n;

  /// Whether the selected tier and billing period is the price the user already pays (or has
  /// scheduled), so there is nothing to switch to.
  bool _selectedPriceIsCurrent(Map<String, dynamic>? availablePlans) {
    final plans = (availablePlans?['plans'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final interval = selectedPlan == 'yearly' ? 'year' : 'month';
    return plans.any(
      (plan) =>
          (selectedTierId == null || plan['plan_id'] == selectedTierId) &&
          plan['interval'] == interval &&
          plan['is_active'] == true,
    );
  }

  /// Groups available plans by plan_id and shows one card per tier.
  /// The selection was resolved in build ([_resolveSelection]) before this runs.
  Widget _buildTierPlanCards(List<Map<String, dynamic>> plans) {
    // Group plans by plan_id
    final Map<String, List<Map<String, dynamic>>> grouped = {};
    for (final plan in plans) {
      final planId = plan['plan_id'] as String? ?? '';
      grouped.putIfAbsent(planId, () => []).add(plan);
    }

    // If only 1 tier, fallback to old behavior (monthly/yearly cards)
    if (grouped.length <= 1) {
      return _buildLegacyPlanCards(plans: plans);
    }

    final sortedTierIds = _sortedTierIds(grouped.keys);
    final isYearly = selectedPlan == 'yearly';
    final subPlans = context.read<UsageProvider>().subscription?.availablePlans ?? [];

    return Column(
      children: [
        PlanBillingPeriodToggle(
          isYearly: isYearly,
          savePercent: bestAnnualDiscountPercent(grouped.values),
          onChanged: (yearly) => _select(() => selectedPlan = yearly ? 'yearly' : 'monthly'),
        ),
        const SizedBox(height: 18),
        ...sortedTierIds.map((tierId) {
          final tierPlans = grouped[tierId]!;
          final planForPeriod = tierPlans.firstWhereOrNull((p) => p['interval'] == (isYearly ? 'year' : 'month'));
          if (planForPeriod == null) return const SizedBox.shrink();

          // The tier's display name comes from the backend (subscription available_plans).
          final planDataWithName = Map<String, dynamic>.from(planForPeriod)
            ..['title'] = planTitleForTier(tierId, subPlans) ?? planForPeriod['title'] as String;

          return Padding(
            padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
            child: _buildDynamicPlanOption(
              isSelected: selectedTierId == tierId,
              planData: planDataWithName,
              saveTag: isYearly ? _monthsFreeLabel(annualMonthsFree(tierPlans)) : null,
              isPopular: planForPeriod['eyebrow'] == 'Most popular',
              featureSummary: planForPeriod['subtitle'] as String?,
              features: subPlans.firstWhereOrNull((sp) => sp.id == tierId)?.features ?? [],
              desktopAccess: _tierGrantsDesktop(tierId),
              onTap: () {
                HapticFeedback.lightImpact();
                _select(() => selectedTierId = tierId);
              },
            ),
          );
        }),
      ],
    );
  }

  /// Fallback for single-tier plan display (old monthly/yearly cards).
  Widget _buildLegacyPlanCards({required List<Map<String, dynamic>> plans}) {
    final tierId = plans.first['plan_id'];
    final desktopAccess = tierId is String ? _tierGrantsDesktop(tierId) : null;
    // A known tier shows its canonical name (e.g. Omi Pro), not a stale backend title.
    final tierName = tierId is String ? planTitleForTier(tierId, const []) : null;
    Map<String, dynamic> named(Map<String, dynamic> plan) => tierName == null
        ? plan
        : {...plan, 'title': '$tierName · ${plan['interval'] == 'year' ? l10n.billingYearly : l10n.billingMonthly}'};
    // A free reader sees only the periods the catalog prices; it cannot select one that has no price.
    final sub = context.read<UsageProvider>().subscription?.subscription;
    final free = !(sub?.plan.isPaid ?? false) && !(sub?.cancelAtPeriodEnd ?? false);
    final showYearly = !free || plans.any((plan) => plan['interval'] == 'year');
    final showMonthly = !free || plans.any((plan) => plan['interval'] == 'month');
    return Column(
      children: [
        if (showYearly)
          _buildDynamicPlanOption(
            isSelected: selectedPlan == 'yearly',
            planData: named(plans.firstWhere((plan) => plan['interval'] == 'year', orElse: () => plans.first)),
            saveTag: _monthsFreeLabel(annualMonthsFree(plans)),
            isPopular: true,
            desktopAccess: desktopAccess,
            onTap: () {
              HapticFeedback.lightImpact();
              _select(() => selectedPlan = 'yearly');
            },
          ),
        if (showYearly && showMonthly) const SizedBox(height: 18),
        if (showMonthly)
          _buildDynamicPlanOption(
            isSelected: selectedPlan == 'monthly',
            planData: named(plans.firstWhere((plan) => plan['interval'] == 'month', orElse: () => plans.first)),
            desktopAccess: desktopAccess,
            onTap: () {
              HapticFeedback.lightImpact();
              _select(() => selectedPlan = 'monthly');
            },
          ),
      ],
    );
  }

  Widget _buildDynamicPlanOption({
    required bool isSelected,
    required Map<String, dynamic> planData,
    String? saveTag,
    bool isPopular = false,
    String? featureSummary,
    List<String> features = const [],
    bool? desktopAccess,
    required VoidCallback onTap,
  }) {
    final interval = planData['interval'] as String;
    final isActive = planData['is_active'] as bool? ?? false;

    // An "Ends on [date]" badge only on the cancelled subscription's own price.
    final sub = context.read<UsageProvider>().subscription?.subscription;
    final isCancelled = sub?.cancelAtPeriodEnd ?? false;
    // The free sheet's footer gives the annual total and its feature list says Mac, mobile and web: its
    // cards skip both. Paid owners' cards keep them.
    final free = !(sub?.plan.isPaid ?? false) && !isCancelled;
    String? endsOnDate;
    if (isCancelled && sub?.currentPeriodEnd != null && sub?.currentPriceId == planData['id']) {
      endsOnDate = OmiDateFormat.of(context).date(DateTime.fromMillisecondsSinceEpoch(sub!.currentPeriodEnd! * 1000));
    }

    return PlanOptionCard(
      isSelected: isSelected,
      saveTag: saveTag,
      isPopular: isPopular,
      title: planData['title'] as String,
      subtitle: interval == 'year' && !free ? l10n.annualBillingSummary(12, planBillingTotal(planData)) : null,
      price: l10n.billingRecurringPrice(planBillingTotal(planData), interval),
      onTap: onTap,
      isActive: isActive && !isCancelled,
      endsOnDate: endsOnDate,
      featureSummary: featureSummary,
      features: features,
      desktopAccess: free && desktopAccess == true ? null : desktopAccess,
      wrapPrice: free,
    );
  }

  /// Whether a plan tier includes the desktop (macOS) app, per
  /// [PlanType.grantsDesktop]. Returns null for unknown tiers.
  bool? _tierGrantsDesktop(String tierId) {
    final plan = PlanType.fromWire(tierId);
    return plan.isUnknown ? null : plan.grantsDesktop;
  }

  String? _monthsFreeLabel(int? months) => months == null ? null : l10n.monthsFreeBadge(months);
}
