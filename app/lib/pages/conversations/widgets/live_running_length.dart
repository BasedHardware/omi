import 'package:clock/clock.dart';
import 'package:flutter/widgets.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/episodes/live_episode_clock.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/ui/format/omi_duration.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// How long a conversation in progress has run: from its start to now, moving every second. The
/// stored-speech length it replaces stood still between two transcribed pieces and read as a stuck
/// stopwatch. It keeps counting through silence; the conversation closes after five minutes of it.
/// [builder] gets '' when the start is unknown or still ahead.
class LiveRunningLength extends StatelessWidget {
  const LiveRunningLength({super.key, required this.startedAt, required this.builder});

  factory LiveRunningLength.forConversation(
    BuildContext context, {
    required ServerConversation conversation,
    required Widget Function(BuildContext context, String length) builder,
  }) {
    // Home and detail receive different projections of the same window. Prefer the shared
    // live read for both the start and provenance so a detail refresh cannot move only its clock.
    final live = context.select<ConversationsV3Provider?, ServerConversation?>((provider) {
          final current = provider?.live;
          return current?.id == conversation.id ? current : null;
        }) ??
        conversation;
    final localStart = context.select<CaptureProvider?, DateTime?>((capture) {
      if (capture == null || capture.liveCaptureSource == null) return null;
      // The window's start, not the recording's: one pendant recording carries every conversation it
      // streams through, so its own start would count the earlier ones too.
      final start = capture.liveWindowStartedAt;
      if (start == null) return null;
      final sources = live.v3?.recordingIds ?? const <String>[];
      final verified = capture.verifiedLiveServerRecordingId;
      // A verified Listen ID takes precedence over a client ID. A window may
      // still reference the just-closed recording while Listen rotates it.
      final recording = verified ?? capture.activeRecordingId;
      if (recording == null || capture.hasClosedServerRecording(recording) || !sources.contains(recording)) {
        return null;
      }
      // After a close, the server may roll empty windows without telling the phone; the conversation
      // in progress then starts at its own server start, never before the last close the phone saw.
      // The first window keeps the recording's start, which the server's start can trail.
      final serverStart = live.startedAt;
      final rolled = start != capture.liveCaptureStartedAt;
      return rolled && serverStart != null && serverStart.isAfter(start) ? serverStart : start;
    });
    return LiveRunningLength(startedAt: localStart ?? live.startedAt, builder: builder);
  }

  final DateTime? startedAt;
  final Widget Function(BuildContext context, String length) builder;

  /// Reads `package:clock`, so `withClock` fixes it in tests; tests may also replace it.
  static DateTime Function() now = _clockNow;

  static DateTime _clockNow() => clock.now();

  static String label(DateTime? startedAt, DateTime now, AppLocalizations l10n) {
    if (startedAt == null) return '';
    final seconds = now.difference(startedAt).inSeconds;
    return seconds <= 0 ? '' : OmiDuration.live(seconds, l10n);
  }

  @override
  Widget build(BuildContext context) => LiveEpisodeClock(
        clock: () => now(),
        builder: (context, time) => builder(context, label(startedAt, time, context.l10n)),
      );
}
