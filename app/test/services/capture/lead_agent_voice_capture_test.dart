// A pendant question through the real capture controller: when it ends, and what it tells the server.
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/lead_agent_voice_capture.dart';
import 'package:omi/utils/app_channel.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

class _Pendant extends ScriptedDeviceConnection {
  final pulses = <int>[];
  int? failingLevel;

  @override
  Future<bool> performPlayToSpeakerHaptic(int level) async {
    pulses.add(level);
    if (level == failingLevel) throw StateError('Bluetooth write failed');
    return true;
  }
}

class _Asked extends NoopCaptureExternalActions {
  final sources = <String?>[];
  void Function()? firstChunk;
  VoiceQuestionResult result = const VoiceQuestionResult.routed();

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
    sources.add(source);
    firstChunk = onFirstChunkRecived;
    if (result.failure == VoiceQuestionFailure.noSpeech) await onNoSpeech();
    return result;
  }
}

void main() {
  final device = BtDevice(id: 'PENDANT-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  const loud = 1, silent = 0;
  late Directory directory;
  late CaptureReplayWorld world;
  late _Pendant pendant;
  late _Asked asked;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('lead_agent_voice_');
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {'uid': 'owner'},
    );
    world.deviceConnection = pendant = _Pendant();
    world.controller.externalActions = asked = _Asked();
  });

  tearDown(() async {
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  Future<void> connect({AppChannel channel = AppChannel.beta, bool lead = true}) async {
    world.controller.leadAgentVoice = LeadAgentVoiceCapture(
      leadAgentActive: () => lead,
      channel: () => channel,
      // Each packet stands for 100 ms, loud or silent by its first byte.
      decode: (frame, _) => Int16List(1600)..fillRange(0, 1600, frame.first == loud ? 3000 : 0),
    );
    await world.controller.streamDeviceRecording(device: device);
    await world.settle();
  }

  Future<void> talk(int value, Duration length) async {
    for (var i = 0; i < length.inMilliseconds ~/ 100; i++) {
      pendant.emitAudio(value: value);
    }
    await world.settle();
  }

  bool asking() => world.controller.hasVoiceCommandSessionForTesting;
  void tap() => world.controller.handleButtonEventForTesting(device.id, 1);

  /// Start, stop, then two ticks far enough apart for the motor to rest.
  Future<void> expectSentToAgentTicks() async {
    expect(pendant.pulses, [2, 1, 1]);
    await world.elapse(const Duration(milliseconds: 199));
    expect(pendant.pulses, [2, 1, 1]);
    await world.elapse(const Duration(milliseconds: 1));
    expect(pendant.pulses, [2, 1, 1, 1]);
  }

  test('with a Lead Agent, a question ends by itself 2.5 s after the person stops', () async {
    await connect();
    tap();
    await talk(silent, const Duration(seconds: 5));
    expect(asking(), isTrue, reason: 'thinking first is fine');
    await talk(loud, const Duration(seconds: 2));
    await talk(silent, const Duration(seconds: 2));
    expect(asking(), isTrue, reason: 'a 2 s pause is fine');
    await talk(silent, const Duration(seconds: 1));
    expect(asking(), isFalse);
    expect(asked.sources, ['pendant']);
    await expectSentToAgentTicks();
  });

  test('the start buzz in the microphone is not speech, so thinking after it is fine', () async {
    await connect();
    tap();
    await talk(silent, const Duration(milliseconds: 100));
    await talk(loud, const Duration(milliseconds: 300));
    await talk(silent, const Duration(seconds: 5));
    expect(asking(), isTrue);
    await talk(loud, const Duration(seconds: 1));
    await talk(silent, const Duration(seconds: 3));
    expect(asking(), isFalse);
  });

  test('an Omi answer after a silence stop keeps its one long buzz', () async {
    asked.result = const VoiceQuestionResult.answered('Done');
    await connect();
    tap();
    await talk(loud, const Duration(seconds: 1));
    await talk(silent, const Duration(seconds: 3));
    asked.firstChunk!();
    await world.elapse(const Duration(seconds: 1));
    expect(pendant.pulses, [2, 1, 2]);
  });

  test('a question nobody could hear ends in one heavy buzz', () async {
    asked.result = const VoiceQuestionResult.failed(VoiceQuestionFailure.noSpeech);
    await connect();
    tap();
    await talk(silent, const Duration(seconds: 1));
    tap();
    await world.elapse(const Duration(seconds: 1));
    expect(pendant.pulses, [2, 1, 3]);
  });

  test('a failed no-speech buzz is contained', () async {
    asked.result = const VoiceQuestionResult.failed(VoiceQuestionFailure.noSpeech);
    await connect();
    pendant.failingLevel = 3;
    tap();
    await talk(silent, const Duration(seconds: 1));
    tap();
    await world.elapse(const Duration(seconds: 1));
    expect(pendant.pulses, [2, 1, 3]);
  });

  test('a second tap still ends it at once, with the same confirmation', () async {
    await connect();
    tap();
    await talk(loud, const Duration(seconds: 1));
    tap();
    await world.settle();
    expect(asking(), isFalse);
    expect(asked.sources, ['pendant']);
    await expectSentToAgentTicks();
  });

  test('with a Lead Agent a question may run 60 s', () async {
    await connect();
    tap();
    await talk(loud, const Duration(seconds: 1));
    await world.elapse(const Duration(seconds: 59));
    expect(asking(), isTrue);
    await world.elapse(const Duration(seconds: 1));
    expect(asking(), isFalse);
    expect(asked.sources, ['pendant']);
  });

  for (final (name, channel, lead, source) in [
    ('TestFlight without a Lead Agent', AppChannel.beta, false, 'pendant'),
    ('the App Store build', AppChannel.store, true, null),
  ]) {
    test('$name keeps 15 s and never stops on silence', () async {
      asked.result = const VoiceQuestionResult.answered('Done');
      await connect(channel: channel, lead: lead);
      tap();
      await talk(loud, const Duration(seconds: 1));
      await talk(silent, const Duration(seconds: 5));
      expect(asking(), isTrue);
      await world.elapse(const Duration(seconds: 14));
      expect(asking(), isTrue);
      await world.elapse(const Duration(seconds: 1));
      expect(asking(), isFalse);
      expect(asked.sources, [source]);
      expect(pendant.pulses, [2]);
    });
  }

  group('LeadAgentVoiceCapture', () {
    LeadAgentVoiceCapture capture({VoiceFrameDecoder? decode}) =>
        LeadAgentVoiceCapture(leadAgentActive: () => true, channel: () => AppChannel.beta, decode: decode);

    test('a tutorial question keeps 15 s; a held button gets 60 s but ends on release', () {
      Int16List noise(Uint8List frame, BleAudioCodec _) => Int16List(16000)..fillRange(0, 16000, frame.first * 3000);
      final voice = capture(decode: noise);
      bool endsOnSilence() {
        voice.questionEnded([loud], BleAudioCodec.opus);
        return [
          for (var i = 0; i < 5; i++) voice.questionEnded([silent], BleAudioCodec.opus)
        ].contains(true);
      }

      expect(voice.begin(tutorial: true, held: false), const Duration(seconds: 15));
      expect(endsOnSilence(), isFalse);
      expect(voice.begin(tutorial: false, held: true), const Duration(seconds: 60));
      expect(endsOnSilence(), isFalse);
      expect(voice.begin(tutorial: false, held: false), const Duration(seconds: 60));
      expect(endsOnSilence(), isTrue);
    });

    test('reads PCM frames, and ignores codecs and frames it cannot read', () {
      Uint8List pcm(int value) => Int16List.fromList(List.filled(1600, value)).buffer.asUint8List();
      final voice = capture()..begin(tutorial: false, held: false);
      bool feed(Uint8List frame, BleAudioCodec codec, int times) =>
          [for (var i = 0; i < times; i++) voice.questionEnded(frame, codec)].contains(true);
      expect(feed(pcm(3000), BleAudioCodec.pcm16, 10), isFalse);
      expect(feed(pcm(0), BleAudioCodec.mulaw8, 100), isFalse);
      expect(feed(pcm(0), BleAudioCodec.pcm16, 30), isTrue);

      final broken = capture(decode: (_, __) => throw StateError('bad frame'))..begin(tutorial: false, held: false);
      expect(broken.questionEnded([1], BleAudioCodec.opus), isFalse);
    });
  });
}
