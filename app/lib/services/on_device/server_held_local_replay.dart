// Drains owner-authenticated server-held allowance units through the phone's local speech engine.
//
// Owns grouping (both standalone backend-sync units and live-lane target-conversation rejoins),
// local WAV transcription, bounded commit batching, and Home publication. Preserves all server
// bytes until commit succeeds and degrades cleanly when the server lacks held-replay routes.

import 'dart:typed_data';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/held_local_replay.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/on_device/sherpa_decode_guard.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_segment_upload.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';

const _heldGroupMaxGapSeconds = 120.0;
const _heldGroupMaxSpanSeconds = 3600.0;
const _heldMaxUnitsPerCommit = 100;
const _heldMaxSegmentsPerCommit = 500;
const _heldMaxListPages = 20;

class HeldReplayGroup {
  const HeldReplayGroup({required this.units, this.targetConversationId});

  final List<HeldLocalUnit> units;
  final String? targetConversationId;

  bool get isLiveLaneRejoin => targetConversationId != null && targetConversationId!.isNotEmpty;
  double get firstCaptureAt => units.first.captureAt;
}

/// Groups server-held units into commit batches without racing phone-local WALs.
///
/// Live-lane units (`recordOrigin == true` with a `targetConversationId`) group strictly by
/// `targetConversationId` in capture order so older and newer fragments rejoin cleanly.
/// Standalone `backend-sync` units group by contiguous capture windows (gap <= 120 s, span <= 1 h).
List<HeldReplayGroup> groupServerHeldUnits(List<HeldLocalUnit> units, {Set<String> activeLocalJobIds = const {}}) {
  final eligible = units.where((u) => u.jobId == null || !activeLocalJobIds.contains(u.jobId)).toList();
  final groups = <HeldReplayGroup>[];

  // 1. Live-lane units grouped strictly per target_conversation_id.
  final byTarget = <String, List<HeldLocalUnit>>{};
  final standalone = <HeldLocalUnit>[];
  for (final unit in eligible) {
    if (unit.recordOrigin && unit.targetConversationId != null && unit.targetConversationId!.isNotEmpty) {
      byTarget.putIfAbsent(unit.targetConversationId!, () => <HeldLocalUnit>[]).add(unit);
    } else if (!unit.recordOrigin) {
      standalone.add(unit);
    }
  }
  for (final entry in byTarget.entries) {
    final sorted = entry.value..sort((a, b) => a.captureAt.compareTo(b.captureAt));
    for (var i = 0; i < sorted.length; i += _heldMaxUnitsPerCommit) {
      final slice = sorted.sublist(i, (i + _heldMaxUnitsPerCommit).clamp(0, sorted.length));
      groups.add(HeldReplayGroup(units: slice, targetConversationId: entry.key));
    }
  }

  // 2. Standalone backend-sync units grouped by contiguous capture window.
  standalone.sort((a, b) => a.captureAt.compareTo(b.captureAt));
  List<HeldLocalUnit>? current;
  for (final unit in standalone) {
    final group = current;
    final previous = group?.last;
    final prevEnd = previous == null ? 0.0 : previous.captureAt + previous.durationSeconds;
    final unitEnd = unit.captureAt + unit.durationSeconds;
    final joins = group != null &&
        previous != null &&
        group.length < _heldMaxUnitsPerCommit &&
        previous.captureAt > 0 &&
        unit.captureAt >= prevEnd - 2.0 &&
        unit.captureAt - prevEnd <= _heldGroupMaxGapSeconds &&
        unitEnd - group.first.captureAt <= _heldGroupMaxSpanSeconds;
    if (joins) {
      group.add(unit);
    } else {
      current = [unit];
      groups.add(HeldReplayGroup(units: current));
    }
  }

  // Newest captures first, matching OnDeviceRunner's phone-WAL ordering.
  groups.sort((a, b) => b.firstCaptureAt.compareTo(a.firstCaptureAt));
  return groups;
}

class ServerHeldReplayOutcome {
  const ServerHeldReplayOutcome({
    this.committedConversations = 0,
    this.committedUnits = 0,
    this.stoppedForHeat = false,
    this.error,
  });

  final int committedConversations;
  final int committedUnits;
  final bool stoppedForHeat;
  final String? error;
}

class ServerHeldLocalReplay {
  ServerHeldLocalReplay({required this.api, required this.conversations});

  final HeldLocalReplayApi api;
  final ConversationApi conversations;

  Future<ServerHeldReplayOutcome> drain({
    required OnDeviceTranscriptionController controller,
    required Future<OnDeviceBatchResult> Function(Uint8List wav, String language) transcribeWav,
    required void Function(ServerConversation) publish,
    required bool Function() shouldContinue,
    required String defaultLanguage,
    Future<bool> Function()? prepareTranscription,
    Set<String> activeLocalJobIds = const {},
    bool transcribeNow = false,
  }) async {
    final allUnits = <HeldLocalUnit>[];
    String? cursor;
    for (var page = 0; page < _heldMaxListPages; page++) {
      if (!shouldContinue()) return const ServerHeldReplayOutcome();
      final res = await api.listHeldUnits(cursor: cursor, limit: _heldMaxUnitsPerCommit);
      switch (res) {
        case ApiSuccess<HeldLocalListPage>(:final data):
          allUnits.addAll(data.units);
          cursor = data.nextCursor;
          if (cursor == null || data.units.isEmpty) page = _heldMaxListPages;
        case ApiFailure<HeldLocalListPage>(:final problem):
          if (problem.kind == ApiProblemKind.rateLimited) {
            throw OnDeviceUploadRateLimited(problem.retryAfter);
          }
          // Older backend or unavailable replay stage: degrade quietly without failing the run.
          if (problem.kind == ApiProblemKind.notFound ||
              (problem.kind == ApiProblemKind.server && problem.statusCode == 503)) {
            return const ServerHeldReplayOutcome();
          }
          return ServerHeldReplayOutcome(error: 'held_list_${problem.kind.name}');
      }
    }

    final groups = groupServerHeldUnits(allUnits, activeLocalJobIds: activeLocalJobIds);
    if (groups.isEmpty) return const ServerHeldReplayOutcome();

    var committedConversations = 0;
    var committedUnits = 0;
    var stoppedForHeat = false;
    String? lastError;

    var prepared = false;
    for (final group in groups) {
      if (!shouldContinue()) break;
      if (!transcribeNow && await controller.phoneIsHot()) {
        stoppedForHeat = true;
        break;
      }
      if (!prepared) {
        if (prepareTranscription != null && !await prepareTranscription()) break;
        if (!shouldContinue()) break;
        prepared = true;
      }
      final batchOutcome = await _processGroup(
        group: group,
        transcribeWav: transcribeWav,
        publish: publish,
        shouldContinue: shouldContinue,
        defaultLanguage: defaultLanguage,
      );
      committedConversations += batchOutcome.committedConversations;
      committedUnits += batchOutcome.committedUnits;
      if (batchOutcome.error != null) lastError = batchOutcome.error;
    }

    return ServerHeldReplayOutcome(
      committedConversations: committedConversations,
      committedUnits: committedUnits,
      stoppedForHeat: stoppedForHeat,
      error: lastError,
    );
  }

  Future<ServerHeldReplayOutcome> _processGroup({
    required HeldReplayGroup group,
    required Future<OnDeviceBatchResult> Function(Uint8List wav, String language) transcribeWav,
    required void Function(ServerConversation) publish,
    required bool Function() shouldContinue,
    required String defaultLanguage,
  }) async {
    final batchUnitIds = <String>[];
    final batchUnits = <HeldLocalUnit>[];
    final batchSegments = <TranscriptSegment>[];
    var committedConversations = 0;
    var committedUnits = 0;
    final groupOrigin = group.units.first.captureAt;

    Future<String?> flushBatch() async {
      if (batchUnitIds.isEmpty || batchSegments.isEmpty) {
        batchUnitIds.clear();
        batchUnits.clear();
        batchSegments.clear();
        return null;
      }
      final first = batchUnits.first;
      final last = batchUnits.last;
      final startedAt = first.captureAt > 0
          ? DateTime.fromMillisecondsSinceEpoch((first.captureAt * 1000).round(), isUtc: true)
          : null;
      final finishedAt = last.captureAt > 0
          ? DateTime.fromMillisecondsSinceEpoch(((last.captureAt + last.durationSeconds) * 1000).round(), isUtc: true)
          : null;
      final sessionId = group.isLiveLaneRejoin
          ? 'held-live-${group.targetConversationId}-${first.segmentId}-n${batchUnitIds.length}'
          : 'held-sync-${first.segmentId}-n${batchUnitIds.length}';
      final lang = first.language.isNotEmpty ? first.language : (defaultLanguage.isEmpty ? 'en' : defaultLanguage);

      final commitRes = await api.commitHeldTranscript(
        segmentIds: List<String>.of(batchUnitIds),
        segments: List<TranscriptSegment>.of(batchSegments),
        clientSessionId: sessionId,
        targetConversationId: group.targetConversationId,
        startedAt: startedAt,
        finishedAt: finishedAt,
        language: lang,
      );
      final flushedCount = batchUnitIds.length;
      batchUnitIds.clear();
      batchUnits.clear();
      batchSegments.clear();

      switch (commitRes) {
        case ApiSuccess<HeldLocalCommitResult>(:final data):
          committedConversations++;
          committedUnits += flushedCount;
          if (!shouldContinue()) return null;
          final detail = await conversations.byId(data.conversationId);
          if (detail is ApiSuccess<ServerConversation>) {
            publish(detail.data);
          }
          return null;
        case ApiFailure<HeldLocalCommitResult>(:final problem):
          if (problem.kind == ApiProblemKind.rateLimited) {
            throw OnDeviceUploadRateLimited(problem.retryAfter);
          }
          // 409 means the server already committed these units; skip cleanly without error.
          if (problem.statusCode == 409) return null;
          return 'held_commit_${problem.kind.name}';
      }
    }

    String? decodeError;
    for (final unit in group.units) {
      if (!shouldContinue()) break;
      final audioRes = await api.downloadHeldAudio(unit.segmentId);
      late final Uint8List wav;
      switch (audioRes) {
        case ApiSuccess<Uint8List>(:final data):
          wav = data;
        case ApiFailure<Uint8List>(:final problem):
          if (problem.kind == ApiProblemKind.rateLimited) {
            throw OnDeviceUploadRateLimited(problem.retryAfter);
          }
          // 404: unit already settled or gone; keep going with sibling units.
          if (problem.kind == ApiProblemKind.notFound) continue;
          // Any transport/server failure: abort group cleanly, preserving all server bytes.
          return ServerHeldReplayOutcome(
            committedConversations: committedConversations,
            committedUnits: committedUnits,
            error: 'held_audio_${problem.kind.name}',
          );
      }

      if (!shouldContinue()) break;
      final lang = unit.language.isNotEmpty ? unit.language : (defaultLanguage.isEmpty ? 'en' : defaultLanguage);
      final OnDeviceBatchResult result;
      try {
        result = await transcribeWav(wav, lang);
      } on SherpaDecodeQuarantined catch (error) {
        if (error.scope == SherpaQuarantineScope.model) rethrow;
        decodeError ??= 'held_audio_quarantined';
        continue;
      } on FormatException {
        decodeError ??= 'held_audio_invalid_pcm';
        continue;
      }
      final offset = (unit.captureAt - groupOrigin).clamp(0.0, double.infinity);
      final unitSegments = _buildSegments(
        result: result,
        offset: offset,
        durationFallback: unit.durationSeconds,
        startIndex: batchSegments.length,
      );

      if (unitSegments.isEmpty) continue;
      if (batchSegments.isNotEmpty && batchSegments.length + unitSegments.length > _heldMaxSegmentsPerCommit) {
        final flushErr = await flushBatch();
        if (flushErr != null) {
          return ServerHeldReplayOutcome(
            committedConversations: committedConversations,
            committedUnits: committedUnits,
            error: flushErr,
          );
        }
      }
      final reindexed = [
        for (var i = 0; i < unitSegments.length; i++)
          TranscriptSegment(
            id: '${batchSegments.length + i}',
            text: unitSegments[i].text,
            speaker: unitSegments[i].speaker,
            isUser: unitSegments[i].isUser,
            personId: unitSegments[i].personId,
            start: unitSegments[i].start,
            end: unitSegments[i].end,
            translations: unitSegments[i].translations,
            sttProvider: unitSegments[i].sttProvider,
          ),
      ];
      if (reindexed.length > _heldMaxSegmentsPerCommit) {
        batchSegments.addAll(reindexed.take(_heldMaxSegmentsPerCommit));
      } else {
        batchSegments.addAll(reindexed);
      }
      batchUnitIds.add(unit.segmentId);
      batchUnits.add(unit);
    }

    if (!shouldContinue()) {
      return ServerHeldReplayOutcome(committedConversations: committedConversations, committedUnits: committedUnits);
    }
    final finalErr = await flushBatch();
    return ServerHeldReplayOutcome(
      committedConversations: committedConversations,
      committedUnits: committedUnits,
      error: finalErr ?? decodeError,
    );
  }

  static List<TranscriptSegment> _buildSegments({
    required OnDeviceBatchResult result,
    required double offset,
    required double durationFallback,
    required int startIndex,
  }) {
    final words = result.words.isNotEmpty
        ? result.words
        : (result.text.trim().isEmpty
            ? const <OnDeviceWord>[]
            : [OnDeviceWord(result.text.trim(), 0, durationFallback)]);
    final out = <TranscriptSegment>[];
    for (var i = 0; i < words.length; i += 30) {
      final chunk = words.skip(i).take(30).where((w) => w.text.trim().isNotEmpty).toList();
      if (chunk.isEmpty) continue;
      final segStart = offset + chunk.first.start;
      final segEnd = (offset + chunk.last.end) < segStart ? segStart : offset + chunk.last.end;
      out.add(
        TranscriptSegment(
          id: '${startIndex + out.length}',
          text: chunk.map((w) => w.text.trim()).join(' '),
          speaker: 'SPEAKER_00',
          isUser: false,
          personId: null,
          start: segStart,
          end: segEnd,
          translations: const [],
          sttProvider: 'on_device:${result.engine}',
        ),
      );
    }
    return out;
  }
}
