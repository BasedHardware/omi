// Owns the speech and End latency clocks for mobile Standard batch capture.
// A row must have capture lineage and actually render before an outcome is emitted.
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';

typedef HomeCaptureKey = ({String recordingId, int windowRevision});

/// Tracks Standard batch capture windows, including ones that have no Home row yet.
class HomeRowTelemetry {
  HomeRowTelemetry({
    required this.elapsedMs,
    required this.appState,
    required this.holdEnabled,
    required this.identityEpoch,
    required this.emit,
  });

  final int Function() elapsedMs;
  final HomeRowClockStartedSurface Function() appState;
  final bool Function() holdEnabled;
  final int Function() identityEpoch;
  final void Function(RegisteredEvent) emit;

  final _captures = <HomeCaptureKey, _HomeCapture>{};
  int? _epoch;
  static const _maxWindows = 64;

  Map<HomeCaptureKey, _HomeCapture> get _currentCaptures {
    final epoch = identityEpoch();
    if (_epoch != epoch) {
      _captures.clear();
      _epoch = epoch;
    }
    return _captures;
  }

  void batchFrame(HomeCaptureKey key) {
    final captures = _currentCaptures;
    if (captures.containsKey(key)) return;
    if (captures.length >= _maxWindows) captures.remove(captures.keys.first);
    captures[key] = _HomeCapture();
  }

  void speech(HomeCaptureKey key, DateTime frameAt) {
    final capture = _currentCaptures[key];
    if (capture == null || capture.speech != null) return;
    capture.speechFrameAt = frameAt;
    capture.speech = _start(HomeRowClockStartedClock.firstVisible);
  }

  void endTap(HomeCaptureKey key, {String? conversationId}) {
    beginEndTap(key, conversationId: conversationId)?.call(true);
  }

  /// Snapshot the tap now, then publish only if Finish expects a Home result.
  void Function(bool)? beginEndTap(HomeCaptureKey key, {String? conversationId}) {
    final captures = _currentCaptures;
    final capture = captures[key];
    if (capture == null || capture.end != null) return null;
    // A retry may arrive after Process Now advanced the window.
    if (conversationId != null &&
        captures.values.any((prior) => prior.end != null && prior.endConversationId == conversationId)) {
      return null;
    }
    final end = _EndClock(_snapshot());
    capture.endConversationId = conversationId;
    capture.end = end;
    return (expectsResult) {
      if (!identical(_currentCaptures[key], capture) || !identical(capture.end, end) || end.confirmed) return;
      if (!expectsResult) {
        capture.end = null;
        capture.endConversationId = null;
        return;
      }
      end.confirmed = true;
      _emitStart(end.clock, HomeRowClockStartedClock.completedVisible);
      _emitEndIfRendered(end);
    };
  }

  void bindClose(HomeCaptureKey key, String conversationId) {
    final capture = _currentCaptures[key];
    if (capture == null) return;
    capture.conversationId ??= conversationId;
    if (capture.end != null) capture.endConversationId ??= conversationId;
  }

  _HomeClock _snapshot() => _HomeClock(
        elapsedMs(),
        appState(),
        holdEnabled() ? HomeRowClockStartedHoldArm.held : HomeRowClockStartedHoldArm.unheld,
      );

  _HomeClock _start(HomeRowClockStartedClock kind) {
    final started = _snapshot();
    _emitStart(started, kind);
    return started;
  }

  void _emitStart(_HomeClock started, HomeRowClockStartedClock kind) {
    _emit(HomeRowClockStarted(
      correlationId: started.id,
      journey: HomeRowClockStartedJourney.capture,
      surface: started.surface,
      holdArm: started.arm,
      clock: kind,
    ));
  }

  void _emit(RegisteredEvent event) {
    try {
      emit(event);
    } catch (_) {
      // Analytics must never affect capture, Finish or painting Home.
    }
  }

  bool _represents(ServerConversation row, String? id) =>
      id != null && (row.id == id || row.captureGroup?.members.any((member) => member.id == id) == true);

  bool observes(ServerConversation row, {required bool completed}) {
    final captures = _currentCaptures;
    return captures.entries.any((entry) =>
        (entry.value.speech?.pending == true && _matchesSpeech(entry, row)) ||
        (completed && entry.value.end?.awaitingRender == true && _represents(row, entry.value.endConversationId)));
  }

  void rowRendered(ServerConversation row, {required bool completed, required int renderedAtMs}) {
    final captures = _currentCaptures;
    final speechMatches =
        captures.entries.where((entry) => entry.value.speech?.pending == true && _matchesSpeech(entry, row)).toList();
    // A row can span multiple windows of a continuous recording. Use an exact
    // close/End id when known, otherwise require an unambiguous lineage match.
    final exact = speechMatches.where((entry) => _represents(row, entry.value.matchingConversationId)).toList();
    final matches = exact.isEmpty ? speechMatches : exact;
    if (matches.length == 1) {
      final speech = matches.single.value.speech!;
      if (renderedAtMs >= speech.startedAtMs) {
        speech.pending = false;
        _emit(HomeRowFirstVisible(
          correlationId: speech.id,
          journey: HomeRowFirstVisibleJourney.capture,
          surface: HomeRowFirstVisibleSurface.values[speech.surface.index],
          holdArm: HomeRowFirstVisibleHoldArm.values[speech.arm.index],
          elapsedMs: renderedAtMs - speech.startedAtMs,
        ));
      }
    }
    if (!completed) return;
    for (final capture in captures.values) {
      final end = capture.end;
      if (end == null ||
          end.renderedAtMs != null ||
          !_represents(row, capture.endConversationId) ||
          renderedAtMs < end.clock.startedAtMs) {
        continue;
      }
      end.renderedAtMs = renderedAtMs;
      _emitEndIfRendered(end);
    }
  }

  void _emitEndIfRendered(_EndClock end) {
    final renderedAtMs = end.renderedAtMs;
    if (!end.confirmed || renderedAtMs == null) return;
    final clock = end.clock;
    _emit(HomeRowCompletedVisible(
      correlationId: clock.id,
      journey: HomeRowCompletedVisibleJourney.capture,
      surface: HomeRowCompletedVisibleSurface.values[clock.surface.index],
      holdArm: HomeRowCompletedVisibleHoldArm.values[clock.arm.index],
      elapsedMs: renderedAtMs - clock.startedAtMs,
    ));
  }

  bool _matchesSpeech(MapEntry<HomeCaptureKey, _HomeCapture> entry, ServerConversation row) {
    final capture = entry.value;
    final speechAt = capture.speechFrameAt;
    if (speechAt == null) return false;
    final conversationId = capture.matchingConversationId;
    if (conversationId != null) return _represents(row, conversationId);
    final recordingId = entry.key.recordingId;
    final v3 = row.v3;
    if (row.id != recordingId &&
        v3?.recordingIds.contains(recordingId) != true &&
        v3?.recordingPieces.any((piece) => piece.recordingId == recordingId) != true) {
      return false;
    }
    // Wall time is only used to identify which part of a continuous recording
    // this row spans. The emitted latency uses the device-relative clock.
    final start = row.startedAt;
    final end = row.finishedAt;
    return start != null && !speechAt.isBefore(start) && (end == null || !speechAt.isAfter(end));
  }
}

class _HomeCapture {
  DateTime? speechFrameAt;
  String? conversationId;
  String? endConversationId;
  _HomeClock? speech;
  _EndClock? end;

  String? get matchingConversationId => conversationId ?? endConversationId;
}

class _EndClock {
  _EndClock(this.clock);

  final _HomeClock clock;
  bool confirmed = false;
  int? renderedAtMs;

  bool get awaitingRender => renderedAtMs == null;
}

class _HomeClock {
  _HomeClock(this.startedAtMs, this.surface, this.arm);

  final EventCorrelation id = EventCorrelation.mint();
  final int startedAtMs;
  final HomeRowClockStartedSurface surface;
  final HomeRowClockStartedHoldArm arm;
  bool pending = true;
}
