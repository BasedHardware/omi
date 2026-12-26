import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/conversation_open.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/memories/widgets/memory_item.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/usage_provider.dart';

/// Taps the conversation button of a memory whose reads end in [answers], one after the other.
Future<List<String>> _tapLink(WidgetTester tester, List<ConversationOpen> answers) async {
  final asked = <String>[];
  final provider = MemoriesProvider();
  addTearDown(provider.dispose);
  final memory = Memory(
    id: 'm1',
    uid: 'u1',
    content: 'Likes hiking',
    category: MemoryCategory.system,
    createdAt: DateTime.utc(2026, 8, 23),
    updatedAt: DateTime.utc(2026, 8, 23),
    visibility: MemoryVisibility.private,
    conversationId: 'c1',
  );
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>(
      create: (_) => UsageProvider(),
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: MemoryItem(
            memory: memory,
            provider: provider,
            onTap: (_, __, ___) {},
            conversationById: (id) async {
              asked.add(id);
              return answers[asked.length - 1];
            },
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.byTooltip('Open conversation'));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 500));
  await tester.pump(const Duration(milliseconds: 500));
  return asked;
}

void main() {
  for (final (answer, text) in <(ConversationOpen, String)>[
    (const ConversationOpenUnreachable(), "Can't connect right now."),
    (const ConversationOpenGone(), 'That conversation was deleted.'),
    (const ConversationOpenLocked(), 'Upgrade to open this one.'),
    (const ConversationOpenOlderThanPlan(), 'Older than 30 days'),
  ]) {
    testWidgets('a memory link says what happened: $text', (tester) async {
      await _tapLink(tester, [answer]);
      expect(find.text(text), findsOneWidget);
      expect(find.text('Try Again'), answer is ConversationOpenUnreachable ? findsOneWidget : findsNothing);
      await tester.pump(const Duration(seconds: 9));
    });
  }

  testWidgets('Try Again reads the conversation again', (tester) async {
    final asked = await _tapLink(tester, const [ConversationOpenUnreachable(), ConversationOpenGone()]);
    await tester.tap(find.text('Try Again'));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    expect(asked, ['c1', 'c1']);
    expect(find.text('That conversation was deleted.'), findsOneWidget);
    expect(find.text("Can't connect right now."), findsNothing);
    await tester.pump(const Duration(seconds: 9));
  });
}
