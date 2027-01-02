import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';

import '../perf/support/counting_io.dart';
import '../support/custody_test_helpers.dart';
import '../support/on_device_fakes.dart';

class _Listings implements IoCounter {
  final paths = <String>[];
  @override
  void listing(String path) => paths.add(path);
  @override
  void syncCall(String path) {}
}

void main() {
  late Directory dir;

  setUp(() async {
    dir = await custodyDirectory();
    resetOnDeviceOverflowIntakeForTesting();
  });

  tearDown(() async {
    await dir.delete(recursive: true);
  });

  Future<File> writeAudio(String name, {List<int> bytes = const [1, 0, 0, 0, 5]}) async {
    final file = await File('${dir.path}/$name').writeAsBytes(bytes);
    await nativeReceipt(file, owner: SharedPreferencesUtil().uid);
    return file;
  }

  group('overflowFileBasename', () {
    test('extracts basename for valid overflow paths without false positives', () {
      const name = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000000.bin';
      expect(overflowFileBasename('/var/mobile/Documents/$name'), name);
      expect(overflowFileBasename(name), name);

      // Non-matching extensions, prefixes, and parent directory lookalikes.
      expect(overflowFileBasename('/var/mobile/Documents/$name.part'), isNull);
      expect(overflowFileBasename('/var/mobile/Documents/$name.geolocation.json'), isNull);
      expect(overflowFileBasename('/var/mobile/Documents/audio_omi_opus_16000_1_fs320_1720000000.bin'), isNull);
      expect(overflowFileBasename('/var/mobile/Documents/audio_omibatch_opus_16000_1_fs320_1720000000.bin'), isNull);
      expect(
        overflowFileBasename('/var/mobile/Documents/audio_omibatchphone_opus_16000_1_fs320_1720000000.bin'),
        isNull,
      );
      expect(overflowFileBasename('/var/mobile/Documents/audio_omibatchoverflow_dir/other.bin'), isNull);
      expect(overflowFileBasename('/var/mobile/Documents/x$name'), isNull);
      expect(overflowFileBasename(''), isNull);
      expect(overflowFileBasename('.bin'), isNull);
      expect(overflowFileBasename('/'), isNull);
    });
  });

  group('intakeOnDeviceOverflow throttling, lazy owners, and coalescing (INV-CAP-1)', () {
    test('cold start scans immediately and ingests overflow files; fresh ledger is not throttled by a prior one',
        () async {
      const overflow = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000000.bin';
      await writeAudio(overflow);

      var now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      var listCalls = 0;
      var ownersReadCalls = 0;

      final first = await custodyLedger();
      await intakeOnDeviceOverflow(
        first,
        now: () => now,
        listDirectory: (d) {
          listCalls++;
          return d.list();
        },
        readLegacyOwners: (d) {
          ownersReadCalls++;
          return LegacyRecordingOwners.read(d);
        },
      );

      expect(listCalls, 1);
      expect(ownersReadCalls, 1);
      final admitted = (await first.getAllWals()).single;
      expect(admitted.filePath, overflow);
      expect(admitted.ownerUid, 'owner');
      expect(admitted.onDeviceOnly, isTrue);
      expect(admitted.capturedOnDeviceOnly, isTrue);
      expect(admitted.status, WalStatus.miss);

      // A separate ledger instance (cold restart / headless background worker) scans immediately.
      const overflow2 = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000060.bin';
      await writeAudio(overflow2);
      final second = await custodyLedger();
      await intakeOnDeviceOverflow(
        second,
        now: () => now,
        listDirectory: (d) {
          listCalls++;
          return d.list();
        },
        readLegacyOwners: (d) {
          ownersReadCalls++;
          return LegacyRecordingOwners.read(d);
        },
      );

      expect(listCalls, 2);
      expect(ownersReadCalls, 2);
      expect(second.nativeWalForFileName(overflow2)?.onDeviceOnly, isTrue);
    });

    test('repeated calls within cooldown with no overflow files skip dir.list and LegacyRecordingOwners.read',
        () async {
      await writeAudio('audio_omi_opus_16000_1_fs320_1720000000.bin');
      await writeAudio('audio_omibatchphone_opus_16000_1_fs320_1720000010.bin');
      await File('${dir.path}/omibatch_owners.json').writeAsString(jsonEncode({'other.bin': 'owner'}));

      var now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      var listCalls = 0;
      var ownersReadCalls = 0;
      final ledger = await custodyLedger();

      Future<void> run() => intakeOnDeviceOverflow(
            ledger,
            now: () => now,
            listDirectory: (d) {
              listCalls++;
              return d.list();
            },
            readLegacyOwners: (d) {
              ownersReadCalls++;
              return LegacyRecordingOwners.read(d);
            },
          );

      // Cold start: lists directory once, never touches omibatch_owners.json.
      await run();
      expect(listCalls, 1);
      expect(ownersReadCalls, 0);

      // 30s, 60s, 119s later: all skipped within the 2-minute cooldown.
      for (final seconds in [30, 60, 119]) {
        now = DateTime.utc(2026, 12, 6, 12, 0, 0).add(Duration(seconds: seconds));
        await run();
      }
      expect(listCalls, 1);
      expect(ownersReadCalls, 0);
    });

    test('cooldown expiry and backwards clock jump re-scan and ingest newly written overflow files', () async {
      var now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      var listCalls = 0;
      var ownersReadCalls = 0;
      final ledger = await custodyLedger();

      Future<void> run() => intakeOnDeviceOverflow(
            ledger,
            now: () => now,
            listDirectory: (d) {
              listCalls++;
              return d.list();
            },
            readLegacyOwners: (d) {
              ownersReadCalls++;
              return LegacyRecordingOwners.read(d);
            },
          );

      await run();
      expect(listCalls, 1);
      expect(ownersReadCalls, 0);

      const overflow1 = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000100.bin';
      await writeAudio(overflow1);

      // Still inside cooldown: skipped.
      now = now.add(const Duration(seconds: 119));
      await run();
      expect(listCalls, 1);
      expect(ledger.nativeWalForFileName(overflow1), isNull);

      // Exactly at cooldown boundary (120s): re-scans and ingests.
      now = now.add(const Duration(seconds: 1));
      await run();
      expect(listCalls, 2);
      expect(ownersReadCalls, 1);
      expect(ledger.nativeWalForFileName(overflow1)?.onDeviceOnly, isTrue);

      // Clock moves backwards: does not wedge cooldown.
      const overflow2 = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000200.bin';
      await writeAudio(overflow2);
      now = now.subtract(const Duration(seconds: 30));
      await run();
      expect(listCalls, 3);
      expect(ledger.nativeWalForFileName(overflow2)?.onDeviceOnly, isTrue);
    });

    test('session generation change, uid change, dirty invalidation, and force:true bypass cooldown immediately',
        () async {
      final now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      var listCalls = 0;
      final ledger = await custodyLedger();

      Future<void> run({bool force = false}) => intakeOnDeviceOverflow(
            ledger,
            force: force,
            now: () => now,
            listDirectory: (d) {
              listCalls++;
              return d.list();
            },
          );

      // Seed clean scan.
      await run();
      expect(listCalls, 1);

      // 1. Ledger-scoped dirty invalidation (e.g. native batch finalization).
      const f1 = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000100.bin';
      await writeAudio(f1);
      invalidateOnDeviceOverflowIntake(ledger);
      await run();
      expect(listCalls, 2);
      expect(ledger.nativeWalForFileName(f1)?.onDeviceOnly, isTrue);

      // 2. Global dirty invalidation (e.g. overflow capture toggled on).
      const f2 = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000200.bin';
      await writeAudio(f2);
      invalidateOnDeviceOverflowIntake();
      await run();
      expect(listCalls, 3);
      expect(ledger.nativeWalForFileName(f2)?.onDeviceOnly, isTrue);

      // 3. Explicit force: true.
      const f3 = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000300.bin';
      await writeAudio(f3);
      await run(force: true);
      expect(listCalls, 4);
      expect(ledger.nativeWalForFileName(f3)?.onDeviceOnly, isTrue);

      // 4. Session generation change via clearUserData().
      const f4 = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000400.bin';
      await writeAudio(f4);
      ledger.clearUserData();
      await run();
      expect(listCalls, 5);
      expect(ledger.nativeWalForFileName(f4)?.onDeviceOnly, isTrue);

      // 5. UID change.
      const f5 = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000500.bin';
      SharedPreferencesUtil().uid = 'other';
      await writeAudio(f5);
      await run();
      expect(listCalls, 6);
      expect(ledger.nativeWalForFileName(f5)?.ownerUid, 'other');
    });

    test('concurrent invocations coalesce into a single scan', () async {
      final now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      final ledger = await custodyLedger();
      final controller = StreamController<FileSystemEntity>();
      final listStarted = Completer<void>();
      var listCalls = 0;
      var activeScans = 0;
      var maxConcurrentScans = 0;

      Stream<FileSystemEntity> controlledList(Directory d) {
        listCalls++;
        activeScans++;
        if (activeScans > maxConcurrentScans) maxConcurrentScans = activeScans;
        if (!listStarted.isCompleted) listStarted.complete();
        return controller.stream.transform(
          StreamTransformer<FileSystemEntity, FileSystemEntity>.fromHandlers(
            handleDone: (sink) {
              activeScans--;
              sink.close();
            },
          ),
        );
      }

      final f1 = intakeOnDeviceOverflow(ledger, now: () => now, listDirectory: controlledList);
      await listStarted.future;
      final f2 = intakeOnDeviceOverflow(ledger, now: () => now, listDirectory: controlledList);
      final f3 = intakeOnDeviceOverflow(ledger, now: () => now, listDirectory: controlledList);

      await controller.close();
      await Future.wait([f1, f2, f3]);

      expect(listCalls, 1);
      expect(maxConcurrentScans, 1);
    });

    test('concurrent invocations do not miss a write that lands mid-scan (invalidation or force)', () async {
      final now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      final ledger = await custodyLedger();
      const midScanFile = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000900.bin';

      final firstPassStarted = Completer<void>();
      final firstPassGate = Completer<void>();
      var listCalls = 0;
      var activeScans = 0;
      var maxConcurrentScans = 0;

      Stream<FileSystemEntity> stagedList(Directory d) async* {
        listCalls++;
        activeScans++;
        if (activeScans > maxConcurrentScans) maxConcurrentScans = activeScans;
        try {
          if (listCalls == 1) {
            firstPassStarted.complete();
            await firstPassGate.future;
            // Pass 1 saw the directory before midScanFile existed.
            return;
          }
          yield* d.list();
        } finally {
          activeScans--;
        }
      }

      final call1 = intakeOnDeviceOverflow(ledger, now: () => now, listDirectory: stagedList);
      await firstPassStarted.future;
      expect(listCalls, 1);

      // Coalesced caller arrives before the mid-scan write.
      final call2 = intakeOnDeviceOverflow(ledger, now: () => now, listDirectory: stagedList);

      // Write lands mid-scan and invalidates.
      await writeAudio(midScanFile);
      invalidateOnDeviceOverflowIntake(ledger);

      // Release Pass 1: a sequential Pass 2 must run automatically before either caller returns.
      firstPassGate.complete();
      await Future.wait([call1, call2]);

      expect(listCalls, 2);
      expect(maxConcurrentScans, 1);
      expect(ledger.nativeWalForFileName(midScanFile)?.onDeviceOnly, isTrue);

      // Also verify mid-scan force: true triggers a sequential follow-up pass.
      const forcedMidScanFile = 'audio_omibatchoverflow_opus_16000_1_fs320_1720000950.bin';
      final thirdPassStarted = Completer<void>();
      final thirdPassGate = Completer<void>();
      var secondRoundCalls = 0;

      Stream<FileSystemEntity> secondStagedList(Directory d) async* {
        secondRoundCalls++;
        activeScans++;
        if (activeScans > maxConcurrentScans) maxConcurrentScans = activeScans;
        try {
          if (secondRoundCalls == 1) {
            thirdPassStarted.complete();
            await thirdPassGate.future;
            return;
          }
          yield* d.list();
        } finally {
          activeScans--;
        }
      }

      invalidateOnDeviceOverflowIntake(ledger);
      final c1 = intakeOnDeviceOverflow(ledger, now: () => now, listDirectory: secondStagedList);
      await thirdPassStarted.future;
      expect(secondRoundCalls, 1);

      await writeAudio(forcedMidScanFile);
      final c2 = intakeOnDeviceOverflow(ledger, force: true, now: () => now, listDirectory: secondStagedList);

      thirdPassGate.complete();
      await Future.wait([c1, c2]);

      expect(secondRoundCalls, 2);
      expect(maxConcurrentScans, 1);
      expect(ledger.nativeWalForFileName(forcedMidScanFile)?.onDeviceOnly, isTrue);
    });

    test('when overflow files are present, LegacyRecordingOwners.read loads once and preserves custody admission',
        () async {
      const ownOverflow = 'audio_omibatchoverflow_opus_16000_1_fs320_1720001000.bin';
      const foreignOverflow = 'audio_omibatchoverflow_opus_16000_1_fs320_1720001060.bin';
      await writeAudio(ownOverflow);
      await File('${dir.path}/$foreignOverflow').writeAsBytes([1, 0, 0, 0, 5]);
      await File('${dir.path}/omibatch_owners.json').writeAsString(jsonEncode({foreignOverflow: 'other'}));

      var ownersReadCalls = 0;
      final ledger = await custodyLedger();
      await intakeOnDeviceOverflow(
        ledger,
        readLegacyOwners: (d) {
          ownersReadCalls++;
          return LegacyRecordingOwners.read(d);
        },
      );

      expect(ownersReadCalls, 1);
      final owned = (await ledger.getAllWals()).single;
      expect(owned.filePath, ownOverflow);
      expect(owned.ownerUid, 'owner');
      expect(owned.onDeviceOnly, isTrue);
      expect(isAutoUploadEligible(owned), isFalse);

      final foreign = ledger.testForeignWals.single;
      expect(foreign.filePath, foreignOverflow);
      expect(foreign.ownerUid, 'other');
      expect(foreign.onDeviceOnly, isTrue);
      expect(isAutoUploadEligible(foreign), isFalse);
    });

    test('deferred or empty overflow files do not enter cooldown so retries admit as soon as ready', () async {
      const emptyOverflow = 'audio_omibatchoverflow_opus_16000_1_fs320_1720001100.bin';
      await writeAudio(emptyOverflow, bytes: const []);

      final now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      var listCalls = 0;
      final ledger = await custodyLedger();

      await intakeOnDeviceOverflow(
        ledger,
        now: () => now,
        listDirectory: (d) {
          listCalls++;
          return d.list();
        },
      );
      expect(listCalls, 1);
      expect(ledger.nativeWalForFileName(emptyOverflow), isNull);

      // Populate bytes and call again at the exact same timestamp: must not be throttled.
      await writeAudio(emptyOverflow);
      await intakeOnDeviceOverflow(
        ledger,
        now: () => now,
        listDirectory: (d) {
          listCalls++;
          return d.list();
        },
      );
      expect(listCalls, 2);
      expect(ledger.nativeWalForFileName(emptyOverflow)?.onDeviceOnly, isTrue);
    });

    test('iOS runner ticks and hidden list refreshes skip Documents for 30 locked minutes', () async {
      var now = DateTime.utc(2026, 12, 24);
      final ledger = await custodyLedger(now: () => now);
      final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
        ..debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      final runner = OnDeviceRunner(sync: ledger, controller: controller, publish: (_) {})..now = () => now;
      final list = LocalRecordingsProvider(ledger: ledger, initialize: false);
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      final state = ListenClientState.instance;
      addTearDown(() {
        debugDefaultTargetPlatformOverride = null;
        state.resetForTest();
        list.dispose();
        controller.dispose();
      });
      state.onLifecycle(AppLifecycleState.paused);
      final listings = _Listings();
      final walks = ledger.nativeIntake.walksForTesting;
      await IOOverrides.runWithIOOverrides(() async {
        for (var tick = 1; tick <= 60; tick++) {
          now = now.add(const Duration(seconds: 30));
          await runner.run();
          if (tick % 10 == 0) await list.refresh();
        }
        expect(listings.paths, isEmpty);
        expect(ledger.nativeIntake.walksForTesting, walks);
        // Explicit OS work still discovers files, and resume refreshes the UI.
        await runner.run(forceOverflowScan: true);
        // Explicit intake collects the owner's native inbox before scanning Documents.
        expect(listings.paths, [SharedPreferencesUtil().getString('batchAudioDir'), dir.path]);
        state.onLifecycle(AppLifecycleState.resumed);
        await list.refresh();
        expect(ledger.nativeIntake.walksForTesting, walks + 1);
      }, CountingIOOverrides(listings));
    });

    test('OnDeviceRunner.run(transcribeNow: true) forces overflow scan inside cooldown', () async {
      final now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      final ledger = await custodyLedger(now: () => now);
      final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource())
        ..debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      final runner = OnDeviceRunner(sync: ledger, controller: controller, publish: (_) {})..now = () => now;

      // Initial run establishes a clean scan with no overflow files.
      await runner.run();

      // A new overflow file appears during cooldown.
      const overflow = 'audio_omibatchoverflow_opus_16000_1_fs320_1720001200.bin';
      await writeAudio(overflow);

      // Periodic tick within cooldown skips Documents scan.
      await runner.run();
      expect(ledger.nativeWalForFileName(overflow), isNull);

      // Explicit transcribeNow forces an immediate scan and ingests the file.
      await runner.run(transcribeNow: true);
      expect(ledger.nativeWalForFileName(overflow)?.onDeviceOnly, isTrue);

      controller.dispose();
    });

    test('LocalWalSyncImpl resume and OnDeviceTranscriptionController overflow activation invalidate cooldown',
        () async {
      final now = DateTime.utc(2026, 12, 6, 12, 0, 0);
      final ledger = await custodyLedger(now: () => now);

      // Seed clean scan inside cooldown.
      await ledger.intakeNativeRecordings();

      // App resume invalidates cooldown and ingests an overflow file written while paused.
      const resumeFile = 'audio_omibatchoverflow_opus_16000_1_fs320_1720001300.bin';
      await writeAudio(resumeFile);
      ledger.didChangeAppLifecycleState(AppLifecycleState.resumed);
      // Wait for the unawaited intake triggered by resume to settle.
      for (var i = 0; i < 50 && ledger.nativeWalForFileName(resumeFile) == null; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      expect(ledger.nativeWalForFileName(resumeFile)?.onDeviceOnly, isTrue);

      // Activating overflow on the controller invalidates cooldown globally.
      const activatedFile = 'audio_omibatchoverflow_opus_16000_1_fs320_1720001400.bin';
      await writeAudio(activatedFile);
      final controller = OnDeviceTranscriptionController(
        model: FakeOnDeviceModel(),
        power: FakePhonePowerSource(),
        readGate: () async => true,
        readStorefrontGate: () async => true,
        readPhoneFirstGate: () async => false,
      );
      await controller.ensureLoaded();
      await controller.updateSettings(const OnDeviceSettings(enabled: true));
      controller.updateEntitlement(atCap: true, paid: false);
      await Future<void>.delayed(const Duration(milliseconds: 20));

      await intakeOnDeviceOverflow(ledger, now: () => now);
      expect(ledger.nativeWalForFileName(activatedFile)?.onDeviceOnly, isTrue);
      controller.dispose();
    });
  });
}
