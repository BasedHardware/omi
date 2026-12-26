// Typed HTTP client for owner-authenticated local replay of allowance-held batch audio.
//
// Owns GET /v2/sync-local-files/held-audio, GET /v2/sync-local-files/held-audio/{segment_id}/audio,
// and POST /v2/sync-local-files/held-audio/commit. Enforces the C3 ApiResult contract, preserves
// account-generation fences via canSend, and returns raw WAV bytes without mutating server state.

import 'dart:convert';
import 'dart:typed_data';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';

class HeldLocalUnit {
  const HeldLocalUnit({
    required this.segmentId,
    required this.captureAt,
    required this.durationSeconds,
    required this.sourceRole,
    required this.recordOrigin,
    this.targetConversationId,
    this.jobId,
    this.language = 'en',
  });

  final String segmentId;
  final double captureAt;
  final double durationSeconds;
  final String sourceRole;
  final bool recordOrigin;
  final String? targetConversationId;
  final String? jobId;
  final String language;

  factory HeldLocalUnit.fromMap(Map<String, dynamic> json) {
    final segmentId = json['segment_id'];
    final captureAt = json['capture_at'];
    final durationSeconds = json['duration_seconds'];
    if (segmentId is! String || segmentId.isEmpty || captureAt is! num || durationSeconds is! num) {
      throw const FormatException('held local unit missing required fields');
    }
    return HeldLocalUnit(
      segmentId: segmentId,
      captureAt: captureAt.toDouble(),
      durationSeconds: durationSeconds.toDouble(),
      sourceRole: json['source_role'] is String ? json['source_role'] as String : 'backend-sync',
      recordOrigin: json['record_origin'] == true,
      targetConversationId:
          json['target_conversation_id'] is String && (json['target_conversation_id'] as String).isNotEmpty
              ? json['target_conversation_id'] as String
              : null,
      jobId: json['job_id'] is String && (json['job_id'] as String).isNotEmpty ? json['job_id'] as String : null,
      language:
          json['language'] is String && (json['language'] as String).isNotEmpty ? json['language'] as String : 'en',
    );
  }
}

class HeldLocalListPage {
  const HeldLocalListPage({required this.units, this.nextCursor});

  final List<HeldLocalUnit> units;
  final String? nextCursor;

  factory HeldLocalListPage.decode(String body) {
    final decoded = jsonDecode(body);
    if (decoded is! Map<String, dynamic>) throw const FormatException('held list: not an object');
    final rawUnits = decoded['units'];
    if (rawUnits is! List) throw const FormatException('held list: missing units');
    final units = <HeldLocalUnit>[];
    for (final item in rawUnits) {
      if (item is! Map) throw const FormatException('held list: unit not an object');
      units.add(HeldLocalUnit.fromMap(Map<String, dynamic>.from(item)));
    }
    final next = decoded['next_cursor'];
    return HeldLocalListPage(
      units: units,
      nextCursor: next is String && next.isNotEmpty ? next : null,
    );
  }
}

class HeldLocalCommitResult {
  const HeldLocalCommitResult({
    required this.conversationId,
    required this.status,
    required this.committedSegmentIds,
    required this.rejoinedExisting,
    required this.homeVisible,
    this.segmentCount,
  });

  final String conversationId;
  final String status;
  final List<String> committedSegmentIds;
  final bool rejoinedExisting;
  final bool homeVisible;
  final int? segmentCount;

  bool get alreadyCommitted => status == 'already_committed';

  factory HeldLocalCommitResult.decode(String body) {
    final decoded = jsonDecode(body);
    if (decoded is! Map<String, dynamic>) throw const FormatException('held commit: not an object');
    final cid = decoded['conversation_id'];
    final status = decoded['status'];
    if (cid is! String || cid.isEmpty || (status != 'committed' && status != 'already_committed')) {
      throw const FormatException('held commit: invalid response');
    }
    final committed = decoded['committed_segment_ids'];
    final count = decoded['segment_count'];
    return HeldLocalCommitResult(
      conversationId: cid,
      status: status as String,
      committedSegmentIds: committed is List ? committed.whereType<String>().toList() : const [],
      rejoinedExisting: decoded['rejoined_existing'] == true,
      homeVisible: decoded['home_visible'] == true,
      segmentCount: count is num ? count.toInt() : null,
    );
  }
}

class HeldLocalReplayApi {
  HeldLocalReplayApi({String? baseUrl, this.send, this.canSend, DateTime Function()? now})
      : baseUrl = _normalizeBase(baseUrl ?? Env.apiBaseUrl ?? ''),
        _now = now ?? DateTime.now;

  final String baseUrl;
  final ApiSend? send;
  final bool Function()? canSend;
  final DateTime Function() _now;

  static String _normalizeBase(String raw) => raw.isEmpty || raw.endsWith('/') ? raw : '$raw/';

  Future<ApiResult<HeldLocalListPage>> listHeldUnits(
      {String? cursor, int limit = 50, Map<String, int> failures = const {}}) {
    final query = <String>['limit=${limit.clamp(1, 100)}'];
    if (cursor != null && cursor.isNotEmpty) {
      query.add('cursor=${Uri.encodeQueryComponent(cursor)}');
    }
    return executeApi<HeldLocalListPage>(
      request: ApiRequest(
        url: '${baseUrl}v2/sync-local-files/held-audio?${query.join('&')}',
        method: 'GET',
        headers: {
          if (cursor == null && failures.isNotEmpty)
            'X-Omi-Held-Failures': [
              for (final reason in const ['empty', 'invalid', 'quarantined', 'interrupted'])
                (failures[reason] ?? 0).clamp(0, 9999),
            ].join(','),
        },
      ),
      decode: HeldLocalListPage.decode,
      send: send,
      canSend: canSend,
      now: _now,
    );
  }

  Future<ApiResult<Uint8List>> downloadHeldAudio(String segmentId) {
    return executeApiBytes(
      request: ApiRequest(
        url: '${baseUrl}v2/sync-local-files/held-audio/${Uri.encodeComponent(segmentId)}/audio',
        method: 'GET',
      ),
      // The pool shares one deadline across the server's 60s WAV preparation and the full body transfer.
      timeout: const Duration(minutes: 2),
      send: send,
      canSend: canSend,
      now: _now,
    );
  }

  static String encodeCommit({
    required List<String> segmentIds,
    required List<TranscriptSegment> segments,
    required String clientSessionId,
    String? targetConversationId,
    DateTime? startedAt,
    DateTime? finishedAt,
    String language = 'en',
  }) {
    final payload = <String, dynamic>{
      'segment_ids': segmentIds,
      'client_session_id': clientSessionId,
      'language': language.isEmpty ? 'en' : language,
      'segments': [
        for (final seg in segments)
          {
            'id': seg.id,
            'text': seg.text,
            'speaker': seg.speaker ?? 'SPEAKER_00',
            'speaker_id': seg.speakerId,
            'is_user': seg.isUser,
            if (seg.personId != null) 'person_id': seg.personId,
            'start': seg.start,
            'end': seg.end,
            'stt_provider': seg.sttProvider ?? 'on_device:local',
          },
      ],
      if (targetConversationId != null && targetConversationId.isNotEmpty)
        'target_conversation_id': targetConversationId,
      if (startedAt != null) 'started_at': startedAt.toUtc().toIso8601String(),
      if (finishedAt != null) 'finished_at': finishedAt.toUtc().toIso8601String(),
    };
    return jsonEncode(payload);
  }

  Future<ApiResult<HeldLocalCommitResult>> commitHeldTranscript(String frozenBody) {
    return executeApi<HeldLocalCommitResult>(
      request: ApiRequest(
        url: '${baseUrl}v2/sync-local-files/held-audio/commit',
        method: 'POST',
        headers: const {'Content-Type': 'application/json'},
        body: frozenBody,
      ),
      decode: HeldLocalCommitResult.decode,
      send: send,
      canSend: canSend,
      now: _now,
    );
  }
}
