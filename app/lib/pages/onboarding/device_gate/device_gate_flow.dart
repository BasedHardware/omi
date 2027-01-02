// Connect-first onboarding: the order of its steps, where a relaunch resumes, and Back.
// The switch is `onboarding_connect_first`; the pages themselves live beside each step.
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/capture/apple_watch_connect.dart';
import 'package:omi/pages/onboarding/about_you/about_you_step.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_step.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/permissions/fresh_permissions_step.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_source.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The steps in the order they are shown. A relaunch reads the saved name, so names stay as they are.
enum DeviceGateFlowStep {
  /// Notifications and location, on one screen. Not shown when both are allowed.
  permissions(0.24),

  /// Android only: may Omi keep working in the background.
  background(0.3),

  /// Before the first conversation, which is transcribed in it.
  language(0.36),

  /// An Omi has to be connected here ([DeviceGateStep], which draws its own progress). Readers without
  /// one wait in its waiting room.
  connect(0.48),

  /// The button training, straight after an Omi CV1 connected, while the pendant is in hand. A relaunch
  /// here waits for the pendant to come back, then opens it; the reader is let in already, so they may
  /// also go on.
  training(0.48),

  /// "Omi is already listening": the first real conversation and the voice profile.
  firstMemory(0.76),

  /// Only when sign-in did not bring one.
  name(0.82),
  about(0.88),
  foundOmi(0.92),
  aiTools(0.96);

  const DeviceGateFlowStep(this.progress);

  final double progress;
}

/// Onboarding that starts with an Omi: nobody new goes past [DeviceGateFlowStep.connect] without one.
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
    this.pairingRequiredForOffer = false,
    this.readStanding = readDeviceGateStanding,
  });

  final Future<bool> Function({required bool paywallShown}) onComplete;

  /// Signs out and starts over, from the connect step's account menu.
  final Future<void> Function() onUseDifferentAccount;

  /// The connect step found that this account finished onboarding before.
  final VoidCallback onAlreadyFinished;

  /// Runs when the reader leaves the connect step; the next step waits for it.
  final Future<void> Function()? afterPairing;

  /// The older placement experiment also makes its offer to readers allowed to skip Connect.
  final bool pairingRequiredForOffer;

  /// Tests replace the account read of the connect step.
  final Future<DeviceGateStanding> Function() readStanding;

  static String resumeKey(String uid) => 'onboarding/device_gate/step/$uid';

  /// The step a relaunch comes back to; null for a run that has not left the first one.
  static DeviceGateFlowStep? savedStep(String uid) =>
      DeviceGateFlowStep.values.asNameMap()[SharedPreferencesUtil().getString(resumeKey(uid))];

  /// Whether this account's run went past Connect on this phone.
  static bool resumesPastConnect(String uid) => (savedStep(uid)?.index ?? -1) > DeviceGateFlowStep.connect.index;

  @override
  State<DeviceGateFlow> createState() => _DeviceGateFlowState();
}

class _DeviceGateFlowState extends State<DeviceGateFlow> {
  late DeviceGateFlowStep _step;
  bool _finishing = false;

  /// The reader came back to the step, so it stays on screen even with nothing left to ask.
  bool _cameBack = false;

  late final AppearanceProvider? _appearance = context.read<AppearanceProvider?>();

  /// This account connected an Omi on this phone before this launch.
  final bool _pairedHere = SharedPreferencesUtil().savedDeviceOwnership?.paired == true;

  /// An Omi was connected when the first-memory step opened; the step listens through it.
  bool _deviceConnected = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _appearance?.setFirstRun(true);
    });
    // Any offer still open at the kill was answered before this flow opened (the wrapper shows it
    // first), so a step recovered here is stored at once: the next launch resumes there too.
    final uid = SharedPreferencesUtil().uid;
    var start = DeviceGateFlow.savedStep(uid) ?? DeviceGateFlowStep.permissions;
    // The Omi takes a few seconds to come back after a relaunch. The first recording needs it, so the
    // reader waits for it at Connect, which they may leave, instead of going past the recording for good.
    if (start == DeviceGateFlowStep.firstMemory && _pairedHere && !_canTeach && !_skipped('first_memory')) {
      start = DeviceGateFlowStep.training;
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

  @override
  void dispose() {
    final appearance = _appearance;
    // Home takes its own look once this frame is done.
    WidgetsBinding.instance.addPostFrameCallback((_) => appearance?.setFirstRun(false));
    super.dispose();
  }

  bool get _omiConnected {
    final devices = context.read<DeviceProvider>();
    return devices.isConnected && devices.connectedDevice != null && !isWatchSilent(devices);
  }

  /// The first-memory step listens through an Omi (the phone microphone no longer records,
  /// SCA-4440). Without one it could only ask to pair again, so the flow goes past it. Read when the
  /// step would open, never from what pairing reported: a pendant can connect or drop while an offer
  /// or the training is on screen.
  bool get _canTeach => _omiConnected || DemoActivationCapture.enabled;

  /// Steps the tuning payload leaves out (`onboarding_skip`). The name, the permissions, the language
  /// and Connect are always shown.
  static bool _skipped(String step) => RetentionList.onboardingSkip.value.contains(step);

  /// Whether [step] has something to show this reader now.
  bool _shown(DeviceGateFlowStep step) => switch (step) {
        DeviceGateFlowStep.name => SharedPreferencesUtil().givenName.trim().isEmpty,
        DeviceGateFlowStep.firstMemory => _canTeach && !_skipped('first_memory'),
        DeviceGateFlowStep.background => Platform.isAndroid,
        DeviceGateFlowStep.about => !_skipped('about'),
        DeviceGateFlowStep.foundOmi => !_skipped('found_omi'),
        DeviceGateFlowStep.aiTools => !_skipped('ai_tools'),
        _ => true,
      };

  /// The step after [step], or null when it was the last one.
  DeviceGateFlowStep? _after(DeviceGateFlowStep step) =>
      DeviceGateFlowStep.values.skip(step.index + 1).where(_shown).firstOrNull;

  /// Null finishes the flow.
  void _show(DeviceGateFlowStep? step, {bool back = false}) {
    if (!mounted) return;
    _cameBack = back;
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

  /// How often the reader was sent back to wait for the Omi: each time is a new Connect screen.
  int _waits = 0;

  /// Connecting an Omi here is asking it to record: a pause left on this phone by the account before
  /// would leave the training and the first recording without sound.
  Future<void> _startRecording() async {
    final capture = context.read<CaptureProvider>();
    if (!capture.isPaused) return;
    try {
      await capture.resumeCapture(source: CaptureMuteSource.deviceSettings);
    } catch (_) {
      if (!mounted) return;
      OmiFeedback.error(context, context.l10n.somethingWentWrong,
          actionLabel: context.l10n.tryAgain, onAction: () => unawaited(_startRecording()));
    }
  }

  /// Out of Connect: the wrapper's offer if it has one here, then the training, then the next step.
  /// Connect stays on screen underneath, so a second call in that time does nothing: one step
  /// completion, one pass. From here on a relaunch never asks for a first connection again.
  Future<void> _leaveConnect(bool connected) async {
    if (_leavingConnect) return;
    _leavingConnect = true;
    var toured = false;
    try {
      // Waiting for the training after a relaunch is not a second choice.
      if (_step == DeviceGateFlowStep.connect) {
        final analytics = PlatformManager.instance.analytics;
        analytics.track('Onboarding Device Choice', properties: {'choice': connected ? 'connected' : 'skipped'});
        analytics.onboardingStepCompleted('Pairing');
        if (connected) unawaited(_startRecording());
      }
      // A permitted skip must never leave a paired offer pending for the next launch.
      if (widget.pairingRequiredForOffer && !connected) {
        _show(_after(DeviceGateFlowStep.training));
        return;
      }
      await SharedPreferencesUtil()
          .saveString(DeviceGateFlow.resumeKey(SharedPreferencesUtil().uid), DeviceGateFlowStep.training.name);
      if (!mounted) return;
      await widget.afterPairing?.call();
      if (!mounted) return;
      toured = _needsTraining();
      if (toured) await routeToPage(context, const InteractiveDeviceOnboardingWrapper(fresh: true));
    } finally {
      _leavingConnect = false;
    }
    if (!mounted) return;
    // The training has the reader turn the Omi off. Left there, the first recording waits for the Omi to
    // come back, on a screen they may leave.
    if (toured && !_canTeach && !_skipped('first_memory')) {
      _waits++;
      return _show(DeviceGateFlowStep.training);
    }
    _show(_after(DeviceGateFlowStep.training));
  }

  Future<void> _finish() async {
    if (_finishing) return;
    _finishing = true;
    final uid = SharedPreferencesUtil().uid;
    if (context.read<UsageProvider>().subscription?.subscription.plan.isPaid != true) {
      SharedPreferencesUtil().homeTrialSheetPending = true;
    }
    if (await widget.onComplete(paywallShown: false)) {
      unawaited(OmiHaptics.celebration());
      SharedPreferencesUtil().remove(DeviceGateFlow.resumeKey(uid));
    }
    _finishing = false;
  }

  Widget _page() {
    switch (_step) {
      case DeviceGateFlowStep.permissions:
        return FreshPermissionsStep(goNext: () => _next('Permissions'), stay: _cameBack);
      case DeviceGateFlowStep.background:
        return PermissionPrimingStep(
          permission: OnboardingPermission.background,
          goNext: () => _next('Background'),
          stay: _cameBack,
        );
      case DeviceGateFlowStep.language:
        return PrimaryLanguageWidget(goNext: () => _next('Primary Language'));
      case DeviceGateFlowStep.connect:
      case DeviceGateFlowStep.training:
        return DeviceGateStep(
          onDone: _leaveConnect,
          onUseDifferentAccount: widget.onUseDifferentAccount,
          onAlreadyFinished: widget.onAlreadyFinished,
          onBack: _step == DeviceGateFlowStep.connect ? _goBack : null,
          connectFirstByPlan: widget.pairingRequiredForOffer,
          mayLeave: _step == DeviceGateFlowStep.training || _pairedHere,
          readStanding: widget.readStanding,
        );
      case DeviceGateFlowStep.firstMemory:
        return FirstMemoryStep(
          deviceConnected: _deviceConnected,
          onDone: ({required bool made}) => _next(made ? 'First Memory' : 'First Memory Skipped'),
        );
      case DeviceGateFlowStep.name:
        return NameWidget(goNext: () => _next('Name'));
      case DeviceGateFlowStep.about:
        return AboutYouStep(goNext: () => _next('About'));
      case DeviceGateFlowStep.foundOmi:
        return FoundOmiWidget(goNext: () => _next('Found Omi'));
      case DeviceGateFlowStep.aiTools:
        return AiToolsStep(goNext: () => _next('AI Tools'));
    }
  }

  bool get _connecting => _step == DeviceGateFlowStep.connect || _step == DeviceGateFlowStep.training;

  /// Where Back goes; null at the first step and at the first recording. Nothing after Connect leads
  /// back into it or into the recording: the reader is connected, trained and heard.
  DeviceGateFlowStep? get _previous => DeviceGateFlowStep.values
      .take(_step.index)
      .skip(_step.index > DeviceGateFlowStep.training.index ? DeviceGateFlowStep.firstMemory.index + 1 : 0)
      .where(_shown)
      .lastOrNull;

  void _goBack() {
    if (_previous case final previous?) _show(previous, back: true);
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      // System back and the iOS swipe step back one page and never leave the flow. The connect step
      // has its own.
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop && !_connecting) _goBack();
      },
      child: OmiFreshScope(
        child: ColoredBox(
          color: OmiFresh.page,
          child: AnimatedSwitcher(
            duration: OmiMotion.of(context).standard,
            child: OmiFreshChrome(
              key: ValueKey((_step, _waits)),
              progress: _step.progress,
              onBack: _previous == null ? null : _goBack,
              child: _page(),
            ),
          ),
        ),
      ),
    );
  }
}
