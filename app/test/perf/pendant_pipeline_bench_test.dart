import 'package:flutter_test/flutter_test.dart';

import '../../tool/perf/pendant_pipeline_bench.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  for (final pcm in [false, true]) {
    test('indexes every ${pcm ? 'PCM' : 'Opus'} frame with deterministic byte counts', () async {
      for (var pass = 0; pass < 2; pass++) {
        final result = await runPendantBenchmark(packetsPerSecond: 50, seconds: 2, pcm: pcm);
        expect(result['packets_delivered'], 100);
        expect(result['wal_frames'], 100);
        expect(result['bytes_ingested'], pcm ? 64000 : 6000);
        expect(result['wal_audio_bytes'], pcm ? 64400 : 6400);
        expect(result['wal_history_count'], 0);
        expect(result['wal_pending_backlog_count'], 0);
        expect(result['wal_upload_batches'], 0);
        expect(result['gc_count'], isNull);
        expect(result['cpu_ms'], greaterThan(0));
      }
    });
  }

  test('seeds WAL history and pending backlog while verifying captured audio', () async {
    final result = await runPendantBenchmark(packetsPerSecond: 50, seconds: 2, walHistoryCount: 200);
    expect(result['packets_delivered'], 100);
    expect(result['wal_frames'], 100);
    expect(result['bytes_ingested'], 6000);
    expect(result['wal_audio_bytes'], 6400);
    expect(result['wal_history_count'], 200);
    expect(result['wal_pending_backlog_count'], 6);
    expect(result['wal_upload_batches'], greaterThanOrEqualTo(4));
    expect(result['bytes_written_disk'], greaterThan(6400));
    expect(result['cpu_ms'], greaterThan(0));
  });

  test('rejects out-of-range WAL history counts', () async {
    await expectLater(
      runPendantBenchmark(packetsPerSecond: 50, seconds: 2, walHistoryCount: -1),
      throwsArgumentError,
    );
    await expectLater(
      runPendantBenchmark(packetsPerSecond: 50, seconds: 2, walHistoryCount: 80001),
      throwsArgumentError,
    );
  });
}
