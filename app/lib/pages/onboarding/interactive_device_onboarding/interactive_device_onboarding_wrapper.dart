import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/services/onboarding_sync_runtime.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/transcription_demo_step.dart';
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

  /// First run already showed live transcription ("Omi is already listening"), so it starts at the
  /// button lessons.
  final bool skipTranscriptionDemo;

  const InteractiveDeviceOnboardingWrapper({super.key, this.allowExit = false, this.skipTranscriptionDemo = false});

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

    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (!mounted) return;
      _captureProvider = context.read<CaptureProvider>();
      _captureProvider!.deviceOnboardingProvider = _onboardingProvider;
      await _captureProvider!.suspendBatchModeForOnboarding();
      if (!mounted) return;
      _started = true;
      AnalyticsManager().deviceOnboardingStarted(source: widget.allowExit ? 'settings' : 'auto');
    });
  }

  void _startTutorial() {
    setState(() => _showIntro = false);
    _onboardingProvider.startOnboarding(
      startStep: widget.skipTranscriptionDemo
          ? DeviceOnboardingProvider.askQuestionStep
          : DeviceOnboardingProvider.transcriptionStep,
    );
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

  Widget _buildStep(int step) {
    switch (step) {
      case DeviceOnboardingProvider.transcriptionStep:
        return TranscriptionDemoStep(
          key: const ValueKey(DeviceOnboardingProvider.transcriptionStep),
          onComplete: () => _onStepComplete('transcription_demo'),
        );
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
          onComplete: () => _onStepComplete('power_cycle'),
        );
      case DeviceOnboardingProvider.doublePressStep:
        return DoublePressConfigStep(
          key: const ValueKey(DeviceOnboardingProvider.doublePressStep),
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
    if (_saving) return false;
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
        child: Scaffold(
          backgroundColor: Colors.transparent,
          body: Container(
            decoration: BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [OmiColors.surface1, OmiColors.surface0],
              ),
            ),
            child: SafeArea(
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
                                  builder: (context, devices, _) => _DeviceStatePill(connected: devices.isConnected),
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
                            builder: (_, provider, __) => OnboardingProgressDots(currentStep: provider.currentStep),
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
