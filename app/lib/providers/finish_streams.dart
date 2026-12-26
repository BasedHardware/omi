// Follow the single notes pass for an accepted Finish and measure its first Home paint.
// Transient sections belong to the current account and are never written to the row cache.
import 'dart:async';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/services/conversation_summary_stream.dart';

typedef FinishOpener = Stream<SummaryStreamEvent> Function(
    String id, DateTime tap, Future<void> cancel, bool Function() active);

Stream<SummaryStreamEvent> _open(String id, DateTime tap, Future<void> cancel, bool Function() active) =>
    streamConversationSummary(id, finishTap: tap, cancelSignal: cancel, canDispatch: active);

class _Run {
  _Run(this.tap);
  final DateTime tap;
  final cancel = Completer<void>();
  late final FinishFeed feed;
  void stop() {
    if (!cancel.isCompleted) cancel.complete();
    feed.close();
  }

  String route = 'unknown';
  String? resolved;
  bool painted = false;
}

/// Each Finish follows its own authoritative writer. Previews stay in memory and never enter the row cache.
class FinishStreams {
  FinishStreams({required this.active, FinishOpener? open, this.read = getConversationDetailReadResult})
      : open = open ?? _open;

  final bool Function() active;
  final FinishOpener open;
  final Future<ConversationByIdResult> Function(String) read;
  final _runs = <String, _Run>{};

  void clear() {
    for (final run in _runs.values) {
      run.stop();
    }
    _runs.clear();
  }

  bool start(
      String id, DateTime tap, Future<void> Function(String, ConversationByIdResult, {required bool settled}) apply) {
    if (!active() || _runs[id]?.tap == tap) return false;
    _runs.remove(id)?.stop();
    if (_runs.length >= 32) _runs.remove(_runs.keys.first)?.stop();
    final run = _runs[id] = _Run(tap);
    bool current() => active() && identical(_runs[id], run);
    run.feed = FinishFeed(current)..bind(id);
    unawaited(_follow(id, run, apply));
    return true;
  }

  Future<void> _follow(
      String id, _Run run, Future<void> Function(String, ConversationByIdResult, {required bool settled}) apply) async {
    final feed = run.feed;
    try {
      await for (final event in open(id, run.tap, run.cancel.future, feed.active)) {
        if (!feed.active()) return;
        if (event is SummarySection) {
          final target = event.conversationId;
          if (target == null || event.markdown.trim().isEmpty) continue;
          if (run.resolved != null && run.resolved != target) return;
          final first = run.resolved == null;
          run.resolved = target;
          feed.bind(target);
          // A live page switches to its existing renderer on the first verified writing row.
          if (first) {
            final result = await read(target);
            final row = result.item;
            if (!feed.active() || result.inaccessible) return;
            if (row != null) {
              if (row.id != target || row.isLocked || row.isHiddenFromDefaultList) return;
              if (row.v3?.tileState == ConversationTileState.writing) await apply(target, result, settled: false);
            }
          }
          if (feed.active()) feed.section(event);
          continue;
        }
        if (event is SummaryDone && event.conversationId != null) {
          final target = event.conversationId!;
          if (run.resolved != null && run.resolved != target) return;
          run.route = event.route ?? 'unknown';
          run.resolved = target;
          feed.bind(target);
          feed.close(event);
          final result = await read(target);
          if (feed.active() && result.item?.id == target && _canShow(result.item!)) {
            await apply(target, result, settled: true);
          }
        } else {
          feed.close(event);
        }
        return;
      }
    } catch (_) {
      // The shipped renderer owns retry. Home retains ordinary sync.
      feed.close(const SummaryFailed('finish_unavailable'));
    } finally {
      feed.close();
    }
  }

  bool _canShow(ServerConversation row) =>
      !row.isLocked &&
      !row.isHiddenFromDefaultList &&
      row.v3?.tileState == ConversationTileState.done &&
      (row.structured.sections.isNotEmpty || row.structured.overview.trim().isNotEmpty);

  _Run? _match(ServerConversation row) {
    if (!active() || _runs.isEmpty || !_canShow(row)) return null;
    for (final entry in _runs.entries) {
      final run = entry.value;
      if (run.painted) continue;
      if (run.resolved == row.id ||
          (run.resolved == null && (entry.key == row.id || row.v3?.recordingIds.contains(entry.key) == true))) {
        return run;
      }
    }
    return null;
  }

  bool observes(ServerConversation row) => _match(row) != null;

  Map<String, Object>? painted(ServerConversation row, DateTime at) {
    final run = _match(row);
    if (run == null) return null;
    run.painted = true;
    return {
      'finish_tap_ms': run.tap.millisecondsSinceEpoch,
      'elapsed_ms': at.difference(run.tap).inMilliseconds,
      'route': run.route
    };
  }
}
