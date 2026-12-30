// Drains owner-authenticated server-held allowance units through the phone's local speech engine.
//
// Owns grouping (both standalone backend-sync units and live-lane target-conversation rejoins),
// local WAV transcription, bounded commit batching, and Home publication. Preserves all server
// bytes until commit succeeds and degrades cleanly when the server lacks held-replay routes.

import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/held_replay_queue.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/debug_log_manager.dart';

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
  ServerHeldLocalReplay({required this.api, required this.conversations, this.now, this.rollback = false});
  final DateTime Function()? now;
  final bool rollback;

  final HeldLocalReplayApi api;
  final ConversationApi conversations;

  Future<ServerHeldReplayOutcome> drain({
    required OnDeviceTranscriptionController controller,
    required Future<OnDeviceBatchResult> Function(Uint8List wav, String language) transcribeWav,
    required void Function(ServerConversation) publish,
    required bool Function() shouldContinue,
    required String defaultLanguage,
    Future<bool> Function(String language)? prepareTranscription,
    Set<String> activeLocalJobIds = const {},
    Future<bool> Function(Set<String> jobs)? hasLocalClaim,
    bool transcribeNow = false,
  }) async {
    final owner = SharedPreferencesUtil().uid;
    bool active() => owner.isNotEmpty && shouldContinue() && owner == SharedPreferencesUtil().uid;
    int clock() => (now ?? DateTime.now)().millisecondsSinceEpoch;
    if (!active()) return const ServerHeldReplayOutcome();
    HeldReplayQueue? existing;
    if (await HeldReplayQueue.exists(owner)) {
      existing = await HeldReplayQueue.open(owner);
      if (await existing.limited(clock())) return const ServerHeldReplayOutcome();
    }

    Future<Never> rateLimit(Duration? wait) async {
      if (active()) {
        final queue = existing ?? await HeldReplayQueue.open(owner);
        if (active()) await queue.throttle(clock() + (wait ?? const Duration(minutes: 5)).inMilliseconds);
      }
      throw OnDeviceUploadRateLimited(wait);
    }

    bool report() =>
        AnalyticsManager.deviceHealthRecordingEnabled &&
        SharedPreferencesUtil().getBool('product_analytics_enabled', defaultValue: true);
    bool throttled(ApiProblem problem) => problem.kind == ApiProblemKind.rateLimited || problem.retryAfter != null;
    // Best-effort deltas travel only on the next ordinary first page. Discard
    // while opted out, and never introduce a telemetry wake or retry.
    final failures = await existing?.takeFailures(clock());
    final allUnits = <String, HeldLocalUnit>{};
    String? cursor;
    for (var page = 0; page < _heldMaxListPages; page++) {
      if (!active()) return const ServerHeldReplayOutcome();
      final res = await api.listHeldUnits(
          cursor: cursor, limit: _heldMaxUnitsPerCommit, failures: report() ? failures ?? const {} : const {});
      switch (res) {
        case ApiSuccess<HeldLocalListPage>(:final data):
          for (final unit in data.units) {
            allUnits[unit.segmentId] = unit;
          }
          cursor = data.nextCursor;
          if (cursor == null || data.units.isEmpty) page = _heldMaxListPages;
        case ApiFailure<HeldLocalListPage>(:final problem):
          if (throttled(problem)) await rateLimit(problem.retryAfter);
          if (problem.kind == ApiProblemKind.notFound ||
              (problem.kind == ApiProblemKind.server && problem.statusCode == 503)) {
            return const ServerHeldReplayOutcome();
          }
          return ServerHeldReplayOutcome(error: 'held_list_${problem.kind.name}');
      }
    }

    final groups = groupServerHeldUnits(allUnits.values.toList(), activeLocalJobIds: activeLocalJobIds);
    if (!active() || (groups.isEmpty && existing == null)) return const ServerHeldReplayOutcome();
    final queue = existing ?? await HeldReplayQueue.open(owner);
    var committedConversations = 0;
    var committedUnits = 0;
    var stoppedForHeat = false;
    String? lastError;
    final outcomes = <String, int>{};
    void count(String reason, [int n = 1]) => outcomes.update(reason, (v) => v + n, ifAbsent: () => n);
    Future<bool> ready() async {
      if (!active()) return false;
      if (!transcribeNow && await controller.phoneIsHot()) stoppedForHeat = true;
      return !stoppedForHeat && active();
    }

    Future<void> fail(HeldRow claim, String reason, {String? error}) async {
      if (!active()) return;
      if (await queue.finish(claim, reason, clock(), report: report())) {
        count(reason);
        lastError ??= error;
      }
    }

    Future<void> send(HeldRow claim, String body, List<String> ids, String? target) async {
      if (!active()) return;
      final result = await api.commitHeldTranscript(body);
      if (!active()) return;
      switch (result) {
        case ApiSuccess<HeldLocalCommitResult>(:final data):
          final ack = data.committedSegmentIds;
          if (ack.length != ids.length ||
              !ack.toSet().containsAll(ids) ||
              (target != null && data.conversationId != target)) {
            await fail(claim, 'commit_partial', error: 'held_commit_partial');
            return;
          }
          if (!await queue.acknowledge(claim, clock())) return;
          committedConversations++;
          committedUnits += ids.length;
          count('committed', ids.length);
          if (!active()) return;
          final detail = await conversations.byId(data.conversationId);
          if (detail is ApiSuccess<ServerConversation> && active()) publish(detail.data);
        case ApiFailure<HeldLocalCommitResult>(:final problem):
          if (throttled(problem)) {
            await queue.throttle(clock() + (problem.retryAfter ?? const Duration(minutes: 5)).inMilliseconds);
          }
          final ambiguous = claim.reason != 'commit_probe' &&
              (problem.kind == ApiProblemKind.transport || problem.kind == ApiProblemKind.decode);
          await fail(claim, ambiguous ? 'commit_unknown' : 'commit_failed', error: 'held_commit_${problem.kind.name}');
          if (throttled(problem)) throw OnDeviceUploadRateLimited(problem.retryAfter);
      }
    }

    final due = await queue.eligible(allUnits.keys.toList(), clock(), rollback);
    // Only an ambiguous send can be replayed without a manifest entry. Never
    // infer acknowledgement from absence, even on the last page.
    for (final batch in await queue.batches(clock())) {
      if (!await ready()) break;
      final saved = await queue.read(batch);
      final ids = (saved['ids'] as List).cast<String>();
      final target = saved['target'] as String?;
      final jobs = (saved['jobs'] as List).cast<String?>();
      if (jobs.any(activeLocalJobIds.contains) ||
          (hasLocalClaim != null && await hasLocalClaim(jobs.whereType<String>().toSet()))) {
        continue;
      }
      final ambiguous = batch.reason == 'commit_unknown' || batch.reason == 'commit_interrupted';
      final eligible = ids.indexed.every((pair) {
        final (i, id) = pair;
        final current = allUnits[id];
        if (current == null) return ambiguous;
        return current.jobId == jobs[i] &&
            current.recordOrigin == (target != null) &&
            current.targetConversationId == target;
      });
      if (!active()) break;
      // Allow only one identical probe after a lost response if the jobs
      // disappeared. A lost probe cannot authorize another absent-job write.
      final claim = await queue.claim(batch.key, 0, clock(),
          rollback: false, commit: true, probe: eligible && ids.any((id) => !allUnits.containsKey(id)));
      if (claim == null) continue;
      if (!eligible) {
        await fail(claim, 'commit_ineligible', error: 'held_commit_ineligible');
        continue;
      }
      await send(claim, saved['body'] as String, ids, target);
    }

    groupsLoop:
    for (final group in groups) {
      final units = <HeldLocalUnit>[];
      final segments = <TranscriptSegment>[];
      Future<void> flush() async {
        if (units.isEmpty || !active()) return;
        final first = units.first;
        final last = units.last;
        final ids = units.map((u) => u.segmentId).toList();
        final target = group.targetConversationId;
        // Keep the released standalone conversation identity during mixed-version
        // drains. Local frozen bodies always use the complete ordered membership.
        final digest = 'held-${sha256.convert(utf8.encode(jsonEncode([target, ids])))}';
        final legacy = 'held-sync-${first.segmentId}-n${ids.length}';
        final session = target == null && legacy.length <= 128 ? legacy : digest;
        final origin = group.isLiveLaneRejoin ? group.firstCaptureAt : first.captureAt;
        final capture = (origin * 1000).round();
        final body = HeldLocalReplayApi.encodeCommit(
          segmentIds: ids,
          segments: segments,
          clientSessionId: session,
          targetConversationId: target,
          startedAt: origin > 0 ? DateTime.fromMillisecondsSinceEpoch(capture, isUtc: true) : null,
          finishedAt: last.captureAt > 0
              ? DateTime.fromMillisecondsSinceEpoch(((last.captureAt + last.durationSeconds) * 1000).round(),
                  isUtc: true)
              : null,
          language: first.language.isNotEmpty ? first.language : defaultLanguage,
        );
        final key = 'b-$digest';
        final sealed = await queue.seal(key, {
          'body': body,
          'ids': ids,
          'target': target,
          'jobs': [for (final u in units) u.jobId],
        });
        if (!active()) return;
        if (hasLocalClaim != null && await hasLocalClaim(units.map((u) => u.jobId).whereType<String>().toSet())) {
          units.clear();
          segments.clear();
          return;
        }
        if (!active()) return;
        final claim = await queue.freeze(key, ids.map(heldKey).toList(), capture, sealed, clock());
        units.clear();
        segments.clear();
        if (claim != null) await send(claim, body, ids, target);
      }

      for (final unit in group.units) {
        final prepared = due[unit.segmentId];
        if (prepared == null) continue;
        if (!await ready()) break groupsLoop;
        final lang = unit.language.isNotEmpty ? unit.language : defaultLanguage;
        // Check before claiming or fetching audio. A missing language pack must
        // not spend an attempt or prevent replay of a supported sibling.
        if (!prepared && prepareTranscription != null) {
          if (!await prepareTranscription(lang)) continue;
          if (!await ready()) break groupsLoop;
        }
        final key = heldKey(unit.segmentId);
        final claim = await queue.claim(key, (unit.captureAt * 1000).round(), clock(), rollback: rollback);
        if (!active()) break groupsLoop;
        if (claim == null) continue;
        late final List<TranscriptSegment> decoded;
        if (claim.reason == 'prepared') {
          final saved = await queue.read(claim);
          if (saved['job'] != unit.jobId || saved['target'] != group.targetConversationId) continue;
          decoded = (saved['segments'] as List).cast<Map<String, dynamic>>().map(TranscriptSegment.fromJson).toList();
        } else {
          final audio = await api.downloadHeldAudio(unit.segmentId);
          if (!active()) break groupsLoop;
          if (audio is ApiFailure<Uint8List>) {
            final problem = audio.problem;
            if (throttled(problem)) {
              await queue.throttle(clock() + (problem.retryAfter ?? const Duration(minutes: 5)).inMilliseconds);
            }
            await fail(claim, 'download_failed',
                error: problem.kind == ApiProblemKind.notFound ? null : 'held_audio_${problem.kind.name}');
            if (throttled(problem)) throw OnDeviceUploadRateLimited(problem.retryAfter);
            continue;
          }
          try {
            final result = await transcribeWav((audio as ApiSuccess<Uint8List>).data, lang);
            if (!active()) break groupsLoop;
            decoded = _buildSegments(result: result, durationFallback: unit.durationSeconds);
          } on SherpaDecodeQuarantined catch (error) {
            await fail(claim, 'quarantined', error: 'held_audio_quarantined');
            if (error.scope == SherpaQuarantineScope.model) rethrow;
            continue;
          } on FormatException {
            await fail(claim, 'invalid', error: 'held_audio_invalid_pcm');
            continue;
          } on Exception {
            await fail(claim, 'decode_failed', error: 'held_audio_decode');
            continue;
          }
          if (decoded.isEmpty || decoded.length > _heldMaxSegmentsPerCommit) {
            await fail(claim, decoded.isEmpty ? 'empty' : 'oversized');
            continue;
          }
          final sealed = await queue.seal(key, {
            'job': unit.jobId,
            'target': group.targetConversationId,
            'segments': decoded.map((s) => s.toJson()).toList()
          });
          if (!active()) break groupsLoop;
          if (!await queue.finish(claim, 'prepared', clock(), prepared: sealed)) continue;
          count('prepared');
        }
        if (segments.length + decoded.length > _heldMaxSegmentsPerCommit) await flush();
        // Rejoins share a timeline even when an earlier sibling fails or a
        // segment limit flushes the batch. New conversations start at zero.
        final origin = group.isLiveLaneRejoin ? group.firstCaptureAt : (units.isEmpty ? unit : units.first).captureAt;
        final offset = unit.captureAt - origin;
        for (final segment in decoded) {
          segments.add(TranscriptSegment(
            id: '${segments.length}',
            text: segment.text,
            speaker: segment.speaker,
            isUser: segment.isUser,
            personId: segment.personId,
            start: offset + segment.start,
            end: offset + segment.end,
            translations: segment.translations,
            sttProvider: segment.sttProvider,
          ));
        }
        units.add(unit);
      }
      await flush();
    }
    if (outcomes.isNotEmpty) await DebugLogManager.logEvent('held_replay', outcomes);
    return ServerHeldReplayOutcome(
        committedConversations: committedConversations,
        committedUnits: committedUnits,
        stoppedForHeat: stoppedForHeat,
        error: lastError);
  }

  static List<TranscriptSegment> _buildSegments({
    required OnDeviceBatchResult result,
    required double durationFallback,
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
      final segStart = chunk.first.start;
      final segEnd = chunk.last.end < segStart ? segStart : chunk.last.end;
      out.add(
        TranscriptSegment(
          id: '${out.length}',
          text: joinOnDeviceWords(chunk),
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
