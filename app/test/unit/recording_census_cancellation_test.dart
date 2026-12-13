// Wave 6A: a paced census that outlives the foreground stops instead of walking,
// decoding and allocation-probing every recording while the phone is locked.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/recording_inventory.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory docs;
  final now = DateTime.utc(2029, 1, 1);
  final secs = now.millisecondsSinceEpoch ~/ 1000;

  setUp(() async {
    docs = await Directory.systemTemp.createTemp('census_cancel_');
    for (var i = 0; i < 12; i++) {
      await File('${docs.path}/audio_dev_opus_16000_1_fs160_${secs - 86400 * 90 - i}.bin')
          .writeAsBytes([1, 0, 0, 0, 7]);
    }
  });
  tearDown(() async {
    if (await docs.exists()) await docs.delete(recursive: true);
  });

  Future<RecordingOrphanCensus> scan({RecordingCensusCancellation? cancellation}) => captureRecordingCensus(
      documents: docs.path,
      memoryBuckets: {'active': []},
      phoneSeconds: secs,
      currentOwner: 'owner',
      bounded: true,
      dryRunObservation: (at: now, reclaimOff: true),
      cancellation: cancellation);

  test('an uncancelled bounded census still completes with its dry-run report', () async {
    final cancellation = RecordingCensusCancellation();
    addTearDown(cancellation.dispose);
    final census = await scan(cancellation: cancellation);
    expect(census.complete, isTrue);
    const audit = bool.fromEnvironment('OMI_ORPHAN_RECLAIM_DRY_RUN', defaultValue: true);
    if (audit) expect((census.dryRun!['files_observed'] as Map)['files'], 12);
  });

  test('a census cancelled before it starts never walks the directory', () async {
    final cancellation = RecordingCensusCancellation()..cancel();
    addTearDown(cancellation.dispose);
    await expectLater(scan(cancellation: cancellation), throwsA(isA<RecordingCensusCancelled>()));
  });

  test('the worker stops once its owner cancels after it started, returning no partial census', () async {
    final cancellation = RecordingCensusCancellation();
    addTearDown(cancellation.dispose);
    // The start-time check has passed; only the worker isolate's own poll of
    // the shared native word can stop it now (the lifecycle observer's cancel).
    final census = scan(cancellation: cancellation);
    cancellation.cancel();
    await expectLater(census, throwsA(isA<RecordingCensusCancelled>()));
  });

  test('cancel and dispose are safe after the census settles', () async {
    final cancellation = RecordingCensusCancellation();
    await scan(cancellation: cancellation);
    cancellation.dispose();
    cancellation.cancel();
    expect(cancellation.isCancelled, isFalse);
    cancellation.dispose();
  });
}
