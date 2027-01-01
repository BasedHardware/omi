import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/services/experiments/locked_uplink_park_gate.dart';
import 'package:omi/services/capture/locked_uplink_park.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_batch_vad.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/reliability_experiments.dart';

import '../support/capture/capture_replay_world.dart';
import '../support/live_preview_fakes.dart';
import '../support/capture/scripted_device_connection.dart';

class _Vad implements MobileBatchVad {
  @override
  Future<double> probability(List<int> opus) async => 1; // Speech throughout: no silence seal.

  @override
  Future<void> close() async {}
}

const _previewGrant = '{"type":"service_status","status":"ready","mobile_standard_batch":true,"local_preview":true}';

/// The fill byte of every frame in a batch file (each test frame is one repeated byte).
Set<int> _fills(File file) {
  final bytes = file.readAsBytesSync();
  final fills = <int>{};
  var offset = 0;
  while (offset + 4 <= bytes.length) {
    final length = ByteData.sublistView(bytes).getUint32(offset, Endian.little);
    if (length > 0) fills.add(bytes[offset + 4 + length - 1]);
    offset += 4 + length;
  }
  return fills;
}

/// A pendant LIVE_MARK: ring record [ringSeq] holds live packet [liveIndex].
void _mark(String deviceId, int ringSeq, int liveIndex) {
  final bd = ByteData(19)
    ..setUint8(0, RingProtocol.notifyLiveMark)
    ..setUint64(1, 42, Endian.big)
    ..setUint64(9, ringSeq, Endian.big)
    ..setUint16(17, liveIndex, Endian.big);
  PendantRingCustody.shared
      .observeLiveMark(deviceId, 1, RingProtocol.parseLiveMarkNotification(bd.buffer.asUint8List())!);
}

// Astra pre-release review of #28889, finding 2: a Standard batch file must never span native park.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('com.omi/capture_policy');
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  late Directory directory;
  late Directory batchDir;
  late MobileBatchBuffer buffer;
  late MobileStandardBatch lane;
  late CaptureReplayWorld world;
  late ScriptedDeviceConnection link;
  late List<Wal> published;
  late List<String> nativeCalls;
  late int publishedAtNativeEntry;
  Future<void> Function()? onPublication;
  Future<void> Function(Wal)? onPublished;
  var nextSeq = 0;
  late Object? Function(int attempt) nativeReply;
  late List<Map<Object?, Object?>> nativeArgs;

  void emit(int count, int fill) {
    for (var i = 0; i < count; i++) {
      final seq = nextSeq++;
      link.emitRawAudio([seq & 0xFF, (seq >> 8) & 0xFF, 0, ...List<int>.filled(80, fill)]);
    }
  }

  setUp(() async {
    LockedUplinkParkGate.overrideForTesting = true;
    CaptureController.nativeParkForTesting = true;
    ListenClientState.instance.resetForTest();
    directory = await Directory.systemTemp.createTemp('locked_park_batch_');
    batchDir = await Directory('${directory.path}/batch').create();
    published = [];
    nativeCalls = [];
    publishedAtNativeEntry = -1;
    nativeReply = (_) => true;
    nativeArgs = [];
    nextSeq = 0;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      nativeCalls.add(call.method);
      if (call.method == 'enterLockedPark') {
        publishedAtNativeEntry = published.length;
        nativeArgs.add(call.arguments as Map<Object?, Object?>);
        return nativeReply(nativeArgs.length);
      }
      if (call.method == 'exitLockedPark') return <dynamic>[];
      return null;
    });
    onPublication = null;
    onPublished = null;
    buffer = MobileBatchBuffer(
        directory: batchDir,
        publish: (wal) async {
          await onPublication?.call();
          published.add(wal);
          await onPublished?.call(wal);
        });
    lane = MobileStandardBatch(
      buffer: buffer,
      loadVad: () async => _Vad(),
      freeDiskBytes: () async => 1 << 40,
      visibility: ListenClientState.instance,
      ownerUid: () => 'owner',
      now: DateTime.now,
    );
    world = await CaptureReplayWorld.boot(
        tempDir: directory, pendantCodec: BleAudioCodec.opus, initialPrefs: {'uid': 'owner'});
    world.socketStopReportsClose = true;
    link = ScriptedDeviceConnection();
    world.deviceConnection = link;
    await PendantRingCustody.shared.beginConnection(
      pendant.id,
      1,
      RingInfo(readSeq: 10, writeSeq: 10, capacityPackets: 1000, droppedPackets: 0, packetSize: 444, ringId: 42),
      effectiveCaps: RingProtocol.capRingId,
    );
    PendantRingCustody.shared.setLivePersistEnabled(pendant.id, 1, true);
    world.controller.installMobileStandardBatch(lane);
    world.controller.installLivePreview(fakeLocalPreview());
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
  });

  /// The Standard batch grant, after ordinary WAL frames ([walFirst]) or before the first frame.
  Future<void> grant({bool walFirst = true}) async {
    if (walFirst) {
      emit(20, 0);
      await world.settle();
    }
    expect(world.localPreviewRequests.last, isTrue);
    world.socket!.emitServerMessage(_previewGrant);
    await world.settle();
    await lane.pendingInitialization;
  }

  tearDown(() async {
    CaptureController.nativeParkForTesting = false;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
    PendantRingCustody.shared.endConnection(pendant.id, 1);
    LockedUplinkParkGate.overrideForTesting = null;
    await world.dispose();
    await lane.close();
    await PendantRingCustody.shared.flush(); // A deferred checkpoint write would race the delete.
    ListenClientState.instance.resetForTest();
    await directory.delete(recursive: true);
  });

  Future<void> parkNativelyThenUnlock({bool proofLags = false, Duration parked = Duration.zero}) async {
    emit(20, 1); // A: before the park, into an open Standard batch file.
    await world.settle();
    expect(lane.eligible, isTrue, reason: 'batch A is open when the park starts');
    _mark(pendant.id, 10, nextSeq - 1); // Proof has caught up with the ring's write head.
    if (proofLags) {
      PendantRingCustody.shared.noteInfo(pendant.id, 1,
          RingInfo(readSeq: 10, writeSeq: 12, capacityPackets: 1000, droppedPackets: 0, packetSize: 444, ringId: 42));
    }
    world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
    await world.elapse(LockedUplinkPark.debounce);
    if (proofLags) {
      expect(nativeCalls, isEmpty, reason: 'refused on proof: the ring head is ahead of the last mark');
      emit(2, 1);
      _mark(pendant.id, 12, nextSeq - 1); // Proof catches up: the refused entry retries.
      PendantRingCustody.shared.noteInfo(pendant.id, 1,
          RingInfo(readSeq: 12, writeSeq: 12, capacityPackets: 1000, droppedPackets: 0, packetSize: 444, ringId: 42));
      await world.settle();
    }
    // The entry waits for batch A's seal on disk (real file IO, outside the virtual clock).
    for (var i = 0; i < 1000 && !world.controller.lockedUplinkParkForTesting.nativeActive; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
      await world.settle();
    }
    expect(world.controller.lockedUplinkParkForTesting.nativeActive, isTrue);
    // B is captured natively, with no Dart burst timer.
    if (parked != Duration.zero) await world.elapse(parked);
    world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
    await world.settle();
    emit(20, 3); // C: after the native interval.
    await world.settle();
    buffer.seal();
    await buffer.pending;
  }

  void expectNoFileSpansNative() {
    expect(publishedAtNativeEntry, greaterThan(0),
        reason: 'batch A was sealed and published before native owned the audio');
    final files = batchDir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')).toList();
    expect(files.where((f) => _fills(f).contains(1)), isNotEmpty, reason: 'A went into a Standard batch file');
    for (final file in files) {
      final fills = _fills(file);
      expect(fills.containsAll({1, 3}), isFalse, reason: '${file.path} holds audio from both sides of native park');
    }
  }

  test('battery-RC4 a new unproved write during batch publication prevents native dispatch', () async {
    await grant();
    emit(20, 1);
    await world.settle();
    _mark(pendant.id, 10, nextSeq - 1);
    final publishing = Completer<void>();
    final release = Completer<void>();
    onPublication = () {
      if (!publishing.isCompleted) publishing.complete();
      return release.future;
    };
    world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
    await world.elapse(LockedUplinkPark.debounce);
    await publishing.future;
    PendantRingCustody.shared.noteInfo(pendant.id, 1,
        RingInfo(readSeq: 10, writeSeq: 12, capacityPackets: 1000, droppedPackets: 0, packetSize: 444, ringId: 42));
    release.complete();
    await buffer.pending;
    await world.settle();
    expect(nativeCalls, isEmpty);
    expect(published, hasLength(1));
    expect(world.controller.lockedUplinkParkForTesting.parked, isTrue);
    world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
    await world.settle();
    expect(nativeCalls, isEmpty);
  });

  RingInfo ringAt(int read, int write) =>
      RingInfo(readSeq: read, writeSeq: write, capacityPackets: 1000, droppedPackets: 0, packetSize: 444, ringId: 42);

  Future<void> until(bool Function() done) async {
    for (var i = 0; i < 300 && !done(); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
      await world.settle();
    }
  }

  /// Marks 10 and 12 bound packets that so far exist only in an open Standard batch file. The file seals
  /// itself neither in speech nor in the park, so no proof of them can arrive before native entry seals it.
  Future<void> lockWithProofInTheOpenBatch() async {
    await lane.pendingInference;
    onPublished = (wal) async {
      // As in production: the row joins the phone index, and custody validates the file's own bytes.
      await File('${batchDir.path}/${wal.filePath}').copy('${directory.path}/${wal.filePath}');
      final phone = world.wal.syncs.phone;
      await phone.addExternalWal(wal, admittedGeneration: phone.sessionGeneration);
    };
    emit(20, 1);
    await world.settle();
    _mark(pendant.id, 10, nextSeq - 10);
    _mark(pendant.id, 12, nextSeq);
    PendantRingCustody.shared.noteInfo(pendant.id, 1, ringAt(10, 12));
    await world.settle();
    expect(PendantRingCustody.shared.canHandLiveToNativePark(pendant.id), isFalse);
    world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
    await world.elapse(LockedUplinkPark.debounce);
  }

  test('native entry seals the open batch first, because only that file proves its packets', () async {
    await grant();
    await lockWithProofInTheOpenBatch();
    await until(() => world.controller.lockedUplinkParkForTesting.nativeActive);
    expect(world.controller.lockedUplinkParkForTesting.nativeActive, isTrue);
    expect(nativeArgs, hasLength(1), reason: 'accepted on the first attempt');
    expect(nativeArgs.single['ringId'], 42);
    expect(nativeArgs.single['ringEpoch'], 1);
    expect(PendantRingCustody.shared.nativeOwnsLive(pendant.id), isTrue);

    // Unlock, then lock again on the same connection.
    world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
    await until(() => !PendantRingCustody.shared.nativeOwnsLive(pendant.id));
    expect(PendantRingCustody.shared.nativeOwnsLive(pendant.id), isFalse, reason: 'handed back after intake');
    nextSeq += 5000; // packets native took
    emit(20, 3);
    await world.settle();
    _mark(pendant.id, 900, nextSeq);
    PendantRingCustody.shared.noteInfo(pendant.id, 1, ringAt(900, 900));
    await world.settle();
    world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
    await world.elapse(LockedUplinkPark.debounce);
    await until(() => world.controller.lockedUplinkParkForTesting.nativeActive);
    expect(world.controller.lockedUplinkParkForTesting.nativeActive, isTrue);
    expect(nativeArgs, hasLength(2));
  });

  for (final failure in ['refusal', 'error']) {
    test('a native $failure is retried after a pause, not on every live mark', () async {
      nativeReply = (attempt) {
        if (attempt > 1) return true;
        if (failure == 'error') throw PlatformException(code: 'busy');
        return false;
      };
      emit(20, 1);
      await world.settle();
      _mark(pendant.id, 10, nextSeq);
      await world.settle();
      world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
      await world.elapse(LockedUplinkPark.debounce);
      await until(() => nativeArgs.isNotEmpty);
      await world.settle();
      for (var i = 0; i < 5; i++) {
        await world.elapse(const Duration(seconds: 4));
        PendantRingCustody.shared.notifyCustodyProgress(pendant.id);
        await world.settle();
      }
      expect(nativeArgs, hasLength(1));
      await world.elapse(LockedUplinkPark.nativeRetrySpacing);
      PendantRingCustody.shared.notifyCustodyProgress(pendant.id);
      await until(() => world.controller.lockedUplinkParkForTesting.nativeActive);
      expect(world.controller.lockedUplinkParkForTesting.nativeActive, isTrue);
      expect(nativeArgs, hasLength(2));
    });
  }

  test('native park entry ends the open Standard batch file; later audio never joins it', () async {
    await grant();
    await parkNativelyThenUnlock();
    expect(nativeCalls.where((c) => c == 'enterLockedPark'), hasLength(1));
    expectNoFileSpansNative();
  });

  test('a long native park hands off the original id and resumes with a fresh listen id', () async {
    await grant();
    final original = world.controller.activeRecordingId;
    final sockets = world.sockets.length;
    await parkNativelyThenUnlock(parked: const Duration(hours: 4));
    await world.elapse(const Duration(seconds: 2));
    expect(nativeArgs.single['recordingSessionId'], original);
    expect(world.sockets.length, sockets + 1);
    expect(world.socketRecordingIds.last, isNot(original));
    expect(world.socketRecordingIds.last, world.controller.activeRecordingId);
    expectNoFileSpansNative();
  });

  test('a native entry retried on proof also ends the open Standard batch file', () async {
    await grant();
    await parkNativelyThenUnlock(proofLags: true);
    expect(nativeCalls.where((c) => c == 'enterLockedPark'), hasLength(1));
    expectNoFileSpansNative();
  });

  // #28907 proxy finding: a grant before the first frame left WAL support unset for the whole lock.
  test('a Standard batch grant before the first frame does not block the park', () async {
    await grant(walFirst: false);
    emit(20, 1);
    await world.settle();
    expect(lane.eligible, isTrue, reason: 'the batch owns every frame from the first');
    world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
    await world.elapse(LockedUplinkPark.debounce);
    final park = world.controller.lockedUplinkParkForTesting;
    expect(park.blocker, isNull);
    expect(park.parked, isTrue);
  });

  test('frames arriving during native park handoff are sealed to disk before native ownership begins', () async {
    emit(20, 1);
    await world.settle();
    _mark(pendant.id, 10, nextSeq - 1);
    await world.settle();

    // Emit additional live frames into Dart right as enterLockedPark IPC runs (after the pre-seal cut).
    nativeReply = (_) {
      emit(10, 7);
      return true;
    };

    world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
    await world.elapse(LockedUplinkPark.debounce);
    await until(() => world.controller.lockedUplinkParkForTesting.nativeActive);
    expect(world.controller.lockedUplinkParkForTesting.nativeActive, isTrue);
    expect(PendantRingCustody.shared.nativeOwnsLive(pendant.id), isTrue);

    // The frames emitted during the IPC await must already be sealed into a durable WAL file on disk.
    final walFiles = directory.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')).toList();
    expect(walFiles.any((f) => _fills(f).contains(7)), isTrue,
        reason: 'in-flight Dart frames must not remain unsealed in memory during native park');
  });

  test('unlocking during the post-accept seal rolls back native park cleanly', () async {
    emit(20, 1);
    await world.settle();
    _mark(pendant.id, 10, nextSeq - 1);
    await world.settle();

    nativeReply = (_) {
      emit(5, 9);
      world.controller.onAppLifecycleChanged(AppLifecycleState.resumed);
      return true;
    };

    world.controller.onAppLifecycleChanged(AppLifecycleState.paused);
    await world.elapse(LockedUplinkPark.debounce);
    await until(() => nativeCalls.contains('exitLockedPark'));
    await world.settle();

    expect(nativeCalls, containsAllInOrder(['enterLockedPark', 'exitLockedPark']));
    expect(world.controller.lockedUplinkParkForTesting.nativeActive, isFalse);
    expect(PendantRingCustody.shared.nativeOwnsLive(pendant.id), isFalse);
  });
}
