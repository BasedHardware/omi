import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/widgets/merge_action_bar.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';

Map<String, dynamic> fixture(String name) =>
    jsonDecode(File('../contracts/parity/conversation_$name.json').readAsStringSync()) as Map<String, dynamic>;

ServerConversation row(String id) =>
    ServerConversation(id: id, createdAt: DateTime.utc(2026), structured: Structured(id, 'Test result'));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('merge visibility follows conversation selection', (tester) async {
    final data = fixture('selection');
    final provider = ConversationProvider(isSignedIn: () => true)
      ..conversations = (data['ids'] as List).cast<String>().map(row).toList();
    addTearDown(provider.dispose);
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: provider,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(body: MergeActionBar()),
      ),
    ));
    await tester.pumpAndSettle();
    final merge = find.byKey(const Key('selection_bar_merge'));
    expect(merge, findsNothing);
    expect(data['steps'], isNotEmpty);
    for (final step in data['steps'] as List) {
      switch (step['action']) {
        case 'enter':
          provider.enterSelectionMode();
          provider.toggleConversationSelection(step['id']);
        case 'toggle':
          provider.toggleConversationSelection(step['id']);
        case 'cancel':
          await tester.tap(find.text('Cancel'));
        default:
          fail('Unknown selection action $step');
      }
      await tester.pumpAndSettle();
      expect(provider.selectedConversationIds, unorderedEquals(step['selected']));
      if (step['merge'] == 'hidden') {
        expect(merge, findsNothing);
      } else {
        expect(merge, findsOneWidget);
        expect(tester.widget<OmiButton>(merge).onPressed == null ? 'disabled' : 'enabled', step['merge']);
      }
    }
  });

  test('search retains hits on failure and clears them on empty success', () async {
    final steps = fixture('search')['steps'] as List;
    expect(steps, isNotEmpty);
    final provider = ConversationProvider(
      isSignedIn: () => true,
      conversationSearchResultFetcher: (query,
          {page, limit, required includeDiscarded, startDate, endDate, speakerId}) async {
        final step = steps.singleWhere((s) => s['query'] == query);
        if (step['status'] != 200) return ConversationSearchResult.failure(statusCode: step['status']);
        return ConversationSearchResult(
          items: [for (final item in step['items']) row(item['id'])],
          currentPage: 1,
          totalPages: 1,
          outcome: ConversationSearchResultOutcome.success,
        );
      },
    );
    addTearDown(provider.dispose);
    for (final step in steps) {
      await provider.searchConversations(step['query']);
      expect(provider.lastSearchResult!.isSuccess, !step['error']);
      if (step['error']) expect(provider.lastSearchResult!.statusCode, step['status']);
      expect(provider.isFetchingConversations, isFalse);
      expect(provider.searchedConversations.map((item) => item.id), step['visible']);
    }
  });
}
