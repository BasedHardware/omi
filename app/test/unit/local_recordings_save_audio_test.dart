// Save in the phone-only sheet and the Activity log only reads a recording's audio: the WAL, its
// file and its custody stay exactly as they were.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/wal.dart';
import '../support/custody_test_helpers.dart';

void main() {
  late Directory dir;
  late List<List<String>> shares;
  const share = MethodChannel('dev.fluttercommunity.plus/share');

  setUp(() async {
    dir = await custodyDirectory();
    shares = [];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(share, (call) async {
      final paths = ((call.arguments as Map)['paths'] as List).cast<String>();
      for (final path in paths) {
        expect(String.fromCharCodes((await File(path).readAsBytes()).sublist(0, 4)), 'RIFF');
      }
      shares.add(paths);
      return 'dev.fluttercommunity.plus/share/success';
    });
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(share, null);
    await dir.delete(recursive: true);
  });

  String name(int start) => 'audio_omibatchphone_pcm16_16000_1_fs160_$start.bin';
  Future<void> audio(int start) => File('${dir.path}/${name(start)}').writeAsBytes([4, 0, 0, 0, 1, 1, 2, 2]);

  test('saving one recording or all of them leaves every WAL, file and custody state unchanged', () async {
    await audio(1720000000);
    await audio(1720003600);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
    addTearDown(view.dispose);
    await view.refresh();
    expect(view.recordings, hasLength(2));
    final failed = ledger.nativeWalForFileName(name(1720000000))!..retryCount = 1;
    await view.refresh();

    Future<Map<String, Object?>> snapshot() async => {
          for (final wal in await ledger.getAllWals())
            wal.filePath!: {
              'json': jsonEncode(wal.toJson()),
              'status': wal.status.name,
              'holdForUser': wal.holdForUser,
              'isSyncing': wal.isSyncing,
              'retryCount': wal.retryCount,
              'bytes': await File('${dir.path}/${wal.filePath}').readAsBytes(),
            },
        };
    final before = await snapshot();
    final listedBefore = [for (final r in view.recordings) '${r.id}|${r.state.name}'];

    await view.saveAudio([view.getById(failed.filePath!)!]);
    await view.saveAudio(view.recordings);

    expect(shares.map((paths) => paths.length), [1, 2], reason: 'Save All shares every file in one sheet');
    expect(await snapshot(), before);
    await view.refresh();
    expect([for (final r in view.recordings) '${r.id}|${r.state.name}'], listedBefore);
    expect(failed.status, WalStatus.miss);
    expect(failed.holdForUser, isTrue);
  });

  test('a recording with no audio on this phone refuses to save instead of sharing nothing', () async {
    final ledger = await custodyLedger();
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
    addTearDown(view.dispose);
    await expectLater(view.saveAudio(const []), throwsStateError);
    expect(shares, isEmpty);
  });
}
