import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_job_policy.dart';
import 'package:omi/services/wals/wal.dart';

void main() {
  group('syncJobTerminalPolicy', () {
    test('acknowledges only a truthful completed terminal job', () {
      expect(
        syncJobTerminalPolicy(status: 'completed', isTerminal: true),
        SyncJobTerminalPolicy.acknowledge,
      );
    });

    test('retains retry material for partial and full failures', () {
      for (final status in ['partial_failure', 'failed']) {
        expect(
          syncJobTerminalPolicy(status: status, isTerminal: true),
          SyncJobTerminalPolicy.retry,
          reason: '$status must never acknowledge the local WAL',
        );
      }
    });

    test('waits for nonterminal jobs regardless of their status text', () {
      expect(
        syncJobTerminalPolicy(status: 'processing', isTerminal: false),
        SyncJobTerminalPolicy.wait,
      );
      expect(
        syncJobTerminalPolicy(status: 'completed', isTerminal: false),
        SyncJobTerminalPolicy.wait,
      );
    });
  });

  group('synchronous sync upload policy', () {
    test('zero frames and terminal deletion acknowledge without retry', () {
      final empty = {'new_memories': [], 'updated_memories': []};
      expect(decodeCompletedSyncUpload(jsonEncode({...empty, 'audio_disposition': 'silence_proved'})).canAcknowledge,
          isTrue);
      final deleted = {...empty, 'reason_code': 'conversation_deleted'};
      final result = decodeCompletedSyncUpload(jsonEncode(deleted));
      expect(result.conversationDeleted, isTrue);
      expect(result.audioProved, isFalse);
      expect(() => decodeCompletedSyncUpload(jsonEncode({...deleted, 'status': 'processing'})),
          throwsA(isA<SyncUploadIncompleteException>()));
    });

    test('empty legacy and unrecognized 200 keep audio', () {
      for (final body in [
        '{}',
        '{"new_memories":[],"updated_memories":[]}',
        '{"new_memories":[]}',
        '{"status":"done"}',
        '{"new_memories":[],"updated_memories":[],"held_audio":true}'
      ]) {
        expect(() => decodeCompletedSyncUpload(body), throwsA(isA<SyncUploadIncompleteException>()));
      }
    });

    for (final value in ['stored', 'covered', 'silence_proved', 'unproved', 'future', null]) {
      test('200 and completed status use the same disposition: $value', () {
        final allowed = const ['stored', 'covered', 'silence_proved'].contains(value);
        final body = {'new_memories': [], 'updated_memories': [], 'audio_disposition': value};
        final job = {'job_id': 'j', 'status': 'completed'};
        expect(() => decodeCompletedSyncUpload(jsonEncode(body)),
            allowed ? returnsNormally : throwsA(isA<SyncUploadIncompleteException>()));
        expect(SyncJobStatusResponse.fromJson({...job, 'result': body}).canAcknowledgeAudio, allowed);
        expect(SyncJobStatusResponse.fromJson({...job, 'audio_disposition': value}).canAcknowledgeAudio, allowed);
        body['new_memories'] = ['conversation'];
        expect(SyncLocalFilesResponse.fromJson(body).canAcknowledge, allowed);
      });
    }

    test('released readers can still project the original result and status fields', () {
      final body = {
        'new_memories': ['c'],
        'updated_memories': [],
        'audio_disposition': 'covered'
      };
      final status = {'job_id': 'j', 'status': 'completed', 'result': body, 'audio_disposition': 'covered'};
      final legacy = jsonDecode(jsonEncode(status)) as Map<String, dynamic>;
      expect(legacy['status'], 'completed');
      expect(legacy['result']['new_memories'], ['c']);
      expect(legacy['result']['updated_memories'], isEmpty);
    });

    test('legacy conversation acknowledges transcription without proving audio', () {
      final result = decodeCompletedSyncUpload('{"new_memories":["conversation"],"updated_memories":[]}');
      expect(result.audioProved, isFalse);
      expect(result.canAcknowledge, isTrue);
    });

    test('rejects a legacy HTTP 200 with failed segments so the WAL remains retryable', () {
      final response = SyncLocalFilesResponse(
        newConversationIds: const ['already-processed-conversation'],
        updatedConversationIds: const [],
        failedSegments: 1,
        totalSegments: 2,
      );

      expect(
        () => requireCompleteSyncUpload(response),
        throwsA(
          isA<SyncUploadIncompleteException>().having(
            (error) => error.failedSegments,
            'failedSegments',
            1,
          ),
        ),
      );
    });
  });

  group('syncJobIsBackendBusy', () {
    SyncJobStatusResponse status({String? reasonCode, String? error}) {
      return SyncJobStatusResponse(
        jobId: 'synthetic-job',
        status: 'failed',
        totalSegments: 0,
        processedSegments: 0,
        successfulSegments: 0,
        failedSegments: 0,
        reasonCode: reasonCode,
        error: error,
      );
    }

    test('recognizes the legacy stale-worker shape', () {
      expect(syncJobIsBackendBusy(status()), isTrue);
      expect(
        syncJobIsBackendBusy(status(error: 'Job timed out (background worker likely died)')),
        isTrue,
      );
    });

    test('does not hide typed zero-segment failures from retry accounting', () {
      expect(syncJobIsBackendBusy(status(reasonCode: 'sync_invalid_audio')), isFalse);
      expect(syncJobIsBackendBusy(status(reasonCode: 'sync_vad_failed')), isFalse);
    });
  });

  group('syncJobFailureIsPermanent', () {
    SyncJobStatusResponse job({required String status, String? reasonCode}) => SyncJobStatusResponse(
          jobId: 'synthetic-job',
          status: status,
          totalSegments: 1,
          processedSegments: 1,
          failedSegments: 1,
          reasonCode: reasonCode,
        );

    test('classifies an input-caused whole-job failure as permanent', () {
      for (final reasonCode in ['sync_invalid_audio', 'stt_invalid_input']) {
        expect(
          syncJobFailureIsPermanent(job(status: 'failed', reasonCode: reasonCode)),
          isTrue,
          reason: '$reasonCode cannot change for the same bytes',
        );
      }
    });

    test('keeps transient and capacity failures retryable', () {
      for (final reasonCode in [
        'sync_decode_failed',
        'sync_vad_failed',
        'stt_timeout',
        'stt_upstream_error',
        'sync_worker_stale',
        'backfill_paced',
        'backfill_capacity',
        null,
      ]) {
        expect(
          syncJobFailureIsPermanent(job(status: 'failed', reasonCode: reasonCode)),
          isFalse,
          reason: '${reasonCode ?? 'an unlabelled failure'} may succeed on a later attempt',
        );
      }
    });

    test('never condemns a batch that partly succeeded', () {
      expect(
        syncJobFailureIsPermanent(job(status: 'partial_failure', reasonCode: 'sync_invalid_audio')),
        isFalse,
        reason: 'segments that landed prove the batch is not wholly unreadable',
      );
      expect(syncJobFailureIsPermanent(job(status: 'completed')), isFalse);
      expect(syncJobFailureIsPermanent(job(status: 'processing', reasonCode: 'sync_invalid_audio')), isFalse);
    });
  });

  group('isAutoUploadEligible', () {
    Wal wal({required int retryCount, WalStatus status = WalStatus.miss}) => Wal(
          timerStart: 1789473658,
          codec: BleAudioCodec.opus,
          seconds: 1,
          status: status,
          storage: WalStorage.disk,
          filePath: 'audio.bin',
          retryCount: retryCount,
        );

    test('admits a recording with budget left', () {
      expect(isAutoUploadEligible(wal(retryCount: 0)), isTrue);
      expect(isAutoUploadEligible(wal(retryCount: walMaxAutoRetries - 1)), isTrue);
    });

    test('drops a recording whose auto-retry budget is spent', () {
      expect(isAutoUploadEligible(wal(retryCount: walMaxAutoRetries)), isFalse);
      expect(isAutoUploadEligible(wal(retryCount: walMaxAutoRetries + 5)), isFalse);
    });

    test('only ever admits retryable on-disk recordings', () {
      expect(isAutoUploadEligible(wal(retryCount: 0, status: WalStatus.uploaded)), isFalse);
      expect(isAutoUploadEligible(wal(retryCount: 0, status: WalStatus.synced)), isFalse);
      expect(isAutoUploadEligible(wal(retryCount: 0, status: WalStatus.outsideRecoveryWindow)), isFalse);
      expect(isAutoUploadEligible(wal(retryCount: 0, status: WalStatus.unsupportedAudio)), isFalse);
    });

    test('a spent budget is exactly what the sync row renders as failed', () {
      expect(wal(retryCount: walMaxAutoRetries).syncDisplayState, WalSyncDisplayState.failed);
      expect(wal(retryCount: walMaxAutoRetries - 1).syncDisplayState, WalSyncDisplayState.retrying);
    });
  });
}
