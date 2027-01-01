import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/goals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/action_items/widgets/goal_form_sheet.dart';
import 'package:omi/providers/goals_provider.dart';

Goal _goal(String id, String title, {double current = 3, double target = 10}) => Goal(
      id: id,
      title: title,
      goalType: 'numeric',
      targetValue: target,
      currentValue: current,
      minValue: 0,
      maxValue: target,
      isActive: true,
      createdAt: DateTime.utc(2026, 9, 1),
      updatedAt: DateTime.utc(2026, 9, 1),
    );

Widget _app(Widget Function(BuildContext) body) => MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: Scaffold(body: Builder(builder: body)),
    );

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'goal-user'});
    await SharedPreferencesUtil.init();
  });

  testWidgets('a staged goal delete hides it and Undo restores it in place', (tester) async {
    final provider =
        GoalsProvider(goalsFetcher: () async => [_goal('a', 'Read'), _goal('b', 'Run'), _goal('c', 'Save')]);
    addTearDown(provider.dispose);
    await provider.loadGoals();
    await tester.pump();

    await tester.pumpWidget(_app((context) => TextButton(
          onPressed: () => deleteGoalWithUndo(context, provider, provider.goals[1]),
          child: const Text('delete'),
        )));
    await tester.tap(find.text('delete'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.byType(AlertDialog), findsNothing, reason: 'goal deletes are Undo-only (D5)');
    expect(provider.goals.map((g) => g.id), ['a', 'c']);
    expect(provider.isGoalDeleteStaged('b'), isTrue);
    expect(find.text('Goal deleted'), findsOneWidget);

    await tester.tap(find.text('Undo'));
    await tester.pumpAndSettle();
    expect(provider.goals.map((g) => g.id), ['a', 'b', 'c']);
    expect(provider.isGoalDeleteStaged('b'), isFalse);
  });

  for (final edit in [
    (field: 'title', title: 'Walk farther', emoji: '🚶', current: 1.24, target: 10.26),
    (field: 'emoji', title: 'Walk', emoji: '🥾', current: 1.24, target: 10.26),
    (field: 'current', title: 'Walk', emoji: '🚶', current: 2.345, target: 10.26),
    (field: 'target', title: 'Walk', emoji: '🚶', current: 1.24, target: 12.345),
  ]) {
    testWidgets('editing only the goal ${edit.field} preserves untouched values', (tester) async {
      (String, double, double, String?)? saved;
      await tester.pumpWidget(_app((context) => TextButton(
            onPressed: () => showGoalFormSheet(
              context,
              goal: _goal('a', 'Walk', current: 1.24, target: 10.26),
              emojiChoices: const ['🚶', '🥾'],
              initialEmoji: '🚶',
              onSave: (title, current, target, emoji) {
                saved = (title, current, target, emoji);
                return true;
              },
            ),
            child: const Text('open'),
          )));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();

      switch (edit.field) {
        case 'title':
          await tester.enterText(find.widgetWithText(TextField, 'Walk'), edit.title);
        case 'emoji':
          await tester.tap(find.text(edit.emoji));
        case 'current':
          await tester.enterText(find.byType(TextField).at(1), edit.current.toString());
        case 'target':
          await tester.enterText(find.byType(TextField).at(2), edit.target.toString());
      }
      await tester.pump();
      await tester.tap(find.byKey(const Key('goal_save_button')));
      await tester.pumpAndSettle();

      expect(saved, (edit.title, edit.current, edit.target, edit.emoji));
    });
  }

  /// Types both numbers into the sheet ([goal] null: a new goal), taps Save, and returns what was saved.
  Future<(double, double)?> saveTyped(WidgetTester tester, String current, String target, {Goal? goal}) async {
    (double, double)? saved;
    await tester.pumpWidget(_app((context) => TextButton(
          onPressed: () => showGoalFormSheet(
            context,
            goal: goal,
            onSave: (title, current, target, emoji) {
              saved = (current, target);
              return true;
            },
          ),
          child: const Text('open'),
        )));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).at(0), 'Weight');
    await tester.enterText(find.byType(TextField).at(1), current);
    await tester.enterText(find.byType(TextField).at(2), target);
    await tester.pump();
    await tester.tap(find.byKey(const Key('goal_save_button')));
    await tester.pumpAndSettle();
    return saved;
  }

  testWidgets('editing a goal saves numbers typed with a decimal comma', (tester) async {
    expect(await saveTyped(tester, '7,5', '82,5', goal: _goal('a', 'Weight')), (7.5, 82.5));
  });

  for (final (typed, expected) in [
    // Already understood: a point is always the decimal sign.
    ('10.26', 10.26),
    ('1.234', 1.234),
    ('1000', 1000.0),
    // Decimal comma.
    ('82,5', 82.5),
    ('82,', 82.0),
    ('0,125', 0.125),
    ('12,3456', 12.3456),
    // Thousands separators.
    ('1,000', 1000.0),
    ('1,000,000', 1000000.0),
    ('1.000.000', 1000000.0),
    ('1,00,000', 100000.0),
    ('12,34,56,789.25', 123456789.25),
    ('1 234 567,89', 1234567.89),
    ('10 000', 10000.0),
    // Both: the last separator is the decimal sign.
    ('1.000,5', 1000.5),
    ('1,000.5', 1000.5),
    ('1\u00a0000,5', 1000.5),
    ('1\u202f000,5', 1000.5),
    // Left empty: the new-goal default stays.
    ('', 100.0),
  ]) {
    testWidgets('a new goal typed with target "$typed" is saved with $expected', (tester) async {
      expect(await saveTyped(tester, '0', typed), (0.0, expected));
    });
  }

  // One comma before exactly three digits: the phone's region decides, not the app language (English here).
  for (final (device, typed, expected) in [
    (const Locale('en', 'US'), '42,195', 42195.0),
    (const Locale.fromSubtags(languageCode: 'en', scriptCode: 'Latn', countryCode: 'US'), '42,195', 42195.0),
    (const Locale('en', 'DE'), '82,5', 82.5),
    (const Locale('en', 'DE'), '0,125', 0.125),
    (const Locale('en', 'DE'), '1.000,50', 1000.5),
    (const Locale('de', 'DE'), '42,195', 42.195),
    (const Locale('pt', 'BR'), '1,000', 1.0),
    (const Locale.fromSubtags(languageCode: 'sr', scriptCode: 'Latn', countryCode: 'RS'), '-1,234', -1.234),
    // Not ambiguous, so the same everywhere.
    (const Locale('de', 'DE'), '1,000,000', 1000000.0),
    (const Locale('de', 'DE'), '1,000.5', 1000.5),
    // A locale without number data reads it as thousands.
    (const Locale('tlh'), '42,195', 42195.0),
  ]) {
    testWidgets('a target "$typed" on a $device phone is saved with $expected', (tester) async {
      tester.platformDispatcher.localeTestValue = device;
      addTearDown(tester.platformDispatcher.clearLocaleTestValue);
      expect(await saveTyped(tester, '0', typed), (0.0, expected));
    });
  }

  for (final (device, typed, corrected) in [
    (const Locale('en', 'DE'), '42,195', '42.195'),
    (const Locale('en', 'FR'), '1,000', '1000'),
    (const Locale('fr', 'US'), '1,000', '1000'),
    (const Locale('de', 'GB'), '42,195', '42195'),
  ]) {
    testWidgets('ambiguous "$typed" on $device waits for an unambiguous value', (tester) async {
      tester.platformDispatcher.localeTestValue = device;
      addTearDown(tester.platformDispatcher.clearLocaleTestValue);
      expect(await saveTyped(tester, '0', typed), isNull);
      expect(find.byKey(const Key('goal_save_failed')), findsOneWidget);
      expect(find.text(typed), findsOneWidget);
      await tester.enterText(find.byType(TextField).at(2), corrected);
      await tester.tap(find.byKey(const Key('goal_save_button')));
      await tester.pumpAndSettle();
      expect(find.byType(GoalFormSheet), findsNothing);
    });
  }

  for (final typed in ['1,2,3', '1.5,3', '1 5', '1.2 345', '1,234,56,789', '1 234,567.8', 'abc', 'NaN', '1e999']) {
    testWidgets('"$typed" is no number: nothing is saved and the sheet says so', (tester) async {
      expect(await saveTyped(tester, '0', typed), isNull);
      expect(find.byKey(const Key('goal_save_failed')), findsOneWidget);
      expect(find.text(typed), findsOneWidget, reason: 'the sheet stays open with what was typed');

      await tester.enterText(find.byType(TextField).at(2), '82,5');
      await tester.tap(find.byKey(const Key('goal_save_button')));
      await tester.pumpAndSettle();
      expect(find.byType(GoalFormSheet), findsNothing);
    });
  }

  testWidgets('an unreadable current value is not saved either', (tester) async {
    expect(await saveTyped(tester, '1,2,3', '10', goal: _goal('a', 'Weight')), isNull);
    expect(find.byKey(const Key('goal_save_failed')), findsOneWidget);
  });

  testWidgets('the goal sheet asks before discarding an edited title', (tester) async {
    String? saved;
    await tester.pumpWidget(_app((context) => TextButton(
          onPressed: () => showGoalFormSheet(
            context,
            goal: _goal('a', 'Read books'),
            onSave: (title, current, target, emoji) {
              saved = title;
              return true;
            },
          ),
          child: const Text('open'),
        )));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(find.text('Edit Goal'), findsOneWidget);

    await tester.enterText(find.widgetWithText(TextField, 'Read books'), 'Read 12 books');
    await tester.pump();
    await tester.tap(find.byTooltip('Close'));
    await tester.pumpAndSettle();
    expect(find.text('Discard Changes?'), findsOneWidget);
    await tester.tap(find.text('Keep Editing'));
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const Key('goal_save_button')));
    await tester.pumpAndSettle();
    expect(saved, 'Read 12 books');
    expect(find.text('Edit Goal'), findsNothing);
  });
}
