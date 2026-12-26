import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/summary_fixtures.dart';

void main() {
  late HttpServer server;
  late (int, String) answer;
  HttpOverrides? previousOverrides;

  setUpAll(() {
    Env.init(HomeFixtureEnv());
    PlatformManager.initializeForLocalHarness();
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
  });
  tearDownAll(() => HttpOverrides.global = previousOverrides);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      await request.drain<void>();
      request.response
        ..statusCode = answer.$1
        ..headers.contentType = ContentType.json
        ..write(answer.$2);
      await request.response.close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
  });
  tearDown(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    await server.close(force: true);
  });

  final cases = <String, ((int, String), String?, String)>{
    'a saved edit stays': ((200, jsonEncode({'status': 'Ok'})), null, 'Corrected'),
    'a full history has its own error': (
      (409, jsonEncode({'detail': 'Transcript correction history is full'})),
      'SEGMENT_EDIT_LIMIT',
      'Original',
    ),
    'another conflict keeps the general error': (
      (409, jsonEncode({'detail': 'Transcript changed; refresh before retrying'})),
      'SEGMENT_EDIT_FAILED',
      'Original',
    ),
    'an unreadable conflict keeps the general error': ((409, '<html>'), 'SEGMENT_EDIT_FAILED', 'Original'),
  };
  for (final MapEntry(key: name, value: (response, error, text)) in cases.entries) {
    test(name, () async {
      answer = response;
      final provider = ConversationDetailProvider();
      addTearDown(provider.dispose);
      final conversation = summaryConversation(segments: [summarySegment('Original')]);
      provider
        ..selectedDate = conversationLocalDayKey(conversation.createdAt)
        ..setCachedConversation(conversation);

      await provider.saveEditingSegmentText(conversation.transcriptSegments.single.id, 'Corrected');

      expect(provider.error, error);
      expect(provider.conversation.transcriptSegments.single.text, text);
    });
  }
}
