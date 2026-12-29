import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/developer_mode_provider.dart';
import '../helpers/developer_webhook_auth_fixture.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import '../test_helpers/loopback_http_overrides_scope.dart';

class _TestEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  final loopbackHttp = LoopbackHttpOverridesScope();
  late HttpServer server;
  HttpOverrides? previousOverrides;
  late List<String> requests;
  late Future<void> answer;
  var responseStatus = 200;

  setUpAll(() {
    loopbackHttp.enable();
    Env.init(_TestEnv());
    PlatformManager.initializeForLocalHarness();
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
  });

  tearDownAll(loopbackHttp.restore);

  tearDownAll(() => HttpOverrides.global = previousOverrides);

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    requests = [];
    responseStatus = 200;
    answer = Future<void>.value();
    // Answers like the backend's webhook enable/disable routes: 200 {"status": "ok"}.
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      requests.add('${request.method} ${request.uri.path}');
      await request.drain<void>();
      await answer;
      request.response
        ..statusCode = responseStatus
        ..headers.contentType = ContentType.json
        ..write(jsonEncode({'status': 'ok'}));
      await request.response.close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
  });

  tearDown(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    await server.close(force: true);
  });

  test('a webhook switch the server confirmed stays where it was flipped', () async {
    final provider = DeveloperModeProvider(authService: DeveloperWebhookAuthFixture().service);
    addTearDown(provider.dispose);
    provider.transcriptsToggled = true;
    provider.daySummaryToggled = true;

    await provider.onConversationEventsToggled(true);
    await provider.onTranscriptsToggled(false);
    await provider.onAudioBytesToggled(true);
    await provider.onDaySummaryToggled(false);

    expect(provider.conversationEventsToggled, isTrue);
    expect(provider.transcriptsToggled, isFalse);
    expect(provider.audioBytesToggled, isTrue);
    expect(provider.daySummaryToggled, isFalse);
    expect(requests, [
      'POST /v1/users/developer/webhook/memory_created/enable',
      'POST /v1/users/developer/webhook/realtime_transcript/disable',
      'POST /v1/users/developer/webhook/audio_bytes/enable',
      'POST /v1/users/developer/webhook/day_summary/disable',
    ]);
  });

  test('a webhook switched off after its URL was edited stays off on Save', () async {
    // The URL write needs a signed-in user, so it is recorded in place of the request.
    final provider = DeveloperModeProvider(
        authService: DeveloperWebhookAuthFixture().service,
        saveWebhookUrl: ({required String type, required String url}) async {
          requests.add('save $type');
          return true;
        });
    addTearDown(provider.dispose);
    provider.transcriptsToggled = true;

    provider.webhookOnTranscriptReceived.text = 'https://example.com/transcript';
    await provider.onTranscriptsToggled(false);
    // Save re-applies the backend URL field, so point it at the test server too.
    provider.customBackendUrl.text = 'http://127.0.0.1:${server.port}/';
    expect(await provider.saveSettings(), isTrue);

    // The URL-only save never enables delivery, so no compensating request is needed.
    expect(requests, [
      'POST /v1/users/developer/webhook/realtime_transcript/disable',
      'save realtime_transcript',
    ]);
  });

  test('a second tap while that webhook is still switching is ignored', () async {
    final release = Completer<void>();
    answer = release.future;
    final provider = DeveloperModeProvider(authService: DeveloperWebhookAuthFixture().service);
    addTearDown(provider.dispose);

    final turningOn = provider.onConversationEventsToggled(true);
    final turningOff = provider.onConversationEventsToggled(false);
    expect(provider.conversationEventsToggled, isTrue);
    release.complete();
    await Future.wait([turningOn, turningOff]);

    expect(provider.conversationEventsToggled, isTrue);
    expect(requests, ['POST /v1/users/developer/webhook/memory_created/enable']);
  });
  test('real URL save uses only PUT and cannot re-enable a disabled webhook', () async {
    final provider = DeveloperModeProvider(authService: DeveloperWebhookAuthFixture().service);
    addTearDown(provider.dispose);
    provider.webhookOnTranscriptReceived.text = 'https://example.com/transcript';
    provider.customBackendUrl.text = 'http://127.0.0.1:${server.port}/';
    expect(await provider.saveSettings(), isTrue);
    expect(requests, ['PUT /v1/users/developer/webhook/realtime_transcript']);
  });

  test('an older backend rejecting PUT is a visible save failure, never a POST fallback', () async {
    responseStatus = 405;
    final provider = DeveloperModeProvider(authService: DeveloperWebhookAuthFixture().service);
    addTearDown(provider.dispose);
    provider.webhookOnTranscriptReceived.text = 'https://example.com/transcript';
    provider.customBackendUrl.text = 'http://127.0.0.1:${server.port}/';
    expect(await provider.saveSettings(), isFalse);
    expect(provider.hasUnsavedWebhookChanges, isTrue);
    expect(requests, ['PUT /v1/users/developer/webhook/realtime_transcript']);
  });
}
