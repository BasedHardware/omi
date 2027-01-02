import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/custody_legacy_projection.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_file_manager.dart';
import '../support/custody_test_helpers.dart';

class _Pendant implements DeviceConnection {
  final advances = <int>[];

  @override
  int get ringCustodyEpoch => 1;

  @override
  Future<RingCommandAck?> advanceRingCustody(int seq,
      {required int expectedEpoch, required int? expectedRingId}) async {
    advances.add(seq);
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  const channel = MethodChannel('com.omi/capture_policy');
  const bytes = [1, 0, 0, 0, 5];
  late Directory dir;
  late File file;
  late bool released;

  setUp(() async {
    released = true;
    dir = await custodyDirectory();
    file = File('${dir.path}/audio_omibatchpark42_opus_fs320_16000_1_fs320_1720000000.bin');
    await file.writeAsBytes(bytes);
    await File('${file.path}.park.json').writeAsString(jsonEncode({'uid': 'owner', 'recordingSessionId': 'session'}));
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      expect(call.method, 'claimLockedPark');
      return released;
    });
  });
  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
    await dir.delete(recursive: true);
  });

  Future<void> receipt(String digest) async {
    await File('${file.path}.uploaded.json').writeAsString(jsonEncode({
      'syncJobId': 'bp_abc',
      'sha256': digest,
      'uploadedAt': 1720000005,
    }));
  }

  test('native content-in-progress survives restart as a pollable job, never a fresh upload', () async {
    await File('${file.path}.custody.json').writeAsString(jsonEncode({
      'schema_version': 1,
      'state': 'waitingServer',
      'reason': 'contentInProgress',
      'job_id': 'poll-me',
      'sha256': sha256.convert(bytes).toString(),
      'next_attempt_at_ms': 1720000005001,
    }));
    final ledger = await custodyLedger();
    await ledger.intakeNativeRecordings();
    final restored = await custodyLedger();
    final wal = (await restored.getAllWals()).single;
    expect(wal.status, WalStatus.uploaded);
    expect(wal.jobId, 'poll-me');
    expect(custodyOfWal(wal).reason, CustodyReason.contentInProgress);
    expect(custodyOfWal(wal).nextAttemptAt, 1720000006);
    expect(await file.readAsBytes(), bytes);
  });

  test('owned loss markers remain distinct from audio and are deduplicated across scans', () async {
    final ledger = await custodyLedger();
    final name = '${file.uri.pathSegments.last}.part';
    for (final owner in ['owner', 'foreign']) {
      final ms = owner == 'owner' ? 1720000005000 : 1720000006000;
      await File('${dir.path}/$name.$ms.lost.json').writeAsString(jsonEncode({
        'schema_version': 1,
        'state': 'lost',
        'reason': 'diskFull',
        'loss_code': 'disk_full',
        'owner_uid': owner,
        'file_path': name,
        'lost_at_ms': ms,
      }));
    }
    await ledger.intakeNativeRecordings();
    final losses = ledger.nativeLosses;
    await ledger.intakeNativeRecordings();
    expect(ledger.nativeLosses, same(losses));
    expect(losses.values.single.row.reason, CustodyReason.diskFull);
    expect(losses.values.single.wal.filePath, isNull);
    expect((await ledger.getAllWals()).single.filePath, file.uri.pathSegments.last);
  });

  test('active files wait, then a matching job goes to the poller once even after restart', () async {
    await receipt(sha256.convert(bytes).toString());
    final ledger = await custodyLedger();
    released = false;
    await ledger.intakeNativeRecordings();
    expect(await ledger.getAllWals(), isEmpty);
    released = true;
    await ledger.intakeNativeRecordings();
    final restored = await custodyLedger();
    await NativeRecordingIntake(restored).scan();
    final row = (await restored.getAllWals()).single;
    expect(row.status, WalStatus.uploaded);
    expect(row.jobId, 'bp_abc');
    expect(row.uploadedAt, 1720000005);
    expect(row.recordingSessionId, 'session');
    expect(row.holdForUser, isFalse);
    expect(await file.readAsBytes(), bytes);
  });

  for (final bad in ['offline', 'wrong digest', 'torn receipt']) {
    test('$bad preserves auto retry and original bytes', () async {
      if (bad == 'wrong digest') await receipt(sha256.convert([0]).toString());
      if (bad == 'torn receipt') await File('${file.path}.uploaded.json').writeAsString('{');
      final ledger = await custodyLedger();
      await NativeRecordingIntake(ledger).scan();
      final row = (await ledger.getAllWals()).single;
      expect(row.status, WalStatus.miss);
      expect(row.jobId, isNull);
      expect(row.holdForUser, isFalse);
      expect(await file.readAsBytes(), bytes);
    });
  }

  test('a post-handoff cut is retried by time without binding it to the live session', () async {
    await File('${file.path}.park.json').writeAsString(jsonEncode({'uid': 'owner', 'postHandoff': true}));
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final row = (await ledger.getAllWals()).single;
    expect(row.recordingSessionId, isNull);
    final later = await ledger.finalizeAndSnapshotSession(sessionStartSeconds: 1720000000, recordingSessionId: 'next');
    await ledger.stampConversationSnapshot(later!, 'next-conversation');
    expect(row.conversationId, isNull, reason: 'a later live close cannot take a time-bound cut');
    expect(row.status, WalStatus.miss);
    expect(row.holdForUser, isFalse);
    expect(await file.readAsBytes(), bytes);
  });

  test('a missing live ID without a post-handoff stamp is still unclaimed', () async {
    await File('${file.path}.park.json').writeAsString(jsonEncode({'uid': 'owner'}));
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    expect(await ledger.getAllWals(), isEmpty);
    expect(await file.readAsBytes(), bytes);
  });

  test('a different login or missing owner stamp cannot claim the file', () async {
    final owner = File('${file.path}.park.json');
    await owner.writeAsString(jsonEncode({'uid': 'foreign', 'recordingSessionId': 'session'}));
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    await owner.delete();
    await NativeRecordingIntake(ledger).scan();
    expect(await ledger.getAllWals(), isEmpty);
    expect(await file.exists(), isTrue);
  });

  test('process death preserves the complete prefix of the released part', () async {
    final part = await file.rename('${file.path}.part');
    await part.writeAsBytes([3, 0, 0, 0, 4], mode: FileMode.append);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    expect((await ledger.getAllWals()).single.totalFrames, 1);
    expect(await file.readAsBytes(), bytes);
  });

  test('a burst of finalize notifications walks the directory at most twice and still sees a late arrival', () async {
    await receipt(sha256.convert(bytes).toString());
    final ledger = await custodyLedger();
    final intake = NativeRecordingIntake(ledger);
    final burst = [for (var i = 0; i < 100; i++) intake.scan()];
    // A file that lands while the first walk runs is picked up by the trailing walk.
    final late = File('${dir.path}/audio_omibatchpark43_opus_fs320_16000_1_fs320_1720000100.bin');
    await late.writeAsBytes(bytes);
    await File('${late.path}.park.json').writeAsString(jsonEncode({'uid': 'owner', 'recordingSessionId': 'session'}));
    burst.add(intake.scan());
    await Future.wait(burst);
    expect(intake.walksForTesting, lessThanOrEqualTo(2));
    expect((await ledger.getAllWals()).map((w) => w.filePath?.split('/').last).toSet(),
        {file.path.split('/').last, late.path.split('/').last});
    await intake.scan();
    expect(intake.walksForTesting, lessThanOrEqualTo(3), reason: 'a later request walks again');
  });

  group('ring proof of a parked file', () {
    const device = 'AA-PENDANT';
    late _Pendant pendant;
    late PendantRingCustody custody;
    late LocalWalSyncImpl ledger;

    RingInfo ring(int read, int write, {int id = 42}) => RingInfo(
        readSeq: read,
        writeSeq: write,
        capacityPackets: 100000,
        droppedPackets: 0,
        packetSize: 444,
        advertisedCaps: 0x0F,
        contractVersion: 1,
        ringId: id,
        infoBytes: 41);

    Future<void> connect({int read = 100, int id = 42}) async {
      await custody.beginConnection(device, 1, ring(read, 5000, id: id));
      custody.setLivePersistEnabled(device, 1, true);
    }

    setUp(() async {
      await file.delete();
      await File('${file.path}.park.json').delete();
      await WalFileManager.init();
      pendant = _Pendant();
      custody = PendantRingCustody();
      await connect();
      ledger = LocalWalSyncImpl(CustodyListener(),
          custody: custody, freeDiskBytes: () async => 1 << 40, connectionResolver: (_) async => pendant);
      await ledger.loadForOnDeviceWorker();
    });
    tearDown(() async => custody.flush());

    /// A file of [count] one-packet frames, named so that listing order is not capture order.
    Future<void> parkedFile(String marker, int start, int first, int count, List<(int, int)> marks,
        {Map<String, Object?> stamp = const {}, int? frames}) async {
      final audio = File('${dir.path}/audio_omibatchpark${marker}_opus_fs320_16000_1_fs320_$start.bin');
      await audio.writeAsBytes([
        for (var i = 0; i < (frames ?? count); i++) ...[1, 0, 0, 0, i & 0xFF]
      ]);
      await File('${audio.path}.park.json').writeAsString(jsonEncode({
        'uid': 'owner',
        'recordingSessionId': 'session',
        'deviceId': device.toLowerCase(),
        'ringId': 42,
        'ringEpoch': 1,
        'firstPacketNumber': first & 0xFFFF,
        'lastPacketNumber': (first + count - 1) & 0xFFFF,
        'packetCount': count,
        'liveMarks': [
          for (final (seq, packet) in marks) {'seq': seq, 'packet': packet & 0xFFFF}
        ],
        ...stamp,
      }));
    }

    Future<void> scan() => NativeRecordingIntake(ledger, custody: custody).scan();

    /// Two back-to-back files across the u16 counter wrap; the range [130, 160) spans both.
    Future<void> twoFiles({int secondFirst = 65636, Map<String, Object?> stamp = const {}}) async {
      await parkedFile('b', 1720000000, 65436, 200, [(100, 65436), (130, 65586)]);
      await parkedFile('a', 1720000004, secondFirst, 200, [(160, 65736), (180, 65836)], stamp: stamp);
    }

    test('back-to-back files release every ring record they hold, and nothing is read again', () async {
      await twoFiles();
      await scan();
      expect(await ledger.getAllWals(), hasLength(2));
      expect(pendant.advances.last, 180);
      expect(await custody.isDurableLiveRecord(device, 42, 145), isTrue, reason: 'a record split across the files');
      expect((await WalFileManager.loadIndexedWals()).map((w) => w.liveDeviceId).toSet(), {device});
    });

    test('a pendant that reconnects only after intake still learns what the park proved', () async {
      custody.endConnection(device, 1);
      await twoFiles();
      await scan();
      expect(pendant.advances, isEmpty);
      await connect();
      expect(custody.advanceTarget(device, 1), 180);
    });

    test('a lost packet between files leaves its records on the pendant', () async {
      await twoFiles(secondFirst: 65637);
      await scan();
      expect(await ledger.getAllWals(), hasLength(2), reason: 'the audio is kept either way');
      expect(pendant.advances.last, 130);
      expect(await custody.isDurableLiveRecord(device, 42, 145), isFalse);
      expect(await custody.isDurableLiveRecord(device, 42, 170), isTrue);
      expect(custody.advanceTarget(device, 1), isNull, reason: 'never ADVANCE across the gap');
    });

    final incomplete = <String, (Map<String, Object?>, int?)>{
      'packets lost inside the file': ({'lastPacketNumber': 200}, null),
      'a count that disagrees with the file': ({'packetCount': 199}, null),
      'fewer frames than packets': ({}, 199),
      'another ring': ({'ringId': 43}, null),
      'no live marks': ({'liveMarks': null}, null),
      'marks out of order': (
        {
          'liveMarks': [
            {'seq': 130, 'packet': 0},
            {'seq': 100, 'packet': 150}
          ]
        },
        null
      ),
      'more packets than the records can hold': (
        {
          'liveMarks': [
            {'seq': 100, 'packet': 0},
            {'seq': 300, 'packet': 150}
          ]
        },
        null
      ),
    };
    for (final entry in incomplete.entries) {
      test('${entry.key}: the recording is kept and proves nothing', () async {
        await parkedFile('a', 1720000000, 0, 200, [(100, 0), (130, 150)],
            stamp: entry.value.$1, frames: entry.value.$2);
        await scan();
        final row = (await ledger.getAllWals()).single;
        expect(row.batchLiveSession, isNull);
        expect(row.recordingSessionId, 'session');
        expect(pendant.advances, isEmpty);
        expect(custody.advanceTarget(device, 1), isNull);
      });
    }

    test('an overnight park proves its whole length from one mark per file', () async {
      var packet = 0, seq = 100;
      for (var i = 0; i < 40; i++) {
        final marks = [for (var m = 0; m <= 10; m++) (seq + m * 2, packet + m * 20)];
        await parkedFile('p${40 - i}', 1720000000 + i * 4, packet, 200, marks);
        packet += 200;
        seq += 20;
      }
      await scan();
      expect(await ledger.getAllWals(), hasLength(40));
      expect(pendant.advances.last, seq);
    });
  });
}
