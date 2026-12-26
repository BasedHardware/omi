import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/schema/capture_group.dart';
import 'package:omi/pages/conversation_detail/capture_group_separation.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/conversation_actions.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/pages/conversations/widgets/date_list_item.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';

ServerConversation _conversation(
  String id, {
  String title = 'Standup notes',
  bool discarded = false,
  DateTime? startedAt,
  DateTime? finishedAt,
}) {
  return ServerConversation(
    id: id,
    createdAt: DateTime(2026, 9, 20, 10),
    startedAt: startedAt,
    finishedAt: finishedAt,
    structured: Structured(title, 'Overview'),
    status: ConversationStatus.completed,
    discarded: discarded,
  );
}

void main() {
  late List<String> deleted;
  late ConversationProvider provider;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-owner'});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    deleted = [];
    provider = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
      isSignedIn: () => true,
    );
    provider.conversationDeleteFetcherOverride = (id) async {
      deleted.add(id);
      return true;
    };
  });

  tearDown(() => provider.dispose());

  Future<void> pump(WidgetTester tester, Widget child) {
    return tester.pumpWidget(
      ChangeNotifierProvider<ConversationProvider>.value(
        value: provider,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(body: child),
        ),
      ),
    );
  }

  Widget deleteButton(List<ServerConversation> conversations) => Builder(
        builder: (context) => TextButton(
          onPressed: () => deleteConversationsWithUndo(context, conversations),
          child: const Center(child: Text('delete')),
        ),
      );

  group('delete with Undo (D5)', () {
    testWidgets('Undo restores the conversation and nothing is deleted on the server', (tester) async {
      final a = _conversation('a');
      provider.conversations = [a];
      await pump(tester, deleteButton([a]));

      await tester.tap(find.text('delete'));
      await tester.pumpAndSettle();
      expect(provider.conversations, isEmpty);
      expect(find.text('Conversation deleted'), findsOneWidget);

      await tester.tap(find.text('Undo'));
      await tester.pumpAndSettle();

      expect(provider.conversations.map((c) => c.id), ['a']);
      await tester.pump(const Duration(seconds: 10));
      expect(deleted, isEmpty);
    });

    testWidgets('the delete is sent when the toast times out', (tester) async {
      final a = _conversation('a');
      provider.conversations = [a];
      await pump(tester, deleteButton([a]));

      await tester.tap(find.text('delete'));
      await tester.pumpAndSettle();
      await tester.pump(OmiFeedbackTiming.undo);
      await tester.pumpAndSettle();

      // The toast closed without Undo, before the provider's own window ran out.
      expect(deleted, ['a']);
    });

    testWidgets('a refused delete restores the row and shows an error', (tester) async {
      final a = _conversation('a');
      provider.conversations = [a];
      provider.conversationDeleteFetcherOverride = (_) async => false;
      await pump(
        tester,
        Consumer<ConversationProvider>(
          builder: (_, current, __) => current.conversations.isEmpty ? const SizedBox.shrink() : deleteButton([a]),
        ),
      );

      await tester.tap(find.text('delete'));
      await tester.pumpAndSettle();
      expect(find.text('delete'), findsNothing);

      await tester.pump(OmiFeedbackTiming.undo);
      await tester.pumpAndSettle();

      expect(provider.conversations.map((c) => c.id), ['a']);
      expect(find.text('Unable to Delete Conversation'), findsOneWidget);
    });

    testWidgets('a bulk delete shows one toast that counts and restores them all', (tester) async {
      final a = _conversation('a');
      final b = _conversation('b');
      provider.conversations = [a, b];
      await pump(tester, deleteButton([a, b]));

      await tester.tap(find.text('delete'));
      await tester.pumpAndSettle();
      expect(find.text('2 conversations deleted'), findsOneWidget);

      await tester.tap(find.text('Undo'));
      await tester.pumpAndSettle();
      expect(provider.conversations.map((c) => c.id).toSet(), {'a', 'b'});
    });

    testWidgets('a bulk delete sends its server deletes one at a time', (tester) async {
      // The server answers overlapping deletes on one account with 409.
      final rows = ['a', 'b', 'c', 'd'].map(_conversation).toList();
      final responses = <String, Completer<bool>>{};
      var inFlight = 0;
      var maxInFlight = 0;
      provider.conversationDeleteFetcherOverride = (id) {
        deleted.add(id);
        maxInFlight = max(maxInFlight, ++inFlight);
        return (responses[id] = Completer<bool>()).future.whenComplete(() => inFlight--);
      };
      provider.conversations = [...rows];
      await pump(tester, deleteButton(rows));

      await tester.tap(find.text('delete'));
      await tester.pumpAndSettle();
      await tester.pump(OmiFeedbackTiming.undo);
      await tester.pumpAndSettle();

      for (final row in rows) {
        expect(deleted.last, row.id);
        expect(inFlight, 1);
        responses[row.id]!.complete(true);
        await tester.pumpAndSettle();
      }
      expect(deleted, ['a', 'b', 'c', 'd']);
      expect(maxInFlight, 1);
      expect(provider.conversations, isEmpty);
    });
  });

  testWidgets('long-press opens one context menu with multi-select as an entry', (tester) async {
    final a = _conversation('a');
    provider.conversations = [a];
    await pump(tester, ConversationListItem(conversation: a, date: DateTime(2026, 9, 20), conversationIdx: 0));

    await tester.longPress(find.byType(ConversationListItem));
    await tester.pumpAndSettle();

    const groupedOnly = {ConversationRowAction.recordings, ConversationRowAction.separate};
    for (final action in ConversationRowAction.values) {
      expect(
        find.byKey(ValueKey('conversation_action_${action.name}')),
        groupedOnly.contains(action) ? findsNothing : findsOneWidget,
        reason: action.name,
      );
    }
    expect(provider.isSelectionModeActive, isFalse);

    await tester.tap(find.byKey(const ValueKey('conversation_action_select')));
    await tester.pumpAndSettle();
    expect(provider.isSelectionModeActive, isTrue);
    expect(provider.isConversationSelected('a'), isTrue);
  });

  testWidgets('a row for an event several devices recorded offers Recordings and Separate…', (tester) async {
    final grouped = ServerConversation(
      id: 'a',
      createdAt: DateTime(2026, 9, 20, 10),
      structured: Structured('Design review', 'Overview'),
      status: ConversationStatus.completed,
      captureGroup: const CaptureGroup(
        id: 'event-1',
        primaryId: 'a',
        members: [
          CaptureGroupMember(id: 'a', source: 'desktop'),
          CaptureGroupMember(id: 'b', source: 'omi'),
        ],
      ),
    );
    provider.conversations = [grouped];
    await pump(tester, ConversationListItem(conversation: grouped, date: DateTime(2026, 9, 20), conversationIdx: 0));

    await tester.longPress(find.byType(ConversationListItem));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('conversation_action_recordings')), findsOneWidget);
    expect(find.byKey(const ValueKey('conversation_action_separate')), findsOneWidget);

    // One other recording: Separate… goes straight to the page's confirmation, naming the pendant.
    await tester.tap(find.byKey(const ValueKey('conversation_action_separate')));
    await tester.pumpAndSettle();
    expect(find.text('Separate this recording?'), findsOneWidget);
    expect(find.textContaining('Pendant'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
  });

  testWidgets('Separate… from a grouped row separates on confirm and reloads the list', (tester) async {
    final separated = <String>[];
    rowSeparationController = () => CaptureGroupSeparationController(
          separate: (id) async {
            separated.add(id);
            return CaptureGroupSeparationResult.separated;
          },
        );
    addTearDown(() => rowSeparationController = CaptureGroupSeparationController.new);
    final grouped = ServerConversation(
      id: 'a',
      createdAt: DateTime(2026, 9, 20, 10),
      structured: Structured('Design review', 'Overview'),
      status: ConversationStatus.completed,
      captureGroup: const CaptureGroup(
        id: 'event-1',
        primaryId: 'a',
        members: [
          CaptureGroupMember(id: 'a', source: 'desktop'),
          CaptureGroupMember(id: 'b', source: 'omi'),
        ],
      ),
    );
    provider.conversations = [grouped];
    await pump(tester, ConversationListItem(conversation: grouped, date: DateTime(2026, 9, 20), conversationIdx: 0));
    await tester.longPress(find.byType(ConversationListItem));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('conversation_action_separate')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Separate').last);
    await tester.pumpAndSettle();
    expect(separated, ['b'], reason: 'the other recording, never the row itself');
  });

  testWidgets('Share on a private row asks before making it public', (tester) async {
    final a = _conversation('a');
    provider.conversations = [a];
    await pump(tester, ConversationListItem(conversation: a, date: DateTime(2026, 9, 20), conversationIdx: 0));
    await tester.longPress(find.byType(ConversationListItem));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('conversation_action_share')));
    await tester.pumpAndSettle();
    expect(find.text('Anyone with the link can view'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(a.visibility, isNot(ConversationVisibility.shared));
  });

  group('row titles (hub audit #21)', () {
    testWidgets('a blank title uses its recording date; a discarded one says so with its length', (tester) async {
      late BuildContext captured;
      await pump(tester, Builder(builder: (context) => (captured = context, const SizedBox()).$2));

      final blankTitle = _conversation('a', title: '  ');
      expect(
        conversationRowTitle(captured, blankTitle),
        OmiDateFormat.of(captured).dateTime(blankTitle.createdAt.toLocal()),
      );
      final start = DateTime(2026, 9, 20, 10);
      final discarded = _conversation(
        'b',
        discarded: true,
        startedAt: start,
        finishedAt: start.add(const Duration(seconds: 12)),
      );
      expect(conversationRowTitle(captured, discarded), 'Discarded · 12s');
    });
  });

  testWidgets('today gets a day header (hub audit #16)', (tester) async {
    await pump(tester, DateListItem(date: DateTime.now(), isFirst: true));
    expect(find.text('Today'), findsOneWidget);
  });
}
