// Reliability experiment `summary_as_written`: a detail read that was requested before the page learned
// the summary is done must not put the open conversation back to "writing".
import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/summary_order_guard.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/utils/reliability_experiments.dart';

ServerConversation row(String tile,
        {String id = 'c',
        bool summary = false,
        String overview = 'One line.',
        bool covered = false,
        bool edited = false}) =>
    ServerConversation.fromJson({
      'id': id,
      'created_at': '2026-12-02T18:55:16.758804Z',
      'started_at': '2026-12-02T18:55:16.758804Z',
      'finished_at': '2026-12-02T18:58:13.137815Z',
      'source': 'omi',
      'status': tile == 'done' ? 'completed' : 'processing',
      'kind': 'conversation',
      'tile_state': tile,
      if (covered) 'summary_covers_through': '2026-12-02T18:58:13Z',
      if (edited) 'user_overview': overview,
      'structured': {
        'title': 'Recording test',
        'overview': overview,
        'emoji': '🎙️',
        'sections': [
          {'heading': 'What was said', 'body_markdown': summary ? 'The stored summary body.' : ''},
        ],
      },
    });

ConversationByIdResult answer(ServerConversation item) => (item: item, ok: true, inaccessible: false);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
  });
  tearDown(() => ReliabilityExperiments.overrideForTesting(null));

  group('SummaryOrderGuard.stale', () {
    test('off: nothing is ever stale', () {
      ReliabilityExperiments.overrideForTesting(const {});
      expect(SummaryOrderGuard.stale(row('done'), row('writing'), askedWhileDone: false), isFalse);
    });

    test('on: only an answer asked before done, saying the summary is still to come', () {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      expect(SummaryOrderGuard.stale(row('done'), row('writing'), askedWhileDone: false), isTrue);
      expect(SummaryOrderGuard.stale(row('done'), row('transcribing'), askedWhileDone: false), isTrue);
      // A rewrite the page asked about after it saw done is believed.
      expect(SummaryOrderGuard.stale(row('done'), row('writing'), askedWhileDone: true), isFalse);
      // Nothing to protect: the page does not hold done, or the answer is done too.
      expect(SummaryOrderGuard.stale(row('writing'), row('writing'), askedWhileDone: false), isFalse);
      expect(SummaryOrderGuard.stale(row('done'), row('done'), askedWhileDone: false), isFalse);
      expect(SummaryOrderGuard.stale(null, row('writing'), askedWhileDone: false), isFalse);
      expect(SummaryOrderGuard.stale(row('done'), row('writing', id: 'other'), askedWhileDone: false), isFalse);
    });
  });

  group('SummaryOrderGuard.storedSummary', () {
    test('only a section with a body is a stored summary; the outline line is not', () {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      expect(SummaryOrderGuard.storedSummary(row('writing')), isNull, reason: 'outline: a line and bare headings');
      expect(SummaryOrderGuard.storedSummary(row('writing', covered: true)), 'One line.');
      expect(SummaryOrderGuard.storedSummary(row('writing', edited: true)), 'One line.');
      expect(SummaryOrderGuard.storedSummary(row('writing', summary: true)), 'One line.',
          reason: 'the body the stored page shows for the same row');
      expect(SummaryOrderGuard.storedSummary(row('writing', summary: true, overview: '')),
          contains('The stored summary body.'));
    });

    test('off: never offered', () {
      ReliabilityExperiments.overrideForTesting(const {});
      expect(SummaryOrderGuard.storedSummary(row('writing', summary: true)), isNull);
    });
  });

  group('ConversationDetailProvider.refreshConversation', () {
    ConversationProvider listProvider() {
      final list = ConversationProvider(
        conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
        isSignedIn: () => true,
      );
      addTearDown(list.dispose);
      return list;
    }

    /// The page shows the list's row; a slow detail read is in flight while the list learns of done.
    Future<({ConversationTileState? page, ConversationTileState? list, bool landed, int reads, bool hydrated})>
        slowReadAfterDone({required bool handed}) async {
      final slow = Completer<ConversationByIdResult>();
      var reads = 0;
      final list = listProvider();
      // The first detail read is the slow one; any later one finds the server done.
      final detail = ConversationDetailProvider(
          fetchConversationResult: (_) =>
              ++reads == 1 && !handed ? slow.future : Future.value(answer(row('done', summary: true))))
        ..conversationProvider = list;
      addTearDown(detail.dispose);
      final opened = row('writing');
      list.conversations = [opened];
      list.groupConversationsByDate();
      detail.selectedDate = list.groupedConversations.keys.single;
      detail.setCachedConversation(opened);
      expect(detail.conversationOrNull?.v3?.tileState, ConversationTileState.writing);

      // Requested while the server still said writing.
      final reading = handed ? null : detail.refreshConversation();
      // A newer list read (or a waiting request's answer shown on Home) brings done.
      list.updateConversation(row('done', summary: true));
      expect(detail.conversationOrNull?.v3?.tileState, ConversationTileState.done);
      // The old answer arrives last. A waiting request's answer is handed in after the fact.
      final landed = handed
          ? await detail.refreshConversation(read: (_) async => answer(row('writing')))
          : await () {
              slow.complete(answer(row('writing')));
              return reading!;
            }();
      // The read that follows a dropped answer, when there is one.
      await Future<void>.delayed(Duration.zero);
      return (
        page: detail.conversationOrNull?.v3?.tileState,
        list: list.conversations.single.v3?.tileState,
        landed: landed,
        reads: reads,
        hydrated: detail.hasHydratedDetail('c'),
      );
    }

    test('off: the late answer puts the page and the list back to writing (the released behaviour)', () async {
      ReliabilityExperiments.overrideForTesting(const {});
      final after = await slowReadAfterDone(handed: false);
      expect(
          (after.page, after.list, after.landed), (ConversationTileState.writing, ConversationTileState.writing, true));
      expect(after.reads, 1, reason: 'nothing is dropped, so nothing is read again');
    });

    test('on: the late answer is dropped; page and list stay done', () async {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final after = await slowReadAfterDone(handed: false);
      expect((after.page, after.list, after.landed), (ConversationTileState.done, ConversationTileState.done, false));
      expect((after.reads, after.hydrated), (2, true), reason: 'one read more leaves a full, current detail row');
    });

    test('on: an unsettled waiting-request answer cannot undo done either', () async {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final after = await slowReadAfterDone(handed: true);
      expect((after.page, after.list, after.landed), (ConversationTileState.done, ConversationTileState.done, false));
      expect((after.reads, after.hydrated), (1, true));
    });

    test('on: a rewrite the page asks about after it saw done still shows', () async {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final list = listProvider();
      final detail = ConversationDetailProvider(fetchConversationResult: (_) async => answer(row('writing')))
        ..conversationProvider = list;
      addTearDown(detail.dispose);
      final opened = row('done', summary: true);
      list.conversations = [opened];
      list.groupConversationsByDate();
      detail.selectedDate = list.groupedConversations.keys.single;
      detail.setCachedConversation(opened);
      expect(await detail.refreshConversation(), isTrue);
      expect(detail.conversationOrNull?.v3?.tileState, ConversationTileState.writing);
    });
  });
}
