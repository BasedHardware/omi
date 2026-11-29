import 'dart:math' as math;

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/audio/audio_timeline_mapper.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart' show walTimerStartPlausible;

/// How much of a conversation the phone's own recordings cover.
enum LocalAudioCoverage { none, partial, full }

/// One recording file placed on the conversation's wall clock: [wallOffset] seconds from the
/// conversation's start (the transcript's timeline), [seconds] long.
class LocalAudioPart {
  const LocalAudioPart({required this.wal, required this.wallOffset, required this.seconds});

  final Wal wal;
  final double wallOffset;
  final double seconds;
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

  /// Matches [conversation] against the ledger's [wals]. Only files owned by [ownerUid] count
  /// (CUSTODY invariant 3: owner before anything, including playback); the caller confirms each
  /// file still exists. Pure: it reads, never changes, a WAL.
  static LocalConversationAudio match(ServerConversation conversation, Iterable<Wal> wals,
      {required String? ownerUid}) {
    if (ownerUid == null || ownerUid.isEmpty) return none;
    final start = conversation.startedAt ?? conversation.createdAt;
    final startSeconds = start.millisecondsSinceEpoch / 1000;
    final playable = wals.where((wal) => _playable(wal, ownerUid)).toList();

    // Stamped files are the conversation's own lineage (live snapshot cut, on-device result).
    // Unstamped audio (drained or offline uploads that the server binds by time, and pendant
    // playback copies, which are never stamped) joins them by a trusted clock only: never an
    // app-estimated one, never a file stamped to another conversation.
    final endSeconds = _endSeconds(conversation, startSeconds);
    final candidates = playable
        .where((wal) =>
            _stampedFor(wal, conversation.id) ||
            (wal.clockRun == null &&
                walTimerStartPlausible(wal.timerStart) &&
                wal.conversationId == null &&
                wal.onDeviceConversation == null &&
                wal.timerStart + wal.seconds > startSeconds - windowSlackSeconds &&
                wal.timerStart < endSeconds + windowSlackSeconds))
        .toList();
    if (candidates.isEmpty) return none;

    // One device per conversation: never interleave a phone copy and its pendant twin.
    final byDevice = <String, int>{};
    for (final wal in candidates) {
      byDevice.update(wal.device, (s) => s + wal.seconds, ifAbsent: () => wal.seconds);
    }
    final device = byDevice.entries.reduce((a, b) => b.value > a.value ? b : a).key;
    final ordered = candidates.where((wal) => wal.device == device).toList()
      ..sort((a, b) => a.timerStart.compareTo(b.timerStart));

    final parts = <LocalAudioPart>[];
    var lastEnd = double.negativeInfinity;
    for (final wal in ordered) {
      final wallStart = wal.timerStart - startSeconds;
      // A file overlapping the one before it (a retry copy, a re-download) would play twice.
      if (wallStart < lastEnd - 1) continue;
      parts.add(LocalAudioPart(wal: wal, wallOffset: wallStart, seconds: wal.seconds.toDouble()));
      lastEnd = wallStart + wal.seconds;
    }
    if (parts.isEmpty) return none;

    final coverage = _coverage(conversation, parts, startSeconds);
    return coverage == LocalAudioCoverage.full
        ? LocalConversationAudio._(coverage, parts)
        : LocalConversationAudio._(coverage, const []);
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
