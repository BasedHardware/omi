import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

import '../support/capture/virtual_capture_time.dart';

class _MockListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    tempDir = await Directory.systemTemp.createTemp('local_durability_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async {
        if (call.method == 'getApplicationDocumentsDirectory') return tempDir.path;
        return null;
      },
    );
    await WalFileManager.init();
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  WalFrame frame(int counter, int fragment) => WalFrame(
        payload: [0xAA, counter & 0xFF],
        syncKey: FrameSyncKey([counter & 0xFF, (counter >> 8) & 0xFF, fragment]),
      );

  List<File> audioFiles() => tempDir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')).toList();

  for (final wasLocal in [true, false]) {
    test('route cut from local=$wasLocal persists old custody including frames arriving during the write', () async {
      final writing = Completer<void>(), finish = Completer<void>();
      var pause = false;
      final sync = LocalWalSyncImpl(_MockListener(),
          freeDiskBytes: () async => 1 << 40,
          persistWals: (wals) async {
            expect(await WalFileManager.saveWals(wals), isTrue);
            if (pause) {
              pause = false;
              writing.complete();
              await finish.future;
            }
          });
      addTearDown(() async {
        if (!finish.isCompleted) finish.complete();
        LocalSttCustody.selectedLocalRoute = false;
        await sync.stop();
      });
      sync.start();
      await sync.walReady;
      await sync.onAudioCodecChanged(BleAudioCodec.opus);
      sync.setDeviceInfo('devkit-1', 'Omi DevKit');
      LocalSttCustody.selectedLocalRoute = wasLocal;
      void capture(int start, int end) {
        for (var i = start; i < end; i++) {
          sync.onFrameCaptured(frame(i, 0));
        }
      }

      capture(0, 50);
      pause = true;
      final seal = sync.sealForRouteChange();
      await writing.future;
      capture(50, 55);
      finish.complete();
      await seal;
      // This is what a restart sees if killed before the preference write.
      final before = await WalFileManager.loadWals();
      expect(before.single.onDeviceOnly, wasLocal);
      expect(before.single.totalFrames, 50);
      LocalSttCustody.selectedLocalRoute = !wasLocal;
      capture(55, 65);
      await sync.sealForRouteChange();
      final after = await WalFileManager.loadWals();
      expect(after.map((w) => w.onDeviceOnly), [wasLocal, wasLocal, !wasLocal]);
      expect(after.map((w) => w.totalFrames), [50, 5, 10]);
      expect(after.map((w) => w.filePath).toSet(), hasLength(3));
      expect(after.where(isAutoUploadEligible).fold<int>(0, (sum, w) => sum + w.totalFrames), wasLocal ? 10 : 55);
      expect(sync.testFrames, isEmpty);
    });
  }

  for (final nextCodec in [BleAudioCodec.opus, BleAudioCodec.pcm16]) {
    test('packets arriving during a codec flush to $nextCodec survive on disk', () async {
      final entered = Completer<void>();
      final release = Completer<void>();
      var holdWrite = false;
      final sync = LocalWalSyncImpl(
        _MockListener(),
        freeDiskBytes: () async => 1 << 40,
        persistWals: (wals) async {
          if (holdWrite) {
            holdWrite = false;
            entered.complete();
            await release.future;
          }
          expect(await WalFileManager.saveWals(wals), isTrue);
        },
      );
      addTearDown(() async {
        if (!release.isCompleted) release.complete();
        await sync.stop();
      });
      sync.start();
      await sync.walReady;
      await sync.onAudioCodecChanged(BleAudioCodec.opus);
      sync.setDeviceInfo('devkit-1', 'Omi DevKit');
      for (var i = 0; i < 50; i++) {
        sync.onFrameCaptured(frame(i, 0));
      }

      holdWrite = true;
      final reconnect = sync.onAudioCodecChanged(nextCodec);
      await entered.future;
      expect(sync.currentCodec, nextCodec, reason: 'the new source boundary precedes asynchronous I/O');
      // Native BLE keeps delivering orphan packets while the old WAL fsync is
      // pending. Hold that exact boundary, rather than racing host file I/O.
      for (var i = 50; i < 60; i++) {
        sync.onFrameCaptured(frame(i, 0));
      }
      release.complete();
      await reconnect;
      await sync.finalizeCurrentSession();

      final index = await WalFileManager.loadWals();
      expect(index.fold<int>(0, (total, wal) => total + wal.totalFrames), 60);
      expect(index.map((wal) => wal.codec), [BleAudioCodec.opus, nextCodec]);
      expect(index.map((wal) => wal.totalFrames), [50, 10]);
      expect(sync.testFrames, isEmpty);
      final payloads = <int>[];
      for (final wal in index) {
        final bytes = await File('${tempDir.path}/${wal.filePath}').readAsBytes();
        final header = ByteData.sublistView(bytes);
        for (var offset = 0; offset < bytes.length;) {
          final length = header.getUint32(offset, Endian.little);
          offset += 4;
          expect(length, 2);
          expect(bytes[offset], 0xAA);
          payloads.add(bytes[offset + 1]);
          offset += length;
        }
      }
      expect(payloads, orderedEquals(List<int>.generate(60, (i) => i)), reason: 'each packet exactly once on disk');
    });
  }

  test('stop indexes pendant packets admitted during successive index writes', () async {
    final entered = List.generate(2, (_) => Completer<void>());
    final release = List.generate(2, (_) => Completer<void>());
    var write = entered.length;
    final telemetry = <WalStopDrain>[];
    final sync = LocalWalSyncImpl(
      _MockListener(),
      stopDrainTelemetry: telemetry.add,
      freeDiskBytes: () async => 1 << 40,
      persistWals: (wals) async {
        if (write < entered.length) {
          final current = write++;
          entered[current].complete();
          await release[current].future;
        }
        expect(await WalFileManager.saveWals(wals), isTrue);
      },
    );
    addTearDown(() async {
      for (final barrier in release) {
        if (!barrier.isCompleted) barrier.complete();
      }
      await sync.stop();
    });
    sync.start();
    await sync.walReady;
    await sync.onAudioCodecChanged(BleAudioCodec.opus);
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    for (var i = 0; i < 50; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }

    write = 0;
    final stopping = sync.stop();
    final lateFrames = <WalFrame>[];
    for (var phase = 0; phase < entered.length; phase++) {
      await entered[phase].future.timeout(const Duration(seconds: 5));
      for (var i = 50 + phase * 5; i < 55 + phase * 5; i++) {
        final captured = sync.onFrameCaptured(frame(i, 0));
        lateFrames.add(captured);
        expect(sync.lastFrameAccepted, isTrue);
        // The socket accepted the write, but has yet to confirm custody.
        sync.markFrameSynced(captured.syncKey);
        expect(sync.isFrameDurable(captured), isFalse);
      }
      release[phase].complete();
    }
    await stopping;

    expect(lateFrames.every(sync.isFrameDurable), isTrue);
    expect(telemetry.single.result, WalStopDrainResult.drained);
    expect(telemetry.single.lateFramesIndexed, 10);
    sync.onFrameCaptured(frame(60, 0));
    expect(sync.lastFrameAccepted, isFalse);

    final restarted = LocalWalSyncImpl(_MockListener(), persistWals: (_) async {});
    restarted.start();
    addTearDown(restarted.stop);
    await restarted.walReady;
    final index = restarted.testWals;
    expect(index.map((wal) => wal.totalFrames), [50, 5, 5]);
    expect(index.every((wal) => wal.syncedAt == 0 && wal.status == WalStatus.miss), isTrue);
    expect(
      index.map((wal) => (wal.syncedFrameOffset, wal.holdForUser)),
      [(0, false), (5, false), (5, false)],
    );
    final payloads = <int>[];
    for (final wal in index) {
      final bytes = await File('${tempDir.path}/${wal.filePath}').readAsBytes();
      final header = ByteData.sublistView(bytes);
      for (var offset = 0; offset < bytes.length; offset += 6) {
        expect(header.getUint32(offset, Endian.little), 2);
        expect(bytes[offset + 4], 0xAA);
        payloads.add(bytes[offset + 5]);
      }
    }
    expect(payloads, orderedEquals(List<int>.generate(60, (i) => i)));
  });

  for (final replace in [false, true]) {
    test('stop leaves a tail usable after ${replace ? 'restart during flush' : 'index failure'}', () async {
      final entered = Completer<void>();
      final release = Completer<void>();
      var holdWrite = false;
      final telemetry = <WalStopDrain>[];
      final scheduler = ManualScheduler(clock: VirtualClock(DateTime.utc(2026, 11, 22)));
      final sync = LocalWalSyncImpl(
        _MockListener(),
        stopDrainTelemetry: telemetry.add,
        periodic: scheduler.periodic,
        now: scheduler.clock.now,
        freeDiskBytes: () async => 1 << 40,
        persistWals: (wals) async {
          if (holdWrite) {
            holdWrite = false;
            entered.complete();
            await release.future;
            if (!replace) throw const FileSystemException('injected stop save failure');
          }
          expect(await WalFileManager.saveWals(wals), isTrue);
        },
      );
      addTearDown(() async {
        if (!release.isCompleted) release.complete();
        await sync.stop();
      });
      sync.start();
      await sync.walReady;
      sync.setDeviceInfo('devkit-1', 'Omi DevKit');
      sync.onFrameCaptured(frame(0, 0));

      holdWrite = true;
      final stopping = sync.stop();
      final stopped = replace ? stopping : expectLater(stopping, throwsA(isA<FileSystemException>()));
      await entered.future.timeout(const Duration(seconds: 5));
      if (replace) sync.start();
      final late = sync.onFrameCaptured(frame(1, 0));
      release.complete();
      await stopped;
      expect(telemetry.single.result, replace ? WalStopDrainResult.superseded : WalStopDrainResult.failed);
      expect(telemetry.single.lateFramesIndexed, 0);
      expect(sync.isFrameDurable(late), isFalse);
      expect(sync.testFrames, [late]);
      if (replace) {
        sync.onFrameCaptured(frame(2, 0));
        expect(sync.lastFrameAccepted, isTrue);
        await sync.stop();
      } else {
        scheduler.elapse(const Duration(seconds: 10));
        await scheduler.waitForCallbackIo();
      }
      expect(sync.isFrameDurable(late), isTrue);
      final rows = await WalFileManager.loadWals();
      expect(rows.fold<int>(0, (count, wal) => count + wal.totalFrames), replace ? 3 : 2);
    });
  }

  test('lifecycle drain before stop keeps the already-sent pendant tail for recovery', () async {
    final sync = LocalWalSyncImpl(
      _MockListener(),
      freeDiskBytes: () async => 1 << 40,
      persistWals: (wals) async {
        expect(await WalFileManager.saveWals(wals), isTrue);
      },
    );
    sync.start();
    await sync.walReady;
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    final captured = sync.onFrameCaptured(frame(0, 0));
    sync.markFrameSynced(captured.syncKey);

    sync.didChangeAppLifecycleState(AppLifecycleState.detached);
    await sync.stop();

    expect(sync.isFrameDurable(captured), isTrue);
    final indexed = (await WalFileManager.loadWals()).single;
    expect(indexed.totalFrames, 1);
    expect(indexed.status, WalStatus.miss);
    expect(indexed.syncedAt, 0);
    expect(indexed.holdForUser, isFalse);
  });

  test('spool reservation shares the disk reserve without being released by a same-size WAL', () async {
    final sync = LocalWalSyncImpl(_MockListener(), freeDiskBytes: () async => minFreeDiskReserveBytes + 1000);
    final generation = sync.sessionGeneration;
    final releaseSpool = await sync.reserveStorageSpool(400, admittedGeneration: generation);
    expect(releaseSpool, isNotNull);

    expect(await sync.ensureStorageAdmission(bytes: 400, admittedGeneration: generation), isTrue);
    sync.releaseStorageAdmission(400);
    expect(await sync.ensureStorageAdmission(bytes: 601, admittedGeneration: generation), isFalse);

    releaseSpool!();
    expect(await sync.ensureStorageAdmission(bytes: 601, admittedGeneration: generation), isTrue);
    sync.releaseStorageAdmission(601);
  });

  test('stopped ledger retries a refused write automatically after free space returns', () async {
    final telemetry = <WalStopDrain>[];
    final scheduler = ManualScheduler(clock: VirtualClock(DateTime.utc(2026, 11, 22)));
    var freeDisk = 0;
    final sync = LocalWalSyncImpl(
      _MockListener(),
      stopDrainTelemetry: telemetry.add,
      periodic: scheduler.periodic,
      now: scheduler.clock.now,
      freeDiskBytes: () async => freeDisk,
      persistWals: (wals) async {
        expect(await WalFileManager.saveWals(wals), isTrue);
      },
    );
    sync.start();
    await sync.walReady;
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    final captured = sync.onFrameCaptured(frame(0, 0));

    await sync.stop();

    expect(telemetry.single.result, WalStopDrainResult.pending);
    expect(telemetry.single.lateFramesIndexed, 0);
    expect(sync.isFrameDurable(captured), isFalse);
    expect(sync.testWals.single.data, [captured.payload]);

    freeDisk = 1 << 40;
    scheduler.elapse(const Duration(seconds: 10));
    await scheduler.waitForCallbackIo();
    expect(sync.isFrameDurable(captured), isTrue);
    expect(telemetry.map((event) => event.result), [WalStopDrainResult.pending, WalStopDrainResult.drained]);

    scheduler.elapse(const Duration(seconds: 30));
    await scheduler.waitForCallbackIo();
    expect(telemetry, hasLength(2), reason: 'indexed custody cancels the stopped-ledger retry');
  });

  test('stop durably seals a short phone-mic tail', () async {
    final sync = LocalWalSyncImpl(
      _MockListener(),
      freeDiskBytes: () async => 1 << 40,
      persistWals: (wals) async {
        expect(await WalFileManager.saveWals(wals), isTrue);
      },
    );
    sync.start();
    await sync.walReady;
    sync.setDeviceInfo('phone-mic', 'Phone');
    for (var i = 0; i < 5; i++) {
      sync.onFrameCaptured(WalFrame(payload: [i], syncKey: FrameSyncKey([i])));
    }
    await sync.stop();

    final index = await WalFileManager.loadWals();
    expect(index, hasLength(1));
    expect(index.single.device, 'phone-mic');
    expect(index.single.totalFrames, 5);
    expect(audioFiles(), hasLength(1));
  });

  test('finalizeCurrentSession produces a fsynced audio file AND a persisted index entry', () async {
    final sync = LocalWalSyncImpl(_MockListener());
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    sync.start();
    await sync.walReady;
    for (var i = 0; i < 50; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }

    await sync.finalizeCurrentSession();

    expect(audioFiles(), isNotEmpty, reason: 'durable audio file must exist after finalize');
    final index = await WalFileManager.loadWals();
    expect(index, isNotEmpty, reason: 'index must persist the WAL across restarts');
    expect(index.first.device, 'devkit-1');
    expect(index.first.storage, WalStorage.disk);
    final walFile = File('${tempDir.path}/${index.first.filePath}');
    expect(await walFile.exists(), isTrue);
    expect(await walFile.length(), greaterThan(0));
    await sync.stop();
  });

  test('an app kill before flush leaves no durable WAL — nothing provable is lost', () async {
    final sync = LocalWalSyncImpl(_MockListener());
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    sync.start();
    await sync.walReady;
    for (var i = 0; i < 50; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }

    final index = await WalFileManager.loadWals();
    expect(index, isEmpty, reason: 'unflushed frames must not appear durable in the index');
    expect(audioFiles(), isEmpty);
    await sync.stop();
  });

  test('two external WALs colliding on device+timerStart both survive on distinct files', () async {
    final sync = LocalWalSyncImpl(_MockListener());
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    sync.start();
    await sync.walReady;

    const ts = 1700000000;
    File makeFile(String name) {
      final f = File('${tempDir.path}/$name');
      f.writeAsBytesSync(List.filled(64, 0xAB), flush: true);
      return f;
    }

    final f1 = makeFile('audio_collision_a.bin');
    final f2 = makeFile('audio_collision_b.bin');

    Wal ext(String path) => Wal(
          timerStart: ts,
          codec: BleAudioCodec.opus,
          seconds: 1,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          filePath: path,
          device: 'devkit-1',
          deviceModel: 'Omi DevKit',
          totalFrames: 10,
        );

    final gen = sync.sessionGeneration;
    await sync.addExternalWal(ext(f1.path.split('/').last), admittedGeneration: gen);
    await sync.addExternalWal(ext(f2.path.split('/').last), admittedGeneration: gen);

    final index = await WalFileManager.loadWals();
    final colliding = index.where((w) => w.timerStart == ts && w.device == 'devkit-1').toList();
    expect(
      colliding,
      hasLength(2),
      reason: 'distinct audio sharing device+timerStart must not be dropped or overwrite',
    );
    expect(colliding.map((w) => w.filePath).toSet(), hasLength(2));
    await sync.stop();
  });

  test('index persists only durable entries — in-memory WALs never reach wals.json', () async {
    final sync = LocalWalSyncImpl(_MockListener());
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    sync.start();
    await sync.walReady;
    for (var i = 0; i < 50; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }

    var index = await WalFileManager.loadWals();
    expect(index.where((w) => w.storage == WalStorage.mem), isEmpty);

    await sync.finalizeCurrentSession();
    index = await WalFileManager.loadWals();
    expect(index.where((w) => w.storage == WalStorage.mem), isEmpty);
    expect(index.where((w) => w.storage == WalStorage.disk), isNotEmpty);
    await sync.stop();
  });

  test('sealForRouteChange retries transient index failure once during live pendant stream', () async {
    final writing = Completer<void>();
    final release = Completer<void>();
    var armed = false;
    var saveAttempts = 0;
    final sync = LocalWalSyncImpl(
      _MockListener(),
      freeDiskBytes: () async => 1 << 40,
      persistWals: (wals) async {
        if (armed) {
          saveAttempts++;
          if (saveAttempts == 1) {
            writing.complete();
            await release.future;
            throw const FileSystemException('transient index failure');
          }
        }
        expect(await WalFileManager.saveWals(wals), isTrue);
      },
    );
    addTearDown(() async {
      armed = false;
      if (!release.isCompleted) release.complete();
      LocalSttCustody.selectedLocalRoute = false;
      await sync.stop();
    });
    sync.start();
    await sync.walReady;
    await sync.onAudioCodecChanged(BleAudioCodec.opus);
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    LocalSttCustody.selectedLocalRoute = false;
    for (var i = 0; i < 50; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }

    armed = true;
    final seal = sync.sealForRouteChange();
    await writing.future;
    // Live pendant frames arrive while the first index write is in flight.
    for (var i = 50; i < 55; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }
    release.complete();
    await seal;
    armed = false;

    expect(saveAttempts, 2);
    final before = await WalFileManager.loadWals();
    expect(before.single.onDeviceOnly, isFalse);
    expect(before.single.totalFrames, 50);
    expect(sync.testWals.single.storage, WalStorage.disk);
    expect(sync.testWals.single.data, isEmpty);
    expect(sync.testFrames, hasLength(5));

    // Concurrent frames keep old custody when the route flips after seal.
    LocalSttCustody.selectedLocalRoute = true;
    for (var i = 55; i < 65; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }
    await sync.sealForRouteChange();
    final after = await WalFileManager.loadWals();
    expect(after.map((w) => w.onDeviceOnly), [false, false, true]);
    expect(after.map((w) => w.totalFrames), [50, 5, 10]);
  });

  test('sealForRouteChange retries transient non-throwing flush failure once and fails closed on persistent failure',
      () async {
    var dirSyncAttempts = 0;
    LiveWalReceipt.syncDirectoryForTesting = (_) async {
      dirSyncAttempts++;
      if (dirSyncAttempts == 1) {
        throw const FileSystemException('transient dir sync');
      }
    };
    addTearDown(() => LiveWalReceipt.syncDirectoryForTesting = null);

    final sync = LocalWalSyncImpl(
      _MockListener(),
      freeDiskBytes: () async => 1 << 40,
      persistWals: (wals) async {
        expect(await WalFileManager.saveWals(wals), isTrue);
      },
    );
    addTearDown(() async {
      LiveWalReceipt.syncDirectoryForTesting = null;
      LocalSttCustody.selectedLocalRoute = false;
      await sync.stop();
    });
    sync.start();
    await sync.walReady;
    await sync.onAudioCodecChanged(BleAudioCodec.opus);
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    for (var i = 0; i < 20; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }

    await sync.sealForRouteChange();
    expect(dirSyncAttempts, greaterThanOrEqualTo(2));
    final persisted = await WalFileManager.loadWals();
    expect(persisted.single.totalFrames, 20);
    expect(sync.testWals.single.storage, WalStorage.disk);
    expect(sync.testWals.single.data, isEmpty);

    // Persistent failure must still throw and never claim the route cut is durable.
    LiveWalReceipt.syncDirectoryForTesting = (_) async {
      throw const FileSystemException('persistent dir sync');
    };
    for (var i = 20; i < 30; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }
    await expectLater(sync.sealForRouteChange(), throwsStateError);
    expect(sync.testWals.any((w) => w.storage == WalStorage.mem || w.data.isNotEmpty), isTrue);
  });

  test('sealForRouteChange does not retry after owner changes during failed flush', () async {
    SharedPreferencesUtil().uid = 'owner-a';
    var armed = false;
    var saveAttempts = 0;
    final sync = LocalWalSyncImpl(
      _MockListener(),
      freeDiskBytes: () async => 1 << 40,
      persistWals: (wals) async {
        if (armed) {
          saveAttempts++;
          SharedPreferencesUtil().uid = 'owner-b';
          throw const FileSystemException('transient index failure');
        }
        expect(await WalFileManager.saveWals(wals), isTrue);
      },
    );
    addTearDown(() async {
      armed = false;
      await sync.stop();
    });
    sync.start();
    await sync.walReady;
    await sync.onAudioCodecChanged(BleAudioCodec.opus);
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    for (var i = 0; i < 10; i++) {
      sync.onFrameCaptured(frame(i, 0));
    }

    armed = true;
    await expectLater(sync.sealForRouteChange(), throwsStateError);
    armed = false;
    expect(saveAttempts, 1);
  });
}
