import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/action_items/widgets/action_item_form_sheet.dart';
import 'package:omi/pages/chat/widgets/chat_starters.dart';
import 'package:omi/pages/memories/widgets/memory_dialog.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _Tasks extends ActionItemsProvider {
  _Tasks()
      : super(
          getActionItems: ({
            int limit = 50,
            int offset = 0,
            bool? completed,
            String? conversationId,
            DateTime? startDate,
            DateTime? endDate,
            DateTime? dueStartDate,
            DateTime? dueEndDate,
          }) async =>
              const ActionItemsResponse(actionItems: [], hasMore: false),
        );
  Completer<ActionItemWithMetadata?> result = Completer();
  int writes = 0;
  DateTime? savedDueDate;

  @override
  Future<ActionItemWithMetadata?> createActionItem({
    required String description,
    DateTime? dueAt,
    String? conversationId,
    bool completed = false,
    String? idempotencyKey,
    String? workstreamId,
  }) {
    writes++;
    savedDueDate = dueAt;
    return result.future;
  }
}

Widget _app(Widget child) => MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: child),
    );

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  testWidgets('starters suit available data, stay editable, and fit large text', (tester) async {
    tester.view.physicalSize = const Size(320, 568);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    String? selected;
    for (final hasData in [false, true]) {
      await tester.pumpWidget(
        _app(
          MediaQuery(
            data: const MediaQueryData(textScaler: TextScaler.linear(2)),
            child: ChatSuggestions(
              hasExistingData: hasData,
              isConnected: true,
              onSelected: (value) => selected = value,
            ),
          ),
        ),
      );
      final key = Key(hasData ? 'chat_starter_decide' : 'chat_starter_goal');
      await tester.ensureVisible(find.byKey(key));
      await tester.tap(find.byKey(key));
      expect(selected, hasData ? 'What did I decide today?' : 'Help me set a goal');
      expect(find.text(hasData ? 'What can you do for me?' : 'What did I decide today?'), findsNothing);
      expect(tester.takeException(), isNull);
    }
    await tester.pumpWidget(_app(ChatSuggestions(hasExistingData: true, isConnected: false, onSelected: (_) {})));
    expect(find.byType(OutlinedButton), findsNothing);
  });

  testWidgets('empty or whitespace memory cannot be saved', (tester) async {
    final memories = MemoriesProvider();
    addTearDown(memories.dispose);
    await tester.pumpWidget(_app(MemoryDialog(provider: memories)));
    final save = find.byKey(const Key('memory_save_button'));
    expect(tester.widget<OmiButton>(save).onPressed, isNull);
    await tester.enterText(find.byKey(const Key('memory_content_field')), '   ');
    await tester.pump();
    expect(tester.widget<OmiButton>(save).onPressed, isNull);
    await tester.enterText(find.byKey(const Key('memory_content_field')), 'I prefer morning meetings.');
    await tester.pump();
    expect(tester.widget<OmiButton>(save).onPressed, isNotNull);
  });

  testWidgets('task character counter shows only in the last 10% of the limit', (tester) async {
    final tasks = _Tasks();
    addTearDown(tasks.dispose);
    await tester.pumpWidget(
      ChangeNotifierProvider<ActionItemsProvider>.value(
        value: tasks,
        child: _app(
          Builder(
            builder: (context) => TextButton(
              onPressed: () => showModalBottomSheet(
                context: context,
                isScrollControlled: true,
                builder: (_) => const ActionItemFormSheet(),
              ),
              child: const Text('Open'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    final field = find.byKey(const Key('task_description'));
    await tester.enterText(field, 'a' * 3685);
    await tester.pump();
    expect(find.byKey(const Key('task_character_count')), findsNothing);
    await tester.enterText(field, 'a' * 3686);
    await tester.pump();
    expect(find.text('3686/4096'), findsOneWidget);
  });

  testWidgets('task awaits save, prevents duplicates, retains a rejected draft and retries', (tester) async {
    final tasks = _Tasks();
    addTearDown(tasks.dispose);
    await tester.pumpWidget(
      ChangeNotifierProvider<ActionItemsProvider>.value(
        value: tasks,
        child: _app(
          Builder(
            builder: (context) => TextButton(
              onPressed: () => showModalBottomSheet(
                context: context,
                isScrollControlled: true,
                builder: (_) => const ActionItemFormSheet(),
              ),
              child: const Text('Open'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    final save = find.byKey(const Key('task_save_button'));
    expect(tester.widget<OmiButton>(save).onPressed, isNull);
    await tester.enterText(find.byKey(const Key('task_description')), 'Send notes');
    await tester.pump();
    // The counter stays out of the way until the last 10% of the limit.
    expect(find.byKey(const Key('task_character_count')), findsNothing);
    await tester.tap(find.byKey(const Key('task_quick_date_1')));
    await tester.pump();
    await tester.tap(save);
    await tester.pump();
    await tester.tap(save);
    expect(tasks.writes, 1);
    expect(find.byType(ActionItemFormSheet), findsOneWidget);
    expect(find.text('Task created'), findsNothing);
    final tomorrow = DateTime.now().add(const Duration(days: 1));
    expect(tasks.savedDueDate!.day, tomorrow.day);
    tasks.result.complete(null);
    await tester.pumpAndSettle();
    expect(find.text('Failed to create task'), findsOneWidget);
    expect(tester.widget<TextField>(find.byKey(const Key('task_description'))).controller!.text, 'Send notes');
    tasks.result = Completer();
    await tester.tap(save);
    await tester.pump();
    tasks.result.complete(const ActionItemWithMetadata(id: 'saved', description: 'Send notes', completed: false));
    await tester.pumpAndSettle();
    expect(tasks.writes, 2);
    expect(find.byType(ActionItemFormSheet), findsNothing);
    expect(find.text('Task created'), findsOneWidget);
  });
}
