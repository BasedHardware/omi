import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/gen/siri_pigeon.g.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/siri_integration.dart';

final _now = DateTime.now();

ServerConversation _conversation(int i) => ServerConversation(
      id: 'c$i',
      createdAt: _now.subtract(Duration(minutes: i)),
      startedAt: _now.subtract(Duration(minutes: i)),
      status: ConversationStatus.completed,
      structured: Structured('Title $i', 'Overview'),
    );

class _Index extends SiriIndexApi {
  final upserts = <int>[];
  final reconciles = <(int, int?)>[];

  @override
  Future<void> upsertConversations(String uid, List<SiriConversation> rows) async => upserts.add(rows.length);
  @override
  Future<void> reconcileConversations(String uid, List<SiriConversation> rows, int? coveredAfterMs) async =>
      reconciles.add((rows.length, coveredAfterMs));
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
  });
  tearDown(() => SiriIntegration.testInstance = null);

  test('scrolling sends Siri each page once; the end of the list settles what is gone', () async {
    final index = _Index();
    final siri = SiriIntegration.testInstance = SiriIntegration.forTest(index, 'owner');
    final all = [for (var i = 0; i < 230; i++) _conversation(i)];
    var at = 50;
    final provider = ConversationProvider(
      isSignedIn: () => true,
      conversationListFetcher: () async => (items: all.sublist(0, 50), ok: true),
      conversationLifecycleFetcher: (_) async => (item: null, ok: true),
    );
    addTearDown(provider.dispose);
    provider.conversationPageFetcherOverride = () async {
      final page = all.sublist(at, (at + 50).clamp(0, all.length));
      at += 50;
      return (items: page, ok: true, truncated: false);
    };
    await provider.getInitialConversations(checkDailySummaries: false);
    await siri.drainIndexForTest();
    index.upserts.clear();
    index.reconciles.clear();

    while (provider.hasMoreConversations) {
      expect(await provider.getMoreConversationsFromServer(), isTrue);
    }
    await siri.drainIndexForTest();
    expect(provider.conversations, hasLength(230));
    expect(index.upserts, [50, 50, 50]);
    expect(index.reconciles, [(230, null)]);
  });
}
