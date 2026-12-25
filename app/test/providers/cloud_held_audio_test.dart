import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';

/// SCA-6157 C, contract §3-§5: held cloud audio from the subscription, Process with this month's
/// minutes (idempotent), and the pre-emptive keep when a free account is known to be out of minutes.
UserSubscriptionResponse subscription({CloudHeldAudio? held, int? remaining = 1800, PlanType plan = PlanType.basic}) =>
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
      cloudHeldAudio: held,
    );

const _held = CloudHeldAudio(count: 12, seconds: 5400);

void main() {
  group('subscription', () {
    test('cloud_held_audio parses from the raw response and survives the cache round trip', () {
      final json = subscription().toJson()
        ..['cloud_held_audio'] = {
          'count': 12,
          'seconds': 5400,
          'processing': true,
        };
      final parsed = UserSubscriptionResponse.fromJson(json);
      expect(parsed.cloudHeldAudio?.count, 12);
      expect(parsed.cloudHeldAudio?.seconds, 5400);
      expect(parsed.cloudHeldAudio?.processing, isTrue);
      final again = UserSubscriptionResponse.fromJson(parsed.toJson());
      expect(again.cloudHeldAudio?.toJson(), parsed.cloudHeldAudio?.toJson());
      expect(parsed.withTrialEligible(true).cloudHeldAudio?.count, 12);
    });

    test('absent, empty or malformed cloud_held_audio is none', () {
      expect(UserSubscriptionResponse.fromJson(subscription().toJson()).cloudHeldAudio, isNull);
      expect(CloudHeldAudio.tryParse({'count': 0, 'seconds': 0}), isNull);
      expect(CloudHeldAudio.tryParse('nope'), isNull);
      expect(CloudHeldAudio.tryParse({'count': 1, 'seconds': 30})?.processing, isFalse);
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
  });

  group('an upload pause for the plan', () {
    final limiter = SyncRateLimiter.instance;
    setUp(() async {
      SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
      await SharedPreferencesUtil.init();
      limiter.markLimited(retryAfterSeconds: 86400, reason: RateLimitReason.planRefused);
    });
    tearDown(limiter.clear);

    Future<void> read(UserSubscriptionResponse? answer) async {
      final usage = UsageProvider(subscriptionRequest: () async => answer);
      addTearDown(usage.dispose);
      await usage.fetchSubscription();
    }

    test('ends with the plan read after an upgrade, before linked recordings are sent', () async {
      final usage =
          UsageProvider(subscriptionRequest: () async => subscription(remaining: null, plan: PlanType.unlimited));
      addTearDown(usage.dispose);
      bool? pausedAtRelease;
      usage.onUpgradeMinutes = (_) async => pausedAtRelease = limiter.isLimited;
      await usage.fetchSubscription();
      expect(limiter.isLimited, isFalse);
      expect(pausedAtRelease, isFalse);
    });

    test('stays while the plan still cannot take uploads, or the read failed', () async {
      await read(subscription(remaining: 0));
      await read(null);
      expect(limiter.reason, RateLimitReason.planRefused);
    });

    test('ends at sign-out: the next account is not paused for this plan', () {
      final usage = UsageProvider(subscriptionRequest: () async => null);
      addTearDown(usage.dispose);
      usage.clearUserData();
      expect(limiter.isLimited, isFalse);
    });
  });

  group('pre-emptive keep (David 2026-12-01)', () {
    final now = DateTime.utc(2026, 12, 14, 10);

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      SharedPreferencesUtil().uid = 'owner-a';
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

    test('a read that went before phone-first was evaluated is read again once it is on', () async {
      PhoneFirst.debugReset();
      var reads = 0;
      final usage = UsageProvider(
          subscriptionRequest: () async {
            reads++;
            return subscription();
          },
          now: () => now);
      addTearDown(usage.dispose);
      await usage.fetchSubscription();
      expect(reads, 1);
      await usage.refreshIfCloudHeldMissed();
      expect(reads, 1, reason: 'still not evaluated: the header would not go either');
      PhoneFirst.update(active: true, capable: false);
      await usage.refreshIfCloudHeldMissed();
      expect(reads, 2);
      await usage.refreshIfCloudHeldMissed();
      expect(reads, 2, reason: 'the last read already asked for cloud_held_audio');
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

    group('what an upgrade may send of the linked recordings kept on this phone', () {
      Future<List<int?>> grants(List<UserSubscriptionResponse> reads, {bool lateCallback = false}) async {
        final grants = <int?>[];
        var next = 0;
        final usage = UsageProvider(subscriptionRequest: () async => reads[next++], now: () => now);
        addTearDown(usage.dispose);
        void listen() => usage.onUpgradeMinutes = (seconds) async => grants.add(seconds);
        if (!lateCallback) listen();
        for (var i = 0; i < reads.length; i++) {
          await usage.fetchSubscription(fresh: true);
          await Future<void>.delayed(Duration.zero);
        }
        if (lateCallback) listen();
        return grants;
      }

      final out = subscription(remaining: 0);
      final unlimited = subscription(remaining: null, plan: PlanType.unlimited);

      test('nothing for a new month on the free plan', () async {
        expect(await grants([out, subscription(remaining: 18000)]), isEmpty);
      });
      test('everything on a plan without a monthly limit, also when it was bought before this version', () async {
        expect(await grants([unlimited]), [null]);
        expect(await grants([out, unlimited], lateCallback: true), [null]);
      });
      test('what fits on Plus, only on the read that finds the upgrade', () async {
        final plus = subscription(remaining: 90000, plan: PlanType.plus);
        expect(await grants([out, plus, plus]), [90000]);
        expect(await grants([plus]), isEmpty);
      });
      test('nothing from an unknown plan or an allowance that could not be read', () async {
        expect(await grants([out, subscription(remaining: null, plan: PlanType.unknown('enterprise_x'))]), isEmpty);
        expect(await grants([out, subscription(remaining: 0, plan: PlanType.unlimited)]), isEmpty);
      });
    });

    test('only the current account and session can supply an allowance', () async {
      final original = PhoneFirst.captureAllowanceOwner()!;
      await PhoneFirst.recordAllowance(owner: original, freeOutOfMinutes: true, at: now);
      expect(PhoneFirst.knownOutOfMinutes(now), isTrue);

      SharedPreferencesUtil().uid = 'owner-b';
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
      await PhoneFirst.resetSession(clearAllowance: true);
      expect(PhoneFirst.subscriptionHeaders(), isEmpty);
      expect(PhoneFirst.headers(), isEmpty);

      SharedPreferencesUtil().uid = original.uid;
      PhoneFirst.update(active: true, capable: true);
      await PhoneFirst.recordAllowance(owner: original, freeOutOfMinutes: true, at: now);
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
    });

    test('unsure means upload: stale, next month, no read, or a phone that cannot transcribe', () async {
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
      await PhoneFirst.recordAllowance(owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: true, at: now);
      expect(PhoneFirst.knownOutOfMinutes(now.add(const Duration(minutes: 15))), isTrue);
      expect(PhoneFirst.knownOutOfMinutes(now.add(const Duration(minutes: 16))), isFalse);
      expect(PhoneFirst.knownOutOfMinutes(now.subtract(const Duration(minutes: 1))), isFalse);
      await PhoneFirst.recordAllowance(
          owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: true, at: DateTime.utc(2026, 11, 30, 23, 55));
      expect(PhoneFirst.knownOutOfMinutes(DateTime.utc(2026, 12, 1, 0, 1)), isFalse);
      await PhoneFirst.recordAllowance(owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: true, at: now);
      PhoneFirst.update(active: true, capable: false);
      expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
    });
  });
}
