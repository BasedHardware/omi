import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/devices/connectors/limitless_realtime_health.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/capture/capture_coordinator.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_wake_scope.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  final hardwareMuteWrites = <bool>[];
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  Future<void> connect() async {
    world.deviceConnection = ScriptedDeviceConnection();
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
  }

  Future<void> elapse(Duration duration) async {
    await world.elapse(duration);
    await world.controller.pendingSourceSwitch;
    await world.settle();
  }

  // Historical state from #20837. New capture never creates this marker;
  // recovery must remain covered for users upgrading from that version.
  Future<void> legacySilencePause() async {
    await world.controller.pauseCapture();
    await SharedPreferencesUtil().saveBool('uplinkSilencePaused', true);
    await world.settle();
  }

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('tiered_capture_');
    hardwareMuteWrites.clear();
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      deviceMuteWriter: (id, muted) async => hardwareMuteWrites.add(muted),
    );
    await connect();
  });
  tearDown(() async {
    await world.controller.pendingSourceSwitch;
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  test('silence beyond the deadline keeps every packet flowing through BLE, socket and WAL', () async {
    world.uploads.failAll = true;
    final socket = world.socket!;
    final recording = world.controller.activeRecordingId;
    for (var second = 0; second < 300; second++) {
      world.deviceConnection!.emitAudio(value: second & 255);
      await elapse(const Duration(seconds: 1));
    }
    expect(world.controller.silencePaused, false);
    expect(world.controller.isPaused, false);
    expect(hardwareMuteWrites, isEmpty);
    expect(world.controller.activeRecordingId, recording);
    expect(socket.closeCalls, 0);
    expect(socket.sentBinary, hasLength(300));
    for (var i = 0; i < 300; i++) {
      expect(socket.sentBinary[i], List<int>.filled(80, i & 255));
    }
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
    expect(world.processCalls, 0);
    final retained = await world.wal.syncs.phone.getAllWals();
    expect(retained.fold<int>(0, (count, wal) => count + wal.totalFrames), 300);
    world.controller.updateRecordingDevice(null);
    await world.settle();
    await connect();
    expect(world.controller.isPaused, false);
    expect(world.socket!.status, PureSocketStatus.connected);
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
  });

  test('Limitless watchdog keeps the admitted owner through metadata and unchanged settings refreshes', () async {
    world.controller.updateRecordingDevice(null);
    await world.settle();
    SharedPreferencesUtil().uid = 'capture-test-owner';
    await SharedPreferencesUtil().saveCustomSttConfig(
      const CustomSttConfig(provider: SttProvider.customLive, url: 'wss://local-stt.example.test'),
    );
    final device = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40);
    final connection = _WatchedLimitlessConnection();
    world.deviceConnection = connection;
    await world.controller.streamDeviceRecording(device: device);
    await world.settle();

    final admitted = connection.captureIsCurrent;
    final recording = world.controller.activeRecordingId;
    expect(recording, isNotNull);
    expect(admitted?.call(), isTrue);

    // Mirrors the second update in DeviceProvider._onDeviceConnected after
    // getDeviceInfo: same capture and physical link, fresh device metadata.
    world.controller.updateRecordingDevice(device.copyWith(firmwareRevision: '1.0.0'));
    await world.settle();

    expect(world.controller.activeRecordingId, recording);
    expect(connection.captureIsCurrent, same(admitted));
    expect(admitted?.call(), isTrue);

    await world.controller.onTranscriptionSettingsChanged();
    expect(world.controller.activeRecordingId, recording);
    expect(connection.captureIsCurrent, same(admitted));

    await SharedPreferencesUtil().saveCustomSttConfig(
      const CustomSttConfig(provider: SttProvider.customLive, url: 'wss://changed-stt.example.test'),
    );
    expect(admitted?.call(), isFalse);
    await world.controller.onTranscriptionSettingsChanged();
    final replacement = connection.captureIsCurrent;
    expect(replacement, isNot(same(admitted)));
    expect(replacement?.call(), isTrue);

    SharedPreferencesUtil().uid = 'replaced-test-owner';
    expect(replacement?.call(), isFalse);
    await world.controller.onTranscriptionSettingsChanged();
    expect(connection.captureIsCurrent, isNull);
  });

  for (final provider in [SttProvider.omi, SttProvider.onDeviceWhisper, SttProvider.customLive]) {
    test('a Limitless that stores sound it never sends reads as no audio with ${provider.name}', () async {
      world.controller.updateRecordingDevice(null);
      await world.settle();
      SharedPreferencesUtil().uid = 'capture-test-owner';
      await SharedPreferencesUtil().saveCustomSttConfig(
        CustomSttConfig(
          provider: provider,
          url: provider == SttProvider.customLive ? 'wss://local-stt.example.test' : null,
        ),
      );
      final device = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40);
      final connection = _WatchedLimitlessConnection();
      world.deviceConnection = connection;
      await world.controller.streamDeviceRecording(device: device);
      await world.settle();

      expect(connection.captureIsCurrent?.call(), isTrue);
      expect(world.controller.pendantCaptureActionRequired, isFalse);
      var notified = 0;
      world.controller.addListener(() => notified++);
      connection.onAudioMissing!(true);
      expect(world.controller.pendantCaptureActionRequired, isTrue);
      expect(notified, 1);
      connection.onAudioMissing!(false);
      expect(world.controller.pendantCaptureActionRequired, isFalse);
      expect(notified, 2);
    });
  }

  test('queued silence event cannot change ownership or run pause effects', () {
    final state = CaptureCoordinatorState.idle().copyWith(phase: CapturePhase.pendantLive);
    final transition = transitionCapture(
        state,
        const UplinkSilenceElapsed(null),
        CaptureEnvironment(
            policyMuted: false,
            paused: false,
            batchModeEnabled: false,
            batchModeSuspendedForOnboarding: false,
            deviceSupportsTranscribeLater: false,
            networkConnected: true,
            signedIn: () => true,
            phoneMicSupportsBatch: false,
            transcriptReady: true,
            socketConnected: true,
            deviceServiceReady: true,
            callActive: false,
            deviceRecording: true,
            micCapturing: false,
            uplinkSilenceExpired: true));
    expect(transition.state, same(state));
    expect(transition.effects, isEmpty);
  });

  test('upgrade clears a persisted automatic pause, while explicit mute still survives restart', () async {
    await legacySilencePause();
    world.disposeController();
    await world.reconstructProcess();
    expect(world.controller.silencePaused, false);
    expect(world.controller.isPaused, false);
    await connect();
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
    await world.controller.pauseCapture();
    world.disposeController();
    await world.reconstructProcess();
    expect(world.controller.isPaused, true);
    expect(world.controller.silencePaused, false);
  });

  test('shared WAL/socket payload owns bytes before the BLE producer reuses its buffer', () async {
    final raw = [1, 0, 0, ...List<int>.generate(80, (i) => i)];
    world.deviceConnection!.emitRawAudio(raw);
    final saved = world.wal.syncs.phone.testFrames.last;
    expect(identical(saved.payload, world.socket!.sentBinary.last), true);
    raw.fillRange(0, raw.length, 255);
    expect(saved.payload, List<int>.generate(80, (i) => i));
    expect(world.socket!.sentBinary.last, saved.payload);
    await world.wal.syncs.phone.finalizeCurrentSession();
    final wals = await world.wal.syncs.phone.getAllWals();
    final disk = wals.where((w) => w.storage == WalStorage.disk).single;
    final bytes = await File('${directory.path}/${disk.filePath}').readAsBytes();
    expect(bytes, [80, 0, 0, 0, ...List<int>.generate(80, (i) => i)]);
  });

  test('a reused producer buffer delivers every burst frame without a timer per packet', () async {
    final timersBefore = world.scheduler.pendingTimers.length;
    final raw = Uint8List(83);
    for (var i = 0; i < 100; i++) {
      raw[0] = i & 0xff;
      raw[1] = (i >> 8) & 0xff;
      raw[2] = i & 0xff;
      for (var b = 3; b < raw.length; b++) {
        raw[b] = (i + b) & 0xff;
      }
      world.deviceConnection!.emitRawAudio(raw);
    }
    raw.fillRange(0, raw.length, 255);

    final frames = world.wal.syncs.phone.testFrames;
    expect(frames, hasLength(100));
    expect(world.socket!.sentBinary, hasLength(100));
    for (var i = 0; i < 100; i++) {
      final expected = [for (var b = 3; b < 83; b++) (i + b) & 0xff];
      expect(frames[i].payload, expected);
      expect(world.socket!.sentBinary[i], expected);
      expect(identical(frames[i].payload, world.socket!.sentBinary[i]), isTrue);
    }
    expect(world.scheduler.pendingTimers.length - timersBefore, lessThan(2));
  });

  for (final foreground in [false, true]) {
    for (final control in ['resume', 'doubleTap', 'liveActivity']) {
      test('resume during reconnect drain restores uplink (foreground=$foreground, control=$control)', () async {
        await legacySilencePause();
        expect(world.controller.silencePaused, true);
        expect(world.controller.keepAliveScheduledForTesting, false);
        final socketCount = world.sockets.length;
        final draining = Completer<void>();
        final release = Completer<void>();
        final coordinator = RecordingTransferCoordinator(
          reconcile: () async {},
          discover: () async {},
          refreshPending: () async {},
          drain: () async {
            draining.complete();
            await release.future;
            return const RecordingTransferDrainResult.skipped();
          },
          autoUploadEnabled: () => true,
        )..setForeground(foreground);
        final wake = coordinator.wake(WakeTrigger.periodic);
        await draining.future;
        Future<void>? resume;
        try {
          expect(SyncWakeScope.syncOnly, true);
          if (control == 'doubleTap') {
            SharedPreferencesUtil().doubleTapAction = 1;
            world.controller.handleButtonEventForTesting(pendant.id, 2);
          } else if (control == 'liveActivity') {
            resume = world.controller.performSystemSurfaceAction(
              'resume',
              recordingId: world.controller.activeRecordingId!,
              conversationRevision: world.controller.systemSurfaceConversationRevision,
            );
          } else {
            resume = world.controller.resumeCapture();
          }
          await world.settle();
          expect(world.controller.silencePaused, true);
          expect(world.controller.isPaused, true);
          expect(world.controller.keepAliveScheduledForTesting, false);
          expect(world.sockets.length, socketCount);
          expect(world.deviceConnection!.openAudioSubscriptions, 0);
        } finally {
          release.complete();
          await wake;
          coordinator.dispose();
        }
        await resume;
        await world.settle();
        await world.controller.pendingSourceSwitch;
        expect(world.controller.silencePaused, false);
        expect(world.controller.isPaused, false);
        expect(world.sockets.length, socketCount + 1);
        expect(world.socket!.status, PureSocketStatus.connected);
        expect(world.deviceConnection!.openAudioSubscriptions, 1);
        expect(world.controller.keepAliveScheduledForTesting, true);
      });
    }
  }

  test('changing silence timeout and speech cannot arm an automatic pause', () async {
    SharedPreferencesUtil().conversationSilenceDuration = 300;
    await connect();
    await elapse(const Duration(seconds: 200));
    world.controller.onSegmentReceived([
      TranscriptSegment(
          id: 'speech',
          text: 'hello',
          speaker: 'SPEAKER_0',
          isUser: false,
          personId: null,
          start: 0,
          end: 1,
          translations: []),
    ]);
    await world.settle();
    await elapse(const Duration(seconds: 200));
    expect(world.controller.isPaused, false);
    world.deviceConnection!.emitAudio();
    await elapse(const Duration(seconds: 100));
    expect(world.controller.silencePaused, false);
  });

  for (final charging in [false, true]) {
    test('${charging ? 'charging' : 'foreground'} resumes silence as a fresh session but respects manual mute',
        () async {
      await legacySilencePause();
      final recording = world.controller.activeRecordingId;
      final sockets = world.sockets.length;
      if (charging) {
        world.controller.onChargingStarted();
      } else {
        world.controller.onAppResumed();
      }
      await world.controller.pendingSourceSwitch;
      await world.settle();
      expect(world.controller.isPaused, false);
      expect(world.controller.silencePaused, false);
      expect(world.controller.activeRecordingId, isNot(recording));
      expect(world.sockets.length, sockets + 1);
      expect(world.deviceConnection!.openAudioSubscriptions, 1);
      await world.controller.pauseCapture();
      world.controller.onChargingStarted();
      world.controller.onAppResumed();
      await world.settle();
      expect(world.controller.isPaused, true);
      expect(world.sockets.length, sockets + 1);
    });
  }

  test('manual pause takes over silence reason and prevents auto resume', () async {
    await legacySilencePause();
    hardwareMuteWrites.clear();
    await world.controller.pauseCapture();
    expect(world.controller.silencePaused, false);
    expect(hardwareMuteWrites, [true]);
    await world.controller.resumeAfterSilence();
    expect(world.controller.isPaused, true);
  });

  test('late transcript delivery cannot reopen a manually paused capture', () async {
    await world.controller.pauseCapture();
    await world.controller.pendingSourceSwitch;
    world.controller.onSegmentReceived([
      TranscriptSegment(
          id: 'late',
          text: 'still speaking',
          speaker: null,
          isUser: false,
          personId: null,
          start: 0,
          end: 1,
          translations: []),
    ]);
    await world.settle();
    expect(world.controller.isPaused, true);
  });
}

class _WatchedLimitlessConnection extends ScriptedDeviceConnection implements LimitlessDeviceConnection {
  bool Function()? captureIsCurrent;
  void Function(bool missing)? onAudioMissing;

  @override
  Future<Map<String, String>> getDeviceInfo() async => {};

  @override
  void watchCustomLiveAudio({
    required bool Function() captureIsCurrent,
    required void Function() onEnabled,
    required void Function(LimitlessRealtimeHealthOutcome) report,
    required void Function(bool missing) onAudioMissing,
  }) {
    if (this.captureIsCurrent?.call() ?? false) return;
    this.captureIsCurrent = captureIsCurrent;
    this.onAudioMissing = onAudioMissing;
    onEnabled();
  }

  @override
  void stopCustomLiveAudioWatch() => captureIsCurrent = null;
}
