import 'dart:async';
import 'dart:io';
import 'dart:convert';
import 'dart:math';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/capture/pendant_recording_choice.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

class _PendantWithButton extends ScriptedDeviceConnection {
  final buttons = StreamController<List<int>>.broadcast(sync: true);

  @override
  Future<StreamSubscription?> getBleButtonListener({required void Function(List<int>) onButtonReceived}) async =>
      buttons.stream.listen(onButtonReceived);
}

void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  bool rejectMuteWrite = false;
  bool deliveringPause = false;
  bool readElsewhere = false;
  bool? reportedMute;
  final muteWrites = <bool>[];

  setUp(() async {
    PendantRecordingChoice.access.debugSetFlag(true);
    addTearDown(PendantRecordingChoice.access.debugReset);
    directory = await Directory.systemTemp.createTemp('capture_pause_');
    rejectMuteWrite = false;
    deliveringPause = false;
    readElsewhere = false;
    reportedMute = null;
    muteWrites.clear();
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner'},
      pendantCodec: BleAudioCodec.opus,
      deviceMuteReader: (_) async => reportedMute,
      pendantReadElsewhere: (_) async => readElsewhere,
      deviceMuteWriter: (id, muted) async {
        expect(id, pendant.id);
        // The pendant must acknowledge before the app claims the new state,
        // except for a pause made while it was out of range.
        if (!deliveringPause) expect(SharedPreferencesUtil().capturePolicy.muted, !muted);
        if (rejectMuteWrite) throw StateError('pendant refused mute');
        muteWrites.add(muted);
        if (reportedMute != null) reportedMute = muted;
      },
    );
    world.deviceConnection = ScriptedDeviceConnection();
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
  });
  tearDown(() async {
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  Future<bool> chooseManual({bool connected = true, bool retry = false}) => PendantRecordingChoice.apply(
        prefs: SharedPreferencesUtil(),
        capture: world.controller,
        deviceId: pendant.id,
        wasPaused: false,
        manual: true,
        retry: retry,
        isCurrent: () => connected,
        readMuted: () async => reportedMute,
      );

  test('a missing rule, failed request or changed account keeps the shortcut and recording untouched', () async {
    reportedMute = false;
    const qa = AuthSessionSnapshot(ownerUid: 'qa', generation: 1);
    final changed = StreamController<int>.broadcast(sync: true);
    addTearDown(changed.close);
    final gate = PendantRecordingChoice.access;
    for (final reply in <ApiResult<List<GeneratedClientFlag>>>[
      const ApiSuccess([]),
      const ApiFailure(ApiProblem(ApiProblemKind.transport)),
      const ApiSuccess([GeneratedClientFlag(key: 'mobile-onboarding-recording-choice', enabled: false)]),
      const ApiSuccess([GeneratedClientFlag(key: 'mobile-onboarding-recording-choice', enabled: true)]),
    ]) {
      gate.debugConfigure(
        session: () => qa,
        isCurrent: (_) => true,
        sessionChanges: () => changed.stream,
        fetch: () async => reply,
      );
      gate.refreshIfDue();
      expect(gate.enabled, isFalse);
      await Future<void>.delayed(Duration.zero);
      expect(gate.enabled, reply is ApiSuccess<List<GeneratedClientFlag>> && reply.data.any((flag) => flag.enabled));
      changed.add(2);
      expect(await chooseManual(), isFalse);
    }
    expect(muteWrites, isEmpty);
    expect(world.controller.isPaused, isFalse);
    expect(SharedPreferencesUtil().doubleTapAction, 0);
  });

  test('revoking the offer before mute readback cannot assign the shortcut', () async {
    reportedMute = false;
    final ok = await PendantRecordingChoice.apply(
      capture: world.controller,
      prefs: SharedPreferencesUtil(),
      deviceId: pendant.id,
      manual: true,
      wasPaused: false,
      isCurrent: () => true,
      readMuted: () async {
        PendantRecordingChoice.access.debugSetFlag(false);
        return reportedMute;
      },
    );
    expect(ok, isFalse);
    expect(world.controller.isPaused, isTrue);
    expect(SharedPreferencesUtil().doubleTapAction, 0);
  });

  test('manual setup closes the socket and double taps resume and pause twice', () async {
    reportedMute = false;
    final socket = world.socket!;
    expect(await chooseManual(), isTrue);
    expect(socket.closeCalls, 1);
    expect(SharedPreferencesUtil().doubleTapAction, 1);
    for (var i = 0; i < 2; i++) {
      world.controller.handleButtonEventForTesting(pendant.id, 2);
      await world.settle();
      expect(world.controller.isPaused, isFalse);
      expect(world.deviceConnection!.openAudioSubscriptions, 1);
      world.controller.handleButtonEventForTesting(pendant.id, 2);
      await world.settle();
      expect(world.controller.isPaused, isTrue);
      expect(world.deviceConnection!.openAudioSubscriptions, 0);
    }
    expect(muteWrites, [true, false, true, false, true]);
  });

  test('lost link, disabled buttons or a refused pause keep the old shortcut', () async {
    final prefs = SharedPreferencesUtil()..doubleTapAction = 2;
    expect(await chooseManual(connected: false), isFalse);
    prefs.omiButtonActionsEnabled = false;
    expect(await chooseManual(), isFalse);
    prefs.omiButtonActionsEnabled = true;
    rejectMuteWrite = true;
    expect(await chooseManual(), isFalse);
    expect(muteWrites, isEmpty);
    expect(prefs.doubleTapAction, 2);
    expect(world.controller.isPaused, isFalse);
  });

  test('retry after a refused pause restores only the button until the next double tap', () async {
    final link = _PendantWithButton();
    addTearDown(link.buttons.close);
    world.deviceConnection = link;
    reportedMute = false;
    rejectMuteWrite = true;
    expect(await chooseManual(), isFalse);
    expect(world.controller.liveCaptureSource, isNull);
    rejectMuteWrite = false;
    expect(await chooseManual(), isFalse);
    expect(await chooseManual(retry: true, connected: false), isFalse);
    expect(await chooseManual(retry: true), isTrue);
    expect(muteWrites, [true]);
    expect(link.buttons.hasListener, isTrue);
    expect(link.audioSubscriptionsOpened, 0);
    expect(world.controller.isPaused, isTrue);
    link.buttons.add([2, ...List.filled(11, 0)]);
    await world.settle();
    expect(muteWrites, [true, false]);
    expect(world.controller.liveCaptureSource, 'omi');
    expect(link.openAudioSubscriptions, 1);
  });

  test('retry cannot claim a working shortcut without a button listener', () async {
    final prefs = SharedPreferencesUtil()..doubleTapAction = 2;
    reportedMute = false;
    rejectMuteWrite = true;
    expect(await chooseManual(), isFalse);
    rejectMuteWrite = false;
    expect(await chooseManual(retry: true), isFalse);
    expect(world.controller.isPaused, isTrue);
    expect(prefs.doubleTapAction, 2);
    expect(world.deviceConnection!.openAudioSubscriptions, 0);
  });

  test('an explicit stop fences a pending retry', () async {
    reportedMute = false;
    rejectMuteWrite = true;
    expect(await chooseManual(), isFalse);
    rejectMuteWrite = false;
    await world.controller.stopStreamDeviceRecording();
    expect(await chooseManual(retry: true), isFalse);
    expect(muteWrites, isEmpty);
  });

  test('retrying resume needs the explicit Resume action after a rejected unmute', () async {
    reportedMute = false;
    expect(await chooseManual(), isTrue);
    Future<bool> resume({required bool retry, required bool wasPaused}) => PendantRecordingChoice.apply(
          prefs: SharedPreferencesUtil(),
          capture: world.controller,
          deviceId: pendant.id,
          wasPaused: wasPaused,
          manual: false,
          retry: retry,
          isCurrent: () => true,
          readMuted: () async => reportedMute,
        );
    rejectMuteWrite = true;
    expect(await resume(retry: false, wasPaused: true), isFalse);
    rejectMuteWrite = false;
    expect(await resume(retry: true, wasPaused: false), isFalse);
    expect(world.controller.isPaused, isTrue);
    expect(await resume(retry: true, wasPaused: true), isTrue);
    expect(muteWrites, [true, false]);
    expect(world.controller.liveCaptureSource, 'omi');
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
  });

  test('missing hardware readback never reports success or unmutes', () async {
    expect(await chooseManual(), isFalse);
    expect(SharedPreferencesUtil().doubleTapAction, 0);
    expect(world.controller.isPaused, isTrue);
    expect(muteWrites, [true]);
  });

  for (final deviceControl in [false, true]) {
    test('pendant pause closes socket and resume opens it (device control: $deviceControl)', () async {
      final socket = world.socket!;
      if (deviceControl) {
        await world.controller.pauseDeviceRecording();
      } else {
        await world.controller.pauseCapture();
      }
      await world.settle();
      expect(socket.closeCalls, 1);
      expect(world.deviceConnection!.openAudioSubscriptions, 0);
      expect(world.controller.keepAliveScheduledForTesting, false);
      final count = world.sockets.length;
      await world.controller.onTranscriptionSettingsChanged();
      await world.controller.changeAudioRecordProfile(audioCodec: BleAudioCodec.pcm16);
      await world.controller.streamDeviceRecording(device: pendant);
      await world.elapse(const Duration(seconds: 30));
      expect(world.sockets.length, count);
      expect(world.controller.isPaused, true);
      expect(muteWrites, [true]);
      await world.controller.resumeDeviceRecording();
      await world.settle();
      expect(world.sockets.length, count + 1);
      expect(world.deviceConnection!.openAudioSubscriptions, 1);
      expect(muteWrites, [true, false]);
    });
  }

  test('storage backpressure keeps pendant capture and live delivery active', () async {
    final socket = world.socket!;
    final connection = world.deviceConnection!;
    world.freeDiskBytes = minFreeDiskReserveBytes;

    connection.emitAudio();
    await world.wal.syncs.phone.onAudioCodecChanged(BleAudioCodec.opus);
    await world.settle();

    final phoneSync = world.wal.syncs.phone;
    expect(phoneSync.pendantStorageBackpressureActive, isTrue);
    expect(world.controller.isPaused, isFalse);
    expect(socket.closeCalls, 0);
    expect(connection.openAudioSubscriptions, 1);

    final sentBefore = socket.sentBinary.length;
    connection.emitAudio(value: 8);
    await world.settle();
    expect(socket.sentBinary.length, sentBefore + 1);
    expect(connection.openAudioSubscriptions, 1);
  });

  test('device pause failure reaches the UI caller without confirming pause', () async {
    rejectMuteWrite = true;
    await expectLater(world.controller.pauseCapture(), throwsStateError);
    expect(muteWrites, isEmpty);
    expect(world.controller.isPaused, false);
  });

  test('a refused device unmute keeps the durable local mute', () async {
    await world.controller.pauseCapture();
    rejectMuteWrite = true;
    await expectLater(world.controller.resumeCapture(), throwsStateError);
    expect(muteWrites, [true]);
    expect(world.controller.isPaused, true);
    expect(world.deviceConnection!.openAudioSubscriptions, 0);
  });
  group('a pause made while the pendant is out of range', () {
    setUp(() async {
      reportedMute = false;
      world.controller.updateRecordingDevice(null, reconnectDeviceId: pendant.id);
      await world.settle();
      await world.controller.pauseCapture();
      expect(world.controller.isPaused, isTrue);
      expect(world.controller.pausePending, isTrue);
      expect(muteWrites, isEmpty);
      await world.elapse(const Duration(minutes: 10));
      deliveringPause = true;
    });

    Future<void> reconnect() async {
      await world.controller.streamDeviceRecording(device: pendant);
      await world.settle();
    }

    Future<void> dropLink() async {
      world.controller.updateRecordingDevice(null);
      await world.settle();
    }

    test('reaches it however long it was away', () async {
      await reconnect();
      expect(world.controller.isPaused, isTrue);
      expect(world.controller.pausePending, isFalse);
      expect(reportedMute, isTrue);
      expect(world.deviceConnection!.openAudioSubscriptions, 0);

      // Delivered once: from then on the pendant is the authority again.
      await dropLink();
      reportedMute = false;
      await reconnect();
      expect(world.controller.isPaused, isFalse);
    });

    test('stays pending while the pendant refuses, and is tried again on the same link', () async {
      rejectMuteWrite = true;
      await reconnect();
      expect(world.controller.isPaused, isTrue);
      expect(world.controller.pausePending, isTrue);
      expect(world.deviceConnection!.openAudioSubscriptions, 0);
      await world.elapse(const Duration(minutes: 1));
      expect(world.controller.pausePending, isTrue);

      rejectMuteWrite = false;
      await world.elapse(const Duration(seconds: 30));
      expect(reportedMute, isTrue);
      expect(world.controller.isPaused, isTrue);
      expect(world.controller.pausePending, isFalse);
      expect(muteWrites, [true]);
    });

    test('is tried again on the next link when the pendant refuses it', () async {
      rejectMuteWrite = true;
      await reconnect();
      expect(world.controller.pausePending, isTrue);
      await dropLink();
      rejectMuteWrite = false;
      await reconnect();
      expect(world.controller.isPaused, isTrue);
      expect(world.controller.pausePending, isFalse);
      expect(reportedMute, isTrue);
    });

    test('survives an app restart, still pending', () async {
      await world.reconstructProcess();
      expect(world.controller.isPaused, isTrue);
      expect(world.controller.pausePending, isTrue);
      await reconnect();
      expect(reportedMute, isTrue);
      expect(world.controller.pausePending, isFalse);
    });

    test('is dropped by a Resume made before it is delivered', () async {
      await world.controller.resumeCapture();
      expect(world.controller.isPaused, isFalse);
      expect(world.controller.pausePending, isFalse);
      await reconnect();
      expect(muteWrites, isNot(contains(true)));
      expect(world.controller.isPaused, isFalse);
    });

    test('a Resume during the retries is the last word', () async {
      rejectMuteWrite = true;
      await reconnect();
      rejectMuteWrite = false;
      await world.controller.resumeCapture();
      await world.elapse(const Duration(minutes: 2));
      expect(muteWrites, isNot(contains(true)));
      expect(reportedMute, isFalse);
      expect(world.controller.isPaused, isFalse);
      expect(world.controller.pausePending, isFalse);
    });

    test('gives way to a second phone that used the pendant since', () async {
      readElsewhere = true;
      await reconnect();
      expect(muteWrites, isEmpty);
      expect(world.controller.isPaused, isFalse);
      expect(world.controller.pausePending, isFalse);
      expect(world.deviceConnection!.openAudioSubscriptions, 1);
      readElsewhere = false;
      await dropLink();
      await reconnect();
      expect(muteWrites, isEmpty);
    });

    test('waits through sign-out for its own account', () async {
      final prefs = SharedPreferencesUtil();
      final owner = prefs.uid;
      await clearPreferencesForSignOut();
      expect(prefs.getString(SharedPreferencesUtil.undeliveredPauseKey), isNotEmpty);
      expect(prefs.getString(SharedPreferencesUtil.undeliveredPauseKey), isNot(contains(owner)));
      prefs.uid = owner;
      await world.reconstructProcess();
      await reconnect();
      expect(reportedMute, isTrue);
      expect(world.controller.isPaused, isTrue);
      expect(world.controller.pausePending, isFalse);
    });

    test('is never replayed for another account, whose use of the pendant ends it', () async {
      final prefs = SharedPreferencesUtil();
      final owner = prefs.uid;
      await clearPreferencesForSignOut();
      prefs.uid = 'someone-else';
      await world.reconstructProcess();
      expect(world.controller.pausePending, isFalse);
      await reconnect();
      expect(muteWrites, isEmpty);
      await dropLink();
      prefs.uid = owner;
      await world.reconstructProcess();
      await reconnect();
      expect(muteWrites, isEmpty);
    });
  });

  test('a short drop follows a Resume another phone made meanwhile', () async {
    reportedMute = false;
    await world.controller.pauseCapture();
    expect(reportedMute, isTrue);
    world.controller.updateRecordingDevice(null, reconnectDeviceId: pendant.id);
    await world.settle();
    reportedMute = false;
    muteWrites.clear();
    deliveringPause = true;
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    expect(muteWrites, isEmpty);
    expect(world.controller.isPaused, isFalse);
    expect(world.controller.recordingState, RecordingState.deviceRecord);
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
  });

  group('any order of pauses, resumes, drops, refusals, restarts and a second phone', () {
    for (var seed = 0; seed < 30; seed++) {
      test('never says Paused over a recording pendant (seed $seed)', () async {
        final random = Random(seed);
        final trace = <String>[];
        reportedMute = false;
        deliveringPause = true;
        var linked = true;

        Future<void> press(Future<void> Function() action) async {
          try {
            await action();
          } on StateError catch (_) {
            // The pendant refused: the screen says so.
          }
          await world.settle();
        }

        Future<void> link() async {
          await world.controller.streamDeviceRecording(device: pendant);
          linked = true;
          await world.settle();
          readElsewhere = false;
        }

        void check() {
          final controller = world.controller;
          final reason = '${trace.join(', ')}: paused ${controller.isPaused}, pending ${controller.pausePending}, '
              'pendant muted $reportedMute';
          // Away, only the second phone can have changed the pendant.
          if ((linked || !readElsewhere) && controller.isPaused && !controller.pausePending) {
            expect(reportedMute, isTrue, reason: reason);
          }
          if (controller.pausePending) expect(controller.isPaused, isTrue, reason: reason);
        }

        for (var step = 0; step < 16; step++) {
          switch (random.nextInt(8)) {
            case 0 || 1:
              trace.add('pause');
              await press(world.controller.pauseCapture);
            case 2:
              trace.add('resume');
              await press(world.controller.resumeCapture);
            case 3 || 4:
              if (linked) {
                trace.add('drop');
                world.controller.updateRecordingDevice(null, reconnectDeviceId: pendant.id);
                linked = false;
                await world.settle();
              } else {
                trace.add('link');
                await link();
              }
            case 5:
              rejectMuteWrite = !rejectMuteWrite;
              trace.add(rejectMuteWrite ? 'refuse' : 'accept');
            case 6:
              final wait = random.nextBool() ? 10 : 200;
              trace.add('wait $wait s');
              await world.elapse(Duration(seconds: wait));
            case 7:
              if (linked) {
                trace.add('restart');
                await world.reconstructProcess();
                linked = false;
              } else {
                trace.add('second phone');
                reportedMute = random.nextBool();
                readElsewhere = true;
                muteWrites.clear();
              }
          }
          check();
        }

        rejectMuteWrite = false;
        if (!linked) await link();
        await world.elapse(const Duration(seconds: 40));
        trace.add('settled');
        check();
        expect(world.controller.pausePending, isFalse, reason: trace.join(', '));
        expect(world.controller.isPaused, reportedMute, reason: trace.join(', '));
      });
    }
  });

  for (final deviceMuted in [false, true]) {
    for (final deviceControl in [false, true]) {
      test('reconnect reconciles mute $deviceMuted then controls work (device control: $deviceControl)', () async {
        if (!deviceMuted) await world.controller.pauseCapture();
        world.controller.updateRecordingDevice(null);
        await world.controller.pendingSourceSwitch;
        reportedMute = deviceMuted;
        muteWrites.clear();
        await world.controller.streamDeviceRecording(device: pendant);
        await world.settle();
        expect(world.controller.isPaused, deviceMuted);
        final snapshot = jsonDecode(SharedPreferencesUtil().getString('captureCoordinatorSnapshot'));
        expect(snapshot['phase'], deviceMuted ? 'pendantPaused' : 'pendantLive');
        expect(world.deviceConnection!.openAudioSubscriptions, deviceMuted ? 0 : 1);
        final recordingId = world.controller.activeRecordingId;
        if (deviceMuted) {
          if (deviceControl) {
            await world.controller.resumeDeviceRecording();
          } else {
            await world.controller.resumeCapture();
          }
        } else {
          if (deviceControl) {
            await world.controller.pauseDeviceRecording();
          } else {
            await world.controller.pauseCapture();
          }
        }
        await world.settle();
        expect(world.controller.activeRecordingId, recordingId);
        expect(muteWrites, [!deviceMuted]);
        expect(world.controller.isPaused, !deviceMuted);
        expect(world.deviceConnection!.openAudioSubscriptions, deviceMuted ? 1 : 0);
        if (deviceMuted) {
          final socket = world.socket!;
          final frames = socket.sentBinary.length;
          world.deviceConnection!.emitAudio();
          await world.settle();
          expect(socket.sentBinary.length, frames + 1);
        }
      });
    }
  }

  test('batch-mode pause freezes the card timer and resume does not count the paused time', () async {
    // The setUp world owns process-global state (SharedPreferences backing
    // store, path_provider handler, WAL handles). Dispose it before booting a
    // second world, or the harness retargets the first one onto the new state.
    await world.dispose();
    final timerDirectory = await Directory.systemTemp.createTemp('capture_timer_');
    final timerWorld = await CaptureReplayWorld.boot(
      tempDir: timerDirectory,
      initialPrefs: {'batchModeEnabled': true},
    );
    timerWorld.deviceConnection = ScriptedDeviceConnection();
    try {
      await timerWorld.controller.streamDeviceRecording(device: pendant);
      await timerWorld.settle();

      await timerWorld.elapse(const Duration(seconds: 5));
      final running = timerWorld.controller.offlineRecordingElapsedSeconds;
      expect(running, isNotNull, reason: 'a live session must expose elapsed seconds');

      await timerWorld.controller.toggleOfflineMute();
      await timerWorld.settle();
      final frozen = timerWorld.controller.offlineRecordingElapsedSeconds;
      expect(frozen, isNotNull);

      await timerWorld.elapse(const Duration(seconds: 20));
      expect(
        timerWorld.controller.offlineRecordingElapsedSeconds,
        frozen,
        reason: 'the timer must stay frozen while muted',
      );

      await timerWorld.controller.toggleOfflineMute();
      await timerWorld.settle();
      expect(
        timerWorld.controller.offlineRecordingElapsedSeconds,
        frozen,
        reason: 'the paused interval must not be added to the elapsed time',
      );

      await timerWorld.elapse(const Duration(seconds: 3));
      expect(
        timerWorld.controller.offlineRecordingElapsedSeconds,
        frozen! + 3,
        reason: 'the timer resumes from the frozen value',
      );
    } finally {
      await timerWorld.dispose();
      // The temp directory is left for the OS to reclaim: the WAL writer can
      // still be flushing after dispose returns, and deleting underneath it
      // fails the test with an unrelated PathNotFoundException.
    }
  });

  test('pendant batch mode pause sets recordingState to pause, freezes elapsed timer, and resume restores deviceRecord',
      () async {
    SharedPreferencesUtil().batchModeEnabled = true;
    world.controller.updateRecordingState(RecordingState.deviceRecord);
    expect(world.controller.offlineMuted, false);

    await world.controller.toggleOfflineMute();
    await world.settle();

    expect(world.controller.offlineMuted, true);
    expect(world.controller.recordingState, RecordingState.pause);
    expect(world.controller.isPaused, true);

    await world.controller.toggleOfflineMute();
    await world.settle();

    expect(world.controller.offlineMuted, false);
    expect(world.controller.recordingState, RecordingState.deviceRecord);
    expect(world.controller.isPaused, false);
  });
}
