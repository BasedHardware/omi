// A conversation made on this phone and never sent: its edits are saved here, and nothing about it goes out.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/summary_fixtures.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late HttpServer server;
  late List<String> requests;
  late List<ServerConversation> saved;
  late bool saves;
  late ConversationDetailProvider provider;
  HttpOverrides? previousOverrides;

  setUpAll(() {
    Env.init(HomeFixtureEnv());
    PlatformManager.initializeForLocalHarness();
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
  });
  tearDownAll(() => HttpOverrides.global = previousOverrides);

  Future<void> open(String id) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    requests = [];
    saved = [];
    saves = true;
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      await request.drain<void>();
      requests.add('${request.method} ${request.uri.path}');
      request.response.statusCode = 404;
      await request.response.close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    final onDevice = OnDeviceTranscriptionController()
      ..saveLocalConversation = (row) async {
        saved.add(ServerConversation.fromJson(row.toJson()));
        return saves;
      };
    OnDeviceTranscriptionController.instance = onDevice;
    provider = ConversationDetailProvider();
    final row =
        summaryConversation(id: id, title: 'First words', overview: 'Short.', segments: [summarySegment('Original')]);
    provider
      ..selectedDate = conversationLocalDayKey(row.createdAt)
      ..setCachedConversation(row);
    addTearDown(() async {
      provider.dispose();
      OnDeviceTranscriptionController.instance = OnDeviceTranscriptionController();
      Env.clearApiBaseUrlOverrideForTesting();
      await server.close(force: true);
    });
  }

  Future<void> editAll() async {
    await provider.saveEditingSegmentText(0, 'Corrected');
    await provider.saveTitle('New title');
    await provider.saveEditingSummarySelection(
        ConversationSummarySelection.firstParty(provider.conversation), 'Longer.');
  }

  test('a line, the title and the summary are saved here, and no request is made', () async {
    await open('ondevice-1790000000');
    await editAll();
    expect(requests, isEmpty);
    expect(saved, hasLength(3));
    expect(saved.last.transcriptSegments.single.text, 'Corrected');
    expect(saved.last.structured.title, 'New title');
    expect(saved.last.structured.overview, 'Longer.');
    expect(provider.error, isNull);
  });

  test('one that could not be saved goes back to what it was', () async {
    await open('ondevice-1790000000');
    saves = false;
    await editAll();
    expect(requests, isEmpty);
    expect(provider.conversation.transcriptSegments.single.text, 'Original');
    expect(provider.conversation.structured.title, 'First words');
    expect(provider.conversation.structured.overview, 'Short.');
  });

  test('Ask Omi is not told its title', () async {
    await open('ondevice-1790000000');
    expect(provider.askContext, isNull);
  });

  test('any other conversation is edited and asked about as before', () async {
    await open('conversation-1');
    expect(provider.askContext?.toJson(), containsPair('title', 'First words'));
    expect(provider.askContext?.id, 'conversation-1');
    await editAll();
    expect(saved, isEmpty);
    expect(requests, hasLength(3));
  });
}
