import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/variants/yinka/activation/activation_capture.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// First run's "Omi is already listening" step. The reader talks for a few sentences while the live
/// transcript comes in; that talk becomes their first real conversation on Home (the recording is
/// closed on Continue so it is summarized now), and its audio becomes their voice profile. With an
/// Omi connected the words come from the Omi; without one, from the phone microphone.
class FirstMemoryStep extends StatefulWidget {
  const FirstMemoryStep({super.key, required this.deviceConnected, required this.onDone, this.capture});

  /// An Omi is paired and should be streaming.
  final bool deviceConnected;

  /// [made] is true when the reader's talk was handed over to become a conversation.
  final void Function({required bool made}) onDone;

  /// Tests and the visual audit pass a fake; otherwise the app's capture pipeline.
  final ActivationCapture? capture;

  /// Words heard before Continue appears: enough for a summary, not a speech.
  static const minWords = 15;

  @override
  State<FirstMemoryStep> createState() => _FirstMemoryStepState();
}

enum _Phase { starting, listening, needsMicrophone, failed }

class _FirstMemoryStepState extends State<FirstMemoryStep> {
  late final ActivationCapture _capture = widget.capture ?? _defaultCapture();

  ActivationCapture _defaultCapture() {
    if (DemoActivationCapture.enabled) {
      return DemoActivationCapture(script: _demoScript, result: const ActivationResult(transcript: ''));
    }
    return PipelineActivationCapture(context, expectDevice: widget.deviceConnected);
  }

  _Phase _phase = _Phase.starting;
  bool _left = false;
  final bool _learnsVoice = !SharedPreferencesUtil().hasSpeakerProfile;

  static const _demoScript = 'Hey Omi, so this week I am mostly fixing our onboarding flow, starting with pairing, '
      'and on the weekend I play a lot of Hearthstone Battlegrounds with friends.';

  @override
  void initState() {
    super.initState();
    unawaited(_start());
  }

  Future<void> _start() async {
    setState(() => _phase = _Phase.starting);
    final result = await _capture.start();
    if (!mounted || _left) return;
    setState(() {
      _phase = switch (result) {
        ActivationStart.listening => _Phase.listening,
        ActivationStart.needsMicrophone => _Phase.needsMicrophone,
        ActivationStart.failed => _Phase.failed,
      };
    });
    PlatformManager.instance.analytics.track('Onboarding First Memory Started', properties: {
      'result': result.name,
      'source': _capture.usesDevice ? 'device' : 'phone',
    });
  }

  Future<void> _allowMicrophone() async {
    OmiHaptics.selection();
    final status = await Permission.microphone.request();
    if (!mounted) return;
    if (status.isGranted) {
      await _start();
    } else {
      await openAppSettings();
    }
  }

  void _continue() {
    if (_left) return;
    _left = true;
    OmiHaptics.selection();
    PlatformManager.instance.analytics.track('Onboarding First Memory Completed', properties: {
      'words': _wordCount(_capture.liveText.value),
      'source': _capture.usesDevice ? 'device' : 'phone',
    });
    // Closes the recording so it is summarized now, and uploads the voice sample, in the background:
    // the notes land on Home while the reader finishes the remaining steps.
    unawaited(_capture.finish(timeout: const Duration(seconds: 60)));
    widget.onDone(made: true);
  }

  void _skip() {
    if (_left) return;
    _left = true;
    PlatformManager.instance.analytics.track('Onboarding First Memory Skipped', properties: {'phase': _phase.name});
    unawaited(_capture.cancel());
    widget.onDone(made: false);
  }

  @override
  void dispose() {
    // System back or a relaunch mid-step: never leave a microphone recording behind.
    if (!_left) unawaited(_capture.cancel());
    super.dispose();
  }

  static int _wordCount(String text) => text.trim().isEmpty ? 0 : text.trim().split(RegExp(r'\s+')).length;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final device = _capture.usesDevice || (widget.deviceConnected && _phase == _Phase.starting);
    return OnboardingStep(
      card: OnboardingCard(
        crossAxisAlignment: CrossAxisAlignment.start,
        content: [
          _StatusPill(
            live: _phase == _Phase.listening,
            label: device ? l10n.firstMemoryListeningDevice : l10n.firstMemoryListeningPhone,
          ),
          const SizedBox(height: OmiSpacing.md),
          // One instruction and a few example topics, never questions to read out: the reader just talks.
          Semantics(header: true, child: Text(l10n.firstMemoryFreeTalkTitle, style: OmiType.title1)),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            device ? l10n.firstMemoryFreeTalkDevice : l10n.firstMemoryFreeTalkPhone,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.firstMemoryFreeTalkHints,
            style: OmiType.footnote.copyWith(color: OmiColors.textTertiary, height: 1.45),
          ),
          const SizedBox(height: OmiSpacing.lg),
          if (_phase == _Phase.needsMicrophone)
            _Notice(text: l10n.firstMemoryMicrophoneNeeded)
          else if (_phase == _Phase.failed)
            _Notice(text: l10n.firstMemoryCouldNotStart)
          else
            // Shown from the first moment, so the reader sees Omi is hearing them before words come back.
            _LiveTranscript(text: _capture.liveText, level: _capture.level, listening: _phase == _Phase.listening),
        ],
        footer: [
          const SizedBox(height: OmiSpacing.md),
          if (_phase == _Phase.listening && _learnsVoice && _capture is VoiceSampleProgress)
            _VoiceProgress(progress: (_capture as VoiceSampleProgress).voiceProgress),
          if (_phase == _Phase.listening) ...[
            const SizedBox(height: OmiSpacing.xs),
            Text(
              l10n.firstMemoryRoughDraft,
              style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
              textAlign: TextAlign.center,
            ),
          ],
          const SizedBox(height: OmiSpacing.md),
          if (_phase == _Phase.needsMicrophone)
            OmiButton(
              key: const Key('first_memory_allow_microphone'),
              label: l10n.firstMemoryAllowMicrophone,
              expand: true,
              onPressed: _allowMicrophone,
            )
          else
            ValueListenableBuilder<String>(
              valueListenable: _capture.liveText,
              builder: (context, text, _) => OmiButton(
                key: const Key('first_memory_continue'),
                label: l10n.continueButton,
                expand: true,
                onPressed:
                    _phase == _Phase.listening && _wordCount(text) >= FirstMemoryStep.minWords ? _continue : null,
              ),
            ),
          const SizedBox(height: OmiSpacing.xxs),
          OmiButton.tertiary(
            key: const Key('first_memory_skip'),
            label: l10n.skip,
            expand: true,
            onPressed: _skip,
          ),
        ],
      ),
    );
  }
}

/// "Listening through your Omi" with a live dot.
class _StatusPill extends StatelessWidget {
  const _StatusPill({required this.live, required this.label});

  final bool live;
  final String label;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: 6),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.pillAll),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          OmiLiveDot(live: live, size: 8),
          const SizedBox(width: OmiSpacing.xs),
          Text(label, style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600)),
        ],
      ),
    );
  }
}

/// The words as they come in, in a box that is there from the start: a sound meter and a
/// placeholder until the first words arrive, then only the end of the text, earlier lines fading out.
class _LiveTranscript extends StatelessWidget {
  const _LiveTranscript({required this.text, required this.level, required this.listening});

  final ValueListenable<String> text;
  final ValueListenable<double> level;
  final bool listening;

  @override
  Widget build(BuildContext context) {
    final light = Theme.of(context).brightness == Brightness.light;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.lgAll,
        border: Border.all(color: OmiColors.border.withValues(alpha: light ? 0.6 : 0.4)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              _SoundMeter(level: level, live: listening),
              const SizedBox(width: OmiSpacing.xs),
              Text(
                context.l10n.firstMemoryTranscriptLabel,
                style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
              ),
            ],
          ),
          const SizedBox(height: OmiSpacing.xs),
          ValueListenableBuilder<String>(
            valueListenable: text,
            builder: (context, value, _) {
              if (value.trim().isEmpty) {
                return SizedBox(
                  height: 96,
                  child: Align(
                    alignment: Alignment.topLeft,
                    child: Text(
                      context.l10n.firstMemoryTranscriptPlaceholder,
                      style: OmiType.body.copyWith(color: OmiColors.textTertiary, height: 1.45),
                    ),
                  ),
                );
              }
              return Semantics(
                liveRegion: true,
                label: value,
                child: ExcludeSemantics(
                  child: SizedBox(
                    height: 96,
                    width: double.infinity,
                    child: ShaderMask(
                      shaderCallback: (rect) => const LinearGradient(
                        begin: Alignment.topCenter,
                        end: Alignment.bottomCenter,
                        colors: [Colors.transparent, Colors.white, Colors.white],
                        stops: [0, 0.4, 1],
                      ).createShader(rect),
                      blendMode: BlendMode.dstIn,
                      child: Align(
                        alignment: Alignment.bottomLeft,
                        child: SingleChildScrollView(
                          reverse: true,
                          physics: const NeverScrollableScrollPhysics(),
                          child: Text(value, style: OmiType.body.copyWith(height: 1.45)),
                        ),
                      ),
                    ),
                  ),
                ),
              );
            },
          ),
        ],
      ),
    );
  }
}

/// Five bars that move with how loud the audio coming in is.
class _SoundMeter extends StatelessWidget {
  const _SoundMeter({required this.level, required this.live});

  final ValueListenable<double> level;
  final bool live;

  static const _shape = [0.45, 0.8, 1.0, 0.7, 0.4];

  @override
  Widget build(BuildContext context) {
    return ExcludeSemantics(
      child: ValueListenableBuilder<double>(
        valueListenable: level,
        builder: (context, value, _) {
          final loud = live ? value.clamp(0.0, 1.0) : 0.0;
          return Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              for (final weight in _shape)
                AnimatedContainer(
                  duration: OmiMotion.of(context).quick,
                  margin: const EdgeInsets.symmetric(horizontal: 1),
                  width: 3,
                  height: 4 + 12 * loud * weight,
                  decoration: BoxDecoration(
                    color: live ? OmiColors.success : OmiColors.textDisabled,
                    borderRadius: OmiRadius.pillAll,
                  ),
                ),
            ],
          );
        },
      ),
    );
  }
}

/// "Learning your voice" filling toward a good sample, then "Omi knows your voice".
class _VoiceProgress extends StatelessWidget {
  const _VoiceProgress({required this.progress});

  final ValueListenable<double> progress;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return ValueListenableBuilder<double>(
      valueListenable: progress,
      builder: (context, value, _) {
        final done = value >= 1;
        return Semantics(
          label: done ? l10n.firstMemoryVoiceLearned : l10n.firstMemoryLearningVoice,
          value: '${(value * 100).round()}%',
          child: ExcludeSemantics(
            child: Row(
              children: [
                Expanded(
                  child: ClipRRect(
                    borderRadius: OmiRadius.pillAll,
                    child: LinearProgressIndicator(
                      value: value,
                      minHeight: 4,
                      backgroundColor: OmiColors.surface2,
                      color: OmiColors.success,
                    ),
                  ),
                ),
                const SizedBox(width: OmiSpacing.sm),
                Text(
                  done ? l10n.firstMemoryVoiceLearned : l10n.firstMemoryLearningVoice,
                  style: OmiType.caption.copyWith(color: done ? OmiColors.success : OmiColors.textSecondary),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _Notice extends StatelessWidget {
  const _Notice({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
      child: Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
    );
  }
}
