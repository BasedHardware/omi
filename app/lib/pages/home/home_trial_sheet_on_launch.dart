import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/prompts/prompt_queue.dart';
import 'package:omi/utils/first_run_launch.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The one-time trial for readers who declined the onboarding offers on a previous launch.
/// Keep it pending until the app is resumed and Home can present it without covering another route.
class HomeTrialSheetOnLaunch extends StatefulWidget {
  const HomeTrialSheetOnLaunch({super.key, required this.child});

  final Widget child;

  @override
  State<HomeTrialSheetOnLaunch> createState() => _HomeTrialSheetOnLaunchState();
}

class _HomeTrialSheetOnLaunchState extends State<HomeTrialSheetOnLaunch> with WidgetsBindingObserver {
  static const _source = 'home_next_launch';
  Timer? _delay;
  bool _consumed = false;

  @override
  void initState() {
    super.initState();
    // Never in the launch that ran onboarding. Give Home time to settle on the next one.
    if (FirstRunLaunch.deferred || !SharedPreferencesUtil().homeTrialSheetPending) return;
    WidgetsBinding.instance.addObserver(this);
    _delay = Timer(const Duration(milliseconds: 1500), _enqueue);
  }

  @override
  void dispose() {
    _delay?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    if (_delay != null) PromptQueue.instance.remove(_source);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && _delay?.isActive == false) _enqueue();
  }

  bool get _homeVisible =>
      mounted &&
      WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
      ModalRoute.of(context)?.isCurrent == true &&
      context.read<HomeProvider>().selectedIndex == HomeProvider.homeTab;

  void _enqueue() {
    if (_consumed || !_homeVisible || !SharedPreferencesUtil().homeTrialSheetPending) return;
    // The queue deduplicates resumes while the subscription or placement is still being checked.
    PromptQueue.instance.enqueue(_source, PromptPriority.low, canShowNow: () => _homeVisible, show: (_) => _show());
    PromptQueue.instance.pump();
  }

  Future<void> _show() async {
    final usage = context.read<UsageProvider>();
    if (usage.subscription == null) {
      await usage.fetchSubscription().timeout(const Duration(seconds: 6), onTimeout: () {});
    }
    if (!mounted || !_homeVisible || usage.subscription == null || usage.codePending) return;
    if (!SharedPreferencesUtil().homeTrialSheetPending) {
      return;
    }

    bool eligible() =>
        usage.showSubscriptionUI &&
        usage.subscription?.subscription.plan.isPaid == false &&
        usage.subscription?.trialEligible == true;

    // A flag read or SDK placement check can outlive foreground Home. Claim only at the push.
    bool claim() {
      if (!_homeVisible || PromptQueue.instance.blocked() || usage.subscription == null) return false;
      if (usage.codePending) return false;
      if (_consumed) return eligible(); // Same attempt, falling back to the trial page.
      if (!SharedPreferencesUtil().homeTrialSheetPending) return false;
      _consumed = true;
      SharedPreferencesUtil().homeTrialSheetPending = false;
      if (!eligible()) return false;
      PlatformManager.instance.analytics.track('Home Trial Sheet Shown', properties: {'source': _source});
      return true;
    }

    if (eligible() && await PaywallRouter.openSuperwallInstead(context, source: _source, beforeOpen: claim)) return;
    if (!mounted || !claim()) return;
    final bought = await routeToPage(context, const TrialPaywallPage(source: _source), fullWindow: true);
    if (bought != true && mounted && _homeVisible) await NewOwnerCloseOffer.showAfterClose(context, source: _source);
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
