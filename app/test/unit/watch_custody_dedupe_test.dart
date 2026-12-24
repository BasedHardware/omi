import 'dart:convert';
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/watch_live_coverage.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'l5_capture_committed_test.dart' show audioReceipt, root, writeWal;
import '../support/custody_test_helpers.dart';

void main() {
  late Directory dir;
  late WatchLiveCoverage coverage;
  late DateTime clock;
  const start = 1792454400;
  const session = '0123456789abcdef0123456789abcdef';
  const name = 'audio_omibatchwatch${session}s0_pcm16_16000_1_fs160_$start.bin';
  Future<LocalWalSyncImpl> openLedger({Future<void> Function(List<Wal>)? persist}) =>
      custodyLedger(now: () => clock, persist: persist);
  NativeRecordingIntake openIntake(LocalWalSyncImpl ledger, {Future<bool> Function()? dedupeOff}) =>
      NativeRecordingIntake(ledger, coverage: coverage, dedupeOff: dedupeOff ?? (() async => false), now: () => clock);

  setUp(() async {
    dir = await custodyDirectory();
    clock = DateTime.fromMillisecondsSinceEpoch((start + 100) * 1000);
    coverage = WatchLiveCoverage(() async => dir, now: () => clock);
    await File('${dir.path}/$name').writeAsBytes(encodeWalFrames(List.generate(100, (_) => List.filled(320, 0))));
    await Directory('${dir.path}/.watch-receipts').create();
    await File('${dir.path}/.watch-receipts/$name').writeAsString(jsonEncode({
      'metadata': {'version': 1, 'sessionID': session, 'segment': 0, 'startedAt': start, 'ownerUID': 'owner'},
      'digest': 'a' * 64
    }));
    await File('${dir.path}/.watch-receipts/$name').setLastModified(clock);
  });
  tearDown(() async {
    await dir.delete(recursive: true);
  });

  test('covered Watch copy is deleted without upload and native receipt stays', () async {
    await coverage.record('owner', start.toDouble(), start + .5, serverReachable: true);
    await coverage.record('owner', start + .4, start + .95, serverReachable: true);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger, coverage: coverage, dedupeOff: () async => false).scan();
    expect(await File('${dir.path}/$name').exists(), isFalse);
    expect(await File('${dir.path}/.watch-receipts/$name').exists(), isTrue);
    expect(await ledger.getAllWals(), isEmpty);
    final restored =
        WatchLiveCoverage(() async => dir, now: () => DateTime.fromMillisecondsSinceEpoch((start + 100) * 1000));
    expect(await restored.covers('owner', start.toDouble(), start + 1), isTrue);
    expect(await restored.covers('other', start.toDouble(), start + 1), isFalse);
  });

  for (final mode in ['uncovered', 'kill-switch', 'flag-error', 'unknown']) {
    test('$mode keeps Watch audio in automatic, unbound custody', () async {
      if (mode != 'uncovered') await coverage.record('owner', start.toDouble(), start + 1, serverReachable: true);
      final ledger = await custodyLedger();
      await NativeRecordingIntake(ledger,
              coverage: coverage,
              dedupeOff: mode == 'unknown'
                  ? null
                  : () async {
                      if (mode == 'flag-error') throw StateError('flag');
                      return mode == 'kill-switch';
                    })
          .scan();
      final wal = (await ledger.getAllWals()).single;
      expect(wal.holdForUser, isFalse);
      expect(wal.recordingSessionId, isNull);
      expect(await File('${dir.path}/$name').exists(), isTrue);
    });
  }

  for (final mode in ['serverAudio', 'bind', 'timeout', 'miss']) {
    test('Watch coverage defers until confirmed; $mode resolves custody safely', () async {
      final ledger = await openLedger();
      final live = Wal(
          timerStart: start,
          codec: BleAudioCodec.pcm16,
          sampleRate: 16000,
          seconds: 1,
          totalFrames: 100,
          storage: WalStorage.disk,
          status: mode == 'miss' ? WalStatus.miss : WalStatus.synced,
          device: 'watch-live',
          deviceType: DeviceType.appleWatch,
          ownerUid: 'owner',
          filePath: 'audio_watch-live_pcm16_16000_1_$start.bin');
      await File('${dir.path}/${live.filePath}')
          .writeAsBytes(encodeWalFrames(List.generate(100, (_) => List.filled(320, 0))));
      await ledger.addExternalWal(live, admittedGeneration: ledger.sessionGeneration);
      final intake = openIntake(ledger);
      await intake.scan();
      final file = File('${dir.path}/$name');
      expect(await file.exists(), isTrue);
      expect(ledger.nativeWalForFileName(name), isNull, reason: 'deferred copies neither upload nor delete');

      if (mode == 'serverAudio') {
        live.audioEvidence = WalAudioEvidence.serverAudio;
        live.syncedAt = start + 10;
      } else if (mode == 'bind') {
        await ledger.stampConversationId(start, 'server-conversation');
        expect(live.conversationId, 'server-conversation');
      }
      if (mode == 'timeout' || mode == 'bind' || mode == 'miss') {
        if (mode == 'bind') {
          // Stamping a conversation ID alone is not server audio confirmation: still deferred.
          await intake.scan();
          expect(await file.exists(), isTrue);
          expect(ledger.nativeWalForFileName(name), isNull);
        }
        clock = clock.add(NativeRecordingIntake.unboundWatchReceiptTimeout + const Duration(seconds: 1));
      }
      await intake.scan();
      if (mode == 'serverAudio') {
        expect(await file.exists(), isFalse);
        expect(ledger.nativeWalForFileName(name), isNull);
      } else {
        expect(await file.exists(), isTrue);
        final admitted = ledger.nativeWalForFileName(name)!;
        expect(admitted.status, WalStatus.miss);
        expect(admitted.holdForUser, isFalse);
        expect(admitted.recordingSessionId, isNull);
      }
      expect(await File('${dir.path}/.watch-receipts/$name').exists(), isTrue);
    });
  }

  for (final refusal in [
    WalStatus.uploadRejected,
    WalStatus.corrupted,
    WalStatus.unsupportedAudio,
    WalStatus.outsideRecoveryWindow,
  ]) {
    test('refused covering Watch WAL (${refusal.name}, <60d) prunes stale durable and admits immediately', () async {
      final ledger = await openLedger();
      // Foreign-owner durable proof and valid serverAudio reachable proof must survive active-owner pruning.
      await coverage.record('other-owner', start.toDouble(), start + 1, serverReachable: false);
      await coverage.record('owner', start + 100.0, start + 101.0, serverReachable: true);
      final live = Wal(
          timerStart: start,
          codec: BleAudioCodec.pcm16,
          sampleRate: 16000,
          seconds: 1,
          totalFrames: 100,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          conversationId: 'conv-refused',
          device: 'watch-live',
          deviceType: DeviceType.appleWatch,
          ownerUid: 'owner',
          filePath: 'audio_watch-live_pcm16_16000_1_$start.bin');
      await File('${dir.path}/${live.filePath}')
          .writeAsBytes(encodeWalFrames(List.generate(100, (_) => List.filled(320, 0))));
      await ledger.addExternalWal(live, admittedGeneration: ledger.sessionGeneration);
      // Simulate prior scan/flush recording durable coverage while still miss, then server refusal.
      await ledger.refreshWatchCoverage(coverage);
      expect(await coverage.covers('owner', start.toDouble(), start + 1, serverReachable: false), isTrue);
      live.status = refusal;
      await ledger.persistRetryMetadata(live);

      // Even before unboundWatchReceiptTimeout, stale durable coverage is pruned and the Watch copy admits immediately.
      await openIntake(ledger).scan();
      expect(await File('${dir.path}/$name').exists(), isTrue);
      expect(ledger.nativeWalForFileName(name)?.status, WalStatus.miss);
      expect(await coverage.covers('owner', start.toDouble(), start + 1, serverReachable: false), isFalse);
      expect(await coverage.covers('other-owner', start.toDouble(), start + 1, serverReachable: false), isTrue);
      expect(await coverage.covers('owner', start + 100.0, start + 101.0, serverReachable: true), isTrue);
    });
  }

  test('age and upload acceptance do not prove Watch audio', () {
    final row = Wal(
      timerStart: start,
      codec: BleAudioCodec.opus,
      seconds: 10,
      storage: WalStorage.disk,
      status: WalStatus.synced,
      device: 'watch-live',
      deviceType: DeviceType.appleWatch,
      uploadedAt: start + 15,
      syncedAt: start + 25,
    );
    expect(watchWalConfirmedForDedupe(row, nowSeconds: start + 70 * 86400), isFalse);
    row.audioEvidence = WalAudioEvidence.serverAudio;
    expect(watchWalConfirmedForDedupe(row, nowSeconds: start + 70 * 86400), isTrue);
  });

  test('unknown timerStart, negative seconds, and invalidCaptureTime never trigger 60d Watch dedupe', () {
    const now = start + 100 * 86400;
    final unknownClock = Wal(
      timerStart: 0,
      codec: BleAudioCodec.pcm16,
      seconds: 60,
      status: WalStatus.outsideRecoveryWindow,
      storage: WalStorage.disk,
      device: 'watch-live',
      deviceType: DeviceType.appleWatch,
    );
    final negativeSeconds = Wal(
      timerStart: start + 90 * 86400,
      codec: BleAudioCodec.pcm16,
      seconds: -60 * 86400,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      syncedAt: start + 90 * 86400,
      audioEvidence: WalAudioEvidence.transcriptOnly,
      device: 'watch-live',
      deviceType: DeviceType.appleWatch,
    );
    final invalidCaptureTime = Wal(
      timerStart: start,
      codec: BleAudioCodec.pcm16,
      seconds: 60,
      status: WalStatus.uploadRejected,
      uploadRejectionReason: WalUploadRejection.invalidCaptureTime,
      storage: WalStorage.disk,
      device: 'watch-live',
      deviceType: DeviceType.appleWatch,
    );
    expect(watchWalConfirmedForDedupe(unknownClock, nowSeconds: now), isFalse);
    expect(watchWalConfirmedForDedupe(negativeSeconds, nowSeconds: now), isFalse);
    expect(watchWalConfirmedForDedupe(invalidCaptureTime, nowSeconds: now), isFalse);
  });

  for (final kind in ['uploaded', 'transcript_only', 'legacy_transcript_only']) {
    test('unproven $kind covering Watch WAL (<60d) never deletes Watch copy', () async {
      final ledger = await openLedger();
      final live = Wal(
          timerStart: start,
          codec: BleAudioCodec.pcm16,
          sampleRate: 16000,
          seconds: 1,
          totalFrames: 100,
          storage: WalStorage.disk,
          status: kind == 'uploaded' ? WalStatus.uploaded : WalStatus.synced,
          syncedAt: kind == 'uploaded' ? 0 : start + 5,
          uploadedAt: kind == 'uploaded' ? start + 5 : 0,
          jobId: kind == 'uploaded' ? 'job-1' : null,
          conversationId: 'conv-1',
          audioEvidence: kind == 'transcript_only' ? WalAudioEvidence.transcriptOnly : null,
          device: 'watch-live',
          deviceType: DeviceType.appleWatch,
          ownerUid: 'owner',
          filePath: 'audio_watch-live_pcm16_16000_1_$start.bin');
      await File('${dir.path}/${live.filePath}')
          .writeAsBytes(encodeWalFrames(List.generate(100, (_) => List.filled(320, 0))));
      await ledger.addExternalWal(live, admittedGeneration: ledger.sessionGeneration);

      final intake = openIntake(ledger);
      await intake.scan();
      expect(await File('${dir.path}/$name').exists(), isTrue);
      expect(ledger.nativeWalForFileName(name), isNull);

      clock = clock.add(NativeRecordingIntake.unboundWatchReceiptTimeout + const Duration(seconds: 1));
      await intake.scan();
      expect(await File('${dir.path}/$name').exists(), isTrue);
      expect(ledger.nativeWalForFileName(name)?.status, WalStatus.miss);
    });
  }

  Future<void> seedLegacyCoverage(int version) async {
    final ranges = {
      'owner': [
        [start, start + 1]
      ]
    };
    await File('${dir.path}/watch_live_coverage.json').writeAsString(jsonEncode({
      'version': version,
      'durable': ranges,
      'reachable': ranges,
    }));
    coverage = WatchLiveCoverage(() async => dir, now: () => clock);
  }

  test('legacy v2 coverage journal cannot delete or defer a Watch copy', () async {
    await seedLegacyCoverage(2);
    expect(await coverage.covers('owner', start.toDouble(), start + 1), isFalse);
    final ledger = await openLedger();
    await openIntake(ledger).scan();
    expect(await File('${dir.path}/$name').exists(), isTrue);
    expect(ledger.nativeWalForFileName(name)?.status, WalStatus.miss);
  });

  for (final livePresent in [true, false]) {
    test('inherited v3 Watch coverage only defers recovery (live row present: $livePresent)', () async {
      if (livePresent) {
        final previous = await openLedger();
        final live = Wal(
          timerStart: start,
          codec: BleAudioCodec.pcm16,
          sampleRate: 16000,
          seconds: 1,
          totalFrames: 100,
          storage: WalStorage.disk,
          status: WalStatus.synced,
          uploadedAt: start + 5,
          syncedAt: start + 10,
          device: 'watch-live',
          deviceType: DeviceType.appleWatch,
          ownerUid: 'owner',
          filePath: 'audio_watch-live_pcm16_16000_1_$start.bin',
        );
        await writeWal(dir, live);
        await previous.addExternalWal(live, admittedGeneration: previous.sessionGeneration);
      }
      // The old writer counted upload and sync timestamps as server coverage.
      await seedLegacyCoverage(3);
      final ledger = await openLedger();
      final rows = await ledger.getAllWals();
      expect(rows, hasLength(livePresent ? 1 : 0));
      if (livePresent) {
        expect(rows.single.audioEvidence, isNull);
        expect(await ledger.nativeWalIsDurable(rows.single, ledger.sessionGeneration), isTrue);
      }
      final intake = openIntake(ledger);
      final file = File('${dir.path}/$name');
      final receipt = File('${dir.path}/.watch-receipts/$name');
      final audioBytes = await file.readAsBytes();
      final receiptBytes = await receipt.readAsBytes();
      Future<void> scanAndCheckCopy() async {
        await intake.scan();
        expect(await file.readAsBytes(), audioBytes);
        expect(await receipt.readAsBytes(), receiptBytes);
        expect(await coverage.covers('owner', start.toDouble(), start + 1), isFalse);
      }

      await scanAndCheckCopy();
      expect(ledger.nativeWalForFileName(name), isNull);
      clock = clock.add(NativeRecordingIntake.unboundWatchReceiptTimeout + const Duration(seconds: 1));
      await scanAndCheckCopy();
      final admitted = ledger.nativeWalForFileName(name)!;
      expect(admitted.status, WalStatus.miss);
      expect(admitted.ownerUid, 'owner');
      expect(admitted.holdForUser, isFalse);
      expect(admitted.recordingSessionId, isNull);
      expect(await ledger.nativeWalIsDurable(admitted, ledger.sessionGeneration), isTrue);
    });
  }

  test('audited serverAudio receipt confirms Watch coverage and survives Free up space', () async {
    final ledger = await openLedger();
    final live = Wal(
        timerStart: start,
        codec: BleAudioCodec.pcm16,
        sampleRate: 16000,
        seconds: 1,
        totalFrames: 100,
        storage: WalStorage.disk,
        status: WalStatus.synced,
        syncedAt: start + 5,
        conversationId: 'conv-1',
        audioEvidence: WalAudioEvidence.transcriptOnly,
        captureRoot: root,
        sourceFrameStart: 0,
        sourceClockEpoch: 0,
        recordingSessionId: 'session',
        device: 'watch-live',
        deviceType: DeviceType.appleWatch,
        ownerUid: 'owner',
        filePath: 'audio_watch-live_pcm16_16000_1_$start.bin');
    await writeWal(dir, live);
    await ledger.addExternalWal(live, admittedGeneration: ledger.sessionGeneration);

    await ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'owner');
    expect(live.audioEvidence, WalAudioEvidence.serverAudio);
    // The verified coverage survives clearing the live WAL before the Watch copy arrives.
    await ledger.deleteAllSyncedWals();
    expect(await ledger.getAllWals(), isEmpty);

    await openIntake(ledger).scan();
    expect(await File('${dir.path}/$name').exists(), isFalse);
    expect(await File('${dir.path}/.watch-receipts/$name').exists(), isTrue);
    expect(await ledger.getAllWals(), isEmpty);
  });

  test('past 60 days a transcript alone cannot authorize removing the Watch copy', () async {
    clock = DateTime.fromMillisecondsSinceEpoch((start + 61 * 86400) * 1000);
    coverage = WatchLiveCoverage(() async => dir, now: () => clock);

    final uncoveredLedger = await openLedger();
    await openIntake(uncoveredLedger).scan();
    expect(await File('${dir.path}/$name').exists(), isTrue);
    expect(uncoveredLedger.nativeWalForFileName(name)?.status, WalStatus.miss);

    // Reset index, file and receipt for the covered >=60d case.
    for (final indexName in ['wals.json', 'wals_delta.jsonl']) {
      final indexFile = File('${dir.path}/$indexName');
      if (indexFile.existsSync()) indexFile.deleteSync();
    }
    await File('${dir.path}/$name').writeAsBytes(encodeWalFrames(List.generate(100, (_) => List.filled(320, 0))));
    await File('${dir.path}/.watch-receipts/$name').setLastModified(clock);
    final coveredLedger = await openLedger();
    final oldLive = Wal(
        timerStart: start,
        codec: BleAudioCodec.pcm16,
        sampleRate: 16000,
        seconds: 1,
        totalFrames: 100,
        storage: WalStorage.disk,
        status: WalStatus.synced,
        syncedAt: start + 5,
        conversationId: 'conv-old',
        audioEvidence: WalAudioEvidence.transcriptOnly,
        device: 'watch-live',
        deviceType: DeviceType.appleWatch,
        ownerUid: 'owner',
        filePath: 'audio_watch-live_pcm16_16000_1_$start.bin');
    await File('${dir.path}/${oldLive.filePath}')
        .writeAsBytes(encodeWalFrames(List.generate(100, (_) => List.filled(320, 0))));
    await coveredLedger.addExternalWal(oldLive, admittedGeneration: coveredLedger.sessionGeneration);

    await openIntake(coveredLedger).scan();
    expect(await File('${dir.path}/$name').exists(), isTrue);
    expect(await File('${dir.path}/.watch-receipts/$name').exists(), isTrue);
  });

  test('legacy journal without server-binding proof cannot delete a copy', () async {
    await File('${dir.path}/watch_live_coverage.json').writeAsString(jsonEncode({
      'owner': [
        [start, start + 1]
      ]
    }));
    expect(await coverage.covers('owner', start.toDouble(), start + 1), isFalse);
  });

  test('coverage below 95 percent, gaps and expired proof keep audio', () async {
    await coverage.record('owner', start.toDouble(), start + .94, serverReachable: true);
    expect(await coverage.covers('owner', start.toDouble(), start + 1), isFalse);
    final expired =
        WatchLiveCoverage(() async => dir, now: () => DateTime.fromMillisecondsSinceEpoch((start + 8 * 86400) * 1000));
    expect(await expired.covers('owner', start.toDouble(), start + 1), isFalse);
  });
  test('live Watch coverage is recorded only after file and ledger are durable', () async {
    final ledger = await custodyLedger();
    final live = Wal(
        timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000,
        codec: BleAudioCodec.pcm16,
        seconds: 1,
        device: 'watch-live',
        deviceType: DeviceType.appleWatch,
        ownerUid: 'owner',
        status: WalStatus.synced,
        storage: WalStorage.mem,
        totalFrames: 100,
        data: List.generate(100, (_) => List.filled(320, 0)));
    ledger.testWals = [live];
    expect(await ledger.watchCoverage.covers('owner', live.timerStart.toDouble(), live.timerStart + 1), isFalse);
    await ledger.syncAll();
    expect(live.storage, WalStorage.disk);
    expect(await ledger.hasDurableWal(live, admittedGeneration: ledger.sessionGeneration), isTrue);
    expect(await ledger.watchCoverage.covers('owner', live.timerStart.toDouble(), live.timerStart + 1), isFalse);
    expect(
        await ledger.watchCoverage
            .covers('owner', live.timerStart.toDouble(), live.timerStart + 1, serverReachable: false),
        isTrue);
  });

  test('an index failure creates no Watch coverage proof', () async {
    final ledger = await custodyLedger(persist: (_) async => throw StateError('disk failure'));
    final live = Wal(
        timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000,
        codec: BleAudioCodec.pcm16,
        seconds: 1,
        device: 'watch-live',
        deviceType: DeviceType.appleWatch,
        ownerUid: 'owner',
        status: WalStatus.synced,
        storage: WalStorage.mem,
        totalFrames: 100,
        data: List.generate(100, (_) => List.filled(320, 0)));
    ledger.testWals = [live];
    await expectLater(ledger.syncAll(), throwsStateError);
    expect(await ledger.watchCoverage.covers('owner', live.timerStart.toDouble(), live.timerStart + 1), isFalse);
  });

  test('Watch checkpoint retains socket-sent frames before a minute receipt without ending the session', () async {
    final ledger = await custodyLedger();
    ledger.sourceDeviceType = DeviceType.appleWatch;
    ledger.setActiveRecordingSessionId('live-session');
    await ledger.onAudioCodecChanged(BleAudioCodec.pcm16, deviceInfo: (id: 'apple-watch', model: 'Watch9,1'));
    for (var i = 0; i < 100; i++) {
      final key = FrameSyncKey.fromIndex(i);
      ledger.onFrameCaptured(WalFrame(payload: List.filled(320, 0), syncKey: key));
      ledger.markFrameSynced(key);
    }
    await ledger.checkpointWatchAudio();
    final live = (await ledger.getAllWals()).single;
    expect(live.deviceType, DeviceType.appleWatch);
    expect(live.totalFrames, 100);
    expect(live.recordingSessionId, 'live-session');
    expect(await ledger.watchCoverage.covers('owner', live.timerStart.toDouble(), live.timerStart + 1), isFalse);
    expect(
        await ledger.watchCoverage
            .covers('owner', live.timerStart.toDouble(), live.timerStart + 1, serverReachable: false),
        isTrue);
  });
}
