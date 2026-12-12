import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/person.dart';
import 'package:omi/pages/settings/widgets/voice_readiness.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The top of People: whether Omi can learn the voices of the people the user names.
///
/// While a step is missing it is a three-step checklist (your voice, cloud audio, Remember voices)
/// with the button that completes each open step. Once all three are done it folds to one line that
/// says how many people Omi recognizes by voice. Hidden until the settings have been read, so it
/// never claims a step is missing on a guess.
class VoiceSetupCard extends StatefulWidget {
  const VoiceSetupCard({super.key, required this.people});

  final List<Person> people;

  @override
  State<VoiceSetupCard> createState() => _VoiceSetupCardState();
}

class _VoiceSetupCardState extends State<VoiceSetupCard> {
  VoiceSetupStep? _busy;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      // Unread settings keep the card hidden rather than guess a missing step; People reads them
      // again the next time it opens.
      if (mounted) loadVoiceReadiness(context);
    });
  }

  VoiceSetupStep? _asking;

  Future<void> _complete(VoiceSetupStep step) async {
    if (_asking != null) return;
    _asking = step;
    final bool done;
    try {
      done = await completeVoiceSetupStep(context, step, busy: (b) {
        if (mounted) setState(() => _busy = b ? step : null);
      });
    } finally {
      _asking = null;
    }
    if (mounted && done) OmiHaptics.success();
  }

  @override
  Widget build(BuildContext context) {
    final readiness = VoiceReadiness.of(context);
    final motion = OmiMotion.of(context);
    return AnimatedSize(
      duration: motion.standard,
      curve: OmiMotion.standardCurve,
      alignment: Alignment.topCenter,
      child: !readiness.known ? const SizedBox(width: double.infinity) : _card(context, readiness),
    );
  }

  Widget _card(BuildContext context, VoiceReadiness readiness) {
    final l10n = context.l10n;
    final cloudAudioSaving = context.watch<UserProvider?>()?.privateCloudSyncSaving ?? false;
    final ready = readiness.ready;
    final total = VoiceSetupStep.values.length;
    final recognized = widget.people.where((p) => p.voiceReadiness == 'ready').length;
    final title = ready ? l10n.voiceSetupReadyTitle : l10n.voiceSetupTitle;
    final subtitle = ready
        ? (widget.people.isEmpty
            ? l10n.voiceSetupReadyEmpty
            : l10n.voiceSetupReadyCount(recognized, widget.people.length))
        : l10n.voiceSetupProgress(readiness.doneCount, total);
    final firstOpen = VoiceSetupStep.values.where((s) => !readiness.isDone(s)).firstOrNull;
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.sm),
      child: Container(
        key: Key(ready ? 'voice_setup_ready' : 'voice_setup_card'),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Semantics(
              header: !ready,
              container: true,
              child: Padding(
                padding: const EdgeInsets.all(OmiSpacing.md),
                child: Row(
                  children: [
                    Container(
                      width: 40,
                      height: 40,
                      decoration: BoxDecoration(color: OmiColors.surface2, shape: BoxShape.circle),
                      child: Icon(Icons.graphic_eq, size: 22, color: OmiColors.textPrimary),
                    ),
                    const SizedBox(width: OmiSpacing.sm),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(title, style: OmiType.callout.copyWith(fontWeight: FontWeight.w600)),
                          const SizedBox(height: 2),
                          Text(subtitle, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                        ],
                      ),
                    ),
                    if (!ready) ...[
                      const SizedBox(width: OmiSpacing.sm),
                      OmiLevelMeter(
                        level: readiness.doneCount,
                        size: OmiLevelMeterSize.medium,
                        semanticsLabel: subtitle,
                      ),
                    ],
                  ],
                ),
              ),
            ),
            if (!ready)
              for (final step in VoiceSetupStep.values) ...[
                Divider(height: 1, thickness: 1, indent: OmiSpacing.md, color: OmiColors.border),
                _StepRow(
                  step: step,
                  done: readiness.isDone(step),
                  primary: step == firstOpen,
                  busy: _busy == step || (step == VoiceSetupStep.cloudAudio && cloudAudioSaving),
                  // Synchronous on purpose: the button spins for the write only, not behind the question.
                  onComplete: _busy == null && !(step == VoiceSetupStep.cloudAudio && cloudAudioSaving)
                      ? () {
                          _complete(step);
                        }
                      : null,
                ),
              ],
          ],
        ),
      ),
    );
  }
}

class _StepRow extends StatelessWidget {
  const _StepRow({
    required this.step,
    required this.done,
    required this.primary,
    required this.busy,
    required this.onComplete,
  });

  final VoiceSetupStep step;
  final bool done;

  /// The first open step gets the filled button; later ones stay secondary.
  final bool primary;
  final bool busy;
  final VoidCallback? onComplete;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final (title, detail) = switch (step) {
      VoiceSetupStep.ownVoice => (
          l10n.voiceSetupOwnVoice,
          done ? l10n.voiceSetupOwnVoiceDone : l10n.voiceSetupOwnVoiceTodo,
        ),
      VoiceSetupStep.cloudAudio => (
          l10n.voiceSetupCloudAudio,
          done ? l10n.voiceSetupCloudAudioDone : l10n.voiceSetupCloudAudioTodo,
        ),
      VoiceSetupStep.rememberVoices => (
          l10n.voiceSetupRemember,
          done ? l10n.voiceSetupRememberDone : l10n.voiceSetupRememberTodo,
        ),
    };
    final label = setupActionLabel(context, step);
    final action = done
        ? null
        : primary
            ? OmiButton(
                key: Key('voice_setup_fix_${step.name}'),
                label: label,
                size: OmiButtonSize.compact,
                pill: true,
                isLoading: busy,
                onPressed: onComplete,
              )
            : OmiButton.secondary(
                key: Key('voice_setup_fix_${step.name}'),
                label: label,
                size: OmiButtonSize.compact,
                pill: true,
                isLoading: busy,
                onPressed: onComplete,
              );
    return MergeSemantics(
      child: Padding(
        key: Key('voice_setup_step_${step.name}'),
        padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.sm, OmiSpacing.sm),
        child: Row(
          children: [
            _StepMark(done: done),
            const SizedBox(width: OmiSpacing.sm),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: OmiType.subhead.copyWith(
                      fontWeight: FontWeight.w500,
                      color: done ? OmiColors.textSecondary : OmiColors.textPrimary,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(detail, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                ],
              ),
            ),
            if (action != null) ...[const SizedBox(width: OmiSpacing.sm), action],
          ],
        ),
      ),
    );
  }
}

/// A filled check for a done step, an empty ring for an open one.
class _StepMark extends StatelessWidget {
  const _StepMark({required this.done});

  final bool done;

  @override
  Widget build(BuildContext context) {
    return AnimatedSwitcher(
      duration: OmiMotion.of(context).quick,
      child: done
          ? Container(
              key: const ValueKey('done'),
              width: 22,
              height: 22,
              decoration: BoxDecoration(color: OmiColors.success, shape: BoxShape.circle),
              child: Icon(Icons.check, size: 14, color: OmiColors.surface0),
            )
          : Container(
              key: const ValueKey('open'),
              width: 22,
              height: 22,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                border: Border.all(color: OmiColors.textTertiary, width: 1.5),
              ),
            ),
    );
  }
}
