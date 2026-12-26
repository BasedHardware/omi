// A pendant question asked while iOS ran the app with no Flutter engine is recorded natively and must
// reach chat once the engine hears the pendant again. Before, the tap was thrown away.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/recording_analytics.dart';

/// A pendant whose button characteristic is live, so capture installs its button listener.
class _ButtonPendant extends ScriptedDeviceConnection {
  final _taps = StreamController<List<int>>.broadcast();

  @override
  Future<StreamSubscription?> getBleButtonListener({required void Function(List<int>) onButtonReceived}) async =>
      _taps.stream.listen(onButtonReceived);
}

class _Asked extends NoopCaptureExternalActions {
  final sent = <({List<List<int>> frames, BleAudioCodec codec, bool spoken})>[];
  VoiceQuestionResult reply = const VoiceQuestionResult.answered('answer');
  Completer<VoiceQuestionResult>? pending;

  @override
  Future<VoiceQuestionResult> sendVoiceMessageStreamToServer(
    List<List<int>> data, {
    required void Function() onFirstChunkRecived,
    required Future<void> Function() onNoSpeech,
    required BleAudioCodec codec,
    required bool playResponseAudio,
    String? source,
  }) async {
    sent.add((frames: data, codec: codec, spoken: playResponseAudio));
    return pending == null ? reply : await pending!.future;
  }
}

void main() {
  final pendant = BtDevice(id: 'PENDANT-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  late Directory directory;
  late Directory pending;
  late CaptureReplayWorld world;
  late _Asked asked;
  late RecordingAnalytics analytics;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('pendant_native_questions_');
    pending = Directory('${directory.path}/support/pendant-voice-pending')..createSync(recursive: true);
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {'uid': 'owner'},
    );
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async => switch (call.method) {
        'getApplicationDocumentsDirectory' => directory.path,
        'getApplicationSupportDirectory' => '${directory.path}/support',
        _ => null,
      },
    );
    asked = _Asked();
    world.controller.externalActions = asked;
    world.deviceConnection = _ButtonPendant();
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

  File save(
    String name, {
    String? owner = 'owner',
    String peripheral = 'PENDANT-1',
    DateTime? createdAt,
    List<List<int>>? frames,
  }) =>
      File('${pending.path}/$name.json')
        ..writeAsStringSync(jsonEncode({
          'version': 1,
          if (owner != null) 'owner_uid': owner,
          'peripheral_uuid': peripheral,
          'created_at_ms': (createdAt ?? world.clock.now()).millisecondsSinceEpoch,
          'frames': [
            for (final frame in frames ??
                const [
                  <int>[1, 2, 3]
                ])
              base64Encode(frame)
          ],
        }));

  Future<List<Object?>> drops() async {
    await AnalyticsManager.flushPending(force: true);
    return [for (final event in analytics.propertiesOf('Pendant Voice Question Dropped')) event['reason']];
  }

  Future<void> connect() async {
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    // The sender reads real files; let that I/O finish.
    await Future<void>.delayed(const Duration(milliseconds: 50));
    await world.settle();
  }

  /// The sender works on real files, so what must happen is waited for, not timed.
  Future<void> until(bool Function() done) async {
    for (var i = 0; i < 500 && !done(); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
      await world.settle();
    }
  }

  test('questions saved by native are sent in order, unspoken, once the pendant button is heard', () async {
    final first = save('1000-a', frames: const [
      [9, 9],
      [8]
    ]);
    final second = save('2000-b', frames: const [
      [7]
    ]);
    await connect();
    await until(() => !second.existsSync());
    expect(asked.sent.map((s) => s.frames), [
      [
        [9, 9],
        [8]
      ],
      [
        [7]
      ],
    ]);
    expect(asked.sent.every((s) => s.codec == BleAudioCodec.opus && !s.spoken), isTrue);
    expect(first.existsSync() || second.existsSync(), isFalse);
    expect(await drops(), isEmpty);
  });

  test('a question with no answer path yet stays for the next connection', () async {
    final question = save('1000-a');
    asked.reply = const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable);
    await connect();
    await until(() => asked.sent.isNotEmpty);
    expect(asked.sent, hasLength(1));
    expect(question.existsSync(), isTrue);

    asked.reply = const VoiceQuestionResult.answered('answer');
    await world.controller.streamButton(pendant.id);
    await until(() => !question.existsSync());
    expect(asked.sent, hasLength(2));
    expect(question.existsSync(), isFalse);
  });

  test('stale or unreadable questions are reported and removed; another pendant keeps its own', () async {
    final stale = save('1000-a', createdAt: world.clock.now().subtract(const Duration(hours: 25)));
    final broken = File('${pending.path}/2000-b.json')..writeAsStringSync('{');
    final other = save('3000-c', peripheral: 'PENDANT-2');
    await connect();
    await until(() => !stale.existsSync() && !broken.existsSync());
    expect(asked.sent, isEmpty);
    expect(stale.existsSync() || broken.existsSync(), isFalse);
    expect(other.existsSync(), isTrue);
    expect(await drops(), ['no_flutter_engine', 'no_flutter_engine']);
  });

  test('a question of another or an unnamed account is neither sent nor removed, however old', () async {
    final yesterday = world.clock.now().subtract(const Duration(hours: 25));
    final kept = [
      save('1000-a', owner: 'someone-else'),
      save('2000-b', owner: null),
      save('3000-c', owner: 'someone-else', createdAt: yesterday),
      save('4000-d', owner: null, createdAt: yesterday),
      save('5000-e', owner: ''),
    ];
    final own = save('6000-f');
    await connect();
    await until(() => !own.existsSync());
    expect(asked.sent, hasLength(1));
    expect(own.existsSync(), isFalse);
    expect(kept.every((file) => file.existsSync()), isTrue);
    expect(await drops(), isEmpty);
  });

  test('a question of an account deleted from this phone is erased, not sent', () async {
    await SharedPreferencesUtil().saveStringList('deletedAccountUids', ['gone', 'owner']);
    final gone = save('1000-a', owner: 'gone');
    final kept = save('2000-b', owner: 'someone-else');
    final own = save('3000-c');
    await connect();
    await until(() => !own.existsSync());
    expect(asked.sent, hasLength(1));
    expect(gone.existsSync() || own.existsSync(), isFalse);
    expect(kept.existsSync(), isTrue);
    expect(await drops(), isEmpty);
  });

  test('an old question stays when the account changes while an earlier one is being answered', () async {
    final answer = Completer<VoiceQuestionResult>();
    asked.pending = answer;
    save('1000-a');
    final old = save('2000-b', createdAt: world.clock.now().subtract(const Duration(hours: 25)));
    await connect();
    await until(() => asked.sent.isNotEmpty);
    expect(asked.sent, hasLength(1));
    SharedPreferencesUtil().uid = 'someone-else';
    answer.complete(const VoiceQuestionResult.answered('answer'));
    await Future<void>.delayed(const Duration(milliseconds: 50));
    await world.settle();
    expect(old.existsSync(), isTrue);
    expect(await drops(), isEmpty);
  });

  test('with nobody signed in every question stays', () async {
    SharedPreferencesUtil().uid = '';
    final kept = [save('1000-a'), save('2000-b', owner: null), save('3000-c', owner: '')];
    await connect();
    expect(asked.sent, isEmpty);
    expect(kept.every((file) => file.existsSync()), isTrue);
  });

  for (final (outcome, reply, stays) in const [
    ('a question that was asked is removed', VoiceQuestionResult.answered('answer'), false),
    ('a question that was not asked stays', VoiceQuestionResult.failed(VoiceQuestionFailure.quota), true),
    ('a question whose answer was cut off stays', VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable), true),
    ('a question an agent took is removed', VoiceQuestionResult.failed(VoiceQuestionFailure.accountChanged), false),
  ]) {
    test('$outcome when the account changes before the reply ends', () async {
      final answer = Completer<VoiceQuestionResult>();
      asked.pending = answer;
      final question = save('1000-a');
      await connect();
      await until(() => asked.sent.isNotEmpty);
      expect(asked.sent, hasLength(1));
      SharedPreferencesUtil().uid = 'someone-else';
      answer.complete(reply);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      await world.settle();
      if (!stays) {
        await until(() => !question.existsSync());
        expect(question.existsSync(), isFalse);
        return;
      }
      // Its owner's next connection asks it again, so it was kept.
      asked.pending = null;
      asked.reply = const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable);
      SharedPreferencesUtil().uid = 'owner';
      for (var i = 0; i < 100 && asked.sent.length < 2; i++) {
        await world.controller.streamButton(pendant.id);
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
      expect(asked.sent, hasLength(2));
      expect(question.existsSync(), isTrue);
    });
  }

  test('a question is not sent when the account changes while the pendant is being asked for its codec', () async {
    final question = save('1000-a');
    await connect();
    await until(() => !question.existsSync());
    expect(asked.sent, hasLength(1));
    expect(question.existsSync(), isFalse);

    final next = save('2000-b');
    final codec = Completer<BleAudioCodec?>();
    world.audioCodecRead = (_) => codec.future;
    await world.controller.streamButton(pendant.id);
    await Future<void>.delayed(const Duration(milliseconds: 50));
    SharedPreferencesUtil().uid = 'someone-else';
    codec.complete(BleAudioCodec.opus);
    await Future<void>.delayed(const Duration(milliseconds: 50));
    await world.settle();
    expect(asked.sent, hasLength(1));
    expect(next.existsSync(), isTrue);
  });
}
