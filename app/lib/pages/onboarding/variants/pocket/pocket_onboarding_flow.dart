import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_pairing_step.dart';
import 'package:omi/pages/onboarding/without_pendant/ai_proof_step.dart';
import 'package:omi/pages/onboarding/without_pendant/setup_choice_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The page (as numbered in the resume key) shown in place of [index] once the steps in [skip] are
/// left out: "how did you find us" (6) gives way to the AI tools step (8), and that one to the end
/// of the flow (-1). The first-memory step is resolved by the flow, which also reads the connection.
int pocketOnboardingAfterSkips(int index, List<String> skip) {
  if (index == _PocketOnboardingFlowState.kFoundOmiPage && skip.contains('found_omi')) {
    index = _PocketOnboardingFlowState.kAgentsPage;
  }
  if (index == _PocketOnboardingFlowState.kAgentsPage && skip.contains('ai_tools')) {
    index = _PocketOnboardingFlowState._kDone;
  }
  return index;
}

/// The native first-run onboarding flow. After the sign-up
/// paywall (and its 30-day upsell, both owned by the wrapper, which may offer them after pairing
/// instead through [afterPairing]): one screen per permission, language
/// (before pairing, so the first conversation is transcribed in it), pairing, "Omi is already
/// listening" (the reader's first real conversation and their voice profile), the device walkthrough
/// when an Omi CV1 connected, how did you find us, and which AI they use, with live examples of what a connected one can do. The name comes first, and only when sign-in
/// did not provide one, so every later step (Omi's spoken greeting included) already uses it. The
/// wrapper still owns completion through [onComplete].
///
/// The first question is whether there is a pendant at all. Without one the flow is two steps: pick
/// the AI and connect it, then see it read Omi. None of the pendant's steps or permissions show.
class PocketOnboardingFlow extends StatefulWidget {
  const PocketOnboardingFlow({super.key, required this.onComplete, this.afterPairing});

  final Future<bool> Function({required bool paywallShown}) onComplete;

  /// Runs when the reader leaves the pairing step, connected or not; the next step waits for it.
  final Future<void> Function()? afterPairing;

  /// A relaunch that resumes at a step after pairing.
  static bool resumesPastPairing(String uid) {
    final saved = SharedPreferencesUtil().getInt(_PocketOnboardingFlowState.resumeKey(uid), defaultValue: -1);
    return saved > _PocketOnboardingFlowState.kPairingPage &&
        saved != _PocketOnboardingFlowState.kSetupChoicePage &&
        !SharedPreferencesUtil().getBool(_PocketOnboardingFlowState.withoutPendantKey(uid)) &&
        _PocketOnboardingFlowState.isResumable(saved);
  }

  @override
  State<PocketOnboardingFlow> createState() => _PocketOnboardingFlowState();
}

class _PocketOnboardingFlowState extends State<PocketOnboardingFlow> {
  static const int kNotificationsPage = 0;
  static const int kLocationPage = 1;
  static const int kBackgroundPage = 2;
  static const int kPrimaryLanguagePage = 3;
  static const int kPairingPage = 4;
  static const int kFirstMemoryPage = 5;
  static const int kFoundOmiPage = 6;
  static const int kNamePage = 7;

  /// After Found Omi; numbered last so a saved step from before it shipped still means the same page.
  static const int kAgentsPage = 8;

  /// With a pendant or without; before the first permission.
  static const int kSetupChoicePage = 9;

  /// The last step without a pendant.
  static const int kAiProofPage = 10;

  /// A saved step a relaunch resumes at: any page but the name, which only ever comes first.
  static bool isResumable(int saved) => saved >= kNotificationsPage && saved <= kAiProofPage && saved != kNamePage;

  /// Not a page: the step after the last one, which finishes the flow.
  static const int _kDone = -1;

  late int _index;
  bool _finishing = false;

  /// An Omi was connected when the first-memory step opened; the step listens through it.
  bool _deviceConnected = false;

  /// v3: the name moved from last to first. v2: permissions split, language before pairing, first
  /// memory added.
  static String resumeKey(String uid) => 'onboarding/pocket/v3/resumeStep/$uid';

  /// Set when the flow went past the first-memory step for want of an Omi; cleared when the step
  /// opens. Kept on disk so Back takes the same path after a relaunch.
  static String voiceStepBypassedKey(String uid) => 'onboarding/pocket/v3/voiceStepBypassed/$uid';

  /// Set by the first question when the person has no pendant.
  static String withoutPendantKey(String uid) => 'onboarding/pocket/v3/withoutPendant/$uid';

  bool get _withoutPendant => SharedPreferencesUtil().getBool(withoutPendantKey(SharedPreferencesUtil().uid));

  bool get _voiceStepBypassed => SharedPreferencesUtil().getBool(voiceStepBypassedKey(SharedPreferencesUtil().uid));

  /// Sign-in usually brings a name; the name step only runs when it did not.
  static bool get needsName => SharedPreferencesUtil().givenName.trim().isEmpty;

  @override
  void initState() {
    super.initState();
    // A run that already got past the name resumes where it was; otherwise it starts at the name
    // (when sign-in gave none) or the first permission.
    // Any offer still open at the kill was answered before this flow opened (the wrapper shows it
    // first), so a step recovered here is stored at once: the next launch resumes there too.
    final uid = SharedPreferencesUtil().uid;
    final saved = SharedPreferencesUtil().getInt(resumeKey(uid), defaultValue: -1);
    final first = needsName ? kNamePage : kSetupChoicePage;
    final resumed = isResumable(saved);
    // A resumed step that would now be left out as the last one stays: the flow ends on a tap.
    final start = resumed ? saved : first;
    final resolved = _resolve(start);
    _index = resolved == _kDone ? start : resolved;
    if (resumed && _index != saved) SharedPreferencesUtil().saveInt(resumeKey(uid), _index);
  }

  bool get _omiConnected {
    final devices = context.read<DeviceProvider>();
    return devices.isConnected && devices.connectedDevice != null;
  }

  /// The first-memory step listens through an Omi (the phone microphone no longer records,
  /// SCA-4440). Without one it could only ask to pair again, one screen after the reader said Not
  /// Now or pairing failed, so the flow goes past it. Read when the step would open, never from
  /// what pairing reported: a pendant can connect or drop while an offer is on screen.
  bool get _canTeach => _omiConnected || DemoActivationCapture.enabled;

  /// Steps the tuning payload leaves out (`onboarding_skip`). Only these four can be named: the
  /// name, each permission, the language and pairing are always shown.
  static bool _skipped(String step) => RetentionList.onboardingSkip.value.contains(step);

  /// The page to show for [index]: a step left out by the payload gives way to the next one, and
  /// leaving out the last one finishes the flow ([_kDone]).
  int _resolve(int index) => _withoutPendant
      ? index // Picking an AI is the whole flow here, so the payload cannot leave it out.
      : pocketOnboardingAfterSkips(
          index == kFirstMemoryPage ? _resolveFirstMemory() : index, RetentionList.onboardingSkip.value);

  int _resolveFirstMemory() {
    final teach = _canTeach && !_skipped('first_memory');
    final key = voiceStepBypassedKey(SharedPreferencesUtil().uid);
    if (teach) {
      _deviceConnected = _omiConnected;
      SharedPreferencesUtil().remove(key);
    } else {
      SharedPreferencesUtil().saveBool(key, true);
    }
    return teach ? kFirstMemoryPage : kFoundOmiPage;
  }

  void _show(int index) {
    if (!mounted) return;
    index = _resolve(index);
    if (index == _kDone) {
      unawaited(_finish());
      return;
    }
    setState(() => _index = index);
    SharedPreferencesUtil().saveInt(resumeKey(SharedPreferencesUtil().uid), index);
  }

  void _step(String name, int next) {
    PlatformManager.instance.analytics.onboardingStepCompleted(name);
    if (next == _kDone) {
      unawaited(_finish());
    } else {
      _show(next);
    }
  }

  void _chooseSetup({required bool withoutPendant}) {
    SharedPreferencesUtil().saveBool(withoutPendantKey(SharedPreferencesUtil().uid), withoutPendant);
    _step(withoutPendant ? 'Setup Without Pendant' : 'Setup With Pendant',
        withoutPendant ? kAgentsPage : kNotificationsPage);
  }

  /// Background activity is an Android-only ask; iOS goes from location straight to language.
  int get _afterLocation => Platform.isAndroid ? kBackgroundPage : kPrimaryLanguagePage;

  bool _needsDeviceTutorial() {
    if (SharedPreferencesUtil().deviceOnboardingCompleted) return false;
    final devices = context.read<DeviceProvider>();
    final device = devices.connectedDevice;
    if (device == null || device.type != DeviceType.omi) return false;
    return DeviceUtils.isOmiCv1(modelNumber: devices.pairedDevice?.modelNumber, deviceName: device.name);
  }

  bool _afterPairingRunning = false;

  /// Pairing's own answer is not used to pick the next step: [_resolve] reads the connection then.
  void _leavePairing(bool _) {
    final afterPairing = widget.afterPairing;
    if (afterPairing != null) {
      unawaited(_leavePairingThen(afterPairing));
      return;
    }
    PlatformManager.instance.analytics.onboardingStepCompleted('Pairing');
    _show(kFirstMemoryPage);
  }

  /// Leaves pairing through [afterPairing]. The step stays on screen while it runs, so a second
  /// tap in that time does nothing: one step completion, one pass. The guard lasts only as long as
  /// the pass, so coming back to Connect (system Back) and leaving it again works.
  Future<void> _leavePairingThen(Future<void> Function() afterPairing) async {
    if (_afterPairingRunning) return;
    _afterPairingRunning = true;
    try {
      PlatformManager.instance.analytics.onboardingStepCompleted('Pairing');
      // Connect is done whatever happens to the offer: a relaunch from here resumes at the offer
      // the reader has not answered and then the next step, never at Connect again.
      await SharedPreferencesUtil().saveInt(resumeKey(SharedPreferencesUtil().uid), kFirstMemoryPage);
      if (!mounted) return;
      await afterPairing();
    } finally {
      _afterPairingRunning = false;
    }
    if (mounted) _show(kFirstMemoryPage);
  }

  /// After the first conversation, show the button walkthrough for CV1.
  Future<void> _leaveFirstMemory({required bool made}) async {
    PlatformManager.instance.analytics.onboardingStepCompleted(made ? 'First Memory' : 'First Memory Skipped');
    if (_deviceConnected && _needsDeviceTutorial() && !_skipped('device_tutorial')) {
      await routeToPage(context, const InteractiveDeviceOnboardingWrapper());
      if (!mounted) return;
    }
    _show(kFoundOmiPage);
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
    if (saved) {
      SharedPreferencesUtil().remove(resumeKey(uid));
      SharedPreferencesUtil().remove(voiceStepBypassedKey(uid));
      SharedPreferencesUtil().remove(withoutPendantKey(uid));
    }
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
      case kNotificationsPage:
        return PermissionPrimingStep(
          permission: OnboardingPermission.notifications,
          goNext: () => _step('Notifications', kLocationPage),
        );
      case kLocationPage:
        return PermissionPrimingStep(
          permission: OnboardingPermission.location,
          goNext: () => _step('Location', _afterLocation),
        );
      case kBackgroundPage:
        return PermissionPrimingStep(
          permission: OnboardingPermission.background,
          goNext: () => _step('Background', kPrimaryLanguagePage),
        );
      case kPrimaryLanguagePage:
        return PrimaryLanguageWidget(goNext: () => _step('Primary Language', kPairingPage));
      case kPairingPage:
        // Back from a survey reached past the first-memory step: Connect stays open even if an Omi
        // connected since; leaving it again picks the next step from the connection then.
        return PocketPairingStep(onDone: _leavePairing, advanceOnReconnect: !_voiceStepBypassed);
      case kFirstMemoryPage:
        return FirstMemoryStep(deviceConnected: _deviceConnected, onDone: _leaveFirstMemory);
      case kFoundOmiPage:
        return FoundOmiWidget(goNext: () => _step('Found Omi', kAgentsPage));
      case kAgentsPage:
        return AiToolsStep(goNext: () => _step('AI Tools', _withoutPendant ? kAiProofPage : _kDone));
      case kSetupChoicePage:
        return SetupChoiceStep(
          onPendant: () => _chooseSetup(withoutPendant: false),
          onAi: () => _chooseSetup(withoutPendant: true),
        );
      case kAiProofPage:
        return AiProofStep(onDone: () => _step('AI Proof', _kDone), onPickAi: () => _show(kAgentsPage));
      default:
        return NameWidget(goNext: () => _step('Name', kSetupChoicePage));
    }
  }

  int get _beforeFoundOmi =>
      !_voiceStepBypassed && _canTeach && !_skipped('first_memory') ? kFirstMemoryPage : kPairingPage;

  /// System back and the iOS swipe step back one page and never leave the flow. Pairing owns its
  /// own back (to its wake screen, then the same guarded skip as its visible button); the first
  /// question has nowhere to go, and the first-memory step goes back to pairing.
  void _systemBack() {
    switch (_index) {
      case kNotificationsPage:
        _show(kSetupChoicePage);
      case kAiProofPage:
        _show(kAgentsPage);
      case kLocationPage:
        _show(kNotificationsPage);
      case kBackgroundPage:
        _show(kLocationPage);
      case kPrimaryLanguagePage:
        _show(_afterLocation == kBackgroundPage ? kBackgroundPage : kLocationPage);
      case kFirstMemoryPage:
        _show(kPairingPage);
      // Back the way the reader came: past the first-memory step goes to pairing; through it reopens
      // it only while an Omi is still there to listen.
      case kFoundOmiPage:
        _show(_beforeFoundOmi);
      case kAgentsPage:
        // Back over a left-out Found Omi lands where Found Omi's own back would.
        _show(_withoutPendant
            ? kSetupChoicePage
            : _skipped('found_omi')
                ? _beforeFoundOmi
                : kFoundOmiPage);
      default:
        break;
    }
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _systemBack();
      },
      child: _index == kPairingPage ? _page(_index) : _stepPage(context),
    );
  }

  Widget _stepPage(BuildContext context) {
    return OnboardingStepShell(
      backdrop: _backdrop(_index),
      child: KeyedSubtree(key: ValueKey(_index), child: _page(_index)),
    );
  }
}
