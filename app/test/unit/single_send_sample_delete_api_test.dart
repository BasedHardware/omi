import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _Env implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// The route names a sample by position, so a 5xx after the server deleted must not send it twice.
void main() {
  late HttpServer server;
  HttpOverrides? previousOverrides;
  final requests = <String>[];

  setUpAll(() {
    Env.init(_Env());
    PlatformManager.initializeForLocalHarness();
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
  });
  tearDownAll(() => HttpOverrides.global = previousOverrides);

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    requests.clear();
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      requests.add('${request.method} ${request.uri.path}');
      await request.drain<void>();
      request.response.statusCode = 503;
      await request.response.close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
  });
  tearDown(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    await server.close(force: true);
  });

  test('a voice sample delete is sent once', () async {
    expect(await deletePersonSpeechSample('p1', 2), isFalse);
    expect(requests, ['DELETE /v1/users/people/p1/speech-samples/2']);
  });
}
