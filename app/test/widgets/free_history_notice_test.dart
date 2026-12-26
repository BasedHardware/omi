/// The notice that older notes will be hidden: one button, in the reader's language, with one date.
library;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/announcement.dart';
import 'package:omi/pages/announcements/announcement_dialog.dart';
import 'package:omi/pages/announcements/free_history_notice.dart';

Announcement _notice({Object? startsOn = '2027-01-18'}) => Announcement.fromJson({
      'id': freeHistoryNoticeId,
      'type': 'announcement',
      'created_at': '2027-01-02T00:00:00Z',
      'active': true,
      'content': {'title': 'Server title', 'body': 'Server body', 'starts_on': startsOn, 'days': 30},
    });

void main() {
  AnnouncementOutcome? outcome;

  Future<void> open(WidgetTester tester, {String locale = 'en', Object? startsOn = '2027-01-18'}) async {
    outcome = null;
    await tester.pumpWidget(
      MaterialApp(
        locale: Locale(locale),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () async => outcome = await showFreeHistoryNotice(context, _notice(startsOn: startsOn)),
              child: const Text('show'),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('show'));
    await tester.pumpAndSettle();
  }

  testWidgets('says what happens and when, and OK is the one answer that counts as told', (tester) async {
    await open(tester);
    expect(find.text('Older notes will need Pro'), findsOneWidget);
    expect(
        find.textContaining('Starting January 18, the free plan shows notes from the last 30 days.'), findsOneWidget);
    expect(find.textContaining('in Settings, under Data & Privacy.'), findsOneWidget);
    expect(find.text('Not Now'), findsNothing);
    expect(find.byTooltip('Close'), findsNothing);

    await tester.tapAt(const Offset(5, 5));
    await tester.pumpAndSettle();
    expect(outcome, isNull);

    await tester.tap(find.text('OK'));
    await tester.pumpAndSettle();
    expect(outcome!.marksSeen, isTrue);
  });

  testWidgets('system back is not an answer', (tester) async {
    await open(tester);
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(outcome, AnnouncementOutcome.none);
    expect(outcome!.marksSeen, isFalse);
  });

  for (final (locale, date) in [('de', '18. Januar'), ('ru', '18 января'), ('ja', '1月18日'), ('es', '18 de enero')]) {
    testWidgets('$locale writes the date its own way', (tester) async {
      await open(tester, locale: locale);
      expect(find.textContaining(date), findsOneWidget);
      expect(find.textContaining('January'), findsNothing);
    });
  }

  testWidgets('without a date it shows the server text', (tester) async {
    await open(tester, startsOn: null);
    expect(find.text('Server title'), findsOneWidget);
    expect(find.text('Server body'), findsOneWidget);
  });
}
