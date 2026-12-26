import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/experiments.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/experiments_wire.g.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/server_experiments.dart';

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.omi.me/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  setUpAll(() => Env.init(_Env()));
  const key = 'test-card';
  const arms = {'control', 'test'};
  final experiments = ServerExperiments.instance;

  late AuthSessionSnapshot? session;
  late DateTime now;
  late List<List<String>> asked;
  late Future<ApiResult<List<GeneratedExperimentAssignment>>> Function() answer;
  late StreamController<int> sessionChanges;

  ApiResult<List<GeneratedExperimentAssignment>> served(String arm, {String? payload}) =>
      ApiSuccess([GeneratedExperimentAssignment(arm: arm, key: key, payloadJson: payload)]);

  void configure({List<String> keys = const [key]}) => experiments.debugConfigure(
        keys: keys,
        session: () => session,
        fetch: (keys) {
          asked.add(keys);
          return answer();
        },
        sessionChanges: () => sessionChanges.stream,
        now: () => now,
      );

  String arm() => experiments.arm(key, fallback: 'control', known: arms);

  setUp(() {
    SharedPreferences.setMockInitialValues({});
    session = const AuthSessionSnapshot(ownerUid: 'a', generation: 1);
    now = DateTime(2026, 12, 21, 9);
    asked = [];
    answer = () async => served('test', payload: '{"title":"Hello","limit":3}');
    sessionChanges = StreamController<int>.broadcast();
    configure();
  });

  tearDown(() => sessionChanges.close());

  test('the default applies until the server answers, then its arm and payload', () async {
    expect(arm(), 'control');
    expect(experiments.value(key, 'title', fallback: 'Built in'), 'Built in');
    await pumpEventQueue();
    expect(asked, [
      [key]
    ]);
    expect(arm(), 'test');
    expect(experiments.value(key, 'title', fallback: 'Built in'), 'Hello');
    expect(experiments.value(key, 'limit', fallback: 1), 3);
  });

  test('an arm or a value this build does not know keeps the default', () async {
    answer = () async => served('holdout', payload: '{"limit":"three"}');
    arm();
    await pumpEventQueue();
    expect(arm(), 'control');
    expect(experiments.value(key, 'limit', fallback: 1), 1);
    expect(experiments.value(key, 'missing', fallback: 'Built in'), 'Built in');
  });

  test('an account outside the experiment keeps the default', () async {
    answer = () async => const ApiSuccess([]);
    arm();
    await pumpEventQueue();
    expect(arm(), 'control');
  });

  test('asks at most once per refresh window and again after it', () async {
    arm();
    await pumpEventQueue();
    arm();
    experiments.refreshIfDue();
    await pumpEventQueue();
    expect(asked, hasLength(1));
    now = now.add(ServerExperiments.refreshEvery);
    answer = () async => served('control');
    arm();
    await pumpEventQueue();
    expect(asked, hasLength(2));
    expect(arm(), 'control');
  });

  test('a build that shows no experiment never asks', () async {
    configure(keys: const []);
    expect(arm(), 'control');
    experiments.refreshIfDue();
    await pumpEventQueue();
    expect(asked, isEmpty);
  });

  test('signed out never asks and uses the default', () async {
    session = null;
    expect(arm(), 'control');
    await pumpEventQueue();
    expect(asked, isEmpty);
  });

  test('a cold start shows the arm kept from the last answer, also when the request fails', () async {
    arm();
    await pumpEventQueue();
    configure();
    final pending = Completer<ApiResult<List<GeneratedExperimentAssignment>>>();
    answer = () => pending.future;
    expect(arm(), 'control');
    await pumpEventQueue();
    expect(arm(), 'test');
    expect(experiments.value(key, 'title', fallback: 'Built in'), 'Hello');
    pending.completeError(StateError('offline'));
    await pumpEventQueue();
    expect(arm(), 'test');
  });

  test('another account never reads the kept arm', () async {
    arm();
    await pumpEventQueue();
    configure();
    session = const AuthSessionSnapshot(ownerUid: 'b', generation: 2);
    answer = () async => const ApiSuccess([]);
    arm();
    await pumpEventQueue();
    expect(arm(), 'control');
  });

  test('a session change drops the arm and an answer still in flight', () async {
    final pending = Completer<ApiResult<List<GeneratedExperimentAssignment>>>();
    answer = () => pending.future;
    arm();
    await pumpEventQueue();
    session = const AuthSessionSnapshot(ownerUid: 'b', generation: 2);
    answer = () async => const ApiSuccess([]);
    sessionChanges.add(2);
    await pumpEventQueue();
    pending.complete(served('test'));
    await pumpEventQueue();
    expect(experiments.listenable.value, isEmpty);
    expect(asked, hasLength(2), reason: 'the new session asks for its own arms at sign-in');
  });

  test('the request posts the keys and reads the assignments', () async {
    late ApiRequest sent;
    final result = await ExperimentsApi(
      send: (request) async {
        sent = request;
        return http.Response('{"assignments":[{"key":"$key","arm":"test","payload_json":"{}"}]}', 200);
      },
    ).getAssignments(const [key]);
    expect(sent.method, 'POST');
    expect(sent.url, endsWith('v1/experiments/assignments'));
    expect(jsonDecode(sent.body), {
      'keys': [key]
    });
    expect((result as ApiSuccess<List<GeneratedExperimentAssignment>>).data.single.arm, 'test');
  });
}
