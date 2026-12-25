import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_step.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The steps in the order they are shown. A relaunch reads the saved name, so names stay as they are.
enum DeviceGateFlowStep {
  /// An Omi has to be connected here ([DeviceGateStep]). Readers without one wait in its waiting room.
  connect,

  /// The button training, straight after an Omi CV1 connected, while the pendant is in hand. A relaunch
  /// here waits for the pendant to come back, then opens it; the reader is let in already, so they may
  /// also go on.
  training,

  /// Only when sign-in did not bring one.
  name,

  /// Before the first conversation, which is transcribed in it.
  language,

  /// "Omi is already listening": the first real conversation and the voice profile.
  firstMemory,

  /// The permissions, now that there is a summary to be told about. Background activity is Android's.
  notifications,
  location,
  background,

  foundOmi,
  aiTools,
}

/// Onboarding that starts with an Omi: nobody new goes past the first step without one connected.
/// `onboarding_connect_first` in the tuning payload puts an account in it
/// ([RetentionKnob.onboardingConnectFirst]); every other account gets [PocketOnboardingFlow]. The
/// sign-up paywall (and its 30-day upsell) comes before either. The wrapper owns it, and completion
/// through [onComplete], and may show an offer right after Connect through [afterPairing].
class DeviceGateFlow extends StatefulWidget {
  const DeviceGateFlow({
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

  static String resumeKey(String uid) => 'onboarding/device_gate/step/$uid';

  /// The step a relaunch comes back to; null for a run that has not left Connect.
  static DeviceGateFlowStep? savedStep(String uid) =>
      DeviceGateFlowStep.values.asNameMap()[SharedPreferencesUtil().getString(resumeKey(uid))];

  @override
  State<DeviceGateFlow> createState() => _DeviceGateFlowState();
}

class _DeviceGateFlowState extends State<DeviceGateFlow> {
  late DeviceGateFlowStep _step;
  bool _finishing = false;

  /// This account connected an Omi on this phone before this launch.
  final bool _pairedHere = SharedPreferencesUtil().savedDeviceOwnership?.paired == true;

  /// An Omi was connected when the first-memory step opened; the step listens through it.
  bool _deviceConnected = false;

  @override
  void initState() {
    super.initState();
    // Any offer still open at the kill was answered before this flow opened (the wrapper shows it
    // first), so a step recovered here is stored at once: the next launch resumes there too.
    final uid = SharedPreferencesUtil().uid;
    var start = DeviceGateFlow.savedStep(uid) ?? DeviceGateFlowStep.connect;
    // The Omi takes a few seconds to come back after a relaunch. The first recording needs it, so the
    // reader waits on the step before, already answered, instead of going past the recording for good.
    if (start == DeviceGateFlowStep.firstMemory && _pairedHere && !_canTeach && !_skipped('first_memory')) {
      start = DeviceGateFlowStep.language;
    }
    // A resumed step that would now be left out as the last one stays: the flow ends on a tap.
    _step = _shown(start) ? start : _after(start) ?? start;
    if (_step == DeviceGateFlowStep.firstMemory) _deviceConnected = _omiConnected;
    if (_step != start) SharedPreferencesUtil().saveString(DeviceGateFlow.resumeKey(uid), _step.name);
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
  /// and Connect are always shown.
  static bool _skipped(String step) => RetentionList.onboardingSkip.value.contains(step);

  /// Whether [step] has something to show this reader now.
  bool _shown(DeviceGateFlowStep step) => switch (step) {
        DeviceGateFlowStep.name => SharedPreferencesUtil().givenName.trim().isEmpty,
        DeviceGateFlowStep.firstMemory => _canTeach && !_skipped('first_memory'),
        DeviceGateFlowStep.background => Platform.isAndroid,
        DeviceGateFlowStep.foundOmi => !_skipped('found_omi'),
        DeviceGateFlowStep.aiTools => !_skipped('ai_tools'),
        _ => true,
      };

  /// The step after [step], or null when it was the last one.
  DeviceGateFlowStep? _after(DeviceGateFlowStep step) =>
      DeviceGateFlowStep.values.skip(step.index + 1).where(_shown).firstOrNull;

  /// Null finishes the flow.
  void _show(DeviceGateFlowStep? step) {
    if (!mounted) return;
    if (step == null) {
      unawaited(_finish());
      return;
    }
    if (step == DeviceGateFlowStep.firstMemory) _deviceConnected = _omiConnected;
    setState(() => _step = step);
    SharedPreferencesUtil().saveString(DeviceGateFlow.resumeKey(SharedPreferencesUtil().uid), step.name);
  }

  void _next(String completed) {
    PlatformManager.instance.analytics.onboardingStepCompleted(completed);
    _show(_after(_step));
  }

  bool _needsTraining() {
    if (SharedPreferencesUtil().deviceOnboardingCompleted || _skipped('device_tutorial')) return false;
    final devices = context.read<DeviceProvider>();
    final device = devices.connectedDevice;
    if (!devices.isConnected || device == null || device.type != DeviceType.omi) return false;
    return DeviceUtils.isOmiCv1(modelNumber: devices.pairedDevice?.modelNumber, deviceName: device.name);
  }

  bool _leavingConnect = false;

  /// Out of Connect: the wrapper's offer if it has one here, then the training, then the next step.
  /// Connect stays on screen underneath, so a second call in that time does nothing: one step
  /// completion, one pass. From here on a relaunch never asks for a first connection again.
  Future<void> _leaveConnect(bool connected) async {
    if (_leavingConnect) return;
    _leavingConnect = true;
    try {
      // Waiting for the training after a relaunch is not a second choice.
      if (_step == DeviceGateFlowStep.connect) {
        final analytics = PlatformManager.instance.analytics;
        analytics.track('Onboarding Device Choice', properties: {'choice': connected ? 'connected' : 'skipped'});
        analytics.onboardingStepCompleted('Pairing');
      }
      await SharedPreferencesUtil()
          .saveString(DeviceGateFlow.resumeKey(SharedPreferencesUtil().uid), DeviceGateFlowStep.training.name);
      if (!mounted) return;
      await widget.afterPairing?.call();
      if (!mounted) return;
      if (_needsTraining()) await routeToPage(context, const InteractiveDeviceOnboardingWrapper());
    } finally {
      _leavingConnect = false;
    }
    if (mounted) _show(_after(DeviceGateFlowStep.training));
  }

  Future<void> _finish() async {
    if (_finishing) return;
    _finishing = true;
    final uid = SharedPreferencesUtil().uid;
    if (context.read<UsageProvider>().subscription?.subscription.plan.isPaid != true) {
      SharedPreferencesUtil().homeTrialSheetPending = true;
    }
    if (await widget.onComplete(paywallShown: false)) SharedPreferencesUtil().remove(DeviceGateFlow.resumeKey(uid));
    _finishing = false;
  }

  Widget _page() {
    switch (_step) {
      case DeviceGateFlowStep.connect:
      case DeviceGateFlowStep.training:
        return DeviceGateStep(
          onDone: _leaveConnect,
          onUseDifferentAccount: widget.onUseDifferentAccount,
          onAlreadyFinished: widget.onAlreadyFinished,
          mayLeave: _step == DeviceGateFlowStep.training || _pairedHere,
          readStanding: widget.readStanding,
        );
      case DeviceGateFlowStep.name:
        return NameWidget(goNext: () => _next('Name'));
      case DeviceGateFlowStep.language:
        return PrimaryLanguageWidget(goNext: () => _next('Primary Language'));
      case DeviceGateFlowStep.firstMemory:
        return FirstMemoryStep(
          deviceConnected: _deviceConnected,
          onDone: ({required bool made}) => _next(made ? 'First Memory' : 'First Memory Skipped'),
        );
      case DeviceGateFlowStep.notifications:
        return PermissionPrimingStep(
          permission: OnboardingPermission.notifications,
          goNext: () => _next('Notifications'),
        );
      case DeviceGateFlowStep.location:
        return PermissionPrimingStep(permission: OnboardingPermission.location, goNext: () => _next('Location'));
      case DeviceGateFlowStep.background:
        return PermissionPrimingStep(permission: OnboardingPermission.background, goNext: () => _next('Background'));
      case DeviceGateFlowStep.foundOmi:
        return FoundOmiWidget(goNext: () => _next('Found Omi'));
      case DeviceGateFlowStep.aiTools:
        return AiToolsStep(goNext: () => _next('AI Tools'));
    }
  }

  bool get _connecting => _step.index <= DeviceGateFlowStep.training.index;

  /// System back and the iOS swipe step back one page and never leave the flow. The connect step owns
  /// its own back, and nothing leads back into it: the reader is connected and trained.
  void _systemBack() {
    if (_connecting) return;
    final before = DeviceGateFlowStep.values.take(_step.index).skip(DeviceGateFlowStep.training.index + 1);
    if (before.where(_shown).lastOrNull case final previous?) _show(previous);
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _systemBack();
      },
      child: _connecting
          ? _page()
          : OnboardingStepShell(
              backdrop: switch (_step) {
                DeviceGateFlowStep.notifications ||
                DeviceGateFlowStep.location ||
                DeviceGateFlowStep.background =>
                  OnboardingBackdrop.permissions,
                DeviceGateFlowStep.language => OnboardingBackdrop.language,
                _ => OnboardingBackdrop.general,
              },
              child: KeyedSubtree(key: ValueKey(_step), child: _page()),
            ),
    );
  }
}
