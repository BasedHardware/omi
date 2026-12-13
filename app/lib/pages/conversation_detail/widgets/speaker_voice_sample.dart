// Speaker voice clips for the naming sheet: talk time and up to three short clips per speaker,
// chosen from lines whose start maps into captured audio, so people can be named by voice.
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/audio/conversation_playback_controller.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// One short stretch of a speaker's voice the reader can play to recognise them.
@immutable
class SpeakerClip {
  const SpeakerClip({required this.segmentId, required this.start, required this.end, required this.text});

  final String segmentId;

  /// Wall-clock seconds, the transcript's timeline.
  final double start;
  final double end;
  final String text;

  double get seconds => end - start;
}

/// How long a speaker talked and a few clips of their voice, from transcript segment times.
@immutable
class SpeakerVoiceSample {
  const SpeakerVoiceSample({required this.talkSeconds, required this.clips});

  /// Sum of the speaker's line lengths. Lines from several recordings of a capture count too:
  /// their clocks differ, but each line's length does not.
  final double talkSeconds;

  /// In the order they were said.
  final List<SpeakerClip> clips;

  /// Clips run at most this long, so a sample is quick to hear.
  static const double maxClipSeconds = 8;

  /// Lines shorter than this ("Yeah.") rarely carry enough voice to recognise; they are used only
  /// when the speaker has nothing longer.
  static const double minClipSeconds = 1.5;

  /// [lines] are one voice's lines. Clips are drawn only from lines in [playable] (the lines on
  /// this conversation's player clock) and whose start passes [playableAt] (captured audio there),
  /// when given: the longest lines, as they carry the most voice, up to [maxClips], then put back
  /// in time order.
  static SpeakerVoiceSample from(
    Iterable<TranscriptSegment> lines, {
    Set<String>? playable,
    bool Function(double wallSeconds)? playableAt,
    int maxClips = 3,
  }) {
    var talk = 0.0;
    final candidates = <TranscriptSegment>[];
    for (final line in lines) {
      final length = line.end - line.start;
      if (!length.isFinite || length <= 0) continue;
      talk += length;
      if ((playable == null || playable.contains(line.id)) && (playableAt == null || playableAt(line.start))) {
        candidates.add(line);
      }
    }
    final longEnough = candidates.where((line) => line.end - line.start >= minClipSeconds).toList();
    final pool = longEnough.isNotEmpty ? longEnough : candidates;
    pool.sort((a, b) {
      final byLength = (b.end - b.start).compareTo(a.end - a.start);
      return byLength != 0 ? byLength : a.start.compareTo(b.start);
    });
    final chosen = pool.take(math.max(0, maxClips)).toList()..sort((a, b) => a.start.compareTo(b.start));
    return SpeakerVoiceSample(
      talkSeconds: talk,
      clips: [
        for (final line in chosen)
          SpeakerClip(
            segmentId: line.id,
            start: line.start,
            end: math.min(line.end, line.start + maxClipSeconds),
            text: line.text.trim(),
          ),
      ],
    );
  }
}

/// "Talk time 4m 12s" and, when the conversation has a player, the speaker's clips: play one to
/// hear the voice, tap again to stop. A clip pauses by itself at its end.
///
/// Clips are offered only where the player can start them ([ConversationPlaybackController.canPlayAt]):
/// a line whose start has no captured audio is left out, and with no wall map there are none. While
/// no player is mounted (the page drops it while the keyboard is up) the rows stay, disabled.
class SpeakerVoiceSampleSection extends StatelessWidget {
  const SpeakerVoiceSampleSection({super.key, required this.lines, this.playableIds, this.playback});

  /// One voice's lines.
  final Iterable<TranscriptSegment> lines;

  /// Lines on [playback]'s clock; null treats every line as on it.
  final Set<String>? playableIds;

  /// The detail page's player; null (a live capture, no audio) shows the talk time alone.
  final ConversationPlaybackController? playback;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final playback = this.playback;
    final talk = SpeakerVoiceSample.from(lines, maxClips: 0).talkSeconds;
    if (talk <= 0) return const SizedBox.shrink();
    return Column(
      key: const Key('speaker_voice_sample'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          l10n.speakerTalkTime(OmiDuration.compact(talk.round(), l10n)),
          key: const Key('speaker_talk_time'),
          style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
        ),
        if (playback != null)
          ListenableBuilder(
            listenable: Listenable.merge([playback, playback.activeClip]),
            builder: (context, _) {
              final canPlay = playback.canPlay;
              // Unmounted, the player cannot say which starts map; keep the rows (disabled) so the
              // sheet does not jump while a name is typed.
              final clips = SpeakerVoiceSample.from(
                lines,
                playable: playableIds,
                playableAt: canPlay ? playback.canPlayAt : null,
              ).clips;
              if (clips.isEmpty) return const SizedBox.shrink();
              final failure = playback.playbackFailed
                  ? l10n.playbackAudioLoadFailed
                  : (playback.clipFailed ? l10n.playbackAudioUnavailable : null);
              return Padding(
                padding: const EdgeInsets.only(top: OmiSpacing.xs),
                child: Column(
                  children: [
                    for (final clip in clips) _ClipRow(clip: clip, playback: playback, enabled: canPlay),
                    if (failure != null)
                      Padding(
                        padding: const EdgeInsets.only(top: OmiSpacing.xxs),
                        child: Text(
                          failure,
                          key: const Key('speaker_clip_failed'),
                          style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                        ),
                      ),
                  ],
                ),
              );
            },
          ),
      ],
    );
  }
}

class _ClipRow extends StatelessWidget {
  const _ClipRow({required this.clip, required this.playback, required this.enabled});

  final SpeakerClip clip;
  final ConversationPlaybackController playback;

  /// A player is mounted that can start the clip.
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final active = playback.activeClip.value;
    final playing = active != null && active.start == clip.start && active.end == clip.end;
    // Started but the audio has not begun yet (first load, a seek in flight).
    final starting = enabled && playing && !playback.isPlaying;
    final at = OmiDuration.offset(clip.start);
    return Padding(
      key: Key('speaker_clip_${clip.segmentId}'),
      padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xxs),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (starting)
            const SizedBox.square(
              dimension: kOmiMinTapTarget,
              child: Center(child: OmiSpinner(size: OmiSpinnerSize.small)),
            )
          else
            OmiIconButton.filled(
              key: Key('speaker_clip_play_${clip.segmentId}'),
              icon: Icon(playing ? Icons.stop_rounded : Icons.play_arrow_rounded, size: 20),
              label: playing ? l10n.speakerClipStop : l10n.speakerClipPlay(at),
              fillColor: OmiColors.surface2,
              onPressed: !enabled
                  ? null
                  : () {
                      OmiHaptics.light();
                      playing ? playback.stopClip() : playback.playClip(clip.start, clip.end);
                    },
            ),
          const SizedBox(width: OmiSpacing.xs),
          Expanded(
            child: Padding(
              padding: const EdgeInsets.only(top: OmiSpacing.xxs),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '$at · ${OmiDuration.compact(clip.seconds.round(), l10n)}',
                    style: OmiType.caption.copyWith(
                      color: OmiColors.textTertiary,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    clip.text,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: OmiType.subhead.copyWith(color: playing ? OmiColors.textPrimary : OmiColors.textSecondary),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
