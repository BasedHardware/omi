import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversation_detail_intent.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';

import '../helpers/reprocess_fakes.dart';

/// SCA-6157 C / PR D (#27016): the idle backlog lane runs full processing on a conversation's first
/// explicit open. Only a reader opening the detail page may say so (`X-Omi-Recording-Detail: 1`);
/// background, prefetch, recovery and after-exit reads must not, or they would claim it unseen.
ServerConversation _conversation(String id) => ServerConversation(
      id: id,
      createdAt: DateTime(2026, 12, 1),
      structured: Structured('Title', 'Summary'),
      status: ConversationStatus.completed,
      transcriptSegments: [
        TranscriptSegment(
          id: 's',
          text: 'Synthetic speech',
          speaker: 'SPEAKER_00',
          isUser: false,
          personId: null,
          translations: [],
          start: 0,
          end: 3,
        ),
      ],
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
  });

  test('the open mark is the header the server already reads for an explicit open', () {
    expect(recordingDetailOpenHeader, 'X-Omi-Recording-Detail');
    expect(conversationDetailHeaders(userOpen: true), {'X-Omi-Recording-Detail': '1'});
    expect(conversationDetailHeaders(userOpen: false), isEmpty);
  });

  test('typed reads carry the mark only when the caller says the reader opened it', () async {
    final sent = <Map<String, String>>[];
    final api = ConversationApi(
        baseUrl: 'http://127.0.0.1:1/',
        send: (request) async {
          sent.add(request.headers);
          return http.Response(jsonEncode(_conversation('c').toJson()), 200);
        });
    // Lifecycle reconciliation, merge recovery and link/citation lookups read this way.
    await api.byId('c');
    expect(sent.last.containsKey(recordingDetailOpenHeader), isFalse);
    await api.byId('c', userInitiated: true);
    expect(sent.last[recordingDetailOpenHeader], '1');
  });

  testWidgets('the detail page reads with the mark; the summary refresh after the reader left does not',
      (tester) async {
    final marked = <String>[];
    final unmarked = <String>[];
    final provider = ConversationDetailProvider(
      assignSpeaker: (id, ids, {isUser, personId, speakerId}) async => true,
      fetchConversationResult: (id) async {
        marked.add(id);
        return (item: _conversation(id), ok: true, inaccessible: false, transcriptUnavailable: false);
      },
      backgroundFetchConversationResult: (id) async {
        unmarked.add(id);
        return (item: null, ok: true, inaccessible: true, transcriptUnavailable: false);
      },
      reprocess: conversationReprocess((id, {appId, requireSpeakerReceipt = false, forceOmi = false}) async => null),
    );
    final opened = _conversation('opened');
    provider.selectedDate = opened.createdAt;
    provider.setCachedConversation(opened);

    // While the page is open, its refresh is the reader's own open.
    expect(await provider.refreshConversation(), isTrue);
    expect(marked, ['opened']);

    // A speaker edit, then the reader leaves: the deferred re-summary read happens with no page open.
    expect(await provider.assignSpeaker(['s'], 'named-person'), isTrue);
    marked.clear();
    provider.dispose();
    await tester.pump(const Duration(seconds: 5));
    expect(unmarked, ['opened']);
    expect(marked, isEmpty);
  });
}
