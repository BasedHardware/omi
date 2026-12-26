// Save in the phone-only sheet and the Activity log only reads a recording's audio: the WAL, its
// file and its custody stay exactly as they were.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/intl.dart';
import 'package:path/path.dart' as p;
import 'package:share_plus/share_plus.dart' show ShareResultStatus;

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/activity/save_phone_audio.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/audio_player_utils.dart';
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
  Future<bool> yes(int _) async => true;
  Future<bool> Function(int) answer(List<int> asked, bool reply) => (count) async {
        asked.add(count);
        return reply;
      };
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

  final exports = <String, Future<Object?> Function(LocalRecordingsProvider, Wal)>{
    'the share of one recording': (view, _) => view.share(view.recordings.single),
    'the save of one recording': (view, _) => view.saveAudio(view.recordings),
    'the share of a recording in Sync': (_, wal) async => AudioPlayerUtils.instance.shareRecordingAsAudio([wal]),
    'Save All': (view, _) => view.saveAllAudio(view.recordings, confirmUnmatched: yes),
  };
  for (final MapEntry(key: export, value: start) in exports.entries) {
    test('$export opens no share sheet once its account has left', () async {
      await audio(1720000000);
      final ledger = await custodyLedger();
      await NativeRecordingIntake(ledger).scan();
      final view = LocalRecordingsProvider(ledger: ledger, initialize: false, ownerUnknownAudio: () async => const []);
      addTearDown(view.dispose);
      await view.refresh();

      final wal = ledger.nativeWalForFileName(name(1720000000))!;
      final running = start(view, wal);
      view.clearUserData();
      await running;
      expect(shares, isEmpty);
      final copies = Directory('${dir.path}/omi-shared-audio');
      expect(copies.existsSync() ? copies.listSync() : const [], isEmpty);

      await view.refresh();
      await start(view, wal);
      expect(shares, hasLength(1), reason: 'the next account can export');
    });
  }

  test('Save All opens no share sheet when the account leaves during the question about unmatched files', () async {
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final file = OrphanAudioExportFile(
        path: '${dir.path}/${name(1720000000)}', info: BatchRecordingInfo.fromFileName(name(1720000000))!);
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false, ownerUnknownAudio: () async => [file]);
    addTearDown(view.dispose);
    await view.refresh();
    await view.saveAllAudio(view.recordings, confirmUnmatched: (_) async {
      view.clearUserData();
      return true;
    });
    expect(shares, isEmpty);
  });

  test('Save All opens no share sheet when the account leaves while the copies are made', () async {
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false, ownerUnknownAudio: () async => const []);
    addTearDown(view.dispose);
    await view.refresh();
    var steps = 0;
    await view.saveAllAudio(view.recordings, confirmUnmatched: yes, onProgress: (_, __) {
      if (steps++ == 0) view.clearUserData();
    });
    expect(steps, isPositive);
    expect(shares, isEmpty);
  });

  test('a recording stops when its account leaves, also while it is still being prepared', () async {
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
    addTearDown(view.dispose);
    await view.refresh();
    final starting = view.togglePlayback(view.recordings.single);
    expect(view.currentPlayingId, isNotNull);
    view.clearUserData();
    expect(view.currentPlayingId, isNull);
    await starting;
    await pumpEventQueue();
    expect((view.currentPlayingId, view.isProcessingAudio), (null, false));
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

    final result = await view.saveAllAudio(view.recordings, confirmUnmatched: yes);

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
    final asked = <int>[];
    expect((await view.saveAllAudio(const [], confirmUnmatched: answer(asked, true))).saved, 1);
    expect(asked, [1], reason: 'no record names an owner for it, so the reader is asked once');
    expect(await orphan.readAsBytes(), bytes);
    expect(await ledger.getAllWals(), isEmpty);

    await orphan.delete();
    await expectLater(view.saveAllAudio(const [], confirmUnmatched: yes), throwsStateError);
    await view.refreshExportAvailability();
    expect(view.hasOwnerUnknownAudio, isFalse);
    expect(shares, hasLength(1));
  });

  test('Save All offers audio a lost index row left behind once recovery no longer takes it', () async {
    final now = DateTime.now();
    int daysAgo(int days) => now.subtract(Duration(days: days)).millisecondsSinceEpoch ~/ 1000;
    String pendant(int start) => 'audio_pendant_pcm16_16000_1_fs160_$start.bin';
    final tooOld = File('${dir.path}/${pendant(daysAgo(90))}'), recent = File('${dir.path}/${pendant(daysAgo(20))}');
    final bytes = [
      for (var i = 0; i < 100; i++) ...[4, 0, 0, 0, 3, 3, 4, 4]
    ];
    await tooOld.writeAsBytes(bytes);
    await recent.writeAsBytes(bytes);
    // One surviving row proves the signed-in account; the rows of the two files above are gone.
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();

    final files = await ownerUnknownAudioForExport(ledger);

    expect([for (final f in files) p.basename(f.path)], [p.basename(tooOld.path)],
        reason: 'the recent one still returns to the list through recovery');
    expect(files.single.matchesAccount, isFalse, reason: 'no row names an owner for this file');
    expect(await tooOld.readAsBytes(), bytes);
  });

  test('Save All counts a skipped file and still shares the rest', () async {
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
    final result = await view.saveAllAudio(view.recordings, confirmUnmatched: yes);
    expect((result.saved, result.skipped), (1, 1));
    expect(shares.single, hasLength(1));
  });

  for (final scenario in [
    (
      label: 'partial export says how many files were saved once the share sheet closes',
      skipFile: true,
      dismiss: false
    ),
    (label: 'complete export shares without an error', skipFile: false, dismiss: false),
    (label: 'dismissed share sheet does not count as saved', skipFile: false, dismiss: true),
    (label: 'dismissed partial export stays silent', skipFile: true, dismiss: true),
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
                matchesAccount: true, // no confirm: these scenarios are about the share sheet
              ),
          ],
        );
        addTearDown(view.dispose);
        await view.refresh();
        await savePhoneAudio(context, view, view.recordings, source: 'all');
      });
      await tester.pumpAndSettle();

      expect(shares.map((paths) => paths.length), [1]);
      expect(find.text("Saved 1 of 2 files. 1 couldn't be read."),
          scenario.skipFile && !scenario.dismiss ? findsOneWidget : findsNothing);
      expect(find.text(AppLocalizations.of(context).phoneOnlySaveFailed), findsNothing,
          reason: 'some audio was saved, so the total-failure message never shows');
      expect(AnalyticsManager.queuedEventCountForTesting, scenario.dismiss ? 0 : 1,
          reason: 'a partial export that reaches the share sheet is recorded too');
      await tester.pump(const Duration(seconds: 10));
    });
  }

  String stamp(int seconds) =>
      DateFormat('yyyy-MM-dd_HH-mm-ss').format(DateTime.fromMillisecondsSinceEpoch(seconds * 1000));

  test('Download all names each file for when it was recorded, adds -2 on a clash, and counts progress', () async {
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final other = Directory('${dir.path}/elsewhere')..createSync();
    OrphanAudioExportFile orphanAt(int start, String device) {
      final file = File('${other.path}/audio_${device}_pcm16_16000_1_fs160_$start.bin')
        ..writeAsBytesSync([4, 0, 0, 0, 3, 3, 4, 4]);
      return OrphanAudioExportFile(path: file.path, info: BatchRecordingInfo.fromFileName(p.basename(file.path))!);
    }

    final orphans = [orphanAt(1710000000, 'a'), orphanAt(1710000000, 'b')];
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false, ownerUnknownAudio: () async => orphans);
    addTearDown(view.dispose);
    await view.refresh();
    final progress = <String>[];

    await view.saveAllAudio(view.recordings,
        confirmUnmatched: yes, onProgress: (done, total) => progress.add('$done/$total'));

    expect(shares.single.map(p.basename), [
      'omi-${stamp(1720000000)}.wav',
      'omi-${stamp(1710000000)}.wav',
      'omi-${stamp(1710000000)}-2.wav',
    ]);
    expect(progress, ['0/3', '1/3', '2/3', '3/3']);
  });

  test('Download all deletes its copies when the share sheet closes and clears copies left earlier', () async {
    final root = Directory('${dir.path}/omi-shared-audio');
    File('${root.path}/omi-audio-AbC123.wav').createSync(recursive: true); // an older version's copy
    File('${root.path}/save-1-0/omi-2026-01-01_00-00-00.wav')
      ..createSync(recursive: true)
      ..writeAsBytesSync([1, 2, 3]); // a save the app was closed during
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
    addTearDown(view.dispose);
    await view.refresh();

    for (final result in ['dev.fluttercommunity.plus/share/success', '']) {
      shareResult = result; // saved, then a sheet the reader closed
      await view.saveAllAudio(view.recordings, confirmUnmatched: yes);
      expect(p.isWithin(root.path, shares.last.single), isTrue);
      expect(root.listSync(), isEmpty, reason: 'no copy outlives its share sheet');
    }
    await view.saveAudio(view.recordings);
    expect(root.listSync(), isEmpty, reason: "a row's Save cleans up the same way");
    expect(File('${dir.path}/${name(1720000000)}').readAsBytesSync(), [4, 0, 0, 0, 1, 1, 2, 2]);
  });

  test('Download all stops before copying anything when the phone lacks room, and says how much it needs', () async {
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
    addTearDown(view.dispose);
    addTearDown(() => AudioPlayerUtils.instance.debugFreeDiskBytes = null);
    await view.refresh();
    final wavBytes = await AudioPlayerUtils.exportWavBytes([(await ledger.getAllWals()).single], const []);
    // An older version's leftover copy is cleared before free space is read, so it never blocks.
    final leftover = File('${dir.path}/omi-shared-audio/omi-audio-old.wav')..createSync(recursive: true);

    AudioPlayerUtils.instance.debugFreeDiskBytes = () async => LocalAudioRetention.lowDiskFloorBytes + wavBytes - 1;
    await expectLater(
      view.saveAllAudio(view.recordings, confirmUnmatched: yes, onProgress: (_, __) => fail('nothing is built')),
      throwsA(isA<AudioExportNoSpace>()
          .having((e) => e.neededBytes, 'needed', LocalAudioRetention.lowDiskFloorBytes + wavBytes)),
    );
    expect(leftover.existsSync(), isFalse);
    expect(shares, isEmpty);
    expect(Directory('${dir.path}/omi-shared-audio').listSync(), isEmpty, reason: 'nothing was copied');

    AudioPlayerUtils.instance.debugFreeDiskBytes = () async => LocalAudioRetention.lowDiskFloorBytes + wavBytes;
    expect((await view.saveAllAudio(view.recordings, confirmUnmatched: yes)).saved, 1);
    expect(gigabytesNeeded(14 * 1024 * 1024 * 1024 + 1), 15);
  });

  test('the size estimate matches the 2026-12-13 device check: about 1.5 MB of WAV per 47 s file', () async {
    final opusFile = File('${dir.path}/audio_pendant_opus_16000_1_fs160_1710000000.bin')
      ..writeAsBytesSync(List.filled(47 * 2400, 0));
    final wal = Wal(timerStart: 1710000000, codec: BleAudioCodec.opus, seconds: 47, storage: WalStorage.disk);
    final file =
        OrphanAudioExportFile(path: opusFile.path, info: BatchRecordingInfo.fromFileName(p.basename(opusFile.path))!);

    expect(await AudioPlayerUtils.exportWavBytes([wal], const []), 44 + 47 * 16000 * 2);
    expect(await AudioPlayerUtils.exportWavBytes(const [], [file]), 44 + 47 * 16000 * 2);
    expect(opusFile.lengthSync(), 47 * 2400, reason: 'estimating only reads the size');
  });

  test(
      'audio only a damaged, set-aside index lists: this account\'s saved, another\'s never, unknown after one confirm',
      () async {
    String pendant(int start) => 'audio_pendant_pcm16_16000_1_fs160_$start.bin';
    Map<String, Object?> row(String file, String? owner) => {
          'file_path': file,
          'timer_start': 1715000000,
          'codec': 'pcm16',
          'storage': 'disk',
          'status': 'miss',
          if (owner != null) 'owner_uid': owner,
          'seconds': 1,
        };
    await audio(1720000000);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan(); // a live row: never listed again here
    final mine = File('${dir.path}/${pendant(1715000000)}')..writeAsBytesSync([4, 0, 0, 0, 5, 5, 6, 6]);
    final theirs = File('${dir.path}/${pendant(1715000100)}')..writeAsBytesSync([4, 0, 0, 0, 7, 7, 8, 8]);
    final unknown = File('${dir.path}/${pendant(1715000200)}')..writeAsBytesSync([4, 0, 0, 0, 9, 9, 9, 9]);
    final quarantine = File('${dir.path}/wals.json.corrupt-1700000000000000')
      ..writeAsStringSync(jsonEncode({
        'wals': [
          row(pendant(1715000000), 'owner'),
          row(pendant(1715000100), 'someone-else'),
          row(pendant(1715000100), 'owner'), // another account's row wins over this one's
          row(pendant(1715000200), null), // a row from before owners were recorded
          row(name(1720000000), 'owner'), // also live: shown as a recording, not here
        ],
      }));
    final indexBefore = quarantine.readAsStringSync();
    final walsBefore = [for (final wal in await ledger.getAllWals()) jsonEncode(wal.toJson())];

    Future<RecordingOrphanCensus> census() => captureRecordingCensus(
          documents: dir.path,
          memoryBuckets: ledger.recordingInventorySnapshot,
          phoneSeconds: DateTime.now().millisecondsSinceEpoch ~/ 1000,
          currentOwner: 'owner',
          bounded: false,
        );
    final reclaimView = await census();
    final files = await ownerUnknownAudioForExport(ledger, censusOverride: census);

    expect(reclaimView.complete, isTrue);
    expect(reclaimView.orphans.map((f) => p.basename(f.filePath)), isNot(contains(pendant(1715000000))),
        reason: 'the quarantined index still keeps the file from adoption and reclaim');
    expect({
      for (final f in files) p.basename(f.path): f.matchesAccount
    }, {
      pendant(1715000000): true,
      pendant(1715000200): false
    }, reason: "another account's file is never listed");
    expect(files.first.bytes, 8);

    var listed = files;
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false, ownerUnknownAudio: () async => listed);
    addTearDown(view.dispose);
    await view.refresh();
    final asked = <int>[];
    final declined = await view.saveAllAudio(view.recordings, confirmUnmatched: answer(asked, false));
    expect(asked, [1], reason: 'one confirm, counting the one unmatched file');
    expect((declined.status, declined.saved), (ShareResultStatus.dismissed, 0));
    expect(shares, isEmpty, reason: 'Cancel saves nothing, not even this account\'s audio');
    expect(Directory('${dir.path}/omi-shared-audio').existsSync(), isFalse, reason: 'nothing was copied');

    final result = await view.saveAllAudio(view.recordings, confirmUnmatched: answer(asked, true));
    expect(asked, [1, 1]);
    expect(result.saved, 3, reason: 'the live recording, this account\'s file and the unknown one');
    expect(shares.single.map(p.basename).toSet(), {
      'omi-${stamp(1720000000)}.wav',
      'omi-${stamp(1715000000)}.wav',
      'omi-${stamp(1715000200)}.wav',
    });

    // With only audio this account owns, Download all saves without asking.
    unknown.deleteSync();
    listed = await ownerUnknownAudioForExport(ledger, censusOverride: census);
    expect([for (final f in listed) f.path], [mine.path]);
    expect((await view.saveAllAudio(view.recordings, confirmUnmatched: (_) => fail('nothing to confirm'))).saved, 2);

    expect(quarantine.readAsStringSync(), indexBefore, reason: 'the damaged index is only read');
    expect(mine.readAsBytesSync(), [4, 0, 0, 0, 5, 5, 6, 6]);
    expect(theirs.readAsBytesSync(), [4, 0, 0, 0, 7, 7, 8, 8]);
    expect([for (final wal in await ledger.getAllWals()) jsonEncode(wal.toJson())], walsBefore,
        reason: 'nothing is adopted into the WAL index');
  });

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
