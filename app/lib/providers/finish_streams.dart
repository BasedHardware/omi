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
  final ended = Completer<void>();
  final sections = <String>[];
  String route = 'unknown';
  String? resolved;
  bool painted = false;
}

/// Each Finish follows its own authoritative writer. Previews stay in memory and never enter the row cache.
class FinishStreams {
  FinishStreams(
      {required this.active, required this.changed, FinishOpener? open, this.read = getConversationDetailReadResult})
      : open = open ?? _open;

  final bool Function() active;
  final void Function() changed;
  final FinishOpener open;
  final Future<ConversationByIdResult> Function(String) read;
  final _runs = <String, _Run>{};

  Future<void>? following(ServerConversation row) {
    if (!active()) return null;
    for (final entry in _runs.entries) {
      final run = entry.value;
      if (!run.ended.isCompleted &&
          (run.resolved == row.id ||
              (run.resolved == null && (row.id == entry.key || row.v3?.recordingIds.contains(entry.key) == true)))) {
        return run.ended.future;
      }
    }
    return null;
  }

  String? preview(String id) {
    if (!active()) return null;
    for (final entry in _runs.entries) {
      final run = entry.value;
      if ((run.resolved ?? entry.key) == id && run.sections.isNotEmpty) return run.sections.join('\n\n');
    }
    return null;
  }

  void clear() {
    for (final run in _runs.values) {
      if (!run.cancel.isCompleted) run.cancel.complete();
    }
    _runs.clear();
  }

  bool start(String id, DateTime tap, Future<void> Function(String, ConversationByIdResult) apply) {
    if (!active() || _runs[id]?.tap == tap) return false;
    final prior = _runs.remove(id);
    if (prior != null && !prior.cancel.isCompleted) prior.cancel.complete();
    if (_runs.length >= 32) {
      final oldest = _runs.remove(_runs.keys.first)!;
      if (!oldest.cancel.isCompleted) oldest.cancel.complete();
    }
    final run = _runs[id] = _Run(tap);
    unawaited(_follow(id, run, apply));
    return true;
  }

  Future<void> _follow(String id, _Run run, Future<void> Function(String, ConversationByIdResult) apply) async {
    bool current() => active() && identical(_runs[id], run);
    try {
      await for (final event in open(id, run.tap, run.cancel.future, current)) {
        if (!current()) return;
        if (event is SummarySection) {
          if (event.conversationId != null && event.conversationId != run.resolved) {
            run.sections.clear();
            run.resolved = event.conversationId;
          }
          if (event.markdown.trim().isNotEmpty && !run.sections.contains(event.markdown)) {
            run.sections.add(event.markdown);
            changed();
          }
          continue;
        }
        // Release provisional content before waiting on transport cancellation or a final read.
        if (run.sections.isNotEmpty) {
          run.sections.clear();
          changed();
        }
        if (event is SummaryDone && event.conversationId != null) {
          final target = event.conversationId!;
          run.route = event.route ?? 'unknown';
          run.resolved = target;
          // The done frame is a commit notification. Read the complete current row once,
          // including its visibility, lineage and title lock, before updating Home.
          final result = await read(target);
          if (current() && result.item?.id == target && _canShow(result.item!)) await apply(target, result);
        }
        return;
      }
    } catch (_) {
      // An open detail page re-reads the committed row on completion. Home retains ordinary sync.
      if (current()) run.sections.clear();
      if (current()) changed();
    } finally {
      run.ended.complete();
      if (current() && run.sections.isNotEmpty) {
        run.sections.clear();
        changed();
      }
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
