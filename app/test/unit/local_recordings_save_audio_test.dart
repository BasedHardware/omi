// Save in the phone-only sheet and the Activity log only reads a recording's audio: the WAL, its
// file and its custody stay exactly as they were.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/activity/save_phone_audio.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/batch_recording.dart';
import '../support/custody_test_helpers.dart';
import '../support/recording_analytics.dart';

void main() {
  late Directory dir;
  late List<List<String>> shares;
  late String shareResult;
  const share = MethodChannel('dev.fluttercommunity.plus/share');

  setUp(() async {
    dir = await custodyDirectory();
    shares = [];
    shareResult = 'dev.fluttercommunity.plus/share/success';
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(share, (call) async {
      final paths = ((call.arguments as Map)['paths'] as List).cast<String>();
      for (final path in paths) {
        expect(String.fromCharCodes((await File(path).readAsBytes()).sublist(0, 4)), 'RIFF');
      }
      shares.add(paths);
      return shareResult;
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

  test('Save All also saves owner_unknown files in the same sheet and changes nothing', () async {
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final other = Directory('${dir.path}/elsewhere')..createSync();
    final orphan = File('${other.path}/${name(1710000000)}')..writeAsBytesSync([4, 0, 0, 0, 3, 3, 4, 4]);
    final orphanFiles = [
      OrphanAudioExportFile(path: orphan.path, info: BatchRecordingInfo.fromFileName(name(1710000000))!),
      // Gone by the time the export runs: skipped, and the rest still save.
      OrphanAudioExportFile(
          path: '${other.path}/${name(1700000000)}', info: BatchRecordingInfo.fromFileName(name(1700000000))!),
    ];
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false, ownerUnknownAudio: () async => orphanFiles);
    addTearDown(view.dispose);
    await view.refresh();
    final walsBefore = [for (final wal in await ledger.getAllWals()) jsonEncode(wal.toJson())];

    final result = await view.saveAllAudio(view.recordings);

    expect(shares.map((paths) => paths.length), [2], reason: 'one recording and one owner_unknown file, one sheet');
    expect(result.saved, 2);
    expect(result.skipped, 1);
    expect(orphan.readAsBytesSync(), [4, 0, 0, 0, 3, 3, 4, 4], reason: 'the owner_unknown file is only read');
    expect([for (final wal in await ledger.getAllWals()) jsonEncode(wal.toJson())], walsBefore,
        reason: 'nothing is adopted into the WAL index');
  });

  test('Availability and Save All find owner_unknown audio with no held recordings', () async {
    final ledger = await custodyLedger();
    final orphan = File('${dir.path}/audio_pendant_pcm16_16000_1_fs160_1710000000.bin');
    final bytes = [4, 0, 0, 0, 3, 3, 4, 4];
    await orphan.writeAsBytes(bytes);
    // Evidence of a foreign account prevents the classifier from inferring an owner.
    await File('${dir.path}/capture_committed_foreign.json').writeAsString('[]');
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
    addTearDown(view.dispose);
    await view.refreshExportAvailability();

    expect(view.hasOwnerUnknownAudio, isTrue);
    expect(view.recordings, isEmpty);
    expect((await view.saveAllAudio(const [])).saved, 1);
    expect(await orphan.readAsBytes(), bytes);
    expect(await ledger.getAllWals(), isEmpty);

    await orphan.delete();
    await expectLater(view.saveAllAudio(const []), throwsStateError);
    await view.refreshExportAvailability();
    expect(view.hasOwnerUnknownAudio, isFalse);
    expect(shares, hasLength(1));
  });

  test('Save All reports a skipped file before the share sheet opens', () async {
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final view = LocalRecordingsProvider(
        ledger: ledger,
        initialize: false,
        ownerUnknownAudio: () async => [
              OrphanAudioExportFile(
                path: '${dir.path}/${name(1710000000)}',
                info: BatchRecordingInfo.fromFileName(name(1710000000))!,
              ),
            ]);
    addTearDown(view.dispose);
    await view.refresh();
    final sharesAtPartial = <int>[];
    final result = await view.saveAllAudio(view.recordings, onPartial: (_) => sharesAtPartial.add(shares.length));
    expect(sharesAtPartial, [0], reason: 'the partial export is reported once, before any share sheet');
    expect(result.skipped, 1);
    expect(shares, hasLength(1));
  });

  for (final scenario in [
    (label: 'partial export shows an error and still shares', skipFile: true, dismiss: false),
    (label: 'complete export shares without an error', skipFile: false, dismiss: false),
    (label: 'dismissed share sheet does not count as saved', skipFile: false, dismiss: true),
  ]) {
    testWidgets('Save All: ${scenario.label}', (tester) async {
      AnalyticsManager.resetForTesting();
      addTearDown(AnalyticsManager.resetForTesting);
      AnalyticsManager.configure(RecordingAnalytics().adapter);
      if (scenario.dismiss) shareResult = '';

      const bodyKey = Key('save_audio_context');
      await tester.pumpWidget(
        const MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          home: Scaffold(body: SizedBox(key: bodyKey)),
        ),
      );
      final context = tester.element(find.byKey(bodyKey));
      await tester.runAsync(() async {
        await audio(1720000000);
        final ledger = await custodyLedger();
        await NativeRecordingIntake(ledger).scan();
        final view = LocalRecordingsProvider(
          ledger: ledger,
          initialize: false,
          ownerUnknownAudio: () async => [
            if (scenario.skipFile)
              OrphanAudioExportFile(
                path: '${dir.path}/${name(1710000000)}',
                info: BatchRecordingInfo.fromFileName(name(1710000000))!,
              ),
          ],
        );
        addTearDown(view.dispose);
        await view.refresh();
        await savePhoneAudio(context, view, view.recordings, source: 'all');
      });
      await tester.pumpAndSettle();

      expect(shares.map((paths) => paths.length), [1]);
      expect(
        find.text(AppLocalizations.of(context).phoneOnlySaveFailed),
        scenario.skipFile ? findsOneWidget : findsNothing,
      );
      expect(AnalyticsManager.queuedEventCountForTesting, scenario.skipFile || scenario.dismiss ? 0 : 1);
    });
  }

  test('the real census lists a finished batch recording nothing adopted, never one still being written', () async {
    await audio(1710000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan(); // adopted: a recording row, never listed again here
    final finished = File('${dir.path}/${name(1720000000)}')..writeAsBytesSync([4, 0, 0, 0, 1, 1, 2, 2]);
    File('${dir.path}/${name(1720003600)}.part').writeAsBytesSync([4, 0, 0, 0, 1, 1, 2, 2]);

    final files = await ownerUnknownAudioForExport(
      ledger,
      censusOverride: () => captureRecordingCensus(
        documents: dir.path,
        memoryBuckets: ledger.recordingInventorySnapshot,
        phoneSeconds: DateTime.now().millisecondsSinceEpoch ~/ 1000,
        currentOwner: 'owner',
        bounded: false,
      ),
    );

    expect([for (final f in files) f.path], [finished.path]);
    expect(files.single.info.timerStart, 1720000000);
    expect(finished.readAsBytesSync(), [4, 0, 0, 0, 1, 1, 2, 2]);
  });

  test('a recording with no audio on this phone refuses to save instead of sharing nothing', () async {
    final ledger = await custodyLedger();
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
    addTearDown(view.dispose);
    await expectLater(view.saveAudio(const []), throwsStateError);
    expect(shares, isEmpty);
  });
}
