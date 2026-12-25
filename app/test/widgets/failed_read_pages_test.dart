import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/apps/widgets/api_keys_widget.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets/calendar_event_sheets.dart';
import 'package:omi/pages/payments/payment_method_provider.dart';
import 'package:omi/pages/payments/payments_page.dart';
import 'package:omi/pages/settings/daily_summary_detail_page.dart';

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

  Future<void> settleRead(WidgetTester tester) async {
    for (var i = 0; i < 40 && find.text('Try Again').evaluate().isEmpty; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  testWidgets('a recap opened from its notification', (tester) async {
    await pumpUi(tester, const DailySummaryDetailPage(summaryId: 'summary-1'));
    await settleRead(tester);
    expect(find.text(failed), findsOneWidget);
    expect(find.text('Summary not found'), findsNothing);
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

  testWidgets('payment methods', (tester) async {
    final provider = PaymentMethodProvider()..statusFailed = true;
    addTearDown(provider.dispose);
    await pumpUi(
      tester,
      ChangeNotifierProvider<PaymentMethodProvider>.value(value: provider, child: const PaymentsPage()),
    );
    await settleRead(tester);
    expect(find.text(failed), findsOneWidget);
    expect(find.text('Not Connected'), findsNothing);
  });

  testWidgets('app API keys', (tester) async {
    final provider = AddAppProvider(listApiKeysServerFn: (_) async => throw Exception());
    addTearDown(provider.dispose);
    await pumpUi(
      tester,
      ChangeNotifierProvider<AddAppProvider>.value(
        value: provider,
        child: const Scaffold(body: SingleChildScrollView(child: ApiKeysWidget(appId: 'app_123'))),
      ),
    );
    await tester.pumpAndSettle();
    expect(provider.apiKeys, isEmpty);
    expect(find.text("Couldn't load API keys."), findsOneWidget);
    expect(find.text('No API keys yet'), findsNothing);
  });
}
