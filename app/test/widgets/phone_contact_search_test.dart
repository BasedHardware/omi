import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/widgets/share_to_contacts_sheet.dart';
import 'package:omi/pages/phone_calls/phone_calls_page.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _FakePhoneCallProvider extends PhoneCallProvider {
  _FakePhoneCallProvider() : super.forTesting();

  @override
  bool get numbersLoaded => true;

  @override
  List<VerifiedPhoneNumber> get verifiedNumbers => const [
        VerifiedPhoneNumber(id: 'n1', isPrimary: true, phoneNumber: '+12025550100', verifiedAt: '2026-12-20T12:00:00Z')
      ];

  @override
  Future<void> loadVerifiedNumbers() async {}
}

Map<String, Object?> _contact(String id, String name, String number) => {
      'id': id,
      'displayName': name,
      'phones': [
        {
          'number': number,
          'label': {'label': 'mobile'},
        },
      ],
    };

Widget _app(Widget home) => MaterialApp(
      theme: buildOmiTheme(brightness: Brightness.dark),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: home,
    );

Future<void> _bootstrap(WidgetTester tester) async {
  SharedPreferences.setMockInitialValues({});
  await SharedPreferencesUtil.init();
  PlatformManager.initializeForLocalHarness();
  const channel = MethodChannel('flutter_contacts');
  final messenger = tester.binding.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(
      channel,
      (call) async => switch (call.method) {
            'permissions.request' => 'granted',
            'crud.getAll' => [
                _contact('a', 'Invented Person A', '(202) 555-0101'),
                _contact('b', 'Invented Person B', '+1 (202) 555-0199'),
              ],
            _ => null,
          });
  addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
}

void main() {
  testWidgets('phone contacts are found by number however it is punctuated', (tester) async {
    await _bootstrap(tester);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<PhoneCallProvider>(create: (_) => _FakePhoneCallProvider()),
        ChangeNotifierProvider(create: (_) => UsageProvider()),
      ],
      child: _app(const PhoneCallsPage()),
    ));
    await tester.pumpAndSettle();
    expect(find.text('Invented Person A'), findsOneWidget);

    for (final query in ['2025550101', '555-0101', '202 555 0101']) {
      await tester.enterText(find.byType(TextField), query);
      await tester.pumpAndSettle();
      expect(find.text('Invented Person A'), findsOneWidget, reason: query);
      expect(find.text('Invented Person B'), findsNothing, reason: query);
    }

    await tester.enterText(find.byType(TextField), '+1 202');
    await tester.pumpAndSettle();
    expect(find.text('Invented Person A'), findsNothing);
    expect(find.text('Invented Person B'), findsOneWidget);

    await tester.enterText(find.byType(TextField), '2025550142');
    await tester.pumpAndSettle();
    expect(find.text('Invented Person A'), findsNothing);
    expect(find.text('Invented Person B'), findsNothing);
  });

  testWidgets('share-to-contacts finds a number typed with brackets and dashes', (tester) async {
    await _bootstrap(tester);
    late BuildContext page;
    await tester.pumpWidget(_app(Scaffold(body: Builder(builder: (context) {
      page = context;
      return const SizedBox();
    }))));
    showShareToContactsBottomSheet(
      page,
      ServerConversation(id: 'c', createdAt: DateTime(2026, 12, 20), structured: Structured('Invented', '')),
    );
    await tester.pumpAndSettle();
    expect(find.text('Invented Person A'), findsOneWidget);

    await tester.enterText(find.byType(TextField), '(202) 555-0101');
    await tester.pumpAndSettle();
    expect(find.text('Invented Person A'), findsOneWidget);
    expect(find.text('Invented Person B'), findsNothing);
  });
}
