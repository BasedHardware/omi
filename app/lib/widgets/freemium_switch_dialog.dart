import 'dart:async';

import 'package:flutter/material.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/models/plan_storefront.dart';
import 'package:omi/backend/schema/gen/budget_choice_wire.g.dart';
import 'package:omi/backend/http/plan_storefront_api.dart';
import 'package:omi/backend/http/budget_choice_api.dart';
import 'package:omi/pages/settings/widgets/plans/contextual_plans.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart';
import 'package:omi/pages/home/widgets/plan_choice_row.dart';
import 'package:omi/pages/on_device/free_cap_sheet.dart';
import 'package:omi/pages/on_device/on_device_at_cap_sheet.dart';
import 'package:omi/pages/on_device/on_device_queue_banner.dart';
import 'package:omi/pages/on_device/on_device_settings_page.dart';
import 'package:omi/pages/on_device/on_device_setup_page.dart';
import 'package:omi/pages/paywall/code_check_page.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/free_tier_on_device_stt_flag.dart';
import 'package:omi/services/capture/freemium_threshold_tracker.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/experiments/free_tier_on_device_stt_gate.dart';
import 'package:omi/services/experiments/on_device_overflow_gate.dart';
import 'package:omi/services/freemium_transcription_service.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/other/temp.dart';

/// Prompt id of the plans sheet offered when the Plus meter runs low.
const String kFreemiumPlansPromptId = 'freemium-plans';

/// Handler for freemium transcription switching
/// Decides when to offer the plans sheet; the sheet itself goes through [PromptQueue].
class FreemiumSwitchHandler {
  FreemiumSwitchHandler({PromptQueue? queue}) : _queue = queue ?? PromptQueue.instance;

  final FreemiumTranscriptionService _freemiumService = FreemiumTranscriptionService();
  final PromptQueue _queue;
  bool _wasEligible = false;
  int? _lastPlusMeterPeriodEnd;

  FreemiumTranscriptionService get service => _freemiumService;

  /// Whether the Plus meter warning applies right now.
  bool _eligible(BuildContext context, CaptureProvider captureProvider) {
    if (!context.mounted) return false;
    final usage = context.read<UsageProvider>();
    if (!usage.showSubscriptionUI || usage.codePending) return false;
    final plan = usage.subscription?.subscription.plan;
    if (plan == PlanType.basic && OnDeviceTranscriptionController.instance.storefrontActive && usage.isOutOfCredits) {
      return true;
    }
    if (freeCapEligible(usage)) return true;
    return FreemiumThresholdTracker.shouldShowPlusMeterPaywall(
      reached: captureProvider.freemiumThresholdReached,
      requiresUserAction: captureProvider.freemiumRequiresUserAction,
      plan: plan,
    );
  }

  /// Call on every capture change. Offers the plans sheet once per session, only when the meter
  /// actually crosses the threshold (not on every capture notification), and never over a recording:
  /// the sheet is queued, and [PromptQueue] holds it until capture stops. Returns true when it was
  /// queued.
  bool checkAndShowPaywall(BuildContext context, CaptureProvider captureProvider) {
    final eligible = _eligible(context, captureProvider);
    final usage = context.read<UsageProvider>();
    final subscription = usage.subscription?.subscription;
    final isPlusMeterWarning = FreemiumThresholdTracker.shouldShowPlusMeterPaywall(
      reached: captureProvider.freemiumThresholdReached,
      requiresUserAction: captureProvider.freemiumRequiresUserAction,
      plan: subscription?.plan,
    );
    final periodEnd = isPlusMeterWarning ? subscription?.currentPeriodEnd : null;
    final periodChanged = periodEnd != null && periodEnd != _lastPlusMeterPeriodEnd;
    final crossed = eligible && (!_wasEligible || periodChanged);
    _wasEligible = eligible;
    if (isPlusMeterWarning) _lastPlusMeterPeriodEnd = periodEnd;
    if (!crossed || _freemiumService.dialogShownThisSession) return false;

    // Plus' explicit meter warning is a paid-plan prompt and must survive capture-session resets
    // and page rebuilds. Scope the latch to the billing period reported by the subscription.
    final prefs = SharedPreferencesUtil();
    final periodKey = periodEnd != null && prefs.uid.isNotEmpty ? 'plusMeterPromptPeriodEnd:${prefs.uid}' : null;
    if (periodKey != null && prefs.getString(periodKey) == periodEnd.toString()) return false;

    _freemiumService.markDialogShown();
    final queued = _queue.enqueue(
      kFreemiumPlansPromptId,
      PromptPriority.low,
      // Still relevant when it is finally shown (the plan may have changed meanwhile).
      canShowNow: () => _eligible(context, captureProvider),
      show: (promptContext) async {
        if (await _offerOnDevice(promptContext)) return;
        if (!promptContext.mounted) return;
        if (await _offerFreeCap(promptContext)) return;
        if (!promptContext.mounted) return;
        if (await PaywallRouter.openVariant(promptContext, source: 'freemium_switch')) return;
        if (!promptContext.mounted) return;
        return showPlansSheetPrompt(promptContext, source: 'freemium_switch');
      },
    );
    if (queued && periodKey != null) unawaited(prefs.saveString(periodKey, periodEnd.toString()));
    return queued;
  }

  /// A free plan at this month's cloud cap that hasn't chosen the phone yet gets [showFreeCapSheet].
  static bool freeCapEligible(UsageProvider usage) {
    final subscription = usage.subscription;
    if (!usage.showSubscriptionUI || subscription == null) return false;
    final plan = subscription.subscription.plan;
    // Spent minutes only: not a blocked plan, a transient lookup failure, or an older server.
    if (plan.isPaid || plan.isUnknown || !SttModeResolver.wantsOnDevice(subscription.transcriptionAllowance)) {
      return false;
    }
    // Killed: the sheet's phone option is gone, so the ordinary plans offers stay in charge.
    if (!FreeTierOnDeviceSttFlag.isEnabled() || FreeTierOnDeviceSttGate.lastKnownKilled) return false;
    // A Custom STT the reader set up answers the sheet's question. The phone choice made automatically
    // at the cap does not: the sheet still offers Omi Pro, once a month.
    return !SharedPreferencesUtil().customSttConfig.isEnabled ||
        PhoneTranscriptionChoice.isPinned(SharedPreferencesUtil());
  }

  /// The free plan's at-cap sheet: Omi Pro first, this phone second. Returns true when it handled the
  /// prompt (including deciding to show nothing), false to fall through to the plans sheet.
  Future<bool> _offerFreeCap(BuildContext context) async {
    final usage = context.read<UsageProvider>();
    if (!freeCapEligible(usage)) return false;
    // Killed since the last read: fall through to the ordinary plans offer.
    if (await FreeTierOnDeviceSttFlag.killed()) return false;
    // Once a month per account: the cap sheet replaces the locked-row paywall, so it must not nag.
    final prefs = SharedPreferencesUtil();
    final now = DateTime.now().toUtc();
    final monthKey = 'freeCapSheetShown:${prefs.uid}';
    final month = '${now.year}-${now.month}';
    if (prefs.getString(monthKey) == month) return true;
    if (!context.mounted) return true;
    // Marked only now, with the sheet about to open in this frame: nothing above can burn the month.
    unawaited(prefs.saveString(monthKey, month));
    await _showFreeCapSheet(context, usage, source: 'free_cap');
    return true;
  }

  static NavigatorState? _activeUpgradeNavigator;
  static bool _openingUpgradeFlow = false;

  /// Runs [action] only while no cap or held-audio upgrade prompt is already opening or visible on
  /// the active navigator, preventing adjacent Home rows (`PlanChoiceRow` / `HomeLockedRowView` /
  /// multi-day rows) from stacking sheets or paywalls across async flag, router, or portal awaits.
  static Future<T?> runGuardedUpgradeFlow<T>(BuildContext context, Future<T?> Function() action) async {
    final active = _activeUpgradeNavigator;
    if (_openingUpgradeFlow && (active == null || active.mounted)) return null;
    final nav = Navigator.maybeOf(context);
    _openingUpgradeFlow = true;
    _activeUpgradeNavigator = nav;
    try {
      return await action();
    } finally {
      if (identical(_activeUpgradeNavigator, nav)) {
        _openingUpgradeFlow = false;
        _activeUpgradeNavigator = null;
      }
    }
  }

  /// The free-cap sheet and what its choice opens, for the at-cap prompt and a held recording's Upgrade.
  static Future<void> _showFreeCapSheet(BuildContext context, UsageProvider usage, {required String source}) =>
      runGuardedUpgradeFlow(context, () => _showFreeCapSheetUnlocked(context, usage, source: source));

  static Future<void> _showFreeCapSheetUnlocked(
    BuildContext context,
    UsageProvider usage, {
    required String source,
  }) async {
    PaywallPacing.markShown();
    PlatformManager.instance.analytics
        .paywallOpened(source, currentPlan: usage.subscription?.subscription.plan.wireName ?? 'unknown');
    // The offer under Upgrade comes from the same prices the paywall it opens reads.
    loadFreeCapPrices(usage);
    final choice = await showFreeCapSheet(context, subscription: usage.subscription, usage: usage);
    const TypedEvents().emit(FreeCapSheetChoice(
      choice: switch (choice) {
        FreeCapChoice.upgrade => FreeCapSheetChoiceChoice.upgrade,
        FreeCapChoice.transcribeOnPhone => FreeCapSheetChoiceChoice.transcribeOnPhone,
        null => FreeCapSheetChoiceChoice.dismissed,
      },
    ));
    if (!context.mounted || choice == null) return;
    switch (choice) {
      case FreeCapChoice.upgrade:
        // A declined first charge is fixed with the card, not with a second purchase.
        final declined = usage.subscription?.paymentIssue;
        if (declined != null && declined.isTrialChargeDeclined) {
          await openPaymentIssuePortal(context, trialChargeDeclined: 1);
          return;
        }
        // The sheet already counted this open; the plans it hands off to don't count it again.
        if (await PaywallRouter.openVariant(context, source: source, trackOpen: false)) return;
        if (!context.mounted) return;
        await showPlansSheetPrompt(context, source: source, trackOpen: false);
      case FreeCapChoice.transcribeOnPhone:
        await routeToPage(context, const TranscriptionSettingsPage(choosePhone: true));
        // The reader's own choice answers Home's plan-choice row for good.
        if (PhoneTranscriptionChoice.isPinned(SharedPreferencesUtil())) await PlanChoice.markMade();
    }
  }

  /// Home's plan-choice row: the free-cap sheet (Omi Pro first, this phone second) whenever the phone
  /// option exists, also while a credit still pays for the cloud. Otherwise the paywall.
  static Future<void> openPlanChoice(BuildContext context, {required String source}) => runGuardedUpgradeFlow(
        context,
        () async {
          final usage = context.read<UsageProvider>();
          if (!usage.showSubscriptionUI) return;
          if (FreeTierOnDeviceSttFlag.isEnabled() && !await FreeTierOnDeviceSttFlag.killed()) {
            if (context.mounted) await _showFreeCapSheetUnlocked(context, usage, source: source);
            return;
          }
          if (!context.mounted) return;
          if (await PaywallRouter.openVariant(context, source: source)) return;
          if (!context.mounted) return;
          await showPlansSheetPrompt(context, source: source);
        },
      );

  /// Upgrade on a recording held by the free plan's monthly allowance. The reader asked, so no
  /// pacing or once-a-month gate: the free-cap sheet where it applies (Omi Pro first, this phone
  /// second), else the paywall the router picks, else the plans sheet.
  static Future<void> openHeldRecordingUpgrade(BuildContext context, {required String source}) => runGuardedUpgradeFlow(
        context,
        () async {
          final usage = context.read<UsageProvider>();
          if (!usage.showSubscriptionUI) return;
          if ((freeCapEligible(usage) || PlanChoice.of(usage) != null) && !await FreeTierOnDeviceSttFlag.killed()) {
            if (context.mounted) await _showFreeCapSheetUnlocked(context, usage, source: source);
            return;
          }
          if (!context.mounted) return;
          if (await PaywallRouter.openVariant(context, source: source)) return;
          if (!context.mounted) return;
          await showPlansSheetPrompt(context, source: source);
        },
      );

  /// With the on-device flag on and this month's usage limit reached, offers transcribing on this phone before
  /// the plans sheet. Returns true when it handled the prompt.
  Future<bool> _offerOnDevice(BuildContext context) async {
    if (!context.read<UsageProvider>().isOutOfCredits || !await OnDeviceOverflowGate.read()) return false;
    if (!context.mounted) return false;
    final controller = OnDeviceTranscriptionController.instance;
    await controller.ensureLoaded();
    if (!context.mounted) return false;
    final storefront = await PlanStorefrontApi()
        .load(source: 'on_device_at_cap', trigger: 'usage_budget', locale: context.l10n.localeName);
    if (!context.mounted) return true;
    final data = storefront is ApiSuccess<PlanStorefront> ? storefront.data : null;
    final copy = data?.atCap;
    final api = BudgetChoiceApi();
    final record = copy == null ? null : await api.load();
    if (!context.mounted) return true;
    if (copy != null && record is! ApiSuccess<GeneratedBudgetChoiceResponse>) {
      return true;
    } // Hold, retry later; no local entitlement guess.
    if (record is ApiSuccess<GeneratedBudgetChoiceResponse> && !record.data.ask) {
      if (record.data.state == 'on_device') {
        await controller.updateSettings(controller.settings.copyWith(enabled: true));
      }
      return true;
    }
    var dontAskAgain = false;
    var current = record;
    OnDeviceAtCapChoice? choice;
    for (var ask = 0; ask < 2; ask++) {
      dontAskAgain = false;
      choice = await showOnDeviceAtCapSheet(context,
          liveHoursReturnOn: onDeviceUsageResetsOn(DateTime.now()),
          copy: copy,
          subscription: context.read<UsageProvider>().subscription,
          onDontAskAgain: (value) => dontAskAgain = value);
      if (!context.mounted || choice == null) return true;
      if (copy == null || current is! ApiSuccess<GeneratedBudgetChoiceResponse>) break;
      final saved = await api.save(
          current.data.period, choice == OnDeviceAtCapChoice.upgrade ? 'upgrade' : 'on_device', dontAskAgain);
      if (!context.mounted) return true;
      if (saved is ApiSuccess) break;
      if (!budgetPeriodChanged(saved) || ask == 1) return true;
      final reloaded = await api.load();
      if (!context.mounted || reloaded is! ApiSuccess<GeneratedBudgetChoiceResponse>) return true;
      current = reloaded;
      if (!reloaded.data.ask) {
        if (reloaded.data.state == 'on_device') {
          await controller.updateSettings(controller.settings.copyWith(enabled: true));
        }
        return true;
      }
    }
    if (choice == null) return true;
    switch (choice) {
      case OnDeviceAtCapChoice.transcribeOnPhone:
        await controller.updateSettings(controller.settings.copyWith(enabled: true));
        if (ServiceManager.isInitialized) {
          final phoneSync = ServiceManager.instance().wal.getSyncs().phone;
          if (phoneSync is LocalWalSyncImpl) {
            final reclaimed = await phoneSync.reclaimAllowanceHeldForOnDevice();
            if (reclaimed > 0) unawaited(controller.runPending?.call(false));
          }
        }
        if (context.mounted && !controller.model.status.isInstalled) {
          await openOnDeviceSetup(context);
        }
      case OnDeviceAtCapChoice.upgrade:
        if (copy != null) {
          await openContextualPlans(context, source: 'on_device_at_cap', trigger: 'usage_budget', storefront: data);
        } else {
          openOnDeviceUpgrade(context);
        }
    }
    return true;
  }

  /// Legacy method name for backward compatibility
  bool checkAndShowDialog(BuildContext context, CaptureProvider captureProvider) {
    return checkAndShowPaywall(context, captureProvider);
  }

  /// Clean up resources
  void dispose() {
    _freemiumService.onAutoSwitch = null;
    _queue.remove(kFreemiumPlansPromptId);
  }

  /// Reset for new session (call when recording starts)
  void resetSession() {
    _freemiumService.resetDialogShownFlag();
    _freemiumService.reset();
  }

  /// Reset just the dialog shown flag
  void resetDialogFlag() {
    _freemiumService.resetDialogShownFlag();
  }
}

/// The shipped plans sheet for an opener outside Settings, once [PaywallRouter] has declined (the
/// control arm, or a reader the trial page can't serve). Emits `Paywall Opened` with [source].
Future<void> showPlansSheetPrompt(BuildContext context, {required String source, bool trackOpen = true}) async {
  final usage = context.read<UsageProvider>();
  if (usage.codePending && (await CodeCheckPage.holdsOffer(context) || !context.mounted)) return;
  final plan = usage.subscription?.subscription.plan.wireName ?? 'unknown';
  if (trackOpen) PlatformManager.instance.analytics.paywallOpened(source, currentPlan: plan);
  final title = await plansSheetTitle(context);
  if (!context.mounted) return;
  return showOmiSheet<void>(
    context: context,
    title: title,
    padding: EdgeInsets.zero,
    builder: (_) => _PlansSheetWrapper(source: source),
  );
}

/// Wrapper widget to create animation controllers for PlansSheet
class _PlansSheetWrapper extends StatefulWidget {
  const _PlansSheetWrapper({required this.source});

  final String source;

  @override
  State<_PlansSheetWrapper> createState() => _PlansSheetWrapperState();
}

class _PlansSheetWrapperState extends State<_PlansSheetWrapper> with TickerProviderStateMixin {
  late AnimationController _waveController;
  late AnimationController _arrowController;
  late Animation<double> _arrowAnimation;

  @override
  void initState() {
    super.initState();
    _waveController = AnimationController(duration: const Duration(milliseconds: 18000), vsync: this)..repeat();

    _arrowController = AnimationController(duration: const Duration(milliseconds: 800), vsync: this)
      ..repeat(reverse: true);

    _arrowAnimation = Tween<double>(
      begin: 0,
      end: 3,
    ).animate(CurvedAnimation(parent: _arrowController, curve: Curves.easeInOut));
  }

  @override
  void dispose() {
    _waveController.dispose();
    _arrowController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return PlansSheet(
      waveController: _waveController,
      notesController: _waveController,
      arrowController: _arrowController,
      arrowAnimation: _arrowAnimation,
      analyticsSource: widget.source,
    );
  }
}
