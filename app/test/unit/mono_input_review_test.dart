// Verify the mobile mono send boundary and local identity across WAL restarts.
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/capture/capture_replay_world.dart';
import '../support/capture/scripted_device_connection.dart';

class _Input implements MicrophoneInput {
  late void Function(WalFrame) emit;
  bool stopped = false;

  @override
  Future<void> start(void Function(WalFrame) consume, void Function() interrupted,
      {required bool Function() admits}) async {
    emit = consume;
  }

  void frame(int sample) => emit(WalFrame(
        payload: [0x55, sample & 255],
        syncKey: FrameSyncKey.fromIndex(sample ~/ 160),
        micSampleStart: sample,
        micEpoch: 'input',
      ));

  @override
  Future<void> stop() async => stopped = true;
}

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

  const root = '12345678-1234-4234-8234-123456789abc';
  Future<LocalWalSyncImpl> open({int free = 1 << 40, Future<void> Function(List<Wal>)? save}) async {
    SharedPreferencesUtil().uid = 'owner';
    final sync = LocalWalSyncImpl(_MockListener(), freeDiskBytes: () async => free, persistWals: save);
    sync.start();
    await sync.walReady;
    await sync.onAudioCodecChanged(BleAudioCodec.opus);
    sync.setDeviceInfo('phone-mic', 'Phone');
    return sync;
  }

  WalFrame capture(LocalWalSyncImpl sync, int i) => sync.onFrameCaptured(
        WalFrame(payload: [0, i], syncKey: FrameSyncKey([i]), micSampleStart: i * 160, micEpoch: 'mic'),
        captureRoot: root,
      );

  test('file alone cannot release a frame during a delayed index commit', () async {
    final writing = Completer<void>(), release = Completer<void>();
    final sync = await open(save: (rows) async {
      if (rows.isNotEmpty && !writing.isCompleted) {
        writing.complete();
        await release.future;
      }
      expect(await WalFileManager.saveWals(rows), isTrue);
    });
    addTearDown(() async {
      if (!release.isCompleted) release.complete();
      await sync.stop();
    });
    final frame = capture(sync, 0);
    final flush = sync.finalizeCurrentSession();
    await writing.future.timeout(const Duration(seconds: 3));
    expect(tempDir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')), isNotEmpty);
    expect(await WalFileManager.loadWals(), isEmpty);
    expect(sync.reviewMonoSend(frame, accepted: true), MonoDeferral.pendingCommit);
    release.complete();
    await flush;
    expect(sync.isFrameDurable(frame), isTrue);
    expect(sync.reviewMonoSend(frame, accepted: true), MonoDeferral.missingRecordingGeneration);
  });

  test('idle restart and another active recording preserve the original mono inputs', () async {
    final sync = await open();
    sync.setActiveRecordingSessionId('recording');
    final frames = List.generate(11, (i) => capture(sync, i));
    await sync.stop();
    Future<List<LocalMonoInput>> recover(LocalWalSyncImpl ledger) async {
      final row = ledger.testWals.single;
      final bytes = await File('${tempDir.path}/${row.filePath}').readAsBytes();
      final generation = ledger.sessionGeneration;
      final inputs = ledger.reviewCommittedMono(row, bytes, generation: generation);
      expect(inputs, hasLength(11));
      expect(row.recordingSessionId, 'recording');
      for (final frame in frames) {
        expect(ledger.reviewMonoSend(frame, accepted: true),
            identical(ledger, sync) ? MonoDeferral.missingRecordingGeneration : MonoDeferral.pendingCommit);
      }
      expect(row.custodyDigest, isNull);
      expect(row.status, isNot(WalStatus.synced));
      expect(row.syncedAt, 0);
      expect(row.needsAudioProofForCleanup, isTrue);
      expect(row.audioEvidence, isNot(WalAudioEvidence.serverAudio));
      expect(ledger.reviewCommittedMono(row, bytes, generation: generation + 1), isNull);
      bytes.last ^= 1;
      expect(ledger.reviewCommittedMono(row, bytes, generation: generation), isNull);
      return inputs!;
    }

    final first = await recover(sync);
    final resumed = await open();
    addTearDown(resumed.stop);
    final idle = await recover(resumed);
    resumed.setActiveRecordingSessionId('another-recording');
    final duringCapture = await recover(resumed);
    expect(first.map((e) => e.key).toSet(), hasLength(11));
    for (final recovered in [idle, duringCapture]) {
      for (var i = 0; i < 11; i++) {
        final input = recovered[i];
        expect(input.key, first[i].key);
        expect(input.packetDigest, first[i].packetDigest);
        expect((input.channel, input.startSample, input.endSample), (1, i * 160, (i + 1) * 160));
      }
    }
    final row = resumed.testWals.single;
    final bytes = await File('${tempDir.path}/${row.filePath}').readAsBytes();
    row.onDeviceOnly = true;
    expect(resumed.reviewCommittedMono(row, bytes, generation: resumed.sessionGeneration), isNull);
    row.onDeviceOnly = false;
    expect(capture(resumed, 11).sourceFramePosition, 11);
    SharedPreferencesUtil().uid = 'other';
    expect(resumed.reviewCommittedMono(row, bytes, generation: resumed.sessionGeneration), isNull);
    SharedPreferencesUtil().uid = 'owner';
  });

  test('storage refusal leaves no durable input', () async {
    final sync = await open(free: 0);
    final frame = capture(sync, 0);
    await sync.stop();
    expect(sync.reviewMonoSend(frame, accepted: true), MonoDeferral.pendingCommit);
    expect(sync.reviewMonoSend(null, accepted: false), MonoDeferral.refused);
    expect(await WalFileManager.loadWals(), isEmpty);
  });

  test('phone mono defers across reconnect and preserves both WAL runs without cleanup proof', () async {
    final mic = _Input();
    final world =
        await CaptureReplayWorld.boot(tempDir: tempDir, initialPrefs: {'uid': 'owner'}, microphoneInput: () => mic);
    addTearDown(world.dispose);
    final reasons = <MonoDeferral>[];
    world.controller.reviewMonoDeferral = reasons.add;
    // withSocket bypasses the network handshake. Check the controller's
    // effective channel count at each open, independently of the WAL default.
    Logger.instance.talker.cleanHistory();
    await world.controller.startPhoneMic();
    await world.settle();
    final first = world.socket!;
    final recording = world.controller.activeRecordingId;
    expect(recording, isNotEmpty);
    for (var i = 0; i < 11; i++) {
      mic.frame(i * 160);
    }
    expect(reasons, List.filled(11, MonoDeferral.pendingCommit));
    expect(first.sentBinary, isEmpty);
    final ledger = world.wal.syncs.phone;
    await ledger.finalizeCurrentSession();

    void checkCustody(Wal row) {
      expect(row.channel, 1);
      expect(row.recordingSessionId, recording);
      expect(row.needsAudioProofForCleanup, isTrue);
      expect(row.audioEvidence, isNot(WalAudioEvidence.serverAudio));
      expect(row.custodyDigest, isNull);
      expect(row.status, isNot(WalStatus.synced));
      expect(row.syncedAt, 0);
    }

    checkCustody((await WalFileManager.loadIndexedWals()).single);
    first.emitClose(1006);
    await world.settle();
    await world.elapse(const Duration(seconds: 2));
    expect(world.socket!, isNot(same(first)));
    expect(world.sockets.map((s) => s.source), ['phone', 'phone']);
    final opens = Logger.instance.talker.history
        .map((e) => e.message ?? '')
        .where((m) => m.startsWith('Initiating WebSocket with:'));
    expect(opens, hasLength(2));
    expect(opens, everyElement(contains('channels=1,')));
    expect(world.controller.activeRecordingId, recording);
    mic.frame(11 * 160);
    expect(reasons, List.filled(12, MonoDeferral.pendingCommit));
    await ledger.finalizeCurrentSession();
    expect(world.sockets.every((s) => s.transport.sentBinary.isEmpty), isTrue);
    final recovered = <LocalMonoInput>[];
    for (final row in ledger.testWals) {
      checkCustody(row);
      final bytes = await File('${tempDir.path}/${row.filePath}').readAsBytes();
      recovered.addAll(ledger.reviewCommittedMono(row, bytes, generation: ledger.sessionGeneration)!);
    }
    expect(recovered, hasLength(12));
    expect(recovered.every((e) => e.channel == 1 && e.endSample == e.startSample + 160), isTrue);
    expect(recovered.map((e) => e.key).toSet(), hasLength(12));
    expect(recovered.map((e) => e.startSample), unorderedEquals(List.generate(12, (i) => i * 160)));
    await world.controller.stopPhoneMic();
    final rows = await WalFileManager.loadIndexedWals();
    for (final row in rows) {
      checkCustody(row);
    }
    expect(rows.fold<int>(0, (n, row) => n + row.totalFrames), 12);
    expect(world.sockets.every((s) => s.transport.sentBinary.isEmpty), isTrue);
  });

  test('fresh and reconnected pendant capture defer before socket dispatch', () async {
    final world = await CaptureReplayWorld.boot(
        tempDir: tempDir, pendantCodec: BleAudioCodec.opus, initialPrefs: {'uid': 'owner'});
    addTearDown(world.dispose);
    world.deviceConnection = ScriptedDeviceConnection();
    var deferred = 0;
    world.controller.reviewMonoDeferral = (_) => deferred++;
    await world.controller
        .streamDeviceRecording(device: BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40));
    await world.settle();
    final first = world.socket!;
    for (var i = 0; i < 11; i++) {
      world.deviceConnection!.emitAudio(value: i + 1);
    }
    await world.settle();
    expect(deferred, 11);
    expect(first.sentBinary, isEmpty);
    first.emitClose(1006);
    await world.settle();
    await world.elapse(const Duration(seconds: 16));
    expect(world.socket!, isNot(same(first)));
    world.deviceConnection!.emitAudio(value: 12);
    await world.settle();
    expect(deferred, 12);
    expect(world.socket!.sentBinary, isEmpty);
    world.controller.reviewMonoDeferral = null;
    world.deviceConnection!.emitAudio(value: 13);
    await world.settle();
    expect(world.socket!.sentBinary, hasLength(1));
  });
}
