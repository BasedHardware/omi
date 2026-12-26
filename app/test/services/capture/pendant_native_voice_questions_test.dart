// A pendant question asked while iOS ran the app with no Flutter engine is recorded natively and must
// reach chat once the engine hears the pendant again. Before, the tap was thrown away.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/streaming_error.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/services/auth/auth_token_result.dart';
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
  final sessions = <String?>[];
  VoiceQuestionResult reply = const VoiceQuestionResult.answered('answer');
  Completer<VoiceQuestionResult>? pending;

  Future<VoiceQuestionResult> Function(void Function(bool)? dispatch)? upload;
  void Function(bool leaving)? dispatch;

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
    sent.add((frames: data, codec: codec, spoken: playResponseAudio));
    sessions.add(session?.ownerUid);
    dispatch = onDispatch;
    if (upload != null) return upload!(onDispatch);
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

  List<String> left() => [for (final file in pending.listSync()) file.uri.pathSegments.last]..sort();

  /// Real file work has no fixed length on a busy machine. Waits until [done], at most ten seconds. Without
  /// [done] nothing is expected to change, so the wait is short.
  Future<void> fileWork([bool Function()? done]) async {
    await Future<void>.delayed(const Duration(milliseconds: 50));
    final waited = Stopwatch()..start();
    while (done != null && !done() && waited.elapsed < const Duration(seconds: 10)) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    await world.settle();
  }

  Future<void> connect([bool Function()? done]) async {
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
    // The sender reads real files; let that I/O finish.
    await fileWork(done);
  }

  test('questions saved by native are sent in order, unspoken, once the pendant button is heard', () async {
    final first = save('1000-a', frames: const [
      [9, 9],
      [8]
    ]);
    final second = save('2000-b', frames: const [
      [7]
    ]);
    await connect(() => left().isEmpty);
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
    asked.reply = const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable, notSent: true);
    await connect(() => asked.sent.length == 1 && question.existsSync());
    expect(asked.sent, hasLength(1));
    expect(question.existsSync(), isTrue);

    asked.reply = const VoiceQuestionResult.answered('answer');
    await world.controller.streamButton(pendant.id);
    await fileWork(() => asked.sent.length == 2 && left().isEmpty);
    expect(asked.sent, hasLength(2));
    expect(question.existsSync(), isFalse);
  });

  test('stale or unreadable questions are reported and removed; another pendant keeps its own', () async {
    final stale = save('1000-a', createdAt: world.clock.now().subtract(const Duration(hours: 25)));
    final broken = File('${pending.path}/2000-b.json')..writeAsStringSync('{');
    final other = save('3000-c', peripheral: 'PENDANT-2');
    await connect(() => !stale.existsSync() && !broken.existsSync());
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
    await connect(() => !own.existsSync());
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
    await connect(() => !gone.existsSync() && !own.existsSync());
    expect(asked.sent, hasLength(1));
    expect(gone.existsSync() || own.existsSync(), isFalse);
    expect(kept.existsSync(), isTrue);
    expect(await drops(), isEmpty);
  });

  test('a question of a deleted account that came back stays while the server has not answered', () async {
    await SharedPreferencesUtil().saveStringList('deletedAccountUids', ['came-back']);
    await SharedPreferencesUtil().saveStringList('returnedAccountUids', ['came-back']);
    final kept = save('1000-a', owner: 'came-back');
    final own = save('2000-b'); // Its turn comes after the kept one.
    await connect(() => !own.existsSync());
    expect(asked.sent, hasLength(1));
    expect(own.existsSync(), isFalse);
    expect(kept.existsSync(), isTrue);
  });

  test('an old question stays when the account changes while an earlier one is being answered', () async {
    final answer = Completer<VoiceQuestionResult>();
    asked.pending = answer;
    save('1000-a');
    final old = save('2000-b', createdAt: world.clock.now().subtract(const Duration(hours: 25)));
    await connect(() => asked.sent.length == 1);
    expect(asked.sent, hasLength(1));
    SharedPreferencesUtil().uid = 'someone-else';
    answer.complete(const VoiceQuestionResult.answered('answer'));
    await fileWork(() => !left().contains('1000-a.json'));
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
  ]) {
    test('$outcome when the account changes before the reply ends', () async {
      final answer = Completer<VoiceQuestionResult>();
      asked.pending = answer;
      final question = save('1000-a');
      await connect(() => asked.sent.length == 1);
      expect(asked.sent, hasLength(1));
      SharedPreferencesUtil().uid = 'someone-else';
      answer.complete(reply);
      await fileWork(() => question.existsSync() == stays);
      expect(question.existsSync(), stays);
    });
  }

  test('a question is not sent when the account changes while the pendant is being asked for its codec', () async {
    final question = save('1000-a');
    await connect(() => !question.existsSync());
    expect(asked.sent, hasLength(1));
    expect(question.existsSync(), isFalse);

    final next = save('2000-b');
    final codec = Completer<BleAudioCodec?>();
    var reading = false;
    world.audioCodecRead = (_) {
      reading = true;
      return codec.future;
    };
    await world.controller.streamButton(pendant.id);
    await fileWork(() => reading);
    SharedPreferencesUtil().uid = 'someone-else';
    codec.complete(BleAudioCodec.opus);
    await fileWork();
    expect(asked.sent, hasLength(1));
    expect(next.existsSync(), isTrue);
  });

  Future<void> reconnect([bool Function()? done]) async {
    await world.controller.streamButton(pendant.id);
    await fileWork(done);
  }

  test('each account gets its own question sent, once, when it signs in', () async {
    save('1000-a');
    save('2000-b', owner: 'someone-else');
    SharedPreferencesUtil().uid = 'someone-else';
    await connect(() => left().length == 1 && asked.sessions.isNotEmpty);
    expect(asked.sessions, ['someone-else']);
    expect(left(), ['1000-a.json']);
    SharedPreferencesUtil().uid = 'owner';
    await reconnect(() => left().isEmpty);
    await reconnect();
    expect(asked.sessions, ['someone-else', 'owner']);
    expect(left(), isEmpty);
  });

  test('nothing is sent while the saved account is no longer signed in', () async {
    save('1000-a');
    world.signedIn = false;
    await connect();
    expect(asked.sent, isEmpty);
    expect(left(), ['1000-a.json']);
  });

  for (final disconnect in [false, true]) {
    test('retries on the next connection after a ${disconnect ? 'mid-upload disconnect' : 'server error'}', () async {
      final question = save('1000-a');
      final audio = File('${directory.path}/question.wav')..writeAsBytesSync([1, 2, 3]);
      ChatStreamException? failure;
      asked.upload = (dispatch) async {
        try {
          await makeMultipartStreamingApiCall(
            url: 'http://127.0.0.1:9/v2/messages',
            files: [audio],
            onDispatch: dispatch,
            seams: ApiStreamingSeams(
              headers: (_) async => {},
              transport: (request) async {
                final body = request.finalize();
                if (disconnect) {
                  await body.first;
                  throw const SocketException('Connection reset by peer');
                }
                await body.drain<void>();
                return http.StreamedResponse(const Stream.empty(), 500);
              },
            ),
          ).drain<void>();
          fail('the first upload should fail');
        } on ChatStreamException catch (error) {
          failure = error;
          return VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable, notSent: error.notSent);
        }
      };
      await connect(() => failure != null);
      expect(failure?.kind, disconnect ? ChatStreamFailureClass.offline : ChatStreamFailureClass.server);
      expect(failure?.notSent, isFalse);
      expect(left(), hasLength(1));
      asked.upload = null;
      await reconnect(() => left().isEmpty);
      expect(asked.sessions, ['owner', 'owner']);
      expect(asked.sent.last.frames, asked.sent.first.frames);
      expect(question.existsSync(), isFalse);
      expect(left(), isEmpty);
    });
  }

  test('the next connection never retries a saved question for a different account', () async {
    final question = save('1000-a');
    asked.reply = const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable);
    await connect(() => asked.sent.isNotEmpty);
    SharedPreferencesUtil().uid = 'someone-else';
    asked.reply = const VoiceQuestionResult.answered('answer');
    final other = save('2000-b', owner: 'someone-else', frames: const [
      [7]
    ]);
    await reconnect(() => !other.existsSync());
    expect(asked.sessions, ['owner', 'someone-else']);
    expect(asked.sent.last.frames, [
      [7]
    ]);
    expect(question.existsSync(), isTrue);
    SharedPreferencesUtil().uid = 'owner';
    await reconnect(() => left().isEmpty);
    expect(asked.sessions, ['owner', 'someone-else', 'owner']);
    expect(asked.sent.last.frames, asked.sent.first.frames);
  });

  test('a retry expires 24 hours after the original question', () async {
    save('1000-a', createdAt: world.clock.now().subtract(const Duration(hours: 23)));
    asked.reply = const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable);
    await connect(() => asked.sent.isNotEmpty);
    world.clock.advanceTo(world.clock.now().add(const Duration(hours: 2)));
    await reconnect(() => left().isEmpty);
    expect(asked.sent, hasLength(1));
    expect(left(), isEmpty);
  });

  test('a pending upload stops if the account changes before the body leaves', () async {
    final reply = asked.pending = Completer<VoiceQuestionResult>();
    final question = save('1000-a');
    await connect(() => asked.sent.isNotEmpty);
    SharedPreferencesUtil().uid = 'someone-else';
    expect(() => asked.dispatch!(true), throwsStateError);
    reply.complete(const VoiceQuestionResult.failed(VoiceQuestionFailure.unavailable));
    await fileWork();
    expect(question.existsSync(), isTrue);
  });

  group('a question asked with the app open', () {
    Future<void> talk() async {
      (world.deviceConnection! as _ButtonPendant).emitAudio(value: 1);
      await world.settle();
    }

    void press() => world.controller.handleButtonEventForTesting(pendant.id, 1);

    test('belongs to the account signed in at the first press', () async {
      await connect();
      press();
      await talk();
      press();
      await world.settle();
      expect(asked.sessions, ['owner']);
    });

    for (final change in ['switch', 'sign-in']) {
      test('is not sent after a $change before the second press', () async {
        await connect();
        if (change == 'sign-in') world.signedIn = false;
        press();
        await talk();
        if (change == 'switch') SharedPreferencesUtil().uid = 'someone-else';
        if (change == 'sign-in') world.signedIn = true;
        press();
        await world.settle();
        expect(asked.sent, isEmpty);
        expect(await drops(), ['cancelled']);
      });
    }
  });
}
