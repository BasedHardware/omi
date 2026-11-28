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
  int _prompt = 0;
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

  List<String> _prompts(BuildContext context) => [
        context.l10n.firstMemoryPromptWork,
        context.l10n.firstMemoryPromptFun,
        context.l10n.firstMemoryPromptPeople,
      ];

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
          Semantics(
            header: true,
            child: Text(device ? l10n.firstMemoryTitleDevice : l10n.firstMemoryTitlePhone, style: OmiType.title1),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            device ? l10n.firstMemorySubtitleDevice : l10n.firstMemorySubtitlePhone,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45),
          ),
          const SizedBox(height: OmiSpacing.md),
          for (final (i, prompt) in _prompts(context).indexed)
            _PromptChip(
              key: Key('first_memory_prompt_$i'),
              text: prompt,
              selected: i == _prompt,
              onTap: () => setState(() => _prompt = i),
            ),
          const SizedBox(height: OmiSpacing.sm),
          if (_phase == _Phase.needsMicrophone)
            _Notice(text: l10n.firstMemoryMicrophoneNeeded)
          else if (_phase == _Phase.failed)
            _Notice(text: l10n.firstMemoryCouldNotStart)
          else
            _LiveTranscript(text: _capture.liveText),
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

class _PromptChip extends StatelessWidget {
  const _PromptChip({super.key, required this.text, required this.selected, required this.onTap});

  final String text;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
      child: Semantics(
        button: true,
        selected: selected,
        child: GestureDetector(
          onTap: onTap,
          child: AnimatedContainer(
            duration: OmiMotion.of(context).quick,
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
            decoration: BoxDecoration(
              color: OmiColors.surface1,
              borderRadius: OmiRadius.lgAll,
              border: Border.all(color: selected ? OmiColors.textPrimary : Colors.transparent, width: 1.5),
            ),
            child: Text(
              text,
              style: OmiType.subhead.copyWith(color: selected ? OmiColors.textPrimary : OmiColors.textSecondary),
            ),
          ),
        ),
      ),
    );
  }
}

/// The words as they come in. Only the end matters, so earlier lines fade out at the top.
class _LiveTranscript extends StatelessWidget {
  const _LiveTranscript({required this.text});

  final ValueListenable<String> text;

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<String>(
      valueListenable: text,
      builder: (context, value, _) {
        return Semantics(
          liveRegion: true,
          label: value,
          child: ExcludeSemantics(
            child: SizedBox(
              height: 104,
              width: double.infinity,
              child: ShaderMask(
                shaderCallback: (rect) => const LinearGradient(
                  begin: Alignment.topCenter,
                  end: Alignment.bottomCenter,
                  colors: [Colors.transparent, Colors.white, Colors.white],
                  stops: [0, 0.45, 1],
                ).createShader(rect),
                blendMode: BlendMode.dstIn,
                child: Align(
                  alignment: Alignment.bottomLeft,
                  child: SingleChildScrollView(
                    reverse: true,
                    physics: const NeverScrollableScrollPhysics(),
                    child: Text(
                      value.isEmpty ? '' : value,
                      style: OmiType.body.copyWith(height: 1.45),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
      },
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
