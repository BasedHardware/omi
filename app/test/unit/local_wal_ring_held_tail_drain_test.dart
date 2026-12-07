// Background pendant-tail pacing (Wave 5B). INV-CAP-1 regression: the phone may
// hold live pendant audio in memory for up to three 10-second ticks instead of
// one only while the pendant's ring provably holds a copy, and every held
// frame must still reach storage. Any state the ring cannot vouch for drains
// on the ordinary 10-second cadence.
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
import 'package:omi/services/experiments/background_sync_pacing_gate.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/capture/virtual_capture_time.dart';

class _MockListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _FakeCustodyConn implements DeviceConnection {
  int epoch = 1;
  RingInfo? info;
  final advances = <({int seq, int? ringId})>[];

  @override
  int get ringCustodyEpoch => epoch;

  @override
  int get ringEffectiveCaps => 0x0F;

  @override
  RingInfo? get lastRingInfo => info;

  @override
  Future<RingInfo?> getRingInfo() async => info;

  @override
  Future<RingCommandAck?> advanceRingCustody(
    int newReadSeq, {
    required int expectedEpoch,
    required int? expectedRingId,
  }) async {
    advances.add((seq: newReadSeq, ringId: expectedRingId));
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// One pendant connection with a granted live-persist capability, a WAL sync on
/// virtual 10-second ticks, and real storage under a temp directory.
class _World {
  static const _methodChannel = MethodChannel('plugins.flutter.io/path_provider');

  late final Directory tempDir = Directory.systemTemp.createTempSync('ring_held_tail_');
  late final Directory custodyDir = Directory.systemTemp.createTempSync('ring_held_tail_cp_');
  late final PendantRingCustody custody;
  final conn = _FakeCustodyConn();
  final scheduler = ManualScheduler(clock: VirtualClock(DateTime.utc(2026)));
  late final LocalWalSyncImpl sync;
  bool _started = false;

  /// A full disk never blocks; `minFreeDiskReserveBytes` engages the disk reserve.
  int freeBytes = 1 << 40;
  bool inBackground = false;
  int framesFed = 0;
  int _packetCounter = 0;

  _World() {
    conn.info = _info(42);
    custody = PendantRingCustody(
      store: PendantCustodyStore(directoryProvider: () async => custodyDir),
      walValidator: walFileManagerCustodyValidator,
    );
    sync = LocalWalSyncImpl(
      _MockListener(),
      custody: custody,
      connectionResolver: (_) async => conn,
      freeDiskBytes: () async => freeBytes,
      appInBackground: () => inBackground,
      now: () => scheduler.clock.now(),
      periodic: scheduler.periodic,
    );
  }

  static RingInfo _info(int ringId) => RingInfo(
        readSeq: 0,
        writeSeq: 100,
        capacityPackets: 1024,
        droppedPackets: 0,
        packetSize: 444,
        advertisedCaps: 0x0F,
        contractVersion: 1,
        ringId: ringId,
        infoBytes: 41,
      );

  Future<void> start({bool grantLivePersist = true}) async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      _methodChannel,
      (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
    );
    await WalFileManager.init();
    sync.setDeviceInfo('dev', 'Omi');
    sync.start();
    _started = true;
    await sync.walReady;
    await custody.beginConnection(
      'dev',
      1,
      _info(42),
      effectiveCaps: 0x0F,
      onAdvanceReady: (seq) async => (await conn.advanceRingCustody(seq, expectedEpoch: 1, expectedRingId: 42))?.status,
    );
    custody.setLivePersistEnabled('dev', 1, grantLivePersist);
  }

  /// Live audio from the pendant, as the connector hands it to the WAL sync.
  void feed(int count) {
    for (var i = 0; i < count; i++) {
      final counter = _packetCounter++;
      sync.onFrameCaptured(
        WalFrame(payload: [0xAA, counter & 0xFF], syncKey: FrameSyncKey([counter & 0xFF, (counter >> 8) & 0xFF, 0])),
      );
      expect(sync.lastFrameAccepted, isTrue, reason: 'frame $counter must not be refused');
      framesFed++;
    }
  }

  void mark(int ringSeq, int liveIndex) => custody.observeLiveMark(
        'dev',
        1,
        LiveMarkNotification(ringId: 42, ringSeq: ringSeq, liveIndex: liveIndex),
      );

  /// One 10-second pendant tick, with its storage work complete.
  Future<void> tick() async {
    scheduler.elapse(const Duration(seconds: 10));
    await scheduler.waitForCallbackIo();
  }

  /// Frames still held in memory rather than moved into WAL custody.
  int get heldFrames => sync.testFrames.length;

  /// Frames in pendant WALs, in memory or on disk.
  int get storedFrames => {...sync.testWals, ...sync.testRetiredWals}
      .where((wal) => wal.device == 'dev')
      .fold(0, (total, wal) => total + wal.totalFrames);

  List<int> get releasedRingSeqs => conn.advances.map((advance) => advance.seq).toList();

  /// Custody advances follow their own checkpoint writes, outside the tick.
  Future<void> settleCustody() => custody.flush();

  Future<void> dispose() async {
    if (_started) await sync.stop();
    await custody.flush();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(_methodChannel, null);
    tempDir.deleteSync(recursive: true);
    custodyDir.deleteSync(recursive: true);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    // Production reads the kill switch from PostHog; these tests answer it directly.
    BackgroundSyncPacingGate.readFlag = (_) => false;
  });

  tearDown(() {
    BackgroundSyncPacingGate.readFlag = null;
  });

  Future<_World> backgroundedWorld({bool grantLivePersist = true}) async {
    final world = _World();
    addTearDown(world.dispose);
    await world.start(grantLivePersist: grantLivePersist);
    world.inBackground = true;
    return world;
  }

  group('background pendant-tail drain', () {
    test('a ring-held tail drains every third tick and every held frame still reaches storage', () async {
      final world = await backgroundedWorld();

      // Records below ring seq 8 hold the first 19 live frames.
      world.feed(20);
      world.mark(0, 0);
      world.mark(8, 19);
      await world.tick();
      await world.settleCustody();
      expect(world.heldFrames, 0, reason: 'the first background tick drains at once');
      expect(world.releasedRingSeqs, [8], reason: 'the pendant frees audio once the phone has stored it');

      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 5, reason: 'the second tick holds the tail');
      expect(world.storedFrames + world.heldFrames, world.framesFed);
      expect(world.sync.testFrames.every((f) => f.connectionEpoch == 1 && f.liveRingId == 42), isTrue,
          reason: 'every held frame carries the ring evidence that vouches for it');
      expect(world.custody.livePersistActive('dev', 1), isTrue);

      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 10, reason: 'the third tick holds it still');
      expect(world.storedFrames + world.heldFrames, world.framesFed);

      world.feed(5);
      world.mark(12, 35);
      expect(world.releasedRingSeqs, [8], reason: 'the ring keeps the held tail: nothing releases it early');
      await world.tick();
      await world.settleCustody();
      expect(world.heldFrames, 0, reason: 'the fourth tick, 30 seconds on, drains it');
      expect(world.storedFrames, world.framesFed, reason: 'every held frame was stored, none dropped');
      expect(world.sync.testWals.every((wal) => wal.storage == WalStorage.disk), isTrue);
      expect(world.releasedRingSeqs, [8, 12], reason: 'and only then does the pendant free it');

      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 5, reason: 'the drained pass opens the next 30-second hold');
    });

    test('the foreground drains the tail every tick', () async {
      final world = await backgroundedWorld();
      world.inBackground = false;

      for (var tick = 0; tick < 4; tick++) {
        world.feed(5);
        await world.tick();
        expect(world.heldFrames, 0, reason: 'tick ${tick + 1}');
      }
      expect(world.storedFrames, 20);
    });

    test('a tail with no live-persist grant is never held', () async {
      final world = await backgroundedWorld(grantLivePersist: false);

      world.feed(5);
      await world.tick();
      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 0, reason: 'the firmware did not advertise and grant ring custody for this audio');
      expect(world.sync.testFrames, isEmpty);
      expect(world.sync.testWals.every((wal) => wal.liveRingId == null), isTrue);
      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 0);
      expect(world.storedFrames, 15);
    });

    group('a tail the ring stops vouching for drains every tick', () {
      Future<_World> holdingTail(Future<void> Function(_World) loseCustody) async {
        final world = await backgroundedWorld();
        world.feed(5);
        await world.tick();
        world.feed(5);
        await world.tick();
        expect(world.heldFrames, 5, reason: 'the tail is held while the ring vouches for it');
        await loseCustody(world);
        expect(world.custody.livePersistActive('dev', 1), isFalse);
        return world;
      }

      test('the live-persist grant is withdrawn', () async {
        final world = await holdingTail((world) async => world.custody.setLivePersistEnabled('dev', 1, false));
        world.feed(5);
        await world.tick();
        expect(world.heldFrames, 0);
        expect(world.storedFrames, 15);
      });

      test('the connection ends', () async {
        final world = await holdingTail((world) async => world.custody.endConnection('dev', 1));
        world.feed(5);
        await world.tick();
        expect(world.heldFrames, 0);
        expect(world.storedFrames, 15);
      });

      test('the live evidence breaks', () async {
        final world = await holdingTail((world) async => world.custody.noteMismatch('dev', 1));
        world.feed(5);
        await world.tick();
        expect(world.heldFrames, 0);
        expect(world.storedFrames, 15);
      });
    });

    test('the kill switch restores the 10-second drain', () async {
      BackgroundSyncPacingGate.readFlag = (_) => true;
      final world = await backgroundedWorld();

      for (var tick = 0; tick < 4; tick++) {
        world.feed(5);
        await world.tick();
        expect(world.heldFrames, 0, reason: 'tick ${tick + 1}');
      }
      expect(world.storedFrames, 20);
    });

    test('the pause seal is never held back', () async {
      final world = _World();
      addTearDown(world.dispose);
      await world.start();
      world.feed(5);
      await world.tick();
      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 0, reason: 'in the foreground the tail is never held');

      world.inBackground = true;
      world.feed(5);
      world.sync.didChangeAppLifecycleState(AppLifecycleState.paused);
      await world.sync.testWalIoQuiescent;
      expect(world.heldFrames, 0, reason: 'suspension may follow the pause; its seal runs at once');
      expect(world.storedFrames, 15);
    });

    test('once the disk reserve has refused audio, the tail drains every tick again', () async {
      final world = await backgroundedWorld();
      world.feed(5);
      await world.tick();
      world.feed(5);
      await world.tick();
      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 10);

      world.freeBytes = minFreeDiskReserveBytes;
      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 0, reason: 'the fourth tick drains on schedule');
      expect(world.sync.retentionRisk?.reason, 'disk_reserve');
      expect(world.sync.testWals.any((wal) => wal.storage == WalStorage.mem && wal.totalFrames == 15), isTrue,
          reason: 'the reserve refused the write');

      world.freeBytes = 1 << 40;
      world.feed(5);
      await world.tick();
      expect(world.heldFrames, 0, reason: 'space is back, so the very next tick drains instead of holding');
      expect(world.sync.testWals.every((wal) => wal.storage == WalStorage.disk), isTrue);
      expect(world.storedFrames, world.framesFed, reason: 'nothing the reserve refused was lost');
    });
  });
}
