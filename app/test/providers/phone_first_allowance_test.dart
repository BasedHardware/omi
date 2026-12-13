import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/phone_first/phone_first.dart';

UserSubscriptionResponse subscription({int? remaining = 1800, PlanType plan = PlanType.basic}) =>
    UserSubscriptionResponse(
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      transcriptionAllowance: TranscriptionAllowanceSnapshot(
        mode: remaining == 0 ? TranscriptionAllowanceSnapshot.modeOnDevice : TranscriptionAllowanceSnapshot.modeManaged,
        reason: remaining == 0 ? 'plan_allowance_exhausted' : 'plan_allowance',
        remainingSeconds: remaining,
      ),
    );

void main() {
  group('UsageProvider', () {
    test('this month\'s minutes: some left, none left, unlimited', () {
      final usage = UsageProvider(subscriptionRequest: () async => null);
      addTearDown(usage.dispose);
      usage.debugSetSubscription(subscription(remaining: 600));
      expect(usage.hasAllowanceLeft, isTrue);
      usage.debugSetSubscription(subscription(remaining: 0));
      expect(usage.hasAllowanceLeft, isFalse);
      usage.debugSetSubscription(subscription(remaining: null, plan: PlanType.unlimited));
      expect(usage.hasAllowanceLeft, isTrue);
    });
  });

  group('pre-emptive keep (David 2026-12-01)', () {
    final now = DateTime.utc(2026, 12, 14, 10);

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      PhoneFirst.debugReset();
      PhoneFirst.update(active: true, capable: true);
    });

    tearDown(PhoneFirst.debugReset);

    test('only a free plan with exactly 0 seconds left is known to be out', () {
      expect(freeOutOfCloudMinutes(subscription(remaining: 0)), isTrue);
      expect(freeOutOfCloudMinutes(subscription(remaining: 60)), isFalse);
      expect(freeOutOfCloudMinutes(subscription(remaining: null)), isFalse);
      expect(freeOutOfCloudMinutes(subscription(remaining: 0, plan: PlanType.plus)), isFalse);
      expect(freeOutOfCloudMinutes(subscription(remaining: 0, plan: PlanType.unknown('enterprise_x'))), isFalse);
    });

    test('0 seconds for another reason (a dependency failed) is not out of minutes', () {
      UserSubscriptionResponse zeroFor(String reason) => UserSubscriptionResponse(
            subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
            transcriptionSecondsUsed: 0,
            transcriptionSecondsLimit: 18000,
            wordsTranscribedUsed: 0,
            insightsGainedUsed: 0,
            transcriptionAllowance: TranscriptionAllowanceSnapshot(
                mode: TranscriptionAllowanceSnapshot.modeOnDevice, reason: reason, remainingSeconds: 0),
          );
      expect(freeOutOfCloudMinutes(zeroFor('plan_allowance_exhausted')), isTrue);
      expect(freeOutOfCloudMinutes(zeroFor('allowance_unavailable')), isFalse);
      expect(freeOutOfCloudMinutes(zeroFor('usage_invalid')), isFalse);
    });

    test('an allowance_unavailable read with 0 seconds does not skip uploads', () async {
      final usage = UsageProvider(
          subscriptionRequest: () async => UserSubscriptionResponse(
                subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
                transcriptionSecondsUsed: 0,
                transcriptionSecondsLimit: 18000,
                wordsTranscribedUsed: 0,
                insightsGainedUsed: 0,
                transcriptionAllowance: const TranscriptionAllowanceSnapshot(
                    mode: TranscriptionAllowanceSnapshot.modeOnDevice,
                    reason: 'allowance_unavailable',
                    remainingSeconds: 0),
              ),
          now: () => now);
      addTearDown(usage.dispose);
      await usage.fetchSubscription();
      await Future<void>.delayed(Duration.zero);
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
    });

    test('a subscription read records it, and a later read with minutes clears it', () async {
      var answer = subscription(remaining: 0);
      final usage = UsageProvider(subscriptionRequest: () async => answer, now: () => now);
      addTearDown(usage.dispose);
      await usage.fetchSubscription();
      await Future<void>.delayed(Duration.zero);
      expect(PhoneFirst.knownOutOfMinutes(now), isTrue);
      answer = subscription(remaining: 600);
      await usage.fetchSubscription(fresh: true);
      await Future<void>.delayed(Duration.zero);
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
    });

    test('unsure means upload: stale, next month, no read, or a phone that cannot transcribe', () async {
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
      await PhoneFirst.recordAllowance(freeOutOfMinutes: true, at: now);
      expect(PhoneFirst.knownOutOfMinutes(now.add(const Duration(minutes: 15))), isTrue);
      expect(PhoneFirst.knownOutOfMinutes(now.add(const Duration(minutes: 16))), isFalse);
      expect(PhoneFirst.knownOutOfMinutes(now.subtract(const Duration(minutes: 1))), isFalse);
      await PhoneFirst.recordAllowance(freeOutOfMinutes: true, at: DateTime.utc(2026, 11, 30, 23, 55));
      expect(PhoneFirst.knownOutOfMinutes(DateTime.utc(2026, 12, 1, 0, 1)), isFalse);
      await PhoneFirst.recordAllowance(freeOutOfMinutes: true, at: now);
      PhoneFirst.update(active: true, capable: false);
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
    });
  });
}
