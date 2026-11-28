// Experimental design: a live conversation's length as a running clock; owns only that label.

import 'package:flutter/widgets.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/episodes/live_episode_clock.dart';
import 'package:omi/ui/format/omi_duration.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// How long a conversation in progress has run: from its start to now, moving every second. The
/// stored-speech length it replaces stood still between two transcribed pieces and read as a stuck
/// stopwatch. It keeps counting through silence; the conversation closes after five minutes of it.
/// [builder] gets '' when the start is unknown or still ahead.
class LiveRunningLength extends StatelessWidget {
  const LiveRunningLength({super.key, required this.startedAt, required this.builder});

  final DateTime? startedAt;
  final Widget Function(BuildContext context, String length) builder;

  /// Tests set the clock.
  static DateTime Function() now = DateTime.now;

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
