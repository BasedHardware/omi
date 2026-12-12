import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/developer_mode_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/developer_webhook_auth_fixture.dart';

class _TestEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://api.omi.me/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late DeveloperWebhookAuthFixture auth;
  late List<ApiRequest> sent;
  late Future<http.Response> Function(ApiRequest) respond;
  late Future<void> Function() buildHeaders;

  DeveloperModeProvider provider() => DeveloperModeProvider(
        execution: ApiExecutionSeams(
          auth: auth.service,
          headers: (_) async {
            await buildHeaders();
            return {'Authorization': 'Bearer fixture-${auth.uid}'};
          },
          transport: (request) async {
            sent.add(request);
            return respond(request);
          },
        ),
      );

  setUpAll(() {
    Env.init(_TestEnv());
    PlatformManager.initializeForLocalHarness();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    auth = DeveloperWebhookAuthFixture();
    sent = [];
    buildHeaders = () async {};
    respond = (_) async => http.Response('{"status":"ok"}', 200);
  });

  test('account switch while initial headers wait prevents the first PUT', () async {
    final started = Completer<void>();
    final release = Completer<void>();
    buildHeaders = () {
      started.complete();
      return release.future;
    };
    final settings = provider();
    addTearDown(settings.dispose);
    settings.webhookOnTranscriptReceived.text = 'https://example.com/account-a';
    final save = settings.saveSettings();
    await started.future;
    auth.switchTo('account-b');
    release.complete();

    expect(await save, isFalse);
    expect(sent, isEmpty);
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, isEmpty);
    expect(settings.savingSettingsLoading, isFalse);
  });

  test('account switch during 401 refresh prevents replay with the new account', () async {
    final started = Completer<void>();
    final release = Completer<RefreshedAuthToken?>();
    auth.refresh = () {
      started.complete();
      return release.future;
    };
    respond = (_) async => http.Response('{}', 401);
    final settings = provider();
    addTearDown(settings.dispose);
    settings.webhookOnTranscriptReceived.text = 'https://example.com/account-a';
    final save = settings.saveSettings();
    await started.future;
    auth.switchTo('account-b');
    SharedPreferencesUtil().webhookOnTranscriptReceived = 'https://example.com/account-b';
    release.complete(RefreshedAuthToken(
      token: 'fixture-old-account-token',
      expirationTime: DateTime.now().add(const Duration(hours: 1)),
    ));

    expect(await save, isFalse);
    expect(auth.refreshCalls, 1);
    expect(sent, hasLength(1));
    expect(sent.single.method, 'PUT');
    expect(sent.single.headers['Authorization'], 'Bearer fixture-account-a');
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/account-b');
    expect(settings.hasUnsavedWebhookChanges, isTrue);
    expect(settings.savingSettingsLoading, isFalse);
  });

  for (final status in [401, 403]) {
    test('late $status after account switch cannot refresh, replay or expire the new account', () async {
      final started = Completer<void>();
      final release = Completer<http.Response>();
      respond = (_) {
        started.complete();
        return release.future;
      };
      final settings = provider();
      addTearDown(settings.dispose);
      settings.webhookOnTranscriptReceived.text = 'https://example.com/account-a';
      final save = settings.saveSettings();
      await started.future;
      auth.switchTo('account-b');
      final newSession = auth.service.captureSessionSnapshot()!;
      release.complete(http.Response(
        '{"detail":{"code":"account_deletion_in_progress","status":"wipe_pending"}}',
        status,
      ));

      expect(await save, isFalse);
      expect(auth.refreshCalls, 0);
      expect(sent, hasLength(1));
      expect(sent.single.method, 'PUT');
      expect(sent.single.headers['Authorization'], 'Bearer fixture-account-a');
      expect(auth.uid, 'account-b');
      expect(auth.service.isSessionSnapshotCurrent(newSession), isTrue);
      expect(SharedPreferencesUtil().webhookOnTranscriptReceived, isEmpty);
      expect(settings.savingSettingsLoading, isFalse);
    });
  }

  testWidgets('late 200 cannot update the next account cache, baseline, busy state or toast', (tester) async {
    await tester.pumpWidget(MaterialApp(
      navigatorKey: globalNavigatorKey,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: const Scaffold(),
    ));
    final started = Completer<void>();
    final oldResponse = Completer<http.Response>();
    respond = (_) {
      started.complete();
      return oldResponse.future;
    };
    final oldSettings = provider();
    addTearDown(oldSettings.dispose);
    oldSettings.webhookOnTranscriptReceived.text = 'https://example.com/account-a';
    final oldSave = oldSettings.saveSettings();
    await started.future;
    auth.switchTo('account-b');
    SharedPreferencesUtil().webhookOnTranscriptReceived = 'https://example.com/account-b';
    final newResponse = Completer<http.Response>();
    final newStarted = Completer<void>();
    respond = (_) {
      newStarted.complete();
      return newResponse.future;
    };
    final newSettings = provider();
    addTearDown(newSettings.dispose);
    newSettings.webhookOnTranscriptReceived.text = 'https://example.com/new-account-b';
    final newSave = newSettings.saveSettings();
    await newStarted.future;
    oldResponse.complete(http.Response('{"status":"ok"}', 200));

    expect(await oldSave, isFalse);
    expect(newSettings.savingSettingsLoading, isTrue);
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/account-b');
    oldSettings.discardWebhookChanges();
    expect(oldSettings.webhookOnTranscriptReceived.text, isEmpty);
    expect(await oldSettings.saveSettings(), isFalse);
    await tester.pump();
    expect(find.text('Settings saved!'), findsNothing);
    expect(find.text('Failed to save. Please check your connection.'), findsNothing);

    newResponse.complete(http.Response('{"status":"ok"}', 200));
    expect(await newSave, isTrue);
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/new-account-b');
    expect(newSettings.savingSettingsLoading, isFalse);
    expect(sent, hasLength(2));
  });

  test('same UID re-login invalidates the old page and its pending success', () async {
    final started = Completer<void>();
    final release = Completer<http.Response>();
    respond = (_) {
      started.complete();
      return release.future;
    };
    final settings = provider();
    addTearDown(settings.dispose);
    settings.webhookDaySummary.text = 'https://example.com/before-signout';
    final save = settings.saveSettings();
    await started.future;
    auth.switchTo(null);
    auth.switchTo('account-a');
    release.complete(http.Response('{"status":"ok"}', 200));

    expect(await save, isFalse);
    expect(SharedPreferencesUtil().webhookDaySummary, isEmpty);
    expect(await settings.saveSettings(), isFalse);
    expect(sent, hasLength(1));
  });

  test('same-account 401 replay acknowledges only submitted edits and allows the next save', () async {
    final started = Completer<void>();
    final release = Completer<http.Response>();
    respond = (_) async {
      if (sent.length == 1) return http.Response('{}', 401);
      if (sent.length == 2) {
        started.complete();
        return release.future;
      }
      return http.Response('{"status":"ok"}', 200);
    };
    final settings = provider();
    addTearDown(settings.dispose);
    settings.webhookOnTranscriptReceived.text = 'https://example.com/submitted';
    final save = settings.saveSettings();
    await started.future;
    expect(await settings.saveSettings(), isFalse);
    settings.webhookOnTranscriptReceived.text = 'https://example.com/newer';
    release.complete(http.Response('{"status":"ok"}', 200));

    expect(await save, isTrue);
    expect(auth.refreshCalls, 1);
    expect(sent, hasLength(2));
    expect(sent.map((request) => request.method), everyElement('PUT'));
    expect(sent.map((request) => jsonDecode(request.body)['url']), everyElement('https://example.com/submitted'));
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/submitted');
    expect(settings.webhookOnTranscriptReceived.text, 'https://example.com/newer');
    expect(settings.hasUnsavedWebhookChanges, isTrue);
    expect(settings.savingSettingsLoading, isFalse);
    expect(await settings.saveSettings(), isTrue);
    expect(sent, hasLength(3));
    expect(jsonDecode(sent.last.body)['url'], 'https://example.com/newer');
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/newer');
    expect(settings.hasUnsavedWebhookChanges, isFalse);
  });

  test('same-account failed save stays dirty and succeeds on manual retry', () async {
    respond = (_) async => http.Response('{}', sent.length == 1 ? 503 : 200);
    final settings = provider();
    addTearDown(settings.dispose);
    settings.webhookDaySummary.text = 'https://example.com/day';

    expect(await settings.saveSettings(), isFalse);
    expect(settings.hasUnsavedWebhookChanges, isTrue);
    expect(settings.savingSettingsLoading, isFalse);
    expect(SharedPreferencesUtil().webhookDaySummary, isEmpty);
    expect(await settings.saveSettings(), isTrue);
    expect(settings.hasUnsavedWebhookChanges, isFalse);
    expect(SharedPreferencesUtil().webhookDaySummary, 'https://example.com/day');
  });

  test('same-account load, switch and URL save retain their separate meanings', () async {
    respond = (request) async {
      if (request.url.endsWith('/status')) {
        return http.Response(
            jsonEncode({
              'memory_created': false,
              'realtime_transcript': false,
              'audio_bytes': false,
              'day_summary': false,
            }),
            200);
      }
      if (request.method == 'GET') {
        return http.Response(
            jsonEncode({
              'url':
                  request.url.endsWith('/audio_bytes') ? 'https://example.com/audio,5' : 'https://example.com/loaded',
            }),
            200);
      }
      return http.Response('{"status":"ok"}', 200);
    };
    final settings = provider();
    addTearDown(settings.dispose);
    await settings.initialize();
    expect(settings.hasUnsavedWebhookChanges, isFalse);
    expect(settings.webhookOnTranscriptReceived.text, 'https://example.com/loaded');
    expect(SharedPreferencesUtil().webhookAudioBytesDelay, '5');
    expect(settings.transcriptsToggled, isFalse);

    await settings.onTranscriptsToggled(true);
    settings.webhookOnTranscriptReceived.text = 'https://example.com/edited';
    expect(await settings.saveSettings(), isTrue);
    expect(settings.transcriptsToggled, isTrue);
    expect(settings.hasUnsavedWebhookChanges, isFalse);
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/edited');
    final writes = sent.where((request) => request.method != 'GET').toList();
    expect(writes, hasLength(2));
    expect(writes.first.method, 'POST');
    expect(writes.first.url, endsWith('/realtime_transcript/enable'));
    expect(writes.last.method, 'PUT');
    expect(writes.last.url, endsWith('/realtime_transcript'));
  });

  test('saving another webhook leaves a cached audio URL with no interval unchanged', () async {
    final prefs = SharedPreferencesUtil();
    prefs.webhookAudioBytes = 'https://example.com/cached-audio';
    prefs.webhookAudioBytesDelay = '';
    respond = (request) async {
      if (request.method == 'PUT') return http.Response('{"status":"ok"}', 200);
      if (request.url.endsWith('/audio_bytes')) return http.Response('{}', 503);
      if (request.url.endsWith('/status')) {
        return http.Response(
            jsonEncode({
              'memory_created': false,
              'realtime_transcript': false,
              'audio_bytes': false,
              'day_summary': false,
            }),
            200);
      }
      return http.Response('{"url":""}', 200);
    };
    final settings = provider();
    addTearDown(settings.dispose);
    await settings.initialize();
    expect(settings.hasUnsavedWebhookChanges, isFalse);
    sent.clear();

    settings.webhookOnTranscriptReceived.text = 'https://example.com/edited-transcript';
    expect(await settings.saveSettings(), isTrue);
    expect(sent, hasLength(1));
    expect(sent.single.method, 'PUT');
    expect(sent.single.url, endsWith('/realtime_transcript'));
    expect(settings.webhookAudioBytes.text, 'https://example.com/cached-audio');
    expect(settings.webhookAudioBytesDelay.text, isEmpty);
    expect(prefs.webhookAudioBytes, 'https://example.com/cached-audio');
    expect(prefs.webhookAudioBytesDelay, isEmpty);
    expect(settings.hasUnsavedWebhookChanges, isFalse);

    // Saving again cannot manufacture an audio update from a defaulted interval.
    expect(await settings.saveSettings(), isTrue);
    expect(sent, hasLength(1));
  });

  test('disposing during a save ignores its receipt and clears only its local busy flag', () async {
    final started = Completer<void>();
    final release = Completer<http.Response>();
    respond = (_) {
      started.complete();
      return release.future;
    };
    final settings = provider();
    settings.webhookOnTranscriptReceived.text = 'https://example.com/closed-page';
    final save = settings.saveSettings();
    await started.future;
    settings.dispose();
    release.complete(http.Response('{"status":"ok"}', 200));

    expect(await save, isFalse);
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, isEmpty);
    expect(settings.savingSettingsLoading, isFalse);
    expect(await settings.saveSettings(), isFalse);
    expect(sent, hasLength(1));
  });

  test('late URL and status loads do not seed a different account or permit an old-page save', () async {
    final allStarted = Completer<void>();
    final release = Completer<void>();
    respond = (request) async {
      if (sent.length == 5) allStarted.complete();
      await release.future;
      return request.url.endsWith('/status')
          ? http.Response(
              jsonEncode({
                'memory_created': true,
                'realtime_transcript': true,
                'audio_bytes': true,
                'day_summary': true,
              }),
              200)
          : http.Response('{"url":"https://example.com/old-account"}', 200);
    };
    final settings = provider();
    addTearDown(settings.dispose);
    final load = settings.initialize();
    await allStarted.future;
    auth.switchTo('account-b');
    SharedPreferencesUtil().webhookOnTranscriptReceived = 'https://example.com/account-b';
    release.complete();
    await load;

    expect(settings.webhookOnTranscriptReceived.text, isEmpty);
    expect(settings.transcriptsToggled, isFalse);
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/account-b');
    expect(SharedPreferencesUtil().transcriptsToggled, isFalse);
    settings.webhookDaySummary.text = 'https://example.com/must-not-send';
    expect(await settings.saveSettings(), isFalse);
    expect(sent, hasLength(5));
    expect(settings.savingSettingsLoading, isFalse);
  });

  test('toggle 401 cannot replay after an account switch', () async {
    final started = Completer<void>();
    final release = Completer<RefreshedAuthToken?>();
    auth.refresh = () {
      started.complete();
      return release.future;
    };
    respond = (_) async => http.Response('{}', 401);
    final settings = provider();
    addTearDown(settings.dispose);
    final toggle = settings.onTranscriptsToggled(true);
    await started.future;
    auth.switchTo('account-b');
    release.complete(RefreshedAuthToken(
      token: 'fixture-old-account-token',
      expirationTime: DateTime.now().add(const Duration(hours: 1)),
    ));
    await toggle;
    await settings.onTranscriptsToggled(false);

    expect(sent, hasLength(1));
    expect(sent.single.method, 'POST');
    expect(sent.single.url, endsWith('/realtime_transcript/enable'));
    expect(SharedPreferencesUtil().transcriptsToggled, isFalse);
  });

  test('signed-out settings cannot load, toggle or save webhook data', () async {
    auth.switchTo(null);
    final settings = provider();
    addTearDown(settings.dispose);
    await settings.initialize();
    await settings.onTranscriptsToggled(true);
    settings.webhookDaySummary.text = 'https://example.com/not-signed-in';

    expect(await settings.saveSettings(), isFalse);
    expect(sent, isEmpty);
    expect(settings.savingSettingsLoading, isFalse);
  });

  test('terminal header failure expires the supplied execution session without sending', () async {
    buildHeaders = () async => throw AuthTokenUnavailableException(const AuthTokenMissingToken());
    final settings = provider();
    addTearDown(settings.dispose);
    settings.webhookDaySummary.text = 'https://example.com/not-authenticated';

    expect(await settings.saveSettings(), isFalse);
    expect(sent, isEmpty);
    expect(auth.uid, isNull);
    expect(settings.savingSettingsLoading, isFalse);
    expect(SharedPreferencesUtil().webhookDaySummary, isEmpty);
  });
}
