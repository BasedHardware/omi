// End response titles are transient display data on the existing conversation page.
// They survive empty reads, yield to canonical titles and never cross an account boundary.

import 'package:flutter_test/flutter_test.dart';
import 'package:clock/clock.dart';
import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/utils/reliability_experiments.dart';

ServerConversation response({String title = 'Planning the visit', String status = 'processing'}) =>
    ServerConversation.fromJson({
      'id': 'recording',
      'created_at': '2026-12-01T10:00:00Z',
      'started_at': '2026-12-01T10:00:00Z',
      'finished_at': '2026-12-01T10:03:00Z',
      'status': status,
      'recording': true,
      'structured': {'title': title, 'overview': '', 'emoji': '💬'},
      'transcript_segments': <Object>[],
    });

void main() {
  setUp(() => ReliabilityExperiments.overrideForTesting({'fast_end_feedback'}));
  tearDown(() => ReliabilityExperiments.overrideForTesting(null));

  test('End title remains display-only on the canonical page through empty refreshes', () async {
    final provider = ConversationsV3Provider(
      uid: () => 'owner',
      fetchLive: () async => ApiSuccess(ConversationsLiveRead.fromGeneratedWireJson({'v3': true})),
    );
    provider.rememberEndTitle(response(), conversationId: 'conversation');
    expect(provider.endTitleFor('recording'), isNull);
    expect(provider.endTitleFor('conversation'), 'Planning the visit');
    await provider.refresh();
    expect(provider.endTitleFor('conversation', canonicalTitle: ''), 'Planning the visit');
    expect(provider.endTitleFor('conversation', canonicalTitle: 'Canonical title'), 'Canonical title');
    await provider.refresh();
    expect(provider.endTitleFor('conversation', canonicalTitle: ''), isNull,
        reason: 'a later empty read must not revive the retired preview');
    provider.dispose();
  });

  test('a transient End title expires at the finish deadline', () {
    final provider = ConversationsV3Provider(uid: () => 'owner');
    final start = DateTime.utc(2026, 12, 1);
    withClock(Clock.fixed(start), () => provider.rememberEndTitle(response(), conversationId: 'conversation'));
    withClock(Clock.fixed(start.add(const Duration(minutes: 21))), () {
      expect(provider.endTitleFor('conversation'), isNull);
    });
    provider.dispose();
  });

  test('an unsuccessful End clears its preview and a different owner never sees it', () async {
    var owner = 'owner';
    final provider = ConversationsV3Provider(
      uid: () => owner,
      fetchLive: () async => ApiSuccess(ConversationsLiveRead.fromGeneratedWireJson({'v3': true})),
    );
    final placeholder = response(title: '');
    provider.startManualFinish(placeholder, 'recording', liveConversationId: 'conversation');
    provider.rememberEndTitle(response(), conversationId: 'conversation');
    provider.settleManualFinish(placeholder, null);
    expect(provider.endTitleFor('conversation'), isNull);
    provider.rememberEndTitle(response(), conversationId: 'conversation');
    owner = 'another-owner';
    expect(provider.endTitleFor('conversation'), isNull);
    await provider.refresh();
    owner = 'owner';
    await provider.refresh();
    expect(provider.endTitleFor('conversation'), isNull);
    provider.dispose();
  });

  test('no preview for an unaccepted or unnamed End, or when feedback is disabled', () {
    final provider = ConversationsV3Provider(uid: () => 'owner');
    provider.rememberEndTitle(response(status: 'in_progress'), conversationId: 'conversation');
    provider.rememberEndTitle(response(), conversationId: null);
    expect(provider.endTitleFor('conversation'), isNull);
    ReliabilityExperiments.overrideForTesting({});
    provider.rememberEndTitle(response(), conversationId: 'conversation');
    expect(provider.endTitleFor('conversation'), isNull);
    provider.dispose();
  });
}
