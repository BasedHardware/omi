import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets/calendar_event_sheets.dart';

import 'ui/ui_test_app.dart';

class _UnreachableApiEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Detail extends ConversationDetailProvider {
  List<CalendarEventLink>? events;

  @override
  ServerConversation get conversation => ServerConversation(
        id: 'a',
        createdAt: DateTime(2026, 9, 20, 10),
        structured: Structured('Standup', 'Overview'),
        status: ConversationStatus.completed,
      );

  @override
  Future<List<CalendarEventLink>?> listCalendarEventsForPicker() async => events;
}

/// A page whose read failed says so and offers Try Again; it does not claim there is nothing.
void main() {
  const failed = 'Check your connection and try again.';

  setUpAll(() => Env.init(_UnreachableApiEnv()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('the calendar event picker, and its retry', (tester) async {
    final provider = _Detail();
    addTearDown(provider.dispose);
    await pumpUi(
      tester,
      ChangeNotifierProvider<ConversationDetailProvider>.value(
        value: provider,
        child: const Scaffold(body: CalendarEventPickerSheet()),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text(failed), findsOneWidget);
    expect(find.text('No calendar events found around this time.'), findsNothing);

    provider.events = [];
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(find.text('No calendar events found around this time.'), findsOneWidget);
  });
}
