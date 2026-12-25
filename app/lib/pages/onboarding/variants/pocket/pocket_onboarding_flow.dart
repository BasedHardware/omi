import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_pairing_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The native first-run onboarding flow. The sign-up paywall (and its 30-day upsell) comes before it,
/// owned by the wrapper. The steps, in order:
///
/// 1. Connect ([PocketPairingStep]): nobody new goes past it without an Omi. Readers without one wait
///    in its waiting room.
/// 2. The button training, straight after an Omi CV1 connected, while the pendant is in hand.
/// 3. The name (only when sign-in did not provide one) and the language, so the first conversation is
///    transcribed in it.
/// 4. "Omi is already listening": the reader's first real conversation and their voice profile.
/// 5. One screen per permission, now that there is a summary to be told about.
/// 6. How did you find us, and which AI they use, with live examples of what a connected one can do.
///
/// The wrapper owns completion through [onComplete], and may show an offer right after Connect through
/// [afterPairing].
class PocketOnboardingFlow extends StatefulWidget {
  const PocketOnboardingFlow({
    super.key,
    required this.onComplete,
    required this.onUseDifferentAccount,
    required this.onAlreadyFinished,
    this.afterPairing,
    this.readStanding = readDeviceGateStanding,
  });

  final Future<bool> Function({required bool paywallShown}) onComplete;

  /// Signs out and starts over, from the connect step's account menu.
  final Future<void> Function() onUseDifferentAccount;

  /// The connect step found that this account finished onboarding before.
  final VoidCallback onAlreadyFinished;

  /// Runs when the reader leaves the connect step; the next step waits for it.
  final Future<void> Function()? afterPairing;

  /// Tests replace the account read of the connect step.
  final Future<DeviceGateStanding> Function() readStanding;

  /// A relaunch that resumes at a step after pairing.
  static bool resumesPastPairing(String uid) {
    final saved = SharedPreferencesUtil().getInt(_PocketOnboardingFlowState.resumeKey(uid), defaultValue: -1);
    return _PocketOnboardingFlowState._order.indexOf(saved) > 0;
  }

  @override
  State<PocketOnboardingFlow> createState() => _PocketOnboardingFlowState();
}

class _PocketOnboardingFlowState extends State<PocketOnboardingFlow> {
  // The numbers are what the resume key stores; [_order] is the order on screen.
  static const int kNotificationsPage = 0;
  static const int kLocationPage = 1;
  static const int kBackgroundPage = 2;
  static const int kPrimaryLanguagePage = 3;
  static const int kPairingPage = 4;
  static const int kFirstMemoryPage = 5;
  static const int kFoundOmiPage = 6;
  static const int kNamePage = 7;
  static const int kAgentsPage = 8;

  /// Connected once, and the button training not finished. A relaunch here waits for the pendant to
  /// come back, then opens the training; the reader is let in already, so they may also go on.
  static const int kTrainingPage = 9;

  static const _order = [
    kPairingPage,
    kTrainingPage,
    kNamePage,
    kPrimaryLanguagePage,
    kFirstMemoryPage,
    kNotificationsPage,
    kLocationPage,
    kBackgroundPage,
    kFoundOmiPage,
    kAgentsPage,
  ];

  /// Not a page: the step after the last one, which finishes the flow.
  static const int _kDone = -1;

  late int _index;
  bool _finishing = false;

  /// This account connected an Omi on this phone before this launch.
  final bool _pairedHere = SharedPreferencesUtil().savedDeviceOwnership?.paired == true;

  /// An Omi was connected when the first-memory step opened; the step listens through it.
  bool _deviceConnected = false;

  /// v4: connecting an Omi comes first and is required, so a run saved in the older order starts there.
  static String resumeKey(String uid) => 'onboarding/pocket/v4/resumeStep/$uid';

  /// Sign-in usually brings a name; the name step only runs when it did not.
  static bool get needsName => SharedPreferencesUtil().givenName.trim().isEmpty;

  @override
  void initState() {
    super.initState();
    // Any offer still open at the kill was answered before this flow opened (the wrapper shows it
    // first), so a step recovered here is stored at once: the next launch resumes there too.
    final uid = SharedPreferencesUtil().uid;
    final saved = SharedPreferencesUtil().getInt(resumeKey(uid), defaultValue: -1);
    var start = _order.contains(saved) ? saved : kPairingPage;
    // The Omi takes a few seconds to come back after a relaunch. The first recording needs it, so the
    // reader waits on the step before, already answered, instead of going past the recording for good.
    if (start == kFirstMemoryPage && _pairedHere && !_canTeach && !_skipped('first_memory')) {
      start = kPrimaryLanguagePage;
    }
    final next = _shown(start) ? start : _after(start);
    // A resumed step that would now be left out as the last one stays: the flow ends on a tap.
    _index = next == _kDone ? start : next;
    if (_index == kFirstMemoryPage) _deviceConnected = _omiConnected;
    if (_index != start) SharedPreferencesUtil().saveInt(resumeKey(uid), _index);
    // Home brings the saved Omi back after a relaunch, but the training and the first conversation need
    // it before Home. Only the one this account connected here: no search and no prompt.
    if (_pairedHere) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(context.read<DeviceProvider>().initiateConnection('Onboarding', boundDeviceOnly: true));
      });
    }
  }

  bool get _omiConnected {
    final devices = context.read<DeviceProvider>();
    return devices.isConnected && devices.connectedDevice != null;
  }

  /// The first-memory step listens through an Omi (the phone microphone no longer records,
  /// SCA-4440). Without one it could only ask to pair again, so the flow goes past it. Read when the
  /// step would open, never from what pairing reported: a pendant can connect or drop while an offer
  /// or the training is on screen.
  bool get _canTeach => _omiConnected || DemoActivationCapture.enabled;

  /// Steps the tuning payload leaves out (`onboarding_skip`). The name, each permission, the language
  /// and pairing are always shown.
  static bool _skipped(String step) => RetentionList.onboardingSkip.value.contains(step);

  /// Whether [index] has something to show this reader now.
  bool _shown(int index) => switch (index) {
        kNamePage => needsName,
        kFirstMemoryPage => _canTeach && !_skipped('first_memory'),
        // Background activity is an Android-only ask.
        kBackgroundPage => Platform.isAndroid,
        kFoundOmiPage => !_skipped('found_omi'),
        kAgentsPage => !_skipped('ai_tools'),
        _ => true,
      };

  /// The step after [index], or [_kDone] when it was the last one.
  int _after(int index) => _order.skip(_order.indexOf(index) + 1).firstWhere(_shown, orElse: () => _kDone);

  void _show(int index) {
    if (!mounted) return;
    if (index == _kDone) {
      unawaited(_finish());
      return;
    }
    if (index == kFirstMemoryPage) _deviceConnected = _omiConnected;
    setState(() => _index = index);
    SharedPreferencesUtil().saveInt(resumeKey(SharedPreferencesUtil().uid), index);
  }

  void _step(String name) {
    PlatformManager.instance.analytics.onboardingStepCompleted(name);
    _show(_after(_index));
  }

  bool _needsTraining() {
    if (SharedPreferencesUtil().deviceOnboardingCompleted || _skipped('device_tutorial')) return false;
    final devices = context.read<DeviceProvider>();
    final device = devices.connectedDevice;
    if (!devices.isConnected || device == null || device.type != DeviceType.omi) return false;
    return DeviceUtils.isOmiCv1(modelNumber: devices.pairedDevice?.modelNumber, deviceName: device.name);
  }

  bool _leavingPairing = false;

  /// Out of Connect: the wrapper's offer if it has one here, then the training, then the next step.
  /// Connect stays on screen underneath, so a second call in that time does nothing: one step
  /// completion, one pass. From here on a relaunch never asks for a first connection again.
  Future<void> _leavePairing(bool connected) async {
    if (_leavingPairing) return;
    _leavingPairing = true;
    try {
      // Waiting for the training after a relaunch is not a second choice.
      if (_index == kPairingPage) {
        final analytics = PlatformManager.instance.analytics;
        analytics.track('Onboarding Device Choice', properties: {'choice': connected ? 'connected' : 'skipped'});
        analytics.onboardingStepCompleted('Pairing');
      }
      await SharedPreferencesUtil().saveInt(resumeKey(SharedPreferencesUtil().uid), kTrainingPage);
      if (!mounted) return;
      await widget.afterPairing?.call();
      if (!mounted) return;
      if (_needsTraining()) await routeToPage(context, const InteractiveDeviceOnboardingWrapper());
    } finally {
      _leavingPairing = false;
    }
    if (mounted) _show(_after(kTrainingPage));
  }

  Future<void> _finish() async {
    if (_finishing) return;
    _finishing = true;
    final uid = SharedPreferencesUtil().uid;
    final usage = context.read<UsageProvider>();
    if (usage.subscription?.subscription.plan.isPaid != true) {
      SharedPreferencesUtil().homeTrialSheetPending = true;
    }
    final saved = await widget.onComplete(paywallShown: false);
    if (saved) SharedPreferencesUtil().remove(resumeKey(uid));
    _finishing = false;
  }

  OnboardingBackdrop _backdrop(int index) {
    switch (index) {
      case kNotificationsPage:
      case kLocationPage:
      case kBackgroundPage:
        return OnboardingBackdrop.permissions;
      case kPrimaryLanguagePage:
        return OnboardingBackdrop.language;
      default:
        return OnboardingBackdrop.general;
    }
  }

  Widget _page(int index) {
    switch (index) {
      case kPairingPage:
      case kTrainingPage:
        return PocketPairingStep(
          onDone: _leavePairing,
          onUseDifferentAccount: widget.onUseDifferentAccount,
          onAlreadyFinished: widget.onAlreadyFinished,
          mayLeave: index == kTrainingPage || _pairedHere,
          readStanding: widget.readStanding,
        );
      case kPrimaryLanguagePage:
        return PrimaryLanguageWidget(goNext: () => _step('Primary Language'));
      case kFirstMemoryPage:
        return FirstMemoryStep(
          deviceConnected: _deviceConnected,
          onDone: ({required bool made}) => _step(made ? 'First Memory' : 'First Memory Skipped'),
        );
      case kNotificationsPage:
        return PermissionPrimingStep(
          permission: OnboardingPermission.notifications,
          goNext: () => _step('Notifications'),
        );
      case kLocationPage:
        return PermissionPrimingStep(permission: OnboardingPermission.location, goNext: () => _step('Location'));
      case kBackgroundPage:
        return PermissionPrimingStep(permission: OnboardingPermission.background, goNext: () => _step('Background'));
      case kFoundOmiPage:
        return FoundOmiWidget(goNext: () => _step('Found Omi'));
      case kAgentsPage:
        return AiToolsStep(goNext: () => _step('AI Tools'));
      default:
        return NameWidget(goNext: () => _step('Name'));
    }
  }

  /// System back and the iOS swipe step back one page and never leave the flow. The connect step owns
  /// its own back, and nothing leads back into it: the reader is connected and trained.
  void _systemBack() {
    if (_index == kPairingPage || _index == kTrainingPage) return;
    final before = _order.take(_order.indexOf(_index)).skip(2).where(_shown);
    if (before.isNotEmpty) _show(before.last);
  }

  @override
  Widget build(BuildContext context) {
    final connecting = _index == kPairingPage || _index == kTrainingPage;
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _systemBack();
      },
      child: connecting ? _page(_index) : _stepPage(context),
    );
  }

  Widget _stepPage(BuildContext context) {
    return OnboardingStepShell(
      backdrop: _backdrop(_index),
      child: KeyedSubtree(key: ValueKey(_index), child: _page(_index)),
    );
  }
}
