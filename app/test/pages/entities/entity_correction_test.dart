import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/entities/entity_page.dart';
import 'package:omi/ui/ui.dart';

void main() {
  testWidgets('a correction cannot be left while it sends, so a late failure is seen', (tester) async {
    final answer = Completer<ApiResult<void>>();
    await tester.pumpWidget(
      MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: EntityPage(
          entityId: 'person:a',
          load: (_) async =>
              const ApiSuccess(EntityPageData(entityId: 'person:a', type: EntityType.person, name: 'Sam')),
          sendCorrection: (_, __) => answer.future,
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byIcon(Icons.edit_outlined));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('entity_correction_text')), 'Sam moved to Lisbon.');
    await tester.pump();
    await tester.tap(find.text('Save'));
    await tester.pump(const Duration(milliseconds: 100));

    await tester.tapAt(const Offset(20, 20)); // the scrim
    await tester.pump(const Duration(milliseconds: 500));
    await tester.tap(find.byType(OmiCloseButton));
    await tester.pump(const Duration(milliseconds: 500));
    answer.complete(const ApiFailure<void>(ApiProblem(ApiProblemKind.transport)));
    await tester.pumpAndSettle();
    expect(find.text('Sam moved to Lisbon.').hitTestable(), findsOneWidget);
    expect(find.text('Couldn’t send your correction. Try again.').hitTestable(), findsOneWidget);

    await tester.tap(find.byType(OmiCloseButton));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('entity_correction_text')), findsNothing, reason: 'after the answer it closes');
  });

  testWidgets('a correction that did not send stays in the sheet and can be sent again', (tester) async {
    final sent = <String>[];
    ApiResult<void> reply = const ApiFailure<void>(ApiProblem(ApiProblemKind.transport));
    await tester.pumpWidget(
      MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: EntityPage(
          entityId: 'person:a',
          load: (_) async =>
              const ApiSuccess(EntityPageData(entityId: 'person:a', type: EntityType.person, name: 'Sam')),
          sendCorrection: (_, text) async {
            sent.add(text);
            return reply;
          },
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byIcon(Icons.edit_outlined));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('entity_correction_text')), 'Sam moved to Lisbon.');
    await tester.pump();
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();

    expect(find.text('Sam moved to Lisbon.'), findsOneWidget, reason: 'typed text must survive a failed send');
    expect(find.text('Couldn’t send your correction. Try again.').hitTestable(), findsOneWidget);

    reply = const ApiSuccess<void>(null);
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(sent, ['Sam moved to Lisbon.', 'Sam moved to Lisbon.']);
    expect(find.byKey(const Key('entity_correction_text')), findsNothing);
  });
}
