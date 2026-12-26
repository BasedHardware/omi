// A deleted conversation stays gone: across a restart, and when a chat citation opens it.
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/providers/conversation_provider.dart';

ServerConversation _row(String id) => ServerConversation(
      id: id,
      createdAt: DateTime(2026, 12, 1, 9),
      structured: Structured(id, ''),
      status: ConversationStatus.completed,
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'delete-owner'});
    await SharedPreferencesUtil.init();
  });

  test('a confirmed delete is still confirmed after a restart', () async {
    await SharedPreferencesUtil().recordConfirmedConversationDelete('gone');
    expect(SharedPreferencesUtil().isConversationDeleteConfirmed('gone'), isTrue);

    // A restart clears the in-memory confirmations; the owner's persisted eviction remains.
    await SharedPreferencesUtil.init();
    expect(SharedPreferencesUtil().isConversationDeleteConfirmed('gone'), isTrue);
    expect(SharedPreferencesUtil().isConversationDeleteConfirmed('kept'), isFalse);
  });

  test('another account does not inherit the confirmation', () async {
    await SharedPreferencesUtil().recordConfirmedConversationDelete('gone');
    await SharedPreferencesUtil().saveString('uid', 'other-owner');
    expect(SharedPreferencesUtil().isConversationDeleteConfirmed('gone'), isFalse);
  });

  test('opening a cited conversation that is pending deletion does not put it back on Home', () {
    final provider = ConversationProvider(isSignedIn: () => false)..memoriesToDelete = {'pending': _row('pending')};
    addTearDown(provider.dispose);

    final (index, _) = provider.addConversationWithDateGrouped(_row('pending'));
    expect(index, -1);
    expect(provider.conversations, isEmpty);
    expect(provider.groupedConversations, isEmpty);

    final (keptIndex, _) = provider.addConversationWithDateGrouped(_row('kept'));
    expect(keptIndex, 0);
    expect(provider.conversations.map((c) => c.id), ['kept']);
  });

  test('opening a cited conversation whose delete was confirmed before a restart does not restore it', () async {
    await SharedPreferencesUtil().recordConfirmedConversationDelete('gone');
    await SharedPreferencesUtil.init();
    final provider = ConversationProvider(isSignedIn: () => false);
    addTearDown(provider.dispose);

    provider.addConversationWithDateGrouped(_row('gone'));
    expect(provider.conversations, isEmpty);
  });
}
