import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/folders.dart';
import 'package:omi/backend/http/api/goals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _Env implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// These routes take no idempotency key, so a 5xx after the server saved must not send them twice.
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

  test('a new goal is sent once', () async {
    expect(await createGoal(title: 'Run', goalType: 'boolean', targetValue: 1), isNull);
    expect(requests, ['POST /v1/goals']);
  });

  test('a new folder is sent once', () async {
    expect(await createFolderApi(name: 'Work'), isNull);
    expect(requests, ['POST /v1/folders']);
  });
}
