import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/widgets/share_to_contacts_sheet.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

const _contactsChannel = MethodChannel('flutter_contacts');

Map<String, Object?> _contact(int i) => {
      'id': 'c$i',
      'displayName': 'Invented Person ${String.fromCharCode(65 + i)}',
      'phones': [
        {
          'number': '+1202555010$i',
          'label': {'label': 'mobile'},
        },
      ],
    };

void main() {
  testWidgets('searching on a short window: the field keeps focus, results are in reach, Share comes back',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(
        _contactsChannel,
        (call) async => switch (call.method) {
              'permissions.request' => 'granted',
              'crud.getAll' => [for (var i = 0; i < 9; i++) _contact(i)],
              _ => null,
            });
    addTearDown(() => messenger.setMockMethodCallHandler(_contactsChannel, null));
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(445, 626);
    addTearDown(tester.view.reset);

    late BuildContext page;
    await tester.pumpWidget(MaterialApp(
      theme: buildOmiTheme(brightness: Brightness.dark),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: Builder(builder: (context) {
        page = context;
        return const SizedBox();
      })),
    ));
    showShareToContactsBottomSheet(
      page,
      ServerConversation(id: 'c', createdAt: DateTime(2026, 12, 20), structured: Structured('Invented', '')),
    );
    await tester.pumpAndSettle();
    final share = find.byType(OmiButton);
    expect(find.text('Invented Person A'), findsOneWidget);
    expect(share, findsOneWidget);

    await tester.tap(find.byType(TextField));
    tester.view.viewInsets = const FakeViewPadding(bottom: 306);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull, reason: 'no overflow');
    tester.testTextInput.enterText('Person C');
    await tester.pumpAndSettle();
    expect(find.text('Person C'), findsOneWidget, reason: 'the field kept its focus as the layout changed');
    expect(share, findsNothing);
    await tester.ensureVisible(find.text('Invented Person C'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Invented Person C'));
    await tester.pumpAndSettle();

    tester.view.viewInsets = FakeViewPadding.zero;
    await tester.pumpAndSettle();
    expect(find.byIcon(Icons.check), findsOneWidget);
    expect(find.widgetWithText(OmiButton, 'Share with 1 contact').hitTestable(), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
