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
    final captures = _currentCaptures;
    final capture = captures[key];
    if (capture == null || capture.end != null) return;
    // A retry may arrive after Process Now advanced the window.
    if (conversationId != null &&
        captures.values.any((prior) => prior.end != null && prior.endConversationId == conversationId)) {
      return;
    }
    capture.endConversationId = conversationId;
    capture.end = _start(HomeRowClockStartedClock.completedVisible);
  }

  void bindClose(HomeCaptureKey key, String conversationId) {
    final capture = _currentCaptures[key];
    if (capture == null) return;
    capture.conversationId ??= conversationId;
    if (capture.end != null) capture.endConversationId ??= conversationId;
  }

  _HomeClock _start(HomeRowClockStartedClock kind) {
    final started = _HomeClock(
      elapsedMs(),
      appState(),
      holdEnabled() ? HomeRowClockStartedHoldArm.held : HomeRowClockStartedHoldArm.unheld,
    );
    emit(HomeRowClockStarted(
      correlationId: started.id,
      journey: HomeRowClockStartedJourney.capture,
      surface: started.surface,
      holdArm: started.arm,
      clock: kind,
    ));
    return started;
  }

  bool observes(ServerConversation row, {required bool completed}) {
    final captures = _currentCaptures;
    return captures.entries.any((entry) =>
        (entry.value.speech?.pending == true && _matchesSpeech(entry, row)) ||
        (completed && entry.value.end?.pending == true && entry.value.endConversationId == row.id));
  }

  void rowRendered(ServerConversation row, {required bool completed, required int renderedAtMs}) {
    final captures = _currentCaptures;
    final speechMatches = captures.entries.where((entry) => _matchesSpeech(entry, row)).toList();
    // A row can span multiple windows of a continuous recording. Use an exact
    // close/End id when known, otherwise require an unambiguous lineage match.
    final exact = speechMatches.where((entry) => entry.value.matchingConversationId == row.id).toList();
    final matches = exact.isEmpty ? speechMatches : exact;
    if (matches.length == 1) {
      final capture = matches.single.value;
      final speech = capture.speech;
      if (speech != null && speech.pending && renderedAtMs >= speech.startedAtMs) {
        capture.conversationId ??= row.id;
        speech.pending = false;
        emit(HomeRowFirstVisible(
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
      if (capture.endConversationId != row.id || end == null || !end.pending || renderedAtMs < end.startedAtMs) {
        continue;
      }
      end.pending = false;
      emit(HomeRowCompletedVisible(
        correlationId: end.id,
        journey: HomeRowCompletedVisibleJourney.capture,
        surface: HomeRowCompletedVisibleSurface.values[end.surface.index],
        holdArm: HomeRowCompletedVisibleHoldArm.values[end.arm.index],
        elapsedMs: renderedAtMs - end.startedAtMs,
      ));
    }
  }

  bool _matchesSpeech(MapEntry<HomeCaptureKey, _HomeCapture> entry, ServerConversation row) {
    final capture = entry.value;
    final speechAt = capture.speechFrameAt;
    if (speechAt == null) return false;
    final conversationId = capture.matchingConversationId;
    if (conversationId != null) return conversationId == row.id;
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
  _HomeClock? end;

  String? get matchingConversationId => conversationId ?? endConversationId;
}

class _HomeClock {
  _HomeClock(this.startedAtMs, this.surface, this.arm);

  final EventCorrelation id = EventCorrelation.mint();
  final int startedAtMs;
  final HomeRowClockStartedSurface surface;
  final HomeRowClockStartedHoldArm arm;
  bool pending = true;
}
