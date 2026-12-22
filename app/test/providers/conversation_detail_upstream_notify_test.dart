import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/utils/note_citations.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('an upstream tick that changes nothing on the open conversation notifies no one', () {
    final convo = ServerConversation(
      id: 'c1',
      createdAt: DateTime.now(),
      startedAt: DateTime.now(),
      structured: Structured('Title', 'Overview'),
      status: ConversationStatus.completed,
    );
    final conversations = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
      isSignedIn: () => true,
    );
    addTearDown(conversations.dispose);
    conversations.conversations = [convo];
    conversations.groupConversationsByDate();
    final apps = AppProvider();
    final detail = ConversationDetailProvider();
    addTearDown(detail.dispose);
    detail.setProviders(apps, conversations);
    detail.updateConversation(convo.id, conversations.groupedConversations.keys.single);
    detail.setProviders(apps, conversations); // the page opened on this conversation
    var notifies = 0;
    detail.addListener(() => notifies++);

    for (var i = 0; i < 10; i++) {
      detail.setProviders(apps, conversations);
    }
    expect(notifies, 0, reason: 'ten unrelated ConversationProvider/AppProvider ticks');

    convo.status = ConversationStatus.processing;
    detail.setProviders(apps, conversations);
    expect(notifies, 1, reason: 'an in-place status change still reaches the page');

    convo.structured.actionItems.add(ActionItem('call back'));
    detail.setProviders(apps, conversations);
    convo.structured.actionItems.single.completed = true;
    detail.setProviders(apps, conversations);
    expect(notifies, 3, reason: 'action items added and completed in place');
  });

  test('citation repair runs once per summary content, not on every selection read', () {
    final structured = Structured('Title', '');
    structured.sections = [
      const Section(heading: 'Decision', bodyMarkdown: 'Approved. [s01234]'),
      const Section(heading: 'Next', bodyMarkdown: 'Ship it. [s05678]'),
    ];
    final convo = ServerConversation(
      id: 'c1',
      createdAt: DateTime.now(),
      structured: structured,
      status: ConversationStatus.completed,
    );
    repairNoteCitationsCalls = 0;
    final first = ConversationSummarySelection.select(convo);
    final perBuild = repairNoteCitationsCalls;
    expect(perBuild, greaterThan(0));
    for (var i = 0; i < 20; i++) {
      // What the summary tab, chips and double-tap edit checks ask on every frame.
      ConversationSummarySelection.select(convo);
      ConversationSummarySelection.available(convo);
      first.canEdit(convo);
    }
    expect(repairNoteCitationsCalls, perBuild, reason: 'no repair on a read of unchanged content');

    structured.overview = 'Edited overview';
    expect(ConversationSummarySelection.select(convo).content, 'Edited overview');
    expect(repairNoteCitationsCalls, greaterThan(perBuild), reason: 'an in-place edit recomputes');
  });
}
