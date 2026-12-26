// What each pendant press does while the app runs, on iPhone and Android alike: both phones hand the
// raw button event to this controller. Presses with no Flutter engine never reach it.
import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/recording_analytics.dart';

class _Pendant extends ScriptedDeviceConnection {
  final pulses = <int>[];

  /// Set to leave the failure pulse's write hanging.
  Completer<bool>? stalledFailure;

  @override
  Future<bool> performPlayToSpeakerHaptic(int level) async {
    pulses.add(level);
    if (level == 3 && stalledFailure != null) return stalledFailure!.future;
    return true;
  }
}

class _Asked extends NoopCaptureExternalActions {
  int sent = 0;
  Completer<VoiceQuestionResult>? pending;
  VoiceQuestionResult result = const VoiceQuestionResult.answered('Two o’clock');

  @override
  Future<VoiceQuestionResult> sendVoiceMessageStreamToServer(
    List<List<int>> data, {
    required void Function() onFirstChunkRecived,
    required Future<void> Function() onNoSpeech,
    required BleAudioCodec codec,
    required bool playResponseAudio,
    String? source,
    AuthSessionSnapshot? session,
    void Function(bool leaving)? onDispatch,
  }) async {
    sent++;
    if (pending case final reply?) return reply.future;
    return result;
  }
}

enum _Press {
  single(1),
  double(2),

  /// Older firmware only. A CV1 powers off instead and sends nothing.
  long(3);

  const _Press(this.state);
  final int state;
}

void main() {
  final device = BtDevice(id: 'PENDANT-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  late Directory directory;
  late CaptureReplayWorld world;
  late RecordingAnalytics analytics;
  late _Pendant pendant;
  late _Asked asked;
  Object? refuseMute;

  setUp(() async {
    refuseMute = null;
    directory = await Directory.systemTemp.createTemp('pendant_button_table_');
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {'uid': 'owner'},
      deviceMuteReader: (_) async => SharedPreferencesUtil().deviceMuted,
      deviceMuteWriter: (_, __) async {
        if (refuseMute != null) throw refuseMute!;
      },
    );
    world.deviceConnection = pendant = _Pendant();
    world.controller.externalActions = asked = _Asked();
    await world.controller.streamDeviceRecording(device: device);
    await world.settle();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });

  tearDown(() async {
    await world.dispose();
    AnalyticsManager.resetForTesting();
    directory.deleteSync(recursive: true);
  });

  /// Pulses the person feels, then what the press did.
  Future<String> press(_Press press, {bool pauseShortcut = false}) async {
    SharedPreferencesUtil().doubleTapAction = pauseShortcut ? 1 : 0;
    final askingBefore = world.controller.hasVoiceCommandSessionForTesting;
    final sentBefore = asked.sent;
    final countBefore = world.controller.deviceOnboardingProvider?.doublePressCount;
    pendant.pulses.clear();
    world.controller.handleButtonEventForTesting(device.id, press.state);
    if (press == _Press.long) world.controller.handleButtonEventForTesting(device.id, 5);
    await world.settle();
    await AnalyticsManager.flushPending(force: true);
    final asking = world.controller.hasVoiceCommandSessionForTesting;
    return [
      'buzz ${pendant.pulses.join('+')}',
      if (asking && !askingBefore) 'listens',
      if (asked.sent > sentBefore) 'sends',
      if (askingBefore && !asking && asked.sent == sentBefore) 'ends',
      for (final tap in analytics.propertiesOf('Omi Double Tap')) '${tap['feature']}',
      if (world.controller.deviceOnboardingProvider?.doublePressCount != countBefore) 'tutorial counts it',
      for (final drop in analytics.propertiesOf('Pendant Voice Question Dropped')) 'dropped:${drop['reason']}',
    ].join(', ');
  }

  Future<void> recording() async {}
  Future<void> paused() => world.controller.pauseCapture(source: CaptureMuteSource.deviceSettings);
  Future<void> inCall() async {
    world.omiCall.value = PhoneCallState.active;
    await world.settle();
  }

  Future<void> asking() async {
    world.controller.handleButtonEventForTesting(device.id, 1);
    pendant.emitAudio();
    await world.settle();
  }

  Future<void> replying() async {
    await asking();
    asked.result = const VoiceQuestionResult.failed(VoiceQuestionFailure.busy);
  }

  Future<void> tutorial(int step) async {
    world.controller.deviceOnboardingProvider = DeviceOnboardingProvider()
      ..startOnboarding()
      ..goToStep(step);
  }

  Future<void> buttonOff() async => SharedPreferencesUtil().omiButtonActionsEnabled = false;

  // Buzz 1 = 100 ms "got it", 2 = 300 ms "listening", 3 = 500 ms "that did not work".
  final table = <String, (Future<void> Function(), Map<_Press, String>)>{
    'recording': (
      recording,
      {
        _Press.single: 'buzz 2, listens',
        _Press.double: 'buzz 1, process_conversation',
        _Press.long: 'buzz 1+3, dropped:empty_frames',
      }
    ),
    'paused': (
      paused,
      {
        _Press.single: 'buzz 3, dropped:empty_frames',
        _Press.double: 'buzz 1, process_conversation',
        _Press.long: 'buzz 3, dropped:empty_frames',
      }
    ),
    'in an Omi call': (
      inCall,
      {
        _Press.single: 'buzz 3, dropped:empty_frames',
        _Press.double: 'buzz 1, process_conversation',
        _Press.long: 'buzz 3, dropped:empty_frames',
      }
    ),
    'asking a question': (
      asking,
      {
        _Press.single: 'buzz 1, sends',
        _Press.double: 'buzz 1, process_conversation',
        _Press.long: 'buzz ',
      }
    ),
    'asking while another reply runs': (replying, {_Press.single: 'buzz 1+3, sends'}),
    'tutorial, ask step': (
      () => tutorial(DeviceOnboardingProvider.askQuestionStep),
      {_Press.single: 'buzz 2, listens', _Press.double: 'buzz 3', _Press.long: 'buzz 3'}
    ),
    'tutorial, ask step, paused': (
      () async {
        await paused();
        await tutorial(DeviceOnboardingProvider.askQuestionStep);
      },
      {_Press.single: 'buzz 3, dropped:empty_frames'}
    ),
    'tutorial, double press step': (
      () async {
        await tutorial(DeviceOnboardingProvider.doublePressStep);
        world.controller.deviceOnboardingProvider!.selectDoubleTapAction(1);
      },
      {_Press.single: 'buzz , dropped:tutorial_consumed', _Press.double: 'buzz , tutorial counts it'}
    ),
    'button actions turned off': (
      buttonOff,
      {_Press.single: 'buzz , dropped:actions_disabled', _Press.double: 'buzz , dropped:actions_disabled'}
    ),
  };

  for (final MapEntry(key: state, value: (arrange, cells)) in table.entries) {
    for (final MapEntry(key: gesture, value: expected) in cells.entries) {
      test('$state: ${gesture.name} press', () async {
        await arrange();
        expect(await press(gesture), expected);
      });
    }
  }

  test('the pause shortcut pauses and resumes', () async {
    expect(await press(_Press.double, pauseShortcut: true), 'buzz 1, mute');
    expect(world.controller.isPaused, isTrue);
    expect(await press(_Press.double, pauseShortcut: true), 'buzz 1, mute, unmute');
    expect(world.controller.isPaused, isFalse);
  });

  test('a pause the pendant refused says so', () async {
    refuseMute = StateError('pendant refused mute');
    expect(await press(_Press.double, pauseShortcut: true), 'buzz 1+3, mute');
    expect(world.controller.isPaused, isFalse);
    refuseMute = null;
    expect(await press(_Press.double, pauseShortcut: true), 'buzz 1, mute, mute');
    expect(world.controller.isPaused, isTrue);
  });

  /// Ends the open question as the 15 s limit does.
  Future<void> autoSubmit() async {
    world.controller.endVoiceCommandSessionForTesting(device.id, autoSubmitted: true);
    await world.settle();
  }

  for (final inTutorial in [false, true]) {
    final where = inTutorial ? 'in the tutorial' : 'outside the tutorial';

    test('a stop tap just after a question sent itself says it is on its way, $where', () async {
      if (inTutorial) await tutorial(DeviceOnboardingProvider.askQuestionStep);
      await asking();
      final reply = asked.pending = Completer<VoiceQuestionResult>();
      await autoSubmit();
      expect(asked.sent, 1);
      expect(await press(_Press.single), startsWith('buzz 1'));
      expect(world.controller.hasVoiceCommandSessionForTesting, isFalse);
      // The question is that tap's now, so its failure is felt.
      reply.complete(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
      await world.settle();
      expect(pendant.pulses, [1, 3]);
    });

    test('a stop tap just after an empty question ended gets no success tick, $where', () async {
      if (inTutorial) await tutorial(DeviceOnboardingProvider.askQuestionStep);
      world.controller.handleButtonEventForTesting(device.id, 1);
      await autoSubmit();
      expect(asked.sent, 0);
      expect(await press(_Press.single), startsWith('buzz 3'));
    });
  }

  test('a tap after the tutorial showed its answer sends nothing, and says so', () async {
    await tutorial(DeviceOnboardingProvider.askQuestionStep);
    await asking();
    await press(_Press.single);
    expect(world.controller.deviceOnboardingProvider!.aiResponse, isNotNull);
    expect(await press(_Press.single), startsWith('buzz 3'));
  });

  test('a late failure of one question is not felt during the next', () async {
    await asking();
    final first = asked.pending = Completer<VoiceQuestionResult>();
    await press(_Press.single);
    asked.pending = null;
    expect(await press(_Press.single), 'buzz 2, listens');
    first.complete(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
    await world.settle();
    expect(pendant.pulses, [2]);
    expect(world.controller.hasVoiceCommandSessionForTesting, isTrue);
  });

  test('a stalled failure pulse does not hold back the next tap', () async {
    refuseMute = StateError('pendant refused mute');
    pendant.stalledFailure = Completer<bool>();
    expect(await press(_Press.double, pauseShortcut: true), 'buzz 1+3, mute');
    refuseMute = null;
    expect(await press(_Press.double, pauseShortcut: true), 'buzz 1, mute, mute');
    expect(world.controller.isPaused, isTrue);
  });

  test('a double tap just after a finished recording gets no accepted tick', () async {
    expect(await press(_Press.double), 'buzz 1, process_conversation');
    expect(await press(_Press.double), 'buzz , process_conversation', reason: 'nothing new was ended');
  });

  test('a refused Finish does not cancel the feedback a question still owes', () async {
    await press(_Press.double);
    await asking();
    final reply = asked.pending = Completer<VoiceQuestionResult>();
    await press(_Press.single);
    await press(_Press.double);
    pendant.pulses.clear();
    reply.complete(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
    await world.settle();
    expect(pendant.pulses, [3]);
  });

  test('a press refused while paused does not cancel the feedback a question still owes', () async {
    await asking();
    final reply = asked.pending = Completer<VoiceQuestionResult>();
    await press(_Press.single);
    await paused();
    expect(await press(_Press.single), startsWith('buzz 3'));
    reply.complete(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
    await world.settle();
    expect(pendant.pulses, [3, 3]);
  });
}
