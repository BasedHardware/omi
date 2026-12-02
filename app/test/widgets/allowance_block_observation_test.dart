import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/held_audio/allowance_block_observation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../support/recording_analytics.dart';

UserSubscriptionResponse _subscription(String reason) => UserSubscriptionResponse(
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 100,
      transcriptionSecondsLimit: 100,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      transcriptionAllowance: TranscriptionAllowanceSnapshot(mode: 'on_device', reason: reason, remainingSeconds: 0),
    );

Widget _block({
  String reason = 'plan_allowance_exhausted',
  AllowanceBlockPresentation? presentation,
  String contents = 'Allowance reached',
}) =>
    AllowanceBlockObservation(
      subscription: _subscription(reason),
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
}
