import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/locked_park_v2.dart';
import 'package:omi/services/experiments/mobile_batch_upload_hold_gate.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/capture/virtual_capture_time.dart';
import '../support/refactor_flag_adapter.dart';

/// SCA-7171: in the background, the pendant tail drains every 30 s instead of 10 s, but only while
/// the pendant's firmware ring holds every live frame until ADVANCE.
class _MockListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

const _pendant = 'pendant-1';

RingInfo _info({int? ringId = 42}) => RingInfo(
      readSeq: 0,
      writeSeq: 10,
      capacityPackets: 1000,
      droppedPackets: 0,
      packetSize: 444,
      ringId: ringId,
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;
  late Directory custodyDir;
  final custodies = <PendantRingCustody>[];

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    tempDir = await Directory.systemTemp.createTemp('bg_drain_cadence_');
    custodyDir = await Directory.systemTemp.createTemp('bg_drain_cadence_cp_');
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
    for (final custody in custodies) {
      await custody.flush();
    }
    custodies.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
    if (custodyDir.existsSync()) custodyDir.deleteSync(recursive: true);
  });

  Future<PendantRingCustody> custodyWithLivePersist({bool liveEnabled = true, int? ringId = 42}) async {
    final custody = PendantRingCustody(
      store: PendantCustodyStore(directoryProvider: () async => custodyDir),
      walValidator: walFileManagerCustodyValidator,
    );
    custodies.add(custody);
    await custody.beginConnection(_pendant, 1, _info(ringId: ringId),
        effectiveCaps: ringId == null ? 0 : RingProtocol.capRingId);
    custody.setLivePersistEnabled(_pendant, 1, liveEnabled);
    return custody;
  }

  group('PendantRingCustody.livePersistActive', () {
    test('holds only while connected, live-enabled, unbroken and ring-identified', () async {
      final custody = await custodyWithLivePersist();
      expect(custody.livePersistActive(_pendant), isTrue);
      expect(custody.livePersistActive('other-pendant'), isFalse);

      custody.setLivePersistEnabled(_pendant, 1, false);
      expect(custody.livePersistActive(_pendant), isFalse, reason: 'legacy live path');
      custody.setLivePersistEnabled(_pendant, 1, true);
      expect(custody.livePersistActive(_pendant), isTrue);

      custody.endConnection(_pendant, 1);
      expect(custody.livePersistActive(_pendant), isFalse, reason: 'disconnected');
    });

    test('broken evidence or an invalid incarnation ends it, matching sourceMarks', () async {
      final broken = await custodyWithLivePersist();
      broken.observeLiveMark(_pendant, 1, const LiveMarkNotification(ringId: 99, ringSeq: 1, liveIndex: 0));
      expect(broken.livePersistActive(_pendant), isFalse);
      expect(broken.sourceMarks(_pendant, 1, 42), isNull);

      final invalid = await custodyWithLivePersist();
      invalid.noteMismatch(_pendant, 1);
      expect(invalid.livePersistActive(_pendant), isFalse);
    });

    test('firmware without a ring id has no ring custody', () async {
      final custody = await custodyWithLivePersist(ringId: null);
      expect(custody.livePersistActive(_pendant), isFalse);
    });
  });

  group('background pendant-tail drain cadence', () {
    late List<({Duration period, void Function(Timer) tick, Timer timer})> timers;
    late LocalWalSyncImpl sync;
    var nextCounter = 0;

    Timer capturePeriodic(Duration period, void Function(Timer) tick) {
      final timer = Timer(const Duration(days: 365), () {});
      timers.add((period: period, tick: tick, timer: timer));
      return timer;
    }

    Future<LocalWalSyncImpl> startSync(PendantRingCustody custody,
        {String deviceId = _pendant, ManualScheduler? scheduler}) async {
      timers = [];
      nextCounter = 0;
      sync = LocalWalSyncImpl(
        _MockListener(),
        custody: custody,
        periodic: capturePeriodic,
        once: scheduler?.once,
        now: scheduler?.clock.now,
        freeDiskBytes: () async => 1 << 40,
        persistWals: (wals) async {
          expect(await WalFileManager.saveWals(wals), isTrue);
        },
      );
      sync.start();
      await sync.walReady;
      sync.setDeviceInfo(deviceId, 'Omi');
      return sync;
    }

    tearDown(() async {
      LockedParkV2.disabledForTesting = null;
      await sync.stop();
    });

    void emit(int count) {
      for (var i = 0; i < count; i++) {
        final c = nextCounter++;
        sync.onFrameCaptured(
            WalFrame(payload: [0xAA, c & 0xFF], syncKey: FrameSyncKey([c & 0xFF, (c >> 8) & 0xFF, 0])));
      }
    }

    Future<void> settle() => Future<void>.delayed(const Duration(milliseconds: 60));

    Future<void> tick() async {
      final pendantTimers =
          timers.where((t) => t.period == LocalWalSyncImpl.pendantDrainInterval && t.timer.isActive).toList();
      expect(pendantTimers, hasLength(1));
      pendantTimers.single.tick(pendantTimers.single.timer);
      await settle();
    }

    test('foreground drains every 10 s tick, with or without ring custody', () async {
      final custody = await custodyWithLivePersist();
      await startSync(custody);
      expect(sync.pendantTailDrainInterval, LocalWalSyncImpl.pendantDrainInterval);
      emit(5);
      await tick();
      expect(sync.testFrames, isEmpty);
    });

    test('battery-RC4 the first protected frame uses the lock deadline and silence arms nothing', () async {
      final clock = VirtualClock(DateTime.now());
      final scheduler = ManualScheduler(clock: clock);
      final custody = await custodyWithLivePersist();
      await startSync(custody, scheduler: scheduler);
      sync.didChangeAppLifecycleState(AppLifecycleState.paused);
      await settle();
      expect(scheduler.hasPendingTimers, isFalse);
      scheduler.elapse(const Duration(seconds: 11));
      emit(5);
      scheduler.elapse(const Duration(seconds: 18));
      emit(5);
      expect(scheduler.pendingTimers, hasLength(1));
      expect(sync.testFrames, hasLength(10));
      scheduler.elapse(const Duration(seconds: 1));
      expect(scheduler.hasInFlightIo, isTrue);
      await scheduler.waitForCallbackIo();
      expect(sync.testFrames, isEmpty);
      expect(scheduler.hasPendingTimers, isFalse);
    });

    test('battery-RC4 a locked flag refresh switches tail timers without a custody event', () async {
      final adapter = await setRefactorFlags({});
      addTearDown(AnalyticsManager.resetForTesting);
      final scheduler = ManualScheduler(clock: VirtualClock(DateTime.now()));
      await startSync(await custodyWithLivePersist(), scheduler: scheduler);
      sync.didChangeAppLifecycleState(AppLifecycleState.paused);
      await settle();
      emit(5);
      expect(scheduler.pendingTimers, hasLength(1));

      adapter.flags[LockedParkV2.killSwitchFlag] = true;
      await MobileBatchUploadHoldGate.refresh();
      expect(scheduler.hasPendingTimers, isFalse);
      await tick();
      await MobileBatchUploadHoldGate.refresh();
      await tick();
      expect(sync.testFrames, hasLength(5));
      await tick();
      expect(sync.testFrames, isEmpty);

      emit(3);
      adapter.flags[LockedParkV2.killSwitchFlag] = false;
      await MobileBatchUploadHoldGate.refresh();
      expect(timers.where((t) => t.period == LocalWalSyncImpl.pendantDrainInterval && t.timer.isActive), isEmpty);
      expect(scheduler.pendingTimers, hasLength(1));
      scheduler.elapse(const Duration(seconds: 30));
      await scheduler.waitForCallbackIo();
      expect(sync.testFrames, isEmpty);
    });

    test('battery-RC4 rollback drains every third tick (30 s)', () async {
      LockedParkV2.disabledForTesting = true;
      final custody = await custodyWithLivePersist();
      await startSync(custody);
      emit(5);
      sync.didChangeAppLifecycleState(AppLifecycleState.paused);
      await settle();
      expect(sync.testFrames, isEmpty, reason: 'the pause-lifecycle seal still runs at once');
      expect(sync.pendantTailDrainInterval, LocalWalSyncImpl.backgroundRingCustodyDrainInterval);

      emit(5);
      await tick();
      expect(sync.testFrames, hasLength(5), reason: '10 s');
      emit(5);
      await tick();
      expect(sync.testFrames, hasLength(10), reason: '20 s');
      expect(custody.livePersistActive(_pendant), isTrue, reason: 'the frames kept custody evidence intact');
      await tick();
      expect(sync.testFrames, isEmpty, reason: '30 s');

      emit(1);
      await tick();
      expect(sync.testFrames, hasLength(1), reason: 'the 30 s count restarts after a drain');
    });

    test('background without live persist (legacy firmware) keeps the 10 s drain', () async {
      final custody = await custodyWithLivePersist(liveEnabled: false);
      await startSync(custody);
      sync.didChangeAppLifecycleState(AppLifecycleState.paused);
      await settle();
      expect(sync.pendantTailDrainInterval, LocalWalSyncImpl.pendantDrainInterval);
      emit(5);
      await tick();
      expect(sync.testFrames, isEmpty);
    });

    test('background on the phone mic or a watch keeps the 10 s drain', () async {
      final custody = await custodyWithLivePersist();
      for (final device in ['phone-mic', 'watch-1']) {
        await startSync(custody, deviceId: device);
        sync.didChangeAppLifecycleState(AppLifecycleState.paused);
        await settle();
        expect(sync.pendantTailDrainInterval, LocalWalSyncImpl.pendantDrainInterval, reason: device);
        await sync.stop();
      }
      await startSync(custody);
    });

    test('battery-RC4 custody loss restores the 10 s safety drain', () async {
      final custody = await custodyWithLivePersist();
      await startSync(custody);
      sync.didChangeAppLifecycleState(AppLifecycleState.paused);
      await settle();
      emit(5);
      expect(timers.where((t) => t.period == LocalWalSyncImpl.pendantDrainInterval && t.timer.isActive), isEmpty);
      final before = timers.length;
      custody.setLivePersistEnabled(_pendant, 1, false);
      expect(timers, hasLength(before + 1));
      expect(timers.last.period, LocalWalSyncImpl.pendantDrainInterval);
      await tick();
      expect(sync.testFrames, isEmpty);
    });

    test('resuming returns to the 10 s drain', () async {
      final custody = await custodyWithLivePersist();
      await startSync(custody);
      sync.didChangeAppLifecycleState(AppLifecycleState.paused);
      await settle();
      expect(sync.pendantTailDrainInterval, LocalWalSyncImpl.backgroundRingCustodyDrainInterval);
      sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
      await settle();
      expect(sync.pendantTailDrainInterval, LocalWalSyncImpl.pendantDrainInterval);
      emit(3);
      await tick();
      expect(sync.testFrames, isEmpty);
    });
  });
}
