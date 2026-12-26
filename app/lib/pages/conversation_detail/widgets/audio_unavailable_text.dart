import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The quiet sentence in the audio player's place, beside the round Ask button. Text only: there is
/// nothing to press. The page colour behind it keeps transcript lines from showing through.
class AudioUnavailableText extends StatelessWidget {
  const AudioUnavailableText({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      key: const ValueKey('detail_audio_unavailable'),
      constraints: const BoxConstraints(minHeight: 56),
      alignment: AlignmentDirectional.centerStart,
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm),
      decoration: BoxDecoration(color: OmiColors.surface0, borderRadius: OmiRadius.lgAll),
      child: Text(
        context.l10n.recordingAudioUnavailable,
        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
      ),
    );
  }
}
