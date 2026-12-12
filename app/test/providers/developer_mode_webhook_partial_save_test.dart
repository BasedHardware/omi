import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/developer_mode_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/developer_webhook_auth_fixture.dart';

class _TestEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://api.omi.me/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Stateful HTTP seam: successful production PUTs change the synthetic server;
/// rejected PUTs do not. No save or dirty-state implementation is replaced.
class _WebhookServer {
  final auth = DeveloperWebhookAuthFixture();
  final urls = {
    'audio_bytes': 'https://example.com/audio,10',
    'realtime_transcript': 'https://example.com/transcript',
    'memory_created': 'https://example.com/conversation',
    'day_summary': 'https://example.com/day',
  };
  final writes = <ApiRequest>[];
  final responses = <String, Completer<http.Response>>{};
  final loseNextAcknowledgement = <String>{};
  final failedReads = <String>{};

  late final execution = ApiExecutionSeams(
    auth: auth.service,
    headers: (_) async => {'Authorization': 'Bearer fixture-${auth.uid}'},
    transport: (request) async {
      final type = Uri.parse(request.url).pathSegments.last;
      if (type == 'status') {
        return http.Response(jsonEncode({for (final type in urls.keys) type: false}), 200);
      }
      if (request.method == 'GET') {
        if (failedReads.contains(type)) return http.Response('{}', 503);
        return http.Response(jsonEncode({'url': urls[type]}), 200);
      }
      expect(request.method, 'PUT');
      writes.add(request);
      if (loseNextAcknowledgement.remove(type)) {
        urls[type] = jsonDecode(request.body)['url'] as String;
        throw http.ClientException('synthetic lost acknowledgement');
      }
      final response = await (responses[type]?.future ?? Future.value(http.Response('{}', 200)));
      if (response.statusCode == 200) urls[type] = jsonDecode(request.body)['url'] as String;
      return response;
    },
  );

  DeveloperModeProvider provider() => DeveloperModeProvider(execution: execution);
}

Future<void> _settle() => Future<void>.delayed(Duration.zero);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() {
    Env.init(_TestEnv());
    PlatformManager.initializeForLocalHarness();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('retry after partial success restores the reverted URL on the server', () async {
    final server = _WebhookServer();
    final settings = server.provider();
    addTearDown(settings.dispose);
    await settings.initialize();
    server.responses['day_summary'] = Completer<http.Response>()..complete(http.Response('{}', 503));
    settings.webhookOnTranscriptReceived.text = 'https://example.com/unwanted';
    settings.webhookDaySummary.text = 'https://example.com/new-day';
    expect(await settings.saveSettings(), isFalse);

    settings.webhookOnTranscriptReceived.text = 'https://example.com/transcript';
    server.responses.clear();
    expect(await settings.saveSettings(), isTrue);
    expect(server.urls['realtime_transcript'], 'https://example.com/transcript');
    expect(server.urls['day_summary'], 'https://example.com/new-day');
  });

  for (final successfulType in ['realtime_transcript', 'audio_bytes']) {
    for (final successFirst in [true, false]) {
      test('$successfulType partial save, success first=$successFirst, reverts and retries the server URL', () async {
        final server = _WebhookServer();
        final settings = server.provider();
        addTearDown(settings.dispose);
        await settings.initialize();
        final prefs = SharedPreferencesUtil();
        final controller =
            successfulType == 'audio_bytes' ? settings.webhookAudioBytes : settings.webhookOnTranscriptReceived;
        final originalUrl = controller.text;
        final originalWireValue = server.urls[successfulType];
        final success = Completer<http.Response>();
        final failure = Completer<http.Response>();
        server.responses.addAll({successfulType: success, 'day_summary': failure});
        controller.text = 'https://example.com/submitted';
        if (successfulType == 'audio_bytes') settings.webhookAudioBytesDelay.text = '15';
        settings.webhookDaySummary.text = 'https://example.com/new-day';
        final save = settings.saveSettings();
        await _settle();
        expect(server.writes, hasLength(2));

        if (successFirst) {
          success.complete(http.Response('{}', 200));
        } else {
          failure.complete(http.Response('{}', 503));
        }
        await _settle();
        expect(settings.savingSettingsLoading, isTrue);
        if (successFirst) {
          expect(successfulType == 'audio_bytes' ? prefs.webhookAudioBytes : prefs.webhookOnTranscriptReceived,
              'https://example.com/submitted');
          failure.complete(http.Response('{}', 503));
        } else {
          success.complete(http.Response('{}', 200));
        }
        expect(await save, isFalse);
        expect(settings.hasUnsavedWebhookChanges, isTrue);
        expect(prefs.webhookDaySummary, 'https://example.com/day');
        expect(settings.daySummaryToggled, isFalse);
        expect(successfulType == 'audio_bytes' ? prefs.webhookAudioBytes : prefs.webhookOnTranscriptReceived,
            'https://example.com/submitted');
        if (successfulType == 'audio_bytes') expect(prefs.webhookAudioBytesDelay, '15');

        // Reverting the successful field is now a real edit: the server already
        // accepted the submitted URL, although the overall Save failed.
        controller.text = originalUrl;
        if (successfulType == 'audio_bytes') settings.webhookAudioBytesDelay.text = '10';
        server.responses.clear();
        server.writes.clear();
        expect(await settings.saveSettings(), isTrue);
        expect(server.writes, hasLength(2));
        expect(server.writes.map((request) => Uri.parse(request.url).pathSegments.last),
            unorderedEquals([successfulType, 'day_summary']));
        expect(server.urls[successfulType], originalWireValue);
        expect(server.urls['day_summary'], 'https://example.com/new-day');
        expect(settings.hasUnsavedWebhookChanges, isFalse);
        expect(settings.savingSettingsLoading, isFalse);
        expect(
            successfulType == 'audio_bytes' ? prefs.webhookAudioBytes : prefs.webhookOnTranscriptReceived, originalUrl);
      });
    }
  }

  test('partial save acknowledges submitted text, discard matches server, and unrelated caches stay intact', () async {
    final server = _WebhookServer();
    final settings = server.provider();
    addTearDown(settings.dispose);
    await settings.initialize();
    final success = Completer<http.Response>();
    final failure = Completer<http.Response>();
    server.responses.addAll({'memory_created': success, 'day_summary': failure});
    settings.webhookOnConversationCreated.text = 'https://example.com/submitted';
    settings.webhookDaySummary.text = 'https://example.com/new-day';
    final save = settings.saveSettings();
    await _settle();
    // Another cache writer must not be overwritten by saving different fields.
    SharedPreferencesUtil().webhookOnTranscriptReceived = 'https://example.com/newer-cache';
    settings.webhookOnConversationCreated.text = 'https://example.com/edited-during-save';
    success.complete(http.Response('{}', 200));
    failure.complete(http.Response('{}', 503));
    expect(await save, isFalse);
    expect(settings.webhookOnConversationCreated.text, 'https://example.com/edited-during-save');
    expect(SharedPreferencesUtil().webhookOnConversationCreated, 'https://example.com/submitted');
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/newer-cache');
    expect(settings.hasUnsavedWebhookChanges, isTrue);

    settings.discardWebhookChanges();
    expect(settings.webhookOnConversationCreated.text, server.urls['memory_created']);
    expect(settings.webhookDaySummary.text, server.urls['day_summary']);
    // The rejected response could also have been lost after a server write.
    // Discard restores the known text but cannot confirm that unknown state.
    expect(settings.hasUnsavedWebhookChanges, isTrue);
    server.responses.clear();
    server.writes.clear();
    expect(await settings.saveSettings(), isTrue);
    expect(server.writes, hasLength(1));
    expect(server.writes.single.url, endsWith('/day_summary'));
    expect(server.urls['day_summary'], 'https://example.com/day');
    expect(settings.hasUnsavedWebhookChanges, isFalse);
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/newer-cache');
  });

  for (final successFirst in [true, false]) {
    test('a thrown sibling failure preserves confirmed saves, success first=$successFirst', () async {
      final server = _WebhookServer();
      final success = Completer<bool>();
      final failure = Completer<bool>();
      final settings = DeveloperModeProvider(
        execution: server.execution,
        saveWebhookUrl: ({required String type, required String url}) async {
          final saved = await (type == 'memory_created' ? success.future : failure.future);
          if (saved) server.urls[type] = url;
          return saved;
        },
      );
      addTearDown(settings.dispose);
      await settings.initialize();
      settings.webhookOnConversationCreated.text = 'https://example.com/submitted';
      settings.webhookDaySummary.text = 'https://example.com/new-day';
      final save = settings.saveSettings();
      if (successFirst) {
        success.complete(true);
      } else {
        failure.completeError(StateError('synthetic failed write'));
      }
      await _settle();
      expect(settings.savingSettingsLoading, isTrue);
      if (successFirst) {
        failure.completeError(StateError('synthetic failed write'));
      } else {
        success.complete(true);
      }
      expect(await save, isFalse);
      expect(SharedPreferencesUtil().webhookOnConversationCreated, 'https://example.com/submitted');
      expect(SharedPreferencesUtil().webhookDaySummary, 'https://example.com/day');
      settings.discardWebhookChanges();
      expect(settings.webhookOnConversationCreated.text, server.urls['memory_created']);
      expect(settings.webhookDaySummary.text, server.urls['day_summary']);
      expect(settings.hasUnsavedWebhookChanges, isTrue);
    });
  }

  for (final boundary in ['account switch', 'same UID re-login', 'dispose']) {
    test('partial acknowledgements cannot cross $boundary', () async {
      final server = _WebhookServer();
      final settings = server.provider();
      if (boundary != 'dispose') addTearDown(settings.dispose);
      await settings.initialize();
      final success = Completer<http.Response>();
      final lateSuccess = Completer<http.Response>();
      server.responses.addAll({'memory_created': success, 'day_summary': lateSuccess});
      settings.webhookOnConversationCreated.text = 'https://example.com/confirmed-before-boundary';
      settings.webhookDaySummary.text = 'https://example.com/late-old-session';
      final save = settings.saveSettings();
      await _settle();
      success.complete(http.Response('{}', 200));
      await _settle();
      expect(SharedPreferencesUtil().webhookOnConversationCreated, 'https://example.com/confirmed-before-boundary');
      switch (boundary) {
        case 'account switch':
          server.auth.switchTo('account-b');
        case 'same UID re-login':
          server.auth.switchTo(null);
          server.auth.switchTo('account-a');
        case 'dispose':
          settings.dispose();
      }
      SharedPreferencesUtil().webhookOnConversationCreated = 'https://example.com/current-session';
      SharedPreferencesUtil().webhookDaySummary = 'https://example.com/current-day';
      lateSuccess.complete(http.Response('{}', 200));
      expect(await save, isFalse);
      expect(SharedPreferencesUtil().webhookOnConversationCreated, 'https://example.com/current-session');
      expect(SharedPreferencesUtil().webhookDaySummary, 'https://example.com/current-day');
      expect(settings.savingSettingsLoading, isFalse);
      expect(await settings.saveSettings(), isFalse);
      expect(server.writes, hasLength(2));
      expect(
          server.writes.map((request) => request.headers['Authorization']), everyElement('Bearer fixture-account-a'));
      settings.discardWebhookChanges();
      expect(settings.webhookOnConversationCreated.text, 'https://example.com/confirmed-before-boundary');
      expect(settings.webhookDaySummary.text, 'https://example.com/day');
    });
  }

  for (final discard in [false, true]) {
    test('lost acknowledgement followed by ${discard ? 'discard' : 'revert'} still retries the persisted URL',
        () async {
      final server = _WebhookServer();
      final settings = server.provider();
      addTearDown(settings.dispose);
      await settings.initialize();
      server.loseNextAcknowledgement.add('realtime_transcript');
      settings.webhookOnTranscriptReceived.text = 'https://example.com/uncertain';

      expect(await settings.saveSettings(), isFalse);
      expect(server.urls['realtime_transcript'], 'https://example.com/uncertain');
      expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/transcript');
      expect(server.writes, hasLength(1));
      if (discard) {
        settings.discardWebhookChanges();
      } else {
        settings.webhookOnTranscriptReceived.text = 'https://example.com/transcript';
      }
      expect(settings.hasUnsavedWebhookChanges, isTrue);
      expect(await settings.saveSettings(), isTrue);
      expect(server.writes, hasLength(2));
      expect(jsonDecode(server.writes.last.body)['url'], 'https://example.com/transcript');
      expect(server.urls['realtime_transcript'], 'https://example.com/transcript');
      expect(settings.hasUnsavedWebhookChanges, isFalse);
    });
  }

  test('only an authoritative successful read clears an uncertain write during reload', () async {
    final server = _WebhookServer();
    final settings = server.provider();
    addTearDown(settings.dispose);
    await settings.initialize();
    server.loseNextAcknowledgement.add('realtime_transcript');
    settings.webhookOnTranscriptReceived.text = 'https://example.com/uncertain';
    expect(await settings.saveSettings(), isFalse);
    server.failedReads.add('realtime_transcript');
    await settings.initialize();
    expect(settings.webhookOnTranscriptReceived.text, 'https://example.com/transcript');
    expect(settings.hasUnsavedWebhookChanges, isTrue);

    server.failedReads.clear();
    await settings.initialize();
    expect(settings.webhookOnTranscriptReceived.text, server.urls['realtime_transcript']);
    expect(SharedPreferencesUtil().webhookOnTranscriptReceived, 'https://example.com/uncertain');
    expect(settings.hasUnsavedWebhookChanges, isFalse);
    expect(await settings.saveSettings(), isTrue);
    expect(server.writes, hasLength(1));
  });
}
