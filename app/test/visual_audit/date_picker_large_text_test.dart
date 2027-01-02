// The time row's width depends on the hour, so the registry alone draws its widest text only at some times of day.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/action_items/widgets/action_item_form_sheet.dart';

import '../../integration_test/visual_audit/harness.dart';

void main() {
  setUpAll(loadAuditFonts);

  testWidgets('a two-digit hour fits the date picker at the largest text size', (tester) async {
    tester.view.physicalSize = const Size(320, 568);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final nextYear = DateTime.now().year + 1;
    await tester.pumpWidget(MaterialApp(
      theme: ThemeData(fontFamily: 'Roboto'),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(textScaler: const TextScaler.linear(3.1)),
        child: child!,
      ),
      home: Scaffold(body: DateTimePickerSheet(initialDateTime: DateTime(nextYear, 3, 4, 12, 58))),
    ));
    await tester.pumpAndSettle();
    expect(find.textContaining('12:58'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
