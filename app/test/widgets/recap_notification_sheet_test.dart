// The in-context notification ask on Home: the reader's latest recap, one button that asks the
// system (or opens Settings when only Settings can), Not Now, and the recap card opens the recap.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/widgets/recap_notification_sheet.dart';
import 'package:omi/services/notifications/recap_notification_ask.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/daily_summary_fixtures.dart';

void main() {
  late List<(String, Map<String, dynamic>)> events;
  late int requests;
  late int settingsOpened;
  late bool allow;
  late bool throwOnRequest;
  RecapNotificationOutcome? outcome;

  setUp(() {
    events = [];
    requests = 0;
    settingsOpened = 0;
    allow = true;
    throwOnRequest = false;
    outcome = null;
  });

  Future<void> pumpAsk(WidgetTester tester, OmiPermissionStatus status) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.light);
    await tester.pumpWidget(MaterialApp(
      theme: buildOmiTheme(brightness: Brightness.light),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Builder(
        builder: (context) => Scaffold(
          body: Center(
            child: TextButton(
              onPressed: () async {
                outcome = await showRecapNotificationSheet(
                  context,
                  check: RecapNotificationCheck(recap: sampleRecap(), status: status),
                  track: (event, properties) => events.add((event, properties)),
                  request: () async {
                    requests++;
                    if (throwOnRequest) throw Exception('plugin failed');
                    return allow;
                  },
                  openSettings: () async {
                    settingsOpened++;
                    return true;
                  },
                );
              },
              child: const Text('ask'),
            ),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('ask'));
    await tester.pumpAndSettle();
  }

  testWidgets('shows the recap and explains it; Turn On asks the system once', (tester) async {
    await pumpAsk(tester, OmiPermissionStatus.askable);
    expect(find.text('Your daily recap is ready'), findsOneWidget);
    expect(find.text('A day of planning'), findsOneWidget);
    expect(events.single.$1, 'Recap Notification Ask Shown');
    await tester.tap(find.byKey(const ValueKey('recap_notification_turn_on')));
    await tester.pumpAndSettle();
    expect(requests, 1);
    expect(outcome, RecapNotificationOutcome.allowed);
    expect(events.last.$2, {'outcome': 'allowed'});
  });

  testWidgets('a refusal at the system prompt closes as denied', (tester) async {
    allow = false;
    await pumpAsk(tester, OmiPermissionStatus.askable);
    await tester.tap(find.byKey(const ValueKey('recap_notification_turn_on')));
    await tester.pumpAndSettle();
    expect(outcome, RecapNotificationOutcome.denied);
  });

  testWidgets('when only Settings can turn them on, the button opens Settings', (tester) async {
    await pumpAsk(tester, OmiPermissionStatus.blocked);
    expect(find.text('Open Settings'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('recap_notification_turn_on')));
    await tester.pumpAndSettle();
    expect(requests, 0);
    expect(settingsOpened, 1);
    expect(outcome, RecapNotificationOutcome.openedSettings);
  });

  testWidgets('Not Now and the recap card close without asking', (tester) async {
    await pumpAsk(tester, OmiPermissionStatus.askable);
    await tester.tap(find.byKey(const ValueKey('recap_notification_not_now')));
    await tester.pumpAndSettle();
    expect(outcome, RecapNotificationOutcome.notNow);

    await tester.tap(find.text('ask'));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('recap_notification_preview')));
    await tester.pumpAndSettle();
    expect(outcome, RecapNotificationOutcome.viewRecap);
    expect(requests, 0);
  });

  testWidgets('tapping outside the sheet closes as dismissed', (tester) async {
    await pumpAsk(tester, OmiPermissionStatus.askable);
    await tester.tapAt(const Offset(16, 16));
    await tester.pumpAndSettle();
    expect(outcome, RecapNotificationOutcome.dismissed);
    expect(events.last.$2, {'outcome': 'dismissed'});
    expect(requests, 0);
  });

  testWidgets('a failed system ask closes as denied instead of spinning forever', (tester) async {
    throwOnRequest = true;
    await pumpAsk(tester, OmiPermissionStatus.askable);
    await tester.tap(find.byKey(const ValueKey('recap_notification_turn_on')));
    await tester.pumpAndSettle();
    expect(outcome, RecapNotificationOutcome.denied);
    expect(find.text('Your daily recap is ready'), findsNothing);
  });

  testWidgets('a double tap on Not Now closes the sheet once and leaves the page under it', (tester) async {
    await pumpAsk(tester, OmiPermissionStatus.askable);
    final notNow = find.byKey(const ValueKey('recap_notification_not_now'));
    await tester.tap(notNow);
    await tester.tap(notNow, warnIfMissed: false);
    await tester.pumpAndSettle();
    expect(outcome, RecapNotificationOutcome.notNow);
    // The page that opened the sheet is still there.
    expect(find.text('ask'), findsOneWidget);
  });
}
