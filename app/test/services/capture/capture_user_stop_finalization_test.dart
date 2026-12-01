import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/phone_mic_pigeon.g.dart';
import 'package:omi/services/capture/capture_end.dart';
import 'package:omi/services/capture/home_row_telemetry.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

/// The server keeps a mobile conversation open when /v4/listen closes, so a
/// reconnect continues it. Only the user's Stop may say "finalize now", via a
/// `finalization_reason: user_stop` frame sent after the last audio, right
/// before the close. Drops and disconnects must stay silent.
void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  final userStop = jsonEncode(const {'type': 'finalization_reason', 'reason': 'user_stop'});
  bool isUserStop(String frame) => frame == userStop;

  int userStops() => world.sockets.expand((s) => s.transport.wire).where(isUserStop).length;

  /// Exactly one user-stop frame: after every audio frame, immediately before the close.
  void expectUserStopThenClose(ScriptedPureSocket socket) {
    final at = socket.wire.indexWhere(isUserStop);
    expect(at, isNonNegative, reason: 'the user stop must reach the server');
    expect(socket.wire.sublist(at + 1), ['<close>']);
    expect(socket.wire.lastIndexOf('<binary>'), lessThan(at));
    expect(userStops(), 1);
  }

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('capture_user_stop_');
    world = await CaptureReplayWorld.boot(tempDir: directory, pendantCodec: BleAudioCodec.opus);
  });

  tearDown(() async {
    await world.controller.pendingSourceSwitch;
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  group('phone recording', () {
    Future<void> recordPhone() async {
      await world.startLiveCapture();
      final sessionId = world.hostApi.lastStartSessionId!;
      world.emitNativeState(PhoneMicCaptureState.running);
      world.injectAudioFrames(50, sessionId: sessionId);
      await world.settle();
      expect(world.socket!.sentBinary, isNotEmpty);
    }

    test('Stop sends one user_stop after the last audio and right before close', () async {
      await recordPhone();
      final socket = world.socket!;

      await world.stopLiveCapture();

      expect(socket.closeCalls, 1);
      expectUserStopThenClose(socket);
    });

    test('a socket drop and its reconnect send no user_stop; the later Stop sends one', () async {
      await recordPhone();
      final dropped = world.socket!;

      dropped.emitClose(1006);
      await world.settle();
      await world.elapse(const Duration(seconds: 5));
      expect(world.sockets.length, greaterThan(1), reason: 'the drop must reconnect');
      expect(userStops(), 0);

      await world.stopLiveCapture();
      expect(dropped.wire.where(isUserStop), isEmpty);
      expectUserStopThenClose(world.socket!);
    });
  });

  group('pendant', () {
    Future<void> connectPendant() async {
      world.deviceConnection = ScriptedDeviceConnection(orphanDeviceId: pendant.id);
      await world.controller.streamDeviceRecording(device: pendant);
      await world.settle();
      world.deviceConnection!.emitAudio();
      await world.settle();
      expect(world.socket!.status, PureSocketStatus.connected);
    }

    test('an explicit stop sends one user_stop right before close', () async {
      await connectPendant();
      final socket = world.socket!;

      await world.controller.stopStreamDeviceRecording();
      await world.settle();

      expect(socket.closeCalls, 1);
      expectUserStopThenClose(socket);
    });

    test('session roll and capture end release before reporting even if speech telemetry throws', () async {
      await connectPendant();
      final controller = world.controller;
      final recording = controller.activeRecordingId;
      expect(recording, isNotNull);
      final lane = MobileStandardBatch(
        buffer: MobileBatchBuffer(directory: directory, publish: (_) async {}),
        loadVad: () async => throw StateError('this test supplies the VAD speech event'),
        freeDiskBytes: () async => 1 << 40,
        visibility: ListenClientState.instance,
        ownerUid: () => 'synthetic-owner',
        now: world.clock.now,
      );
      controller.installMobileStandardBatch(lane);
      var analyticsAttempts = 0;
      controller.homeRowTelemetry = HomeRowTelemetry(
        elapsedMs: () => 1000,
        appState: () => HomeRowClockStartedSurface.foregroundPreviewOff,
        holdEnabled: () => true,
        identityEpoch: () => 1,
        emit: (_) {
          analyticsAttempts++;
          throw StateError('analytics failed');
        },
      )..batchFrame((recordingId: recording!, windowRevision: 1));
      lane.onSpeech!(recording, world.clock.now(), 1);
      expect(analyticsAttempts, 1);
      final events = <(String, String)>[];
      controller.onMobileBatchCaptureEnded = (id) => events.add(('release', id));
      controller.captureEndReporter = _RecordingEndReporter((signal) {
        expect(signal.type, CaptureEndType.userInitiated);
        events.add(('report', signal.recordingSessionId));
      });

      await controller.stopStreamDeviceRecording();

      expect(events, [('release', recording), ('release', recording), ('report', recording)]);
      controller.onMobileBatchCaptureEnded = null;
    });

    test('a BLE disconnect closes the socket without a user_stop', () async {
      await connectPendant();
      final socket = world.socket!;

      world.controller.updateRecordingDevice(null);
      await world.settle();
      await world.controller.pendingSourceSwitch;

      expect(socket.closeCalls, 1);
      expect(userStops(), 0);
    });
  });

  group('best effort', () {
    test('a dead socket gets no frame and still closes', () async {
      final socket = ScriptedPureSocket();
      final service = TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.opus, 'en', socket);

      await service.stop(userStop: true);

      expect(socket.sentText, isEmpty);
      expect(socket.closeCalls, 1);
    });

    test('a failed send never blocks the close', () async {
      final socket = _TextRefusingSocket();
      final service = TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.opus, 'en', socket);
      await service.start();

      await service.stop(userStop: true);

      expect(socket.closeCalls, 1);
    });
  });
}

class _RecordingEndReporter extends CaptureEndReporter {
  _RecordingEndReporter(this.onReport)
      : super(
            post: (_, {required pendingWals, required sentAt}) async => true,
            pendingWals: (_) => 0,
            disabled: () async => false);

  final void Function(CaptureEndSignal) onReport;

  @override
  Future<void> report(CaptureEndSignal signal) async => onReport(signal);
}

/// A transport whose sink closed underneath the app just as Stop was tapped.
class _TextRefusingSocket extends ScriptedPureSocket {
  @override
  void send(dynamic message) {
    if (message is String && message.contains('finalization_reason')) throw StateError('sink closed');
    super.send(message);
  }
}
