// Matches a conversation to recording files the phone still holds and lays them on the same
// wall-clock map the server artifact uses, so local playback keeps tap-to-seek and follow exact.
import 'dart:math' as math;

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/audio/audio_timeline_mapper.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart' show walTimerStartPlausible;

/// How much of a conversation the phone's own recordings cover.
enum LocalAudioCoverage { none, partial, full }

/// One recording file placed on the conversation's wall clock: [wallOffset] seconds from the
/// conversation's start (the transcript's timeline), [seconds] long, starting [skipSeconds] into
/// the file (its head was outside the conversation, or overlapped the file before it).
class LocalAudioPart {
  const LocalAudioPart({required this.wal, required this.wallOffset, required this.seconds, this.skipSeconds = 0});

  final Wal wal;
  final double wallOffset;
  final double seconds;
  final double skipSeconds;
}

/// The phone's recordings of one conversation, placed on its wall clock exactly as the server's
/// playback artifact is: one span per recording file, silence inside a file kept, gaps between
/// files collapsed (`backend/utils/sync/playback.py`, `build_conversation_playback_artifact`). The
/// transcript's tap-to-seek and follow read the same [AudioTimelineMapper] either way.
///
/// Partial coverage plays from the server (ruling David 2026-11-29): only [LocalAudioCoverage.full]
/// produces [parts].
class LocalConversationAudio {
  const LocalConversationAudio._(this.coverage, this.parts);

  static const none = LocalConversationAudio._(LocalAudioCoverage.none, []);

  /// Matched, but a file is gone from disk: the server plays.
  static const partialMissingFile = LocalConversationAudio._(LocalAudioCoverage.partial, []);

  final LocalAudioCoverage coverage;

  /// The files to play, in order; empty unless [coverage] is full.
  final List<LocalAudioPart> parts;

  /// Wall offset to playback offset, in the server's span shape.
  List<ConversationAudioSpan> get spans {
    final spans = <ConversationAudioSpan>[];
    var offset = 0.0;
    for (final part in parts) {
      spans.add(ConversationAudioSpan(
        fileId: 'local:${part.wal.id}',
        wallOffset: part.wallOffset,
        artifactOffset: offset,
        len: part.seconds,
      ));
      offset += part.seconds;
    }
    return spans;
  }

  /// The audio actually heard.
  double get seconds => parts.fold(0.0, (total, part) => total + part.seconds);

  /// Share of transcript speech that must be covered for the phone to play the conversation.
  static const minimumSpeechCoverage = 0.98;

  /// How far around the conversation's window an unstamped recording may start or end.
  static const windowSlackSeconds = 5;

  /// Drift guard (DESIGN §4.4): local audio must match the server's captured length within this
  /// share, or, without one, start and end within [edgeToleranceSeconds] of the conversation.
  static const capturedDurationTolerance = 0.02;
  static const edgeToleranceSeconds = 2.0;

  /// Parts shorter than this after trimming add nothing audible.
  static const _minimumPartSeconds = 0.05;

  /// Matches [conversation] against the ledger's [wals]. Only files owned by [ownerUid] count
  /// (CUSTODY invariant 3: owner before anything, including playback); the caller confirms each
  /// file still exists. Pure: it reads, never changes, a WAL.
  static LocalConversationAudio match(ServerConversation conversation, Iterable<Wal> wals,
          {required String? ownerUid}) =>
      matchCandidates(conversation, candidates(conversation, wals, ownerUid: ownerUid));

  /// The files in [wals] that may hold [conversation]'s audio, in one pass with no intermediate
  /// list: the owner and the stamp or time window reject nearly every row in a few field reads
  /// before the playability checks run (a phone ledger holds thousands of rows).
  ///
  /// Stamped files are the conversation's own lineage (live snapshot cut, on-device result).
  /// Unstamped audio (drained or offline uploads that the server binds by time, and pendant
  /// playback copies, which are never stamped) joins them by a trusted clock only: never an
  /// app-estimated one, never a file stamped to another conversation.
  static List<Wal> candidates(ServerConversation conversation, Iterable<Wal> wals, {required String? ownerUid}) {
    if (ownerUid == null || ownerUid.isEmpty) return const [];
    final window = playbackWindow(conversation);
    return [
      for (final wal in wals)
        if (isCandidate(wal, ownerUid, conversation.id, window.start, window.end)) wal,
    ];
  }

  static ({double start, double end}) playbackWindow(ServerConversation conversation) {
    final start = (conversation.startedAt ?? conversation.createdAt).millisecondsSinceEpoch / 1000;
    return (start: start - windowSlackSeconds, end: _endSeconds(conversation, start) + windowSlackSeconds);
  }

  /// Shared by the warm pass and the SQLite reader. Keep subsecond boundaries
  /// here even though the index uses whole seconds for its initial selection.
  static bool isCandidate(Wal wal, String ownerUid, String id, double windowStart, double windowEnd) =>
      wal.ownerUid == ownerUid &&
      (_stampedFor(wal, id) ||
          (wal.timerStart < windowEnd &&
              wal.timerStart + wal.seconds > windowStart &&
              wal.conversationId == null &&
              wal.onDeviceConversation == null &&
              wal.clockRun == null &&
              walTimerStartPlausible(wal.timerStart))) &&
      _playable(wal, ownerUid);

  /// Places files chosen by [LocalConversationAudio.candidates] on [conversation]'s wall clock.
  static LocalConversationAudio matchCandidates(ServerConversation conversation, List<Wal> candidates) {
    final start = conversation.startedAt ?? conversation.createdAt;
    final startSeconds = start.millisecondsSinceEpoch / 1000;
    final endSeconds = _endSeconds(conversation, startSeconds);
    if (candidates.isEmpty) return none;

    // One device per conversation: never interleave a phone copy and its pendant twin.
    final byDevice = <String, int>{};
    for (final wal in candidates) {
      byDevice.update(wal.device, (s) => s + wal.seconds, ifAbsent: () => wal.seconds);
    }
    final device = byDevice.entries.reduce((a, b) => b.value > a.value ? b : a).key;
    final ordered = candidates.where((wal) => wal.device == device).toList()
      ..sort((a, b) => a.timerStart.compareTo(b.timerStart));

    // Each file is clipped to the conversation's window, and a head that overlaps the file before
    // it (a retry copy, a re-download, a rolling-file boundary) is trimmed, never played twice.
    final windowEnd = _windowEndSeconds(conversation, startSeconds, endSeconds);
    final parts = <LocalAudioPart>[];
    var lastEnd = 0.0;
    for (final wal in ordered) {
      var from = wal.timerStart - startSeconds;
      var to = from + wal.seconds;
      var skip = 0.0;
      final head = math.max(lastEnd, 0.0);
      if (from < head) {
        skip = head - from;
        from = head;
      }
      if (to > windowEnd) to = windowEnd;
      if (to - from < _minimumPartSeconds) continue;
      parts.add(LocalAudioPart(wal: wal, wallOffset: from, seconds: to - from, skipSeconds: skip));
      lastEnd = to;
    }
    if (parts.isEmpty) return none;

    var coverage = _coverage(conversation, parts, startSeconds);
    if (coverage == LocalAudioCoverage.full && !_withinDriftGuard(conversation, parts, windowEnd)) {
      coverage = LocalAudioCoverage.partial;
    }
    return coverage == LocalAudioCoverage.full
        ? LocalConversationAudio._(coverage, parts)
        : LocalConversationAudio._(coverage, const []);
  }

  /// The conversation's wall-clock end, relative to its start: when it finished, or its last
  /// transcript line if that runs later.
  static double _windowEndSeconds(ServerConversation conversation, double startSeconds, double endSeconds) {
    final segments = conversation.transcriptSegments;
    final lastLine = segments.isEmpty ? 0.0 : segments.map((s) => s.end).reduce(math.max);
    return math.max(endSeconds - startSeconds, lastLine);
  }

  /// Local clocks drift from the server's; a local timeline that disagrees plays from the server.
  static bool _withinDriftGuard(ServerConversation conversation, List<LocalAudioPart> parts, double windowEnd) {
    final local = parts.fold(0.0, (total, part) => total + part.seconds);
    final captured = conversation.conversationAudio?.capturedDuration ?? 0;
    if (captured > 0) return (local - captured).abs() <= captured * capturedDurationTolerance;
    final first = parts.first;
    final last = parts.last;
    return first.wallOffset <= edgeToleranceSeconds &&
        last.wallOffset + last.seconds >= windowEnd - edgeToleranceSeconds;
  }

  static bool _playable(Wal wal, String ownerUid) =>
      wal.ownerUid == ownerUid &&
      wal.storage == WalStorage.disk &&
      (wal.filePath?.isNotEmpty ?? false) &&
      wal.seconds > 0 &&
      (wal.codec == BleAudioCodec.opus || wal.codec == BleAudioCodec.opusFS320 || wal.codec == BleAudioCodec.pcm16) &&
      wal.status != WalStatus.corrupted &&
      wal.status != WalStatus.unsupportedAudio;

  static bool _stampedFor(Wal wal, String conversationId) =>
      wal.conversationId == conversationId || wal.onDeviceConversation?['id'] == conversationId;

  static double _endSeconds(ServerConversation conversation, double startSeconds) {
    final finished = conversation.finishedAt;
    if (finished != null) return finished.millisecondsSinceEpoch / 1000;
    final segments = conversation.transcriptSegments;
    final lastEnd = segments.isEmpty ? 0.0 : segments.map((s) => s.end).reduce(math.max);
    return startSeconds + lastEnd;
  }

  /// Full when every transcript line starts inside local audio and at least
  /// [minimumSpeechCoverage] of transcript speech is covered; without a transcript, when the files
  /// cover that share of the conversation's window.
  static LocalAudioCoverage _coverage(
      ServerConversation conversation, List<LocalAudioPart> parts, double startSeconds) {
    bool covers(double wall) => parts.any((p) => wall >= p.wallOffset && wall < p.wallOffset + p.seconds);
    double coveredWithin(double from, double to) {
      var covered = 0.0;
      for (final p in parts) {
        final overlap = math.min(to, p.wallOffset + p.seconds) - math.max(from, p.wallOffset);
        if (overlap > 0) covered += overlap;
      }
      return covered;
    }

    final segments = conversation.transcriptSegments.where((s) => s.start >= 0 && s.end > s.start).toList();
    if (segments.isNotEmpty) {
      var speech = 0.0, covered = 0.0;
      var everyLineStarts = true;
      for (final segment in segments) {
        speech += segment.end - segment.start;
        covered += math.min(segment.end - segment.start, coveredWithin(segment.start, segment.end));
        if (!covers(segment.start)) everyLineStarts = false;
      }
      if (everyLineStarts && covered >= speech * minimumSpeechCoverage) return LocalAudioCoverage.full;
      return covered > 0 ? LocalAudioCoverage.partial : LocalAudioCoverage.none;
    }
    final window = _endSeconds(conversation, startSeconds) - startSeconds;
    if (window <= 0) return LocalAudioCoverage.partial;
    final covered = coveredWithin(0, window);
    if (covered >= window * minimumSpeechCoverage) return LocalAudioCoverage.full;
    return covered > 0 ? LocalAudioCoverage.partial : LocalAudioCoverage.none;
  }
}
