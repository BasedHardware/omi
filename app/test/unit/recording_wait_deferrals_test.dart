import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';

void main() {
  test('a recording wait holds only its own conversation until it expires', () async {
    var now = DateTime.utc(2026, 11, 7, 12);
    final waits = RecordingWaitDeferrals(() => now);

    await waits.defer({'stuck-conversation'}, 30);

    expect(waits.isWaiting('stuck-conversation'), isTrue);
    expect(waits.isWaiting('other-conversation'), isFalse);
    expect(waits.isWaiting(null), isFalse);
    now = now.add(const Duration(seconds: 29));
    expect(waits.isWaiting('stuck-conversation'), isTrue);
    now = now.add(const Duration(seconds: 8));
    expect(waits.isWaiting('stuck-conversation'), isFalse);
  });

  test('recording and header hints are bounded independently', () async {
    var now = DateTime.utc(2026, 11, 7, 12);
    final waits = RecordingWaitDeferrals(() => now);

    await waits.defer({'header'}, 999999);
    await waits.defer({'recording'}, 30, recordingWaitSeconds: 999999);
    now = now.add(const Duration(minutes: 5));

    expect(waits.isWaiting('header'), isFalse);
    expect(waits.isWaiting('recording'), isTrue);
    now = now.add(const Duration(minutes: 25));
    expect(waits.isWaiting('recording'), isFalse);
  });

  test('a pending response after a daily retry starts with its own short wait', () async {
    var now = DateTime.utc(2026, 12, 1);
    final waits = RecordingWaitDeferrals(() => now);
    final key = RecordingWaitDeferrals.key(filePath: 'old.bin')!;
    await waits.deferDailyRetry(['old.bin']);
    now = now.add(const Duration(days: 1));
    await waits.defer({key}, 30);
    expect(waits.isWaiting(key), isTrue);
    expect(waits.isDailyRetryWaiting('old.bin'), isFalse);
    now = now.add(const Duration(seconds: 38));
    expect(waits.isWaiting(key), isFalse);
  });

  test('a recognized wait without server pacing still holds for the default', () async {
    var now = DateTime.utc(2026, 11, 7, 12);
    final waits = RecordingWaitDeferrals(() => now);

    await waits.defer({'a'}, null);
    await waits.defer({'b'}, 0);

    expect(waits.isWaiting('a'), isTrue);
    expect(waits.isWaiting('b'), isTrue);
    now = now.add(const Duration(seconds: RecordingWaitDeferrals.defaultWaitSeconds - 1));
    expect(waits.isWaiting('a'), isTrue);
    expect(waits.isWaiting('b'), isTrue);
    now = now.add(const Duration(seconds: 8));
    expect(waits.isWaiting('a'), isFalse);
    expect(waits.isWaiting('b'), isFalse);
  });

  test('repeated refusals grow the delay within the jitter window and reset on acceptance', () async {
    var now = DateTime.utc(2026, 11, 7, 12);
    final waits = RecordingWaitDeferrals(() => now);
    const keys = {'recording'};

    for (final base in [30, 60, 120, 240, 240]) {
      await waits.defer(keys, 30);
      now = now.add(Duration(seconds: base - 1));
      expect(waits.isWaiting(keys.single), isTrue);
      now = now.add(Duration(seconds: base ~/ 4 + 1));
      expect(waits.isWaiting(keys.single), isFalse);
    }

    await waits.clear(keys);
    await waits.defer(keys, 30);
    now = now.add(const Duration(seconds: 37));
    expect(waits.isWaiting(keys.single), isFalse);
  });

  test('only a record_capture_pending body carries recording pacing', () {
    expect(
      syncUploadServerWaitSeconds(
          http.Response('{"code":"record_capture_pending","detail":"x","retry_after_seconds":1800}', 503)),
      1800,
    );
    expect(syncUploadServerWaitSeconds(http.Response('{"code":"record_capture_pending"}', 503)), isNull);
    expect(
        syncUploadServerWaitSeconds(
            http.Response('{"code":"sync_dispatch_unavailable","retry_after_seconds":30}', 503)),
        isNull);
    expect(syncUploadServerWaitSeconds(http.Response('Service Unavailable', 503)), isNull);
  });
}
