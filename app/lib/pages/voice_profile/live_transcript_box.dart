import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The words as they come in, in a box that is there from the start: a sound meter and a
/// placeholder until the first words arrive, then only the end of the text, earlier lines fading out.
class LiveTranscriptBox extends StatelessWidget {
  const LiveTranscriptBox({
    super.key,
    required this.text,
    required this.level,
    required this.listening,
    required this.source,
    this.earlier,
  });

  final ValueListenable<String> text;
  final ValueListenable<double> level;
  final bool listening;

  /// "Listening through your Omi" or "... phone": where the words come from.
  final String source;

  /// True while [text] is an earlier answer shown again, not words being heard now: it shows in grey,
  /// and turns the usual color once new words arrive. Null: always the usual color.
  final ValueListenable<bool>? earlier;

  Widget _words(String value) {
    final earlier = this.earlier;
    Text words(bool old) => Text(
          value,
          style: OmiType.body.copyWith(height: 1.45, color: old ? OmiColors.textSecondary : null),
        );
    if (earlier == null) return words(false);
    return ValueListenableBuilder<bool>(valueListenable: earlier, builder: (context, old, _) => words(old));
  }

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
              // Wraps at the largest text sizes instead of running past the box.
              Flexible(child: Text(source, style: OmiType.caption.copyWith(color: OmiColors.textTertiary))),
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
                          child: _words(value),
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
  Widget build(BuildContext context) => ExcludeSemantics(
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
