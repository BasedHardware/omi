// The prompt slot leaves Today's first place to a locked row: no Connect an Agent above it.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/home/widgets/home_agent_card.dart';
import 'package:omi/ui/ui.dart';

Future<void> _mount(WidgetTester tester, {required bool lockedToday}) async {
  SharedPreferences.setMockInitialValues({'uid': 'owner'});
  await SharedPreferencesUtil.init();
  await tester.pumpWidget(MaterialApp(
    theme: buildOmiTheme(brightness: Brightness.light),
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: Scaffold(body: HomePromptSlot(lockedToday: lockedToday)),
  ));
  await tester.pump();
}

void main() {
  testWidgets('without a locked row the empty slot holds Connect an Agent', (tester) async {
    await _mount(tester, lockedToday: false);
    expect(find.byType(HomeAgentCard), findsOneWidget);
  });

  testWidgets('a locked row in Today leaves the slot empty', (tester) async {
    await _mount(tester, lockedToday: true);
    expect(find.byType(HomeAgentCard), findsNothing);
    expect(find.byType(HomePromptSlot), findsOneWidget);
  });
}
