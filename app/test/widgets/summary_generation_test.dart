import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversation_detail/widgets.dart';
import 'package:omi/pages/conversation_detail/widgets/summarized_apps_sheet.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/summary_fixtures.dart';

/// Records reprocess calls; each waits on [gate] when set.
class _Reprocess {
  final List<String?> appIds = [];
  final List<bool> forcedOmi = [];
  Completer<ReprocessResult>? gate;
  ReprocessResult result = const ReprocessFailed();

  Future<ReprocessResult> call(String id, {String? appId, bool requireSpeakerReceipt = false, bool forceOmi = false}) {
    appIds.add(appId);
    forcedOmi.add(forceOmi);
    return gate?.future ?? Future.value(result);
  }
}

Widget _summaryTab() => const Scaffold(
      body: CustomScrollView(slivers: [GetAppsWidgets()]),
    );

/// A page with a button that opens the template sheet.
Widget _sheetLauncher() => Scaffold(
      body: Builder(
        builder: (context) => Center(
          child: TextButton(onPressed: () => showSummarizedAppsSheet(context), child: const Text('open')),
        ),
      ),
    );

Future<void> _openSheet(WidgetTester tester) async {
  await tester.tap(find.text('open'));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 500));
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'defaultSummaryTemplateAppId:': ''});
    await SharedPreferencesUtil.init();
    OmiColors.active = OmiPalette.dark;
  });
  tearDown(() {
    OmiColors.active = OmiPalette.light;
  });

  group('empty state', () {
    testWidgets('an empty Summary tab offers Generate Summary', (tester) async {
      final provider = summaryProvider(summaryConversation());
      addTearDown(provider.dispose);
      await tester.pumpWidget(summaryHarness(provider, _summaryTab()));
      final l10n = summaryL10n(tester);
      expect(find.text(l10n.noSummaryForConversation), findsOneWidget);
      expect(find.text(l10n.generateSummary), findsOneWidget);
    });

    testWidgets('Generate Summary directly retries the default without installed templates', (tester) async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      final reprocess = _Reprocess();
      final provider = summaryProvider(summaryConversation(), reprocess: reprocess.call);
      addTearDown(provider.dispose);
      await tester.pumpWidget(summaryHarness(provider, _summaryTab()));
      final l10n = summaryL10n(tester);
      expect(reprocess.appIds, isEmpty);
      for (var attempt = 0; attempt < 3; attempt++) {
        await tester.tap(find.text(l10n.generateSummary));
        await tester.pumpAndSettle();
        expect(reprocess.appIds, hasLength(attempt + 1));
        expect(reprocess.appIds.last, 'omi-default-summary');
        expect(reprocess.forcedOmi.last, isFalse);
        expect(find.byType(SummarizedAppsBottomSheet), findsNothing);
      }
    });

    testWidgets('Generate Summary respects a saved template', (tester) async {
      final reprocess = _Reprocess();
      final provider =
          summaryProvider(summaryConversation(), reprocess: reprocess.call, catalog: [summaryApp('pg', 'Paul Graham')]);
      addTearDown(provider.dispose);
      expect(await provider.setPreferredSummarizationApp('pg'), isTrue);
      await tester.pumpWidget(summaryHarness(provider, _summaryTab()));
      await tester.tap(find.text(summaryL10n(tester).generateSummary));
      await tester.pumpAndSettle();
      expect(reprocess.appIds, ['pg']);
      expect(reprocess.forcedOmi, [false]);
    });
  });

  group('template sheet', () {
    testWidgets('the template picker waits for fetched templates before showing the built-in row', (tester) async {
      final fetches = SummaryTemplateFetches();
      final provider = summaryProvider(summaryConversation(), fetches: fetches);
      addTearDown(provider.dispose);
      await tester.pumpWidget(summaryHarness(provider, _sheetLauncher()));
      await _openSheet(tester);
      expect(find.byKey(const Key('dismissible_omi-default-summary')), findsNothing);
      fetches.enabled.single.complete([]);
      fetches.suggested.single.complete([]);
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('dismissible_omi-default-summary')), findsOneWidget);
    });
  });

  group('generating and results', () {
    testWidgets('the tab names the template it is summarizing with', (tester) async {
      final reprocess = _Reprocess()..gate = Completer();
      final provider = summaryProvider(
        summaryConversation(overview: 'Old summary'),
        reprocess: reprocess.call,
        catalog: [summaryApp('pg', 'Paul Graham')],
      );
      addTearDown(provider.dispose);
      await tester.pumpWidget(summaryHarness(provider, _summaryTab()));
      unawaited(provider.reprocessConversation(appId: 'pg'));
      await tester.pump();
      final l10n = summaryL10n(tester);
      expect(find.text(l10n.summarySummarizingWith('Paul Graham')), findsOneWidget);
      expect(find.text('Old summary'), findsNothing, reason: 'the summary being replaced is not shown');
      reprocess.gate!.complete(const ReprocessBusy());
      await tester.pump();
    });
  });

  testWidgets('a long title ends in an ellipsis at rest instead of being cut off', (tester) async {
    final provider =
        summaryProvider(summaryConversation(title: List.filled(12, 'Turn right at the next one').join(' ')));
    addTearDown(provider.dispose);
    await tester.pumpWidget(summaryHarness(
      provider,
      Scaffold(
        body: ConversationTitleField(
          style: OmiType.title1,
          controller: provider.titleController,
          focusNode: provider.titleFocusNode,
        ),
      ),
    ));
    final text = tester.widget<Text>(find.byKey(const Key('conversation_title_at_rest')));
    expect(text.maxLines, 3);
    expect(text.overflow, TextOverflow.ellipsis);
    await tester.tap(find.byType(ConversationTitleField));
    await tester.pump();
    expect(find.byKey(const Key('conversation_title_at_rest')), findsNothing, reason: 'editing shows the field');
  });
}
