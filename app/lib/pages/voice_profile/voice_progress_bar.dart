import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// "Keep talking…" filling toward a good voice sample, then a check mark and "Got your voice". Shared by
/// today's first-memory step and the guided one, so both show the reader the same progress.
class VoiceProgressBar extends StatelessWidget {
  const VoiceProgressBar({super.key, required this.progress, this.halfwayLabel});

  final ValueListenable<double> progress;

  /// Shown in place of "Keep talking…" once the bar is half full, so the reader feels close to done.
  /// Null keeps "Keep talking…" all the way (today's step).
  final String? halfwayLabel;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return ValueListenableBuilder<double>(
      valueListenable: progress,
      builder: (context, value, _) {
        final done = value >= 1;
        final label = done
            ? l10n.firstMemoryGotYourVoice
            : value >= 0.5 && halfwayLabel != null
                ? halfwayLabel!
                : l10n.firstMemoryKeepTalking;
        return Semantics(
          key: const Key('first_memory_voice_progress'),
          label: label,
          liveRegion: done,
          value: '${(value * 100).round()}%',
          child: ExcludeSemantics(
            // The label may take up to 60% of the width and wraps past it, so large text never runs off the
            // screen; at normal sizes it fits on one line and the bar fills the rest.
            child: LayoutBuilder(
              builder: (context, box) => Row(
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
                  if (done) ...[
                    Icon(Icons.check_circle_rounded, size: 16, color: OmiColors.success),
                    const SizedBox(width: OmiSpacing.xxs),
                  ],
                  ConstrainedBox(
                    constraints: BoxConstraints(maxWidth: box.maxWidth * 0.6),
                    child: Text(
                      label,
                      style: OmiType.caption.copyWith(color: done ? OmiColors.success : OmiColors.textSecondary),
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}
