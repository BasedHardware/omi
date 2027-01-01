import 'dart:async';
import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/services/capture/capture_system_surface.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

class _Surface implements CaptureSystemSurfaceSink {
  late Future<Map<String, Object?>> Function(Map<String, Object?>) action;
  final states = <Map<String, Object?>>[];
  bool closed = false;
  bool fail = false;
  @override
  Future<void> start(Future<Map<String, Object?>> Function(Map<String, Object?>) action) async {
    this.action = action;
  }

  @override
  Future<void> publish(Map<String, Object?> state) async {
    if (fail) throw StateError('Presentation unavailable');
    states.add(state);
  }

  @override
  Future<void> close() async {
    closed = true;
  }
}

void main() {
  late Directory directory;
  late CaptureReplayWorld world;
  late CaptureSystemSurface presentation;
  late _Surface sink;
  late int battery;

  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  Future<void> recordWithPendant() async {
    world.deviceConnection = ScriptedDeviceConnection();
    await world.controller.streamDeviceRecording(device: pendant);
    world.deviceConnection!.emitAudio();
    await world.settle();
    expect(presentation.snapshot['source'], 'pendant');
  }

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('omi_live_activity_');
    world = await CaptureReplayWorld.boot(tempDir: directory);
    sink = _Surface();
    battery = -1;
    presentation = CaptureSystemSurface(world.controller, sink, now: world.clock.now, pendantBattery: () => battery);
    await presentation.start();
    await recordWithPendant();
  });

  void lifecycle(List<AppLifecycleState> states) =>
      states.forEach(TestWidgetsFlutterBinding.instance.handleAppLifecycleStateChanged);
  void lock() => lifecycle([AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]);
  void unlock() => lifecycle([AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]);

  Future<int> publishesIn(Duration time) async {
    final before = sink.states.length;
    await world.elapse(time);
    await world.settle();
    return sink.states.length - before;
  }

  tearDown(() async {
    TestWidgetsFlutterBinding.instance.resetInternalState();
    await presentation.close();
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  Map<String, Object?> request(String action) => {
        'recordingId': presentation.snapshot['recordingId'],
        'conversationRevision': presentation.snapshot['conversationRevision'],
        'action': action,
      };

  test('a repeated Pause does not issue a second mute intent', () async {
    final pause = request('pause');
    await sink.action(pause);
    final revision = SharedPreferencesUtil().capturePolicy.revision;
    await sink.action(pause);
    expect(SharedPreferencesUtil().capturePolicy.revision, revision);
  });

  test('star is not a system surface action', () async {
    expect(presentation.snapshot.containsKey('canStar'), false);
    await expectLater(sink.action(request('star')), throwsStateError);
    expect(world.controller.isConversationMarkedForStarring, false);
  });

  test('silence timeout does not publish a false pause to the Live Activity', () async {
    await world.elapse(const Duration(seconds: 120));
    await world.controller.pendingSourceSwitch;
    await world.settle();
    expect(presentation.snapshot['paused'], false);
    expect(presentation.snapshot['status'], 'listening');
    expect(presentation.snapshot['canPause'], true);
  });

  test('an Omi call holding the pendant reads as an interruption, without Stop or Start', () async {
    world.omiCall.value = PhoneCallState.active;
    await world.controller.pendingSourceSwitch;
    await world.settle();
    expect(world.controller.pendantPausedForCall, isTrue);
    expect(presentation.snapshot['active'], true);
    expect(presentation.snapshot['status'], 'interrupted');
    expect(presentation.snapshot['paused'], true);
    expect(presentation.snapshot['canPause'], false);
    await expectLater(sink.action(request('resume')), throwsStateError);

    world.omiCall.value = PhoneCallState.ended;
    await world.controller.pendingSourceSwitch;
    await world.settle();
    expect(presentation.snapshot['paused'], false);
    expect(presentation.snapshot['canPause'], true);
  });
  test('a running card is refreshed every 30 s; an ended card already delivered is not (SCA-9445)', () async {
    final running = sink.states.length;
    await world.elapse(const Duration(seconds: 90));
    await world.settle();
    expect(sink.states.length - running, greaterThanOrEqualTo(3), reason: 'the stale deadline keeps advancing');

    world.controller.updateRecordingState(RecordingState.stop);
    await world.settle();
    expect(presentation.snapshot['active'], false);
    expect(sink.states.last['active'], false, reason: 'the end itself is delivered at once');
    final ended = sink.states.length;
    await world.elapse(const Duration(hours: 1));
    await world.settle();
    expect(sink.states.length, ended, reason: 'no 30 s publishes for a card that has ended');
  });

  test('while locked, healthy pendant capture shows no card and runs no heartbeat; unlocking resumes it', () async {
    lock();
    expect(await publishesIn(const Duration(minutes: 10)), 0);
    unlock();
    expect(await publishesIn(const Duration(seconds: 90)), greaterThanOrEqualTo(3));
  });

  test('while locked, a card that may be showing keeps its 30 s refresh', () async {
    battery = 15;
    lock();
    expect(await publishesIn(const Duration(seconds: 90)), greaterThanOrEqualTo(3), reason: 'low pendant battery');

    battery = 80;
    world.controller.updateRecordingState(RecordingState.initialising);
    await world.settle();
    expect(presentation.snapshot['status'], 'connecting');
    expect(await publishesIn(const Duration(seconds: 90)), greaterThanOrEqualTo(3), reason: 'an unheard pendant');
  });

  test('a failed ended-card delivery is retried by the heartbeat', () async {
    sink.fail = true;
    world.controller.updateRecordingState(RecordingState.stop);
    await world.settle();
    sink.fail = false;
    await world.elapse(const Duration(seconds: 30));
    await world.settle();
    expect(sink.states.last['active'], false);
    final delivered = sink.states.length;
    await world.elapse(const Duration(minutes: 5));
    await world.settle();
    expect(sink.states.length, delivered);
  });
}
