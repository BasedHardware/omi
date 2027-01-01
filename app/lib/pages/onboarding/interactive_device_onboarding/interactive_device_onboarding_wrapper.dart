import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/services/onboarding_sync_runtime.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/capture/capture_controller.dart' show PendantControlRecovery;
import 'package:omi/services/capture/pendant_recording_choice.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/recording_choice_step.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/single_press_step.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/voice_reply_step.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/power_cycle_step.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/double_press_config_step.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/all_set_step.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_intro_screen.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_step_scaffold.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

class InteractiveDeviceOnboardingWrapper extends StatefulWidget {
  // True when re-opened from Settings → Device Tutorial. The flow is always
  // dismissible (a hardware/BLE hiccup mid-tutorial must never soft-lock the
  // app); leaving on the first run persists completion so it doesn't re-fire,
  // and the tutorial stays reachable from device settings.
  final bool allowExit;

  final String? source;

  /// Drawn in the omi.me look: opened from connect-first onboarding, or with the app itself in it.
  final bool fresh;

  const InteractiveDeviceOnboardingWrapper({super.key, this.allowExit = false, this.source, this.fresh = false});

  @override
  State<InteractiveDeviceOnboardingWrapper> createState() => _InteractiveDeviceOnboardingWrapperState();
}

class _InteractiveDeviceOnboardingWrapperState extends State<InteractiveDeviceOnboardingWrapper> {
  late DeviceOnboardingProvider _onboardingProvider;
  CaptureProvider? _captureProvider;
  bool _showIntro = true;
  bool _started = false;
  bool _completed = false;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _onboardingProvider = DeviceOnboardingProvider();
    PendantRecordingChoice.access.listenable.addListener(_onChoiceAccessChanged);
    PendantRecordingChoice.access.refreshIfDue();

    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (!mounted) return;
      _captureProvider = context.read<CaptureProvider>();
      _captureProvider!.deviceOnboardingProvider = _onboardingProvider;
      await _captureProvider!.suspendBatchModeForOnboarding();
      if (!mounted) return;
      _started = true;
      AnalyticsManager().deviceOnboardingStarted(source: widget.source ?? (widget.allowExit ? 'settings' : 'auto'));
    });
  }

  void _startTutorial() {
    setState(() => _showIntro = false);
    _onboardingProvider.startOnboarding();
  }

  @override
  void dispose() {
    if (_started && !_completed) {
      AnalyticsManager().deviceOnboardingAbandoned(_onboardingProvider.currentStep);
    }
    // Cancel only a tutorial-owned voice session. Opening Settings → Device
    // Tutorial attaches CaptureProvider in the post-frame callback before the
    // user starts the flow; exiting the intro must not discard an unrelated
    // in-flight Omi voice command. `_showIntro` stays true until `_startTutorial`.
    if (!_showIntro) {
      _captureProvider?.cancelTutorialOwnedVoiceSession();
    }
    _captureProvider?.restoreBatchModeAfterOnboarding();
    _captureProvider?.deviceOnboardingProvider = null;
    PendantRecordingChoice.access.listenable.removeListener(_onChoiceAccessChanged);
    _onboardingProvider.dispose();
    super.dispose();
  }

  void _onStepComplete(String stepName) {
    AnalyticsManager().deviceOnboardingStepCompleted(stepName);

    if (_onboardingProvider.reviewingFromSummary) {
      _onboardingProvider.returnToSummary();
    } else if (_onboardingProvider.currentStep < DeviceOnboardingProvider.totalSteps - 1) {
      // advanceStep() notifies; the Consumer below rebuilds and the AnimatedSwitcher
      // swaps to the next step (keyed by currentStep) with a fade + small slide.
      _onboardingProvider.advanceStep();
    } else {
      _completeOnboarding();
    }
  }

  void _onChoiceAccessChanged() {
    if (PendantRecordingChoice.access.enabled || _onboardingProvider.recordingChoiceDeviceId == null) return;
    setState(() {
      _onboardingProvider.recordingChoiceDeviceId = null;
      _onboardingProvider.choosingRecording = false;
    });
  }

  bool _checkingDevice = false;
  bool _applyingChoice = false;
  OmiDeviceConnection? _failedChoiceLink;

  OmiDeviceConnection? _activePendant(String id) {
    final devices = context.read<DeviceProvider>();
    final capture = _captureProvider;
    if (capture == null ||
        !devices.isConnected ||
        devices.connectedDevice?.id != id ||
        capture.recordingDevice?.id != id ||
        !SharedPreferencesUtil().omiButtonActionsEnabled) {
      return null;
    }
    final connection = ServiceManager.instance().device.connectionFor(id);
    if (connection is! OmiDeviceConnection) return null;
    if (capture.liveCaptureSource == 'omi') return connection;
    return identical(connection, _failedChoiceLink) && capture.canRetryPendantControl(id) ? connection : null;
  }

  Future<void> _afterPowerCycle() async {
    final tour = _onboardingProvider;
    if (_checkingDevice || _saving || tour.currentStep != DeviceOnboardingProvider.powerCycleStep) return;
    _checkingDevice = true;
    final device = context.read<DeviceProvider>().connectedDevice;
    if (!tour.reviewingFromSummary &&
        device != null &&
        PendantRecordingChoice.access.enabled &&
        DeviceUtils.isOmiCv1(modelNumber: device.modelNumber, deviceName: device.name)) {
      // Old firmware can pause only on the phone. Require a readable hardware mute.
      final link = _activePendant(device.id);
      final muted = await link?.getCaptureMuted().timeout(const Duration(seconds: 2), onTimeout: () => null);
      if (!mounted) return;
      if (PendantRecordingChoice.access.enabled &&
          muted != null &&
          muted == _captureProvider?.isPaused &&
          link == _activePendant(device.id)) {
        tour.recordingChoiceDeviceId = device.id;
        tour.choosingRecording = true;
      }
    }
    _checkingDevice = false;
    if (!_saving) _onStepComplete('power_cycle');
  }

  Future<bool> _applyRecordingChoice(bool manual, {required bool wasPaused}) async {
    final tour = _onboardingProvider;
    final id = tour.recordingChoiceDeviceId;
    final capture = _captureProvider;
    if (id == null || capture == null || _saving || _applyingChoice || !tour.choosingRecording) return false;
    final link = _activePendant(id);
    if (link == null || capture.isPaused != wasPaused) return false;
    _applyingChoice = true;
    try {
      final saved = await PendantRecordingChoice.apply(
        prefs: SharedPreferencesUtil(),
        capture: capture,
        deviceId: id,
        manual: manual,
        wasPaused: wasPaused,
        isCurrent: () => mounted && link == _activePendant(id),
        readMuted: link.getCaptureMuted,
        retry: identical(link, _failedChoiceLink),
      );
      if (!mounted) return false;
      if (!saved) {
        _failedChoiceLink = link;
        return false;
      }
      tour.recordingChoiceConfirmed(manual: manual);
      AnalyticsManager().deviceOnboardingStepCompleted(manual ? 'recording_on_demand' : 'recording_always_on');
      if (manual) AnalyticsManager().deviceOnboardingStepCompleted('double_press_config');
      return true;
    } finally {
      _applyingChoice = false;
    }
  }

  Widget _buildStep(int step) {
    switch (step) {
      case DeviceOnboardingProvider.askQuestionStep:
        return SinglePressStep(
          key: const ValueKey(DeviceOnboardingProvider.askQuestionStep),
          onComplete: () => _onStepComplete('single_press_ask_question'),
        );
      case DeviceOnboardingProvider.voiceReplyStep:
        return VoiceReplyStep(
          key: const ValueKey(DeviceOnboardingProvider.voiceReplyStep),
          firstRun: !widget.allowExit,
          previewText: _onboardingProvider.aiResponse,
          onComplete: () => _onStepComplete('voice_reply'),
        );
      case DeviceOnboardingProvider.powerCycleStep:
        return PowerCycleStep(
          key: const ValueKey(DeviceOnboardingProvider.powerCycleStep),
          onComplete: _afterPowerCycle,
        );
      case DeviceOnboardingProvider.doublePressStep:
        if (_onboardingProvider.choosingRecording) {
          return Selector<CaptureProvider, bool>(
            selector: (_, capture) => capture.isPaused,
            builder: (_, paused, __) => RecordingChoiceStep(
              key: const ValueKey('recording_choice'),
              paused: paused,
              onConfirm: (manual) => _applyRecordingChoice(manual, wasPaused: paused),
            ),
          );
        }
        return DoublePressConfigStep(
          key: const ValueKey(DeviceOnboardingProvider.doublePressStep),
          firstRun: !widget.allowExit,
          onComplete: () => _onStepComplete('double_press_config'),
        );
      default:
        return AllSetStep(
          key: const ValueKey(DeviceOnboardingProvider.allSetStep),
          onComplete: () => _onStepComplete('all_set'),
        );
    }
  }

  Future<bool> _saveCompletion() async {
    if (_saving || _applyingChoice) return false;
    _saving = true;
    final saved = await OnboardingSyncRuntime.enqueue(deviceOnboardingCompleted: true);
    _saving = false;
    if (!mounted) return false;
    if (!saved) OmiFeedback.error(context, context.l10n.somethingWentWrong);
    return saved;
  }

  Future<void> _completeOnboarding() async {
    if (!await _saveCompletion() || !mounted) return;
    _completed = true;
    // Standalone replay from Settings finishes with the full crescendo; first-run reserves
    // celebration() for the final handoff into Home.
    unawaited(widget.allowExit ? OmiHaptics.celebration() : OmiHaptics.success());
    AnalyticsManager().deviceOnboardingCompleted();
    AnalyticsManager().deviceOnboardingDoubleTapConfigured(_onboardingProvider.selectedDoubleTapAction);
    _onboardingProvider.completeOnboarding();
    SharedPreferencesUtil().deviceOnboardingCompleted = true;
    Navigator.of(context).pop();
  }

  /// Leave the tutorial from any point. Persists completion so the forced
  /// first-run never re-fires (redo anytime via Settings → Device Tutorial);
  /// dispose() records the abandoned step for analytics.
  Future<void> _skipOnboarding() async {
    if (!await _saveCompletion() || !mounted) return;
    SharedPreferencesUtil().deviceOnboardingCompleted = true;
    Navigator.of(context).pop();
  }

  Widget _freshTour() => OmiFreshScope(
        child: ColoredBox(
          color: OmiFresh.page,
          child: Consumer<DeviceOnboardingProvider>(
            builder: (context, tour, _) => OmiFreshChrome(
              top: _TourTop(step: _showIntro ? 0 : tour.currentStep, onClose: _skipOnboarding),
              child: AnimatedSwitcher(
                duration: OmiMotion.of(context).standard,
                child: _showIntro
                    ? OnboardingIntroScreen(
                        key: const ValueKey('intro'),
                        onStart: _startTutorial,
                        onSkip: _skipOnboarding,
                      )
                    : _buildStep(tour.currentStep),
              ),
            ),
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    return ChangeNotifierProvider.value(
      value: _onboardingProvider,
      child: PopScope(
        // Intercept system back so leaving mid-tutorial persists completion —
        // otherwise the forced flow re-fires on next launch. System back does what
        // the on-screen close X does. _completeOnboarding and _skipOnboarding pop
        // directly (didPop == true) and skip this path.
        canPop: false,
        onPopInvokedWithResult: (didPop, _) {
          if (didPop) return;
          _skipOnboarding();
        },
        child: widget.fresh || OmiColors.isFresh
            ? _freshTour()
            : Scaffold(
                backgroundColor: Colors.transparent,
                body: OmiEdgeToEdge(
                  background: DecoratedBox(
                    decoration: BoxDecoration(
                      gradient: LinearGradient(
                        begin: Alignment.topCenter,
                        end: Alignment.bottomCenter,
                        colors: [OmiColors.surface1, OmiColors.surface0],
                      ),
                    ),
                  ),
                  child: SafeArea(
                    child: OmiReadableWidth(
                      child: AnimatedSwitcher(
                        duration: OmiMotion.of(context).standard,
                        child: _showIntro
                            ? OnboardingIntroScreen(
                                key: const ValueKey('intro'),
                                onStart: _startTutorial,
                                onSkip: _skipOnboarding,
                              )
                            : Column(
                                key: const ValueKey('steps'),
                                children: [
                                  // Always dismissible: a stuck step (e.g. the mic-test
                                  // waiting on a response) must never trap the user. The
                                  // tutorial floats over the app, so it leaves by a trailing
                                  // close X, never a back chevron (docs/ux-contract.md §1).
                                  SizedBox(
                                    height: 48,
                                    child: Row(
                                      children: [
                                        const SizedBox(width: OmiSpacing.md),
                                        // Live device state: the reader sees the pendant respond while learning it.
                                        Consumer<DeviceProvider>(
                                          builder: (context, devices, _) =>
                                              _DeviceStatePill(connected: devices.isConnected),
                                        ),
                                        const Spacer(),
                                        OmiCloseButton(
                                          key: const Key('device_onboarding_close_button'),
                                          onPressed: _skipOnboarding,
                                        ),
                                      ],
                                    ),
                                  ),
                                  // Persistent progress indicator — stays fixed and animates the
                                  // active dot in place while only the content below transitions.
                                  Consumer<DeviceOnboardingProvider>(
                                    builder: (_, provider, __) =>
                                        OnboardingProgressDots(currentStep: provider.currentStep),
                                  ),
                                  Expanded(
                                    child: Consumer<DeviceOnboardingProvider>(
                                      builder: (context, provider, _) => AnimatedSwitcher(
                                        duration: const Duration(milliseconds: 320),
                                        switchInCurve: Curves.easeOutCubic,
                                        switchOutCurve: Curves.easeInCubic,
                                        layoutBuilder: (currentChild, previousChildren) => Stack(
                                          alignment: Alignment.topCenter,
                                          children: [...previousChildren, if (currentChild != null) currentChild],
                                        ),
                                        transitionBuilder: (child, animation) {
                                          final slide = Tween<Offset>(
                                            begin: const Offset(0.08, 0),
                                            end: Offset.zero,
                                          ).animate(animation);
                                          return FadeTransition(
                                            opacity: animation,
                                            child: SlideTransition(position: slide, child: child),
                                          );
                                        },
                                        child: _buildStep(provider.currentStep),
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                      ),
                    ),
                  ),
                ),
              ),
      ),
    );
  }
}

/// The top of the tour in the omi.me look: a piece of the bar per lesson, the live state of the Omi,
/// and the way out.
class _TourTop extends StatelessWidget {
  const _TourTop({required this.step, required this.onClose});

  /// 0 is the intro.
  final int step;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    const lessons = DeviceOnboardingProvider.totalSteps - DeviceOnboardingProvider.askQuestionStep;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(OmiFreshPage.gutter, 6, OmiFreshPage.gutter, 6),
          child: Row(
            children: [
              for (var lesson = 1; lesson <= lessons; lesson++) ...[
                if (lesson > 1) const SizedBox(width: 6),
                Expanded(
                  child: AnimatedContainer(
                    duration: OmiMotion.of(context).standard,
                    height: 3,
                    decoration: BoxDecoration(
                      color: lesson <= step ? OmiFresh.blue : OmiFresh.track,
                      borderRadius: OmiRadius.pillAll,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
        SizedBox(
          height: 48,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: OmiFreshPage.gutter - 10),
            child: Row(
              children: [
                const SizedBox(width: 10),
                Expanded(
                  child: Align(
                    alignment: AlignmentDirectional.centerStart,
                    child: Consumer<DeviceProvider>(
                      builder: (context, devices, _) => Semantics(
                        liveRegion: true,
                        child: OmiFreshPill(
                          key: const Key('device_onboarding_state_pill'),
                          leading: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 4),
                            child: Container(
                              width: 8,
                              height: 8,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: devices.isConnected ? OmiFresh.blue : OmiFresh.faint,
                              ),
                            ),
                          ),
                          label: devices.isConnected
                              ? context.l10n.deviceOnboardingStatusConnected
                              : context.l10n.deviceOnboardingStatusDisconnected,
                        ),
                      ),
                    ),
                  ),
                ),
                OmiCloseButton(
                  key: const Key('device_onboarding_close_button'),
                  color: OmiFresh.ink,
                  onPressed: onClose,
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// "Connected" with a live dot, or "Disconnected", at the top of the walkthrough.
class _DeviceStatePill extends StatelessWidget {
  const _DeviceStatePill({required this.connected});

  final bool connected;

  @override
  Widget build(BuildContext context) {
    final label =
        connected ? context.l10n.deviceOnboardingStatusConnected : context.l10n.deviceOnboardingStatusDisconnected;
    return Semantics(
      liveRegion: true,
      label: label,
      child: ExcludeSemantics(
        child: Container(
          key: const Key('device_onboarding_state_pill'),
          padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: 6),
          decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.pillAll),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              OmiLiveDot(live: connected, size: 8),
              const SizedBox(width: OmiSpacing.xs),
              Text(label, style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600)),
            ],
          ),
        ),
      ),
    );
  }
}
