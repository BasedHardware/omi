import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/providers/usage_provider.dart';

/// SCA-6157 C, contract §3-§5: held cloud audio from the subscription, Process with this month's
/// minutes (idempotent), and the opt-in auto-process setting.
UserSubscriptionResponse subscription({CloudHeldAudio? held, int? remaining = 1800, PlanType plan = PlanType.basic}) =>
    UserSubscriptionResponse(
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      transcriptionAllowance: TranscriptionAllowanceSnapshot(
        mode: remaining == 0 ? TranscriptionAllowanceSnapshot.modeOnDevice : TranscriptionAllowanceSnapshot.modeManaged,
        reason: remaining == 0 ? 'plan_allowance_exhausted' : 'plan_allowance',
        remainingSeconds: remaining,
      ),
      cloudHeldAudio: held,
    );

const _held = CloudHeldAudio(count: 12, seconds: 5400, earliestExpiresAt: 1767225600);

void main() {
  group('subscription', () {
    test('cloud_held_audio parses from the raw response and survives the cache round trip', () {
      final json = subscription().toJson()
        ..['cloud_held_audio'] = {
          'count': 12,
          'seconds': 5400,
          'earliest_expires_at': 1767225600,
          'processing': false,
          'auto_process': true,
        };
      final parsed = UserSubscriptionResponse.fromJson(json);
      expect(parsed.cloudHeldAudio?.count, 12);
      expect(parsed.cloudHeldAudio?.seconds, 5400);
      expect(parsed.cloudHeldAudio?.earliestExpiresAt, 1767225600);
      expect(parsed.cloudHeldAudio?.autoProcess, isTrue);
      final again = UserSubscriptionResponse.fromJson(parsed.toJson());
      expect(again.cloudHeldAudio?.toJson(), parsed.cloudHeldAudio?.toJson());
      expect(parsed.withTrialEligible(true).cloudHeldAudio?.count, 12);
    });

    test('absent, empty or malformed cloud_held_audio is none', () {
      expect(UserSubscriptionResponse.fromJson(subscription().toJson()).cloudHeldAudio, isNull);
      expect(CloudHeldAudio.tryParse({'count': 0, 'seconds': 0}), isNull);
      expect(CloudHeldAudio.tryParse('nope'), isNull);
      expect(
          CloudHeldAudio.tryParse({'count': 1, 'seconds': 30, 'earliest_expires_at': null})?.earliestExpiresAt, isNull);
    });
  });

  group('process answers', () {
    test('200, 402, 404 and anything else', () {
      final released = cloudHeldProcessOutcome(
          200, '{"released_count":3,"released_seconds":2700,"left_count":9,"left_seconds":2700,"remaining_seconds":0}');
      expect(released, isA<CloudHeldProcessReleased>());
      released as CloudHeldProcessReleased;
      expect(released.releasedSeconds, 2700);
      expect(released.leftCount, 9);
      expect(released.remainingSeconds, 0);
      expect(cloudHeldProcessOutcome(402, '{"error":"usage_budget_exhausted"}'), isA<CloudHeldProcessNoMinutes>());
      expect(cloudHeldProcessOutcome(404, ''), isA<CloudHeldProcessNothingHeld>());
      expect(cloudHeldProcessOutcome(409, '{"error":"in_progress"}'), isA<CloudHeldProcessInProgress>());
      expect(cloudHeldProcessOutcome(503, '{"error":"unavailable"}'), isA<CloudHeldProcessFailed>());
      final unlimited = cloudHeldProcessOutcome(200,
              '{"released_count":1,"released_seconds":60,"left_count":0,"left_seconds":0,"remaining_seconds":null,"truncated":true}')
          as CloudHeldProcessReleased;
      expect(unlimited.remainingSeconds, isNull);
      expect(unlimited.truncated, isTrue);
      expect(cloudHeldProcessOutcome(500, ''), isA<CloudHeldProcessFailed>());
      expect(cloudHeldProcessOutcome(null, null), isA<CloudHeldProcessFailed>());
      expect(cloudHeldProcessOutcome(200, 'garbage'), isA<CloudHeldProcessFailed>());
    });
  });

  group('UsageProvider', () {
    test('a failed Process keeps its idempotency key; a definitive answer ends it', () async {
      final calls = <(String, String?)>[];
      final answers = <CloudHeldProcessOutcome>[
        const CloudHeldProcessFailed(),
        const CloudHeldProcessReleased(releasedCount: 2, releasedSeconds: 1800, leftCount: 10, leftSeconds: 3600),
        const CloudHeldProcessNoMinutes(),
      ];
      var reads = 0;
      final usage = UsageProvider(
        subscriptionRequest: () async {
          reads++;
          return subscription(held: _held);
        },
        cloudHeldProcessRequest: ({required idempotencyKey, conversationId}) async {
          calls.add((idempotencyKey, conversationId));
          return answers.removeAt(0);
        },
      );
      addTearDown(usage.dispose);
      usage.debugSetSubscription(subscription(held: _held));

      expect(await usage.processCloudHeldAudio(), isA<CloudHeldProcessFailed>());
      expect(reads, 0);
      final released = await usage.processCloudHeldAudio();
      expect(released, isA<CloudHeldProcessReleased>());
      expect(calls[0].$1, calls[1].$1);
      expect(calls[0].$2, isNull);
      // What is left stays on the card, shown as processing until the refresh lands.
      await Future<void>.delayed(Duration.zero);
      expect(reads, greaterThanOrEqualTo(1));
      expect(await usage.processCloudHeldAudio(), isA<CloudHeldProcessNoMinutes>());
      expect(calls[2].$1, isNot(calls[1].$1));
    });

    test('a truncated run continues with a new key until everything that fits is released', () async {
      final keys = <String>[];
      final answers = <CloudHeldProcessOutcome>[
        const CloudHeldProcessReleased(
            releasedCount: 200, releasedSeconds: 7000, leftCount: 50, leftSeconds: 1750, truncated: true),
        const CloudHeldProcessReleased(releasedCount: 50, releasedSeconds: 1750, leftCount: 0, leftSeconds: 0),
      ];
      final usage = UsageProvider(
        subscriptionRequest: () async => subscription(),
        cloudHeldProcessRequest: ({required idempotencyKey, conversationId}) async {
          keys.add(idempotencyKey);
          return answers.removeAt(0);
        },
      );
      addTearDown(usage.dispose);
      usage.debugSetSubscription(subscription(held: _held, remaining: null, plan: PlanType.unlimited));
      final outcome = await usage.processCloudHeldAudio() as CloudHeldProcessReleased;
      expect(outcome.releasedCount, 250);
      expect(outcome.releasedSeconds, 8750);
      expect(outcome.leftCount, 0);
      expect(keys, hasLength(2));
      expect(keys.first, isNot(keys.last));
      expect(usage.cloudHeldAudio, isNull);
    });

    test('a conversation has its own key and in-flight state', () async {
      final keys = <String?, String>{};
      final usage = UsageProvider(
        subscriptionRequest: () async => subscription(held: _held),
        cloudHeldProcessRequest: ({required idempotencyKey, conversationId}) async {
          keys[conversationId] = idempotencyKey;
          return const CloudHeldProcessNothingHeld();
        },
      );
      addTearDown(usage.dispose);
      usage.debugSetSubscription(subscription(held: _held));
      final pending = usage.processCloudHeldAudio(conversationId: 'conv-1');
      expect(usage.isProcessingCloudHeld('conv-1'), isTrue);
      expect(usage.isProcessingCloudHeld(), isFalse);
      expect(await pending, isA<CloudHeldProcessNothingHeld>());
      expect(usage.isProcessingCloudHeld('conv-1'), isFalse);
      await usage.processCloudHeldAudio();
      expect(keys.keys, containsAll(<String?>['conv-1', null]));
      expect(keys['conv-1'], isNot(keys[null]));
    });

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

    test('auto-process shows at once and saves only what the server stored', () async {
      final sent = <bool>[];
      bool? answer = true;
      final usage = UsageProvider(
        subscriptionRequest: () async => null,
        heldAutoProcessRequest: (value) async {
          sent.add(value);
          return answer;
        },
      );
      addTearDown(usage.dispose);
      usage.debugSetSubscription(subscription(held: _held));
      usage.showAutoProcessHeldAudio(true);
      expect(usage.cloudHeldAudio?.autoProcess, isTrue);
      expect(await usage.saveAutoProcessHeldAudio(true), isTrue);
      answer = null;
      expect(await usage.saveAutoProcessHeldAudio(false), isFalse);
      expect(sent, [true, false]);
    });
  });
}
