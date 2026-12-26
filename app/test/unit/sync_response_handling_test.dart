import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/conversation.dart';

void main() {
  test('sync job status preserves backfill pacing metadata', () {
    final status = SyncJobStatusResponse.fromJson({
      'job_id': 'job-backfill',
      'status': 'failed',
      'total_segments': 4,
      'processed_segments': 0,
      'successful_segments': 0,
      'failed_segments': 0,
      'lane': 'backfill',
      'reason_code': 'backfill_paced',
      'retry_after': 3600,
    });

    expect(status.lane, 'backfill');
    expect(status.reasonCode, 'backfill_paced');
    expect(status.retryAfter, 3600);
  });

  group('SyncLocalFilesResponse parsing', () {
    test('parses HTTP 200 success response (no partial failure fields)', () {
      final json = {
        'new_memories': ['conv-1', 'conv-2'],
        'updated_memories': ['conv-3'],
      };

      final response = SyncLocalFilesResponse.fromJson(json);

      expect(response.newConversationIds, ['conv-1', 'conv-2']);
      expect(response.updatedConversationIds, ['conv-3']);
      expect(response.failedSegments, 0);
      expect(response.totalSegments, 0);
      expect(response.errors, isEmpty);
      expect(response.hasPartialFailure, false);
    });

    test('parses HTTP 207 partial failure response', () {
      final json = {
        'new_memories': ['conv-1'],
        'updated_memories': [],
        'failed_segments': 1,
        'total_segments': 2,
        'errors': ['Failed to process segment syncing/uid/123.wav: Deepgram returned no words'],
      };

      final response = SyncLocalFilesResponse.fromJson(json);

      expect(response.newConversationIds, ['conv-1']);
      expect(response.updatedConversationIds, isEmpty);
      expect(response.failedSegments, 1);
      expect(response.totalSegments, 2);
      expect(response.errors, hasLength(1));
      expect(response.errors.first, contains('Deepgram returned no words'));
      expect(response.hasPartialFailure, true);
    });

    test('hasPartialFailure is false when failedSegments is 0', () {
      final json = {
        'new_memories': ['conv-1'],
        'updated_memories': [],
        'failed_segments': 0,
        'total_segments': 1,
        'errors': [],
      };

      final response = SyncLocalFilesResponse.fromJson(json);
      expect(response.hasPartialFailure, false);
    });

    test('handles missing optional fields gracefully', () {
      final json = {'new_memories': [], 'updated_memories': []};

      final response = SyncLocalFilesResponse.fromJson(json);
      expect(response.failedSegments, 0);
      expect(response.totalSegments, 0);
      expect(response.errors, isEmpty);
      expect(response.hasPartialFailure, false);
    });

    test('handles multiple errors in partial failure', () {
      final json = {
        'new_memories': ['conv-1'],
        'updated_memories': [],
        'failed_segments': 3,
        'total_segments': 5,
        'errors': [
          'Failed to process segment 1: Deepgram returned no words',
          'Failed to process segment 2: Connection timeout',
          'Failed to process segment 3: Rate limited',
        ],
      };

      final response = SyncLocalFilesResponse.fromJson(json);
      expect(response.failedSegments, 3);
      expect(response.totalSegments, 5);
      expect(response.errors, hasLength(3));
      expect(response.hasPartialFailure, true);
    });
  });

  group('Backward compatibility', () {
    test('old server response without partial failure fields works', () {
      // Old servers return just new_memories and updated_memories
      final json = {
        'new_memories': ['conv-1'],
        'updated_memories': [],
      };

      final response = SyncLocalFilesResponse.fromJson(json);
      expect(response.hasPartialFailure, false);
      expect(response.newConversationIds, ['conv-1']);
    });
  });
}
