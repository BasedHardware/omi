import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/settings/transcription/transcription_phone_setup.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/providers/usage_provider.dart';

import '../helpers/render_shells.dart';

UserSubscriptionResponse _snapshot({
  int used = 18300,
  int remaining = 7500,
  String mode = 'managed',
  String reason = 'support_credit',
}) =>
    UserSubscriptionResponse(
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: used,
      transcriptionSecondsLimit: 18000,
      transcriptionAllowance: TranscriptionAllowanceSnapshot(mode: mode, reason: reason, remainingSeconds: remaining),
      wordsTranscribedUsed: 1200,
      wordsTranscribedLimit: 8000,
      insightsGainedUsed: 8,
      insightsGainedLimit: 30,
    );

void main() {
  setUpAll(loadFonts);

  testWidgets('Plan & Usage and Transcription agree when a grant covers a spent plan, expires, and the plan resets',
      (tester) async {
    final provider = UsageProvider()
      ..debugSetSubscription(_snapshot())
      ..debugSetUsage(
          'today',
          UsageStats(
            transcriptionSeconds: 600,
            speechSeconds: 420,
            wordsTranscribed: 1200,
            insightsGained: 8,
            memoriesCreated: 3,
          ),
          []);
    await pumpRenderApp(tester, const UsagePage(debugSkipFetch: true),
        providers: [
          ChangeNotifierProvider<UsageProvider>.value(value: provider),
        ],
        includeDefaultProviders: false);
    String? subtitle({bool visible = true}) =>
        cloudUsageLine(tester.element(find.byType(UsagePage)), provider.subscription, showSubscriptionUI: visible);

    await captureRenderFrame(tester, 'usage-grant');
    expect(find.text('125 cloud minutes available'), findsOneWidget);
    expect(find.textContaining('Premium minutes used', findRichText: true), findsNothing);
    expect(find.textContaining('of 300 min used'), findsNothing);
    expect(find.textContaining('of 8,000 words used'), findsOneWidget);
    expect(find.textContaining('of 30 insights gained'), findsOneWidget);
    expect(subtitle(), '125 cloud minutes available');
    expect(subtitle(visible: false), isNull);

    // Funded usage can include speech seconds ahead of the display counter.
    provider.debugSetSubscription(_snapshot(used: 15000, remaining: 300));
    await tester.pump();
    expect(find.text('5 cloud minutes available'), findsOneWidget);
    expect(subtitle(), '5 cloud minutes available');

    provider.debugSetSubscription(_snapshot(mode: 'blocked'));
    await tester.pump();
    expect(find.textContaining('cloud minutes available'), findsNothing);
    expect(subtitle(), isNot(contains('cloud minutes available')));

    provider.debugSetSubscription(_snapshot(remaining: 29));
    await tester.pump();
    expect(find.textContaining('Less than a minute'), findsOneWidget);
    expect(subtitle(), contains('Less than a minute'));

    provider.debugSetSubscription(_snapshot(mode: 'on_device', remaining: 0, reason: 'plan_allowance_exhausted'));
    await tester.pump();
    expect(find.textContaining('Premium minutes used', findRichText: true), findsOneWidget);
    expect(subtitle(), startsWith('0 of 300 min left · resets '));

    provider.debugSetSubscription(_snapshot(used: 120, remaining: 17880, reason: 'plan_within_allowance'));
    await tester.pump();
    expect(find.text('2 of 300 min used this month'), findsOneWidget);
    expect(find.textContaining('Premium minutes used', findRichText: true), findsNothing);
    expect(subtitle(), startsWith('298 of 300 min left · resets '));
  });
}
