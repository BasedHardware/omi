// Reliability experiment `summary_as_written`: finds the conversation of an End that was answered
// before its conversation existed, so the waiting requests of `fast_end_feedback` can start for it.

import 'dart:async';

import 'package:clock/clock.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';

/// An End the server stored before its conversation existed names no conversation, so nothing could be
/// waited for: the app learned of the summary from Home's next 15 s row re-read, and only while Home was
/// in front. The server writes that conversation within a second or two of the End and stamps it with
/// the End's instant (`v3_manual_cut_at`).
///
/// One seek per End. It looks at the rows the app already holds, then re-reads the recent rows at each
/// of [readAfter] (two bounded list reads at most) until a row carries the same End time, and hands that
/// row's id to [found] once. [check] lets any other row re-read (Home's own tick) complete the seek
/// without a read of its own. After [giveUpAfter] the seek ends; the app's polls carry on as before.
class StoredEndSummarySeek {
  StoredEndSummarySeek({
    required this.found,
    this.onExpired,
    this.readAfter = const [Duration(milliseconds: 1500), Duration(milliseconds: 2500)],
    this.giveUpAfter = const Duration(minutes: 2),
  });

  /// Delays between the End's answer and each re-read: 1.5 s after the answer, then 2.5 s later.
  final List<Duration> readAfter;
  final Duration giveUpAfter;
  final void Function()? onExpired;
  final void Function(String conversationId) found;

  DateTime? _cut;
  DateTime? _until;
  Timer? _timer;
  Timer? _expiry;
  Iterable<ServerConversation> Function()? _rows;
  Future<void> Function()? _readRecent;
  int _step = 0;
  int _run = 0;

  /// Re-reads this seek has made, for tests and for counting what an End costs.
  int reads = 0;

  bool get seeking => _cut != null;

  /// Whether [row] is the ended conversation of the End at [cut]. The server keeps microseconds and
  /// the phone sent milliseconds, so the two instants are compared within 2 ms.
  static bool closedAt(ServerConversation row, DateTime cut) {
    final closedAt = row.v3?.manualCutAt;
    return closedAt != null &&
        closedAt.difference(cut).abs() <= const Duration(milliseconds: 2) &&
        row.v3?.tileState != ConversationTileState.live &&
        row.status != ConversationStatus.in_progress;
  }

  void start(
    DateTime cut, {
    required Iterable<ServerConversation> Function() rows,
    required Future<void> Function() readRecent,
  }) {
    cancel();
    _cut = cut;
    _until = clock.now().add(giveUpAfter);
    _rows = rows;
    _readRecent = readRecent;
    _step = 0;
    reads = 0;
    _expiry = Timer(giveUpAfter, _expire);
    if (!check()) _arm();
  }

  void _arm() {
    if (_step >= readAfter.length) return;
    final run = _run;
    _timer = Timer(readAfter[_step], () async {
      _step++;
      // The immediate list read of the End, or Home's own, may already have brought the row.
      if (check() || run != _run) return;
      reads++;
      try {
        await _readRecent?.call();
        // A failed read is one lost chance; the next step, or Home's tick, looks again.
      } catch (_) {} // omi-ux-allow: silent-catch -- background look-up; Home's own row re-read still shows it
      if (run != _run || check()) return;
      _arm();
    });
  }

  /// Looks at the rows the app holds now. Returns whether the seek is over (found, expired or idle).
  bool check() {
    final cut = _cut;
    if (cut == null) return true;
    if (!clock.now().isBefore(_until!)) {
      _expire();
      return true;
    }
    for (final row in _rows!()) {
      if (closedAt(row, cut)) {
        cancel();
        found(row.id);
        return true;
      }
    }
    return false;
  }

  void _expire() {
    cancel();
    onExpired?.call();
  }

  void cancel() {
    _expiry?.cancel();
    _expiry = null;
    _run++;
    _timer?.cancel();
    _timer = null;
    _cut = null;
    _until = null;
    _rows = null;
    _readRecent = null;
  }
}
