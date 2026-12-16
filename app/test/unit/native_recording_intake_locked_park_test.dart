import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/wal.dart';
import '../support/custody_test_helpers.dart';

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
}
