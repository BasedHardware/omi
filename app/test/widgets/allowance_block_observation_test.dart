import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/on_device/free_cap_sheet.dart';
import 'package:omi/pages/on_device/on_device_at_cap_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/pages/held_audio/allowance_block_observation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/transcription_hold_wire.dart';
import '../support/recording_analytics.dart';

Widget _block({
  String reason = 'plan_allowance_exhausted',
  AllowanceBlockPresentation? presentation,
  String contents = 'Allowance reached',
}) =>
    AllowanceBlockObservation(
      subscription: allowanceSubscription(reason: reason),
      source: AllowanceBlockShownSource.heldAudio,
      presentation: presentation,
      child: Text(contents, textDirection: TextDirection.ltr),
    );

void main() {
  late RecordingAnalytics analytics;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });
  tearDown(AnalyticsManager.resetForTesting);

  testWidgets('only a painted block emits, once across rows and rebuilds per presentation', (tester) async {
    final presentation = AllowanceBlockPresentation();
    await tester.pumpWidget(Offstage(child: _block(presentation: presentation)));
    expect(analytics.propertiesOf('Allowance Block Shown'), isEmpty);

    await tester.pumpWidget(Column(children: [
      _block(presentation: presentation),
      _block(presentation: presentation),
    ]));
    await tester.pump();
    analytics.expectSingle('Allowance Block Shown', {
      'source': 'held_audio',
      'current_plan': 'basic',
      'reason': 'plan_allowance_exhausted',
    });

    await tester.pumpWidget(_block(presentation: presentation, contents: 'Updated block'));
    expect(analytics.propertiesOf('Allowance Block Shown'), hasLength(1));

    await tester.pumpWidget(_block(presentation: AllowanceBlockPresentation(), reason: 'usage_budget_exhausted'));
    await tester.pump();
    expect(analytics.propertiesOf('Allowance Block Shown'), hasLength(2));
    expect(analytics.propertiesOf('Allowance Block Shown').last['reason'], 'usage_budget_exhausted');
  });

  testWidgets('an unresolved on-device allowance emits zero', (tester) async {
    await tester.pumpWidget(_block(reason: 'allowance_unavailable'));
    await tester.pump();
    expect(find.text('Allowance reached'), findsOneWidget);
    expect(analytics.propertiesOf('Allowance Block Shown'), isEmpty);
  });

  for (final source in ['free_cap', 'on_device_at_cap']) {
    testWidgets('$source emits from the visible modal once per opening', (tester) async {
      final subscription = allowanceSubscription();
      final usage = UsageProvider()..debugSetSubscription(subscription);
      addTearDown(usage.dispose);
      tester.view.physicalSize = const Size(1179, 2556);
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);

      await tester.pumpWidget(MaterialApp(
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: Builder(builder: (context) {
            return TextButton(
              onPressed: () {
                if (source == 'free_cap') {
                  showFreeCapSheet(context, capMinutes: 300, subscription: subscription, usage: usage);
                } else {
                  showOnDeviceAtCapSheet(context, subscription: subscription);
                }
              },
              child: const Text('Open cap sheet'),
            );
          }),
        ),
      ));

      expect(analytics.propertiesOf('Allowance Block Shown'), isEmpty);
      for (var opening = 1; opening <= 2; opening++) {
        await tester.tap(find.text('Open cap sheet'));
        await tester.pumpAndSettle();
        final sheet = source == 'free_cap' ? find.byType(FreeCapSheet) : find.byType(OnDeviceAtCapSheet);
        expect(sheet, findsOneWidget);
        final events = analytics.propertiesOf('Allowance Block Shown');
        expect(events, hasLength(opening));
        expect(events.last, containsPair('source', source));
        expect(events.last, containsPair('current_plan', 'basic'));
        expect(events.last, containsPair('reason', 'plan_allowance_exhausted'));
        Navigator.of(tester.element(sheet)).pop();
        await tester.pumpAndSettle();
        expect(events, hasLength(opening));
      }
    });
  }
}
