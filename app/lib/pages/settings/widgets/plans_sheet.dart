import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:collection/collection.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart' show PaymentIssueRow;
import 'package:omi/pages/paywall/code_check_page.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/plan_storefront.dart';
import 'package:omi/backend/http/api/payment.dart' show PrepaidCodeRedemption, paymentRefusalMessage, useGooglePlayCode;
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
import 'package:omi/providers/auth_provider.dart';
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
import 'package:omi/utils/analytics/registry/events.g.dart';

/// What a successful plan change did, from the server's answer: a schedule waits for the end of the
/// period, a free trial keeps its end date, and anything else is charged and active now.
String planChangeMessage(AppLocalizations l10n, Map<String, dynamic> result, String? newInterval) {
  if (result['schedule_id'] != null) {
    return newInterval == 'month' ? l10n.planChangeScheduledMonthlyMessage : l10n.planUpgradeScheduledMessage;
  }
  return (result['days_remaining'] as num? ?? 0) > 0 ? l10n.planChangedAfterTrialMessage : l10n.planChangedNowMessage;
}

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
  ({int generation, PrepaidCodeRedemption receipt})? _storefrontPrepaidReceipt;
  bool _promoCodeApplied = false;
  // A discount code typed into "Have a code?" lands here, in today's promo field, for checkout.
  bool _showPromoField = false;
  Timer? _codeRetryTimer;
  bool _selectionTouched = false;
  bool _seededCurrentPrice = false;
  (UsageProvider, int)? _selectionSession;
  String? _renewalConfirmation;
  String? _purchaseError;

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
    final provider = context.read<UsageProvider>();
    if (_isUpgrading || _isRedeemingCode || _acceptedPrepaidCode(provider) != null || !provider.showSubscriptionUI) {
      return;
    }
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

  PrepaidCodeRedemption? _acceptedPrepaidCode(UsageProvider provider) {
    final receipt = _storefrontPrepaidReceipt;
    return receipt?.generation == provider.accountSessionGeneration ? receipt?.receipt : null;
  }

  Future<ApiResult<PrepaidCodeRedemption>> _redeemStorefrontCode(String code, PrepaidCodeRedeem redeem) async {
    final provider = context.read<UsageProvider>();
    if (_isUpgrading || _isRedeemingCode || _acceptedPrepaidCode(provider) != null || !provider.canRedeemPrepaidCode) {
      return const ApiFailure(ApiProblem(ApiProblemKind.rejected, detail: 'not_eligible'));
    }
    final generation = provider.accountSessionGeneration;
    setState(() => _isRedeemingCode = true);
    try {
      final result = await redeem(code);
      if (generation != provider.accountSessionGeneration) {
        return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
      }
      if (mounted && result is ApiSuccess<PrepaidCodeRedemption>) {
        _storefrontPrepaidReceipt = (generation: generation, receipt: result.data);
      }
      return result;
    } finally {
      if (mounted) setState(() => _isRedeemingCode = false);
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
    // A cancel or an accepted offer makes the Resubscribe message's date wrong.
    if (mounted && _renewalConfirmation != null) setState(() => _renewalConfirmation = null);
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
  }) async {
    if (_isRedeemingCode) return;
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

    if (selectedPlanData == null) {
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
    // A code sent earlier may be about to bring the plan this would pay for.
    if (provider.codePending && (await CodeCheckPage.holdsOffer(context) || !mounted)) return;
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

    if (currentSub.plan.isPaid &&
        currentSub.hasRecurringStripeSubscription &&
        !resubscribing &&
        !confirmedByStorefront) {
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
      // Granted non-Stripe plans (null id or one-time `pi_...` org grants) also
      // start a fresh customer-initiated checkout rather than calling upgrade.
      final resubscribe = storefrontDecision == StorefrontCheckoutDecision.resubscribe;
      if (currentSub.plan.isPaid &&
          currentSub.hasRecurringStripeSubscription &&
          currentSub.status == SubscriptionStatus.active &&
          !currentSub.cancelAtPeriodEnd &&
          !resubscribe) {
        result = await provider.upgradeUserSubscription(
          priceId: priceId,
          promotionCode: promoCode.isNotEmpty ? promoCode : null,
        );
        if (result?['code'] == 'monthly_only') {
          if (mounted) _surfacePurchaseError(l10n.monthlyProCodeOnly);
          return;
        }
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
          if (mounted) OmiFeedback.confirm(context, planChangeMessage(l10n, result, billingInterval));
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
        final account = provider.accountSession;
        if (currentSub.plan == PlanType.basic && provider.subscription?.paymentIssue != null) return;
        final sessionData = await provider.createUserCheckoutSession(
          priceId: priceId,
          promotionCode: promoCode.isNotEmpty ? promoCode : null,
          currency: selectedOffer?['currency'] as String?,
        );
        if (!mounted || provider.accountSession != account) return;
        if (sessionData != null && sessionData['error'] == true) {
          if (currentSub.plan == PlanType.basic && PaywallCheckout.shouldRecheckPlan(sessionData)) {
            final paid = await PaywallCheckout.refreshPaidPlan(provider);
            if (!mounted || provider.accountSession != account) return;
            if (paid) {
              _closeOffer(plansRoute);
              return;
            }
            if (provider.subscription?.paymentIssue != null && !provider.subscriptionStale) return;
          }
          checkoutEnded = true;
          _surfacePurchaseError(PaywallCheckout.refusalText(sessionData, l10n));
          // The server now sells this client through Google Play: read the plan again so the sheet shows Play.
          if (sessionData['code'] == useGooglePlayCode) await provider.fetchSubscription(fresh: true);
        } else if (sessionData != null) {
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
          } else if (sessionData.containsKey('url') && sessionData['url'] != null && !provider.buysThroughPlay) {
            final checkoutResult = await routeToPage(
                context,
                PaymentWebViewPage(
                  checkoutUrl: sessionData['url']!,
                  onPresented: () => PlatformManager.instance.analytics.checkoutOpened(
                    plan: targetPlan,
                    billingInterval: billingInterval,
                    source: widget.analyticsSource,
                    provider: CheckoutOpenedProvider.stripe,
                  ),
                ),
                fullWindow: true);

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
              style: secondary,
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

  void _keepCurrentPriceSelected(UsageProvider provider, List<Map<String, dynamic>> plans) {
    if (_selectionTouched) return;

    final sub = provider.subscription?.subscription;
    // Revalidate the automatic selection against the current catalog until the reader taps a card.
    if (_seededCurrentPrice) {
      selectedPlan = 'yearly';
      selectedTierId = null;
      _seededCurrentPrice = false;
    }
    final priceId = sub?.currentPriceId;
    if (sub == null || priceId == null || priceId.isEmpty) return;

    if (sub.cancelAtPeriodEnd) {
      final current = plans.firstWhereOrNull((plan) => plan['id'] == priceId);
      if (current == null) return;
      selectedTierId = current['plan_id'] as String?;
      selectedPlan = current['interval'] == 'year' ? 'yearly' : 'monthly';
      return;
    }
    if (!sub.plan.isPaid ||
        sub.status != SubscriptionStatus.active ||
        sub.stripeSubscriptionId?.isNotEmpty != true ||
        provider.subscriptionStale) {
      return;
    }
    final current = plans.where((plan) => plan['id'] == priceId).singleOrNull;
    if (current == null || current['is_active'] != true) return;
    final interval = current['interval'];
    final tierId = current['plan_id'] as String?;
    if ((interval != 'month' && interval != 'year') ||
        (tierId != null && PlanType.fromWire(tierId) != sub.plan) ||
        !identical(planForCheckout(plans, interval: interval as String, selectedTierId: tierId), current)) {
      return;
    }
    selectedTierId = tierId;
    selectedPlan = interval == 'year' ? 'yearly' : 'monthly';
    _seededCurrentPrice = true;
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
          fullWindow: true,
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
    if (plans.isNotEmpty) {
      _keepCurrentPriceSelected(usageProvider, plans);
      return _buildTierPlanCards(plans);
    }
    return OmiErrorState(
      title: context.l10n.unableToLoadPlans,
      message: context.l10n.checkConnectionTryAgain,
      onRetry: _loadAvailablePlans,
    );
  }

  /// The main action: Upgrade, Continue or Resubscribe.
  Widget _primaryAction({Key? key, required String label}) {
    return OmiButton(
      key: key,
      label: label,
      expand: true,
      isLoading: _isUpgrading,
      onPressed: () {
        HapticFeedback.mediumImpact();
        return _handleUpgradeWithSelectedPlan();
      },
    );
  }

  Widget _purchaseLegalLinks(BuildContext context) {
    final l10n = context.l10n;
    final style = OmiType.caption.copyWith(
      color: OmiColors.textPrimary,
      decoration: TextDecoration.underline,
      decorationColor: OmiColors.textPrimary,
    );
    Widget link(String key, String label, void Function(AuthenticationProvider) open) => Semantics(
          link: true,
          child: InkWell(
            key: ValueKey(key),
            onTap: () => open(context.read<AuthenticationProvider>()),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xs),
                child: Center(widthFactor: 1, child: Text(label, textAlign: TextAlign.center, style: style)),
              ),
            ),
          ),
        );

    return Wrap(
      alignment: WrapAlignment.center,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: OmiSpacing.xs,
      children: [
        link('plans_sheet_terms', l10n.termsOfUse, (auth) => auth.openTermsOfService()),
        link('plans_sheet_privacy', l10n.privacyPolicy, (auth) => auth.openPrivacyPolicy()),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<UsageProvider>(
      builder: (context, provider, child) {
        final session = (provider, provider.accountSession);
        if (_selectionSession != session) {
          _selectionSession = session;
          _selectionTouched = false;
          _seededCurrentPrice = false;
          selectedPlan = 'yearly';
          selectedTierId = null;
        }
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
          return PlayPlansContent.plansSheet(analyticsSource: widget.analyticsSource);
        }
        final current = provider.subscription?.subscription;
        final acceptedPrepaidCode = _acceptedPrepaidCode(provider);
        // A declined renewal projects as Basic. Resolve its invoice instead of selling another plan.
        if (!provider.buysThroughPlay &&
            current?.plan == PlanType.basic &&
            provider.subscription?.paymentIssue != null) {
          return const Padding(
            padding: EdgeInsets.all(OmiSpacing.md),
            child: PaymentIssueRow(invoiceOnly: true),
          );
        }
        if (provider.buysThroughPlay && current != null && current.plan.isPaid && current.prepaid != true) {
          return _stripePlanOnPlayBuild(provider, current);
        }

        // Play buyers are handled above. An active prepaid plan uses the end-date view below.
        if (_storefrontEnabled &&
            !provider.buysThroughPlay &&
            current?.prepaid != true &&
            acceptedPrepaidCode == null) {
          return StorefrontPlansContent(
            storefront: _storefront,
            loading: _storefrontLoading,
            failed: _storefrontFailed,
            busy: _isUpgrading || _isRedeemingCode,
            livePlan: current?.plan,
            cancelScheduled: current?.cancelAtPeriodEnd ?? false,
            prepaidCodeEntry: provider.canRedeemPrepaidCode && !_isUpgrading && !_isRedeemingCode
                ? PrepaidCodeEntry(redeem: _redeemStorefrontCode, prepaidOnly: true)
                : null,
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
        final plans = (provider.availablePlans?['plans'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
        final plansLoaded = !provider.isLoadingPlans && plans.isNotEmpty;
        final isOnAnnualPlan = _getCurrentPlanDetails()?['interval'] == 'year';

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

        final isPrepaid = isPaidPlan && sub?.prepaid == true;
        if (isPrepaid || acceptedPrepaidCode != null) {
          final planName =
              isPrepaid ? currentPlanDisplayName(context, provider.subscription) : acceptedPrepaidCode!.plan;
          final endDate = isPrepaid ? renewalDate : OmiDateFormat.of(context).date(acceptedPrepaidCode!.endsAt);
          return DecoratedBox(
            key: const ValueKey('plans_sheet_prepaid'),
            decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.sheetTop),
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(OmiSpacing.xl),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Semantics(
                    header: true,
                    child: Text(planName, style: OmiType.title3, textAlign: TextAlign.center),
                  ),
                  const SizedBox(height: OmiSpacing.xs),
                  Text(
                    l10n.yourPlanEndsOn(planName, endDate),
                    key: const ValueKey('plans_sheet_prepaid_ends'),
                    textAlign: TextAlign.center,
                    style: secondary,
                  ),
                ],
              ),
            ),
          );
        }

        return DecoratedBox(
          // Paints the sheet surface itself too, for hosts that present it without showOmiSheet.
          decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.sheetTop),
          child: SizedBox(
            height: MediaQuery.sizeOf(context).height * 0.85,
            child: ListView(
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
                            color: _renewalConfirmation == null ? OmiColors.textSecondary : OmiColors.success,
                          ),
                        ),
                        if (_renewalConfirmation == null && knownFutureEnd) ...[
                          const SizedBox(height: OmiSpacing.xxs),
                          Text(
                            l10n.resubscribeNowNoChargeUntil(renewalDate),
                            key: const ValueKey('plans_sheet_cancel_reassurance'),
                            textAlign: TextAlign.center,
                            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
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
                        if (sub?.hasRecurringStripeSubscription == true) ...[
                          const SizedBox(height: OmiSpacing.xs),
                          Text(
                            hasScheduledUpgrade ? l10n.annualPlanStartsAutomatically : l10n.planRenewsOn(renewalDate),
                            textAlign: TextAlign.center,
                            style: secondary,
                          ),
                          if (!hasScheduledUpgrade) const YearlySwitchPlansRow(),
                        ] else if (knownFutureEnd) ...[
                          const SizedBox(height: OmiSpacing.xs),
                          Text(
                            l10n.yourPlanEndsOn(currentPlanDisplayName(context, provider.subscription), renewalDate),
                            textAlign: TextAlign.center,
                            style: secondary,
                          ),
                        ],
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

                      if (isUnlimited && !isCancelled && hasScheduledUpgrade)
                        PlanStatusCard(
                          icon: Icons.schedule,
                          title: l10n.upgradeScheduled,
                          message: l10n.annualPlanStartsAutomatically,
                        )
                      else if (isUnlimited && !isCancelled && isOnAnnualPlan)
                        PlanStatusCard(
                          icon: Icons.check_circle_outline,
                          iconColor: OmiColors.success,
                          title: l10n.youreOnAnnualPlan,
                          message: l10n.alreadyBestValuePlan,
                        )
                      else
                        _plansOrPlaceholder(provider, plans),

                      const SizedBox(height: OmiSpacing.xl),
                      // One code entry: "Have a code?" redeems a prepaid code; a discount code goes to today's
                      // promo field for checkout.
                      if (provider.canRedeemPrepaidCode && !_showPromoField)
                        PrepaidCodeEntry(
                          onDiscountCode: (code) => setState(() {
                            _promoCodeController.text = code;
                            _promoCodeError = null;
                            _showPromoField = true;
                          }),
                        )
                      else
                        _buildPromoCodeField(),
                      const SizedBox(height: OmiSpacing.md),

                      // Continue/Upgrade — hidden for same-tier annual (nothing to change) and for
                      // desktop-plan → mobile-tier switches.
                      if (shouldShowPlanContinueButton(
                        isOnAnnualPlan: isOnAnnualPlan,
                        hasScheduledUpgrade: hasScheduledUpgrade,
                        isCancelled: isCancelled,
                        plansLoaded: plansLoaded,
                        selectedPriceId: planForCheckout(
                          plans,
                          interval: selectedPlan == 'yearly' ? 'year' : 'month',
                          selectedTierId: selectedTierId,
                        )?['id'] as String?,
                        selectedTierId: selectedTierId,
                        currentTierId: sub?.plan.wireName,
                        currentGrantsDesktop: sub?.plan.grantsDesktop ?? false,
                        selectedPriceIsCurrent: _selectedPriceIsCurrent(provider.availablePlans),
                      )) ...[
                        // For basic users, show "Upgrade". For paid users upgrading, show "Continue".
                        _primaryAction(
                          key: const ValueKey('plans_sheet_upgrade_button'),
                          label: isUnlimited ? l10n.continueText : l10n.upgrade,
                        ),
                        if (!isUnlimited) _purchaseLegalLinks(context),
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
                          style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                        ),
                        const SizedBox(height: OmiSpacing.sm),
                      ],
                      if (_purchaseError != null) ...[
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
                      if (sub?.hasRecurringStripeSubscription == true) ...[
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
            ),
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
        final message = switch (status) {
          400 when problem?.detail == 'monthly_only' => l10n.monthlyProCodeOnly,
          400 || 422 => l10n.subscriptionCodeResult('refused'),
          409 => l10n.subscriptionCodeResult('conflict'),
          429 => l10n.subscriptionCodeResult('rateLimited'),
          _ => l10n.subscriptionCodeResult('error'),
        };
        setState(() => _promoCodeError = message);
      }
    } catch (_) {
      // No exception text: payment errors may contain codes or identifiers.
      if (mounted) setState(() => _promoCodeError = l10n.subscriptionCodeResult('error'));
    } finally {
      if (mounted) setState(() => _isRedeemingCode = false);
    }
  }

  Widget _buildPromoCodeField() => PlanPromoCodeField(
        controller: _promoCodeController,
        error: _promoCodeError,
        canApply: context.read<UsageProvider>().canRedeemSubscriptionCode,
        busy: _isRedeemingCode,
        applyEnabled: !_isUpgrading && _codeRetryTimer == null,
        applied: _promoCodeApplied,
        initiallyExpanded: _showPromoField,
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

    // Tier ordering
    // Omi Pro is the only plan sold; retired tiers appear only for their own subscribers.
    const tierOrder = ['unlimited_v2', 'plus', 'unlimited', 'operator', 'architect'];
    final sortedTierIds = grouped.keys.toList()
      ..sort((a, b) {
        final ai = tierOrder.indexOf(a);
        final bi = tierOrder.indexOf(b);
        return (ai == -1 ? 999 : ai).compareTo(bi == -1 ? 999 : bi);
      });

    final isYearly = selectedPlan == 'yearly';
    final interval = isYearly ? 'year' : 'month';

    // A tier with no price for this billing period renders no card, so it cannot stay selected.
    // Select the current plan's tier, or the first tier, among those shown for this period.
    final visibleTierIds = sortedTierIds.where((tid) => grouped[tid]!.any((p) => p['interval'] == interval)).toList();
    if (visibleTierIds.isNotEmpty && !visibleTierIds.contains(selectedTierId)) {
      final activeTier = visibleTierIds.firstWhereOrNull((tid) => grouped[tid]!.any((p) => p['is_active'] == true));
      selectedTierId = activeTier ?? visibleTierIds.first;
    }
    final subPlans = context.read<UsageProvider>().subscription?.availablePlans ?? [];

    return Column(
      children: [
        PlanBillingPeriodToggle(
          isYearly: isYearly,
          savePercent: bestAnnualDiscountPercent(grouped.values),
          onChanged: (yearly) {
            _selectionTouched = true;
            setState(() => selectedPlan = yearly ? 'yearly' : 'monthly');
          },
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
                _selectionTouched = true;
                setState(() => selectedTierId = tierId);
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
    return Column(
      children: [
        _buildDynamicPlanOption(
          isSelected: selectedPlan == 'yearly',
          planData: named(plans.firstWhere((plan) => plan['interval'] == 'year', orElse: () => plans.first)),
          saveTag: _monthsFreeLabel(annualMonthsFree(plans)),
          isPopular: true,
          desktopAccess: desktopAccess,
          onTap: () {
            HapticFeedback.lightImpact();
            _selectionTouched = true;
            setState(() => selectedPlan = 'yearly');
          },
        ),
        const SizedBox(height: 18),
        _buildDynamicPlanOption(
          isSelected: selectedPlan == 'monthly',
          planData: named(plans.firstWhere((plan) => plan['interval'] == 'month', orElse: () => plans.first)),
          desktopAccess: desktopAccess,
          onTap: () {
            HapticFeedback.lightImpact();
            _selectionTouched = true;
            setState(() => selectedPlan = 'monthly');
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
    String? endsOnDate;
    if (isCancelled && sub?.currentPeriodEnd != null && sub?.currentPriceId == planData['id']) {
      endsOnDate = OmiDateFormat.of(context).date(DateTime.fromMillisecondsSinceEpoch(sub!.currentPeriodEnd! * 1000));
    }

    return PlanOptionCard(
      isSelected: isSelected,
      saveTag: saveTag,
      isPopular: isPopular,
      title: planData['title'] as String,
      subtitle: interval == 'year' ? l10n.annualBillingSummary(12, planBillingTotal(planData)) : null,
      price: l10n.billingRecurringPrice(planBillingTotal(planData), interval),
      onTap: onTap,
      isActive: isActive && !isCancelled,
      endsOnDate: endsOnDate,
      featureSummary: featureSummary,
      features: features,
      desktopAccess: desktopAccess,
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
