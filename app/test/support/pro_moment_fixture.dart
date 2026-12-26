// What a Pro moment needs around it: a free, trial-eligible reader in an arm of `pro-moments`, the
// plan prices, and a connection, capture and pendant whose state a test sets.
import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/experiments_wire.g.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/server_experiments.dart';
import 'package:omi/utils/enums.dart';

const proMomentPrices = {
  'plans': [
    {'id': 'price_month', 'plan_id': 'unlimited_v2', 'interval': 'month', 'unit_amount': 2400, 'currency': 'usd'},
    {'id': 'price_year', 'plan_id': 'unlimited_v2', 'interval': 'year', 'unit_amount': 22800, 'currency': 'usd'},
  ],
};

UserSubscriptionResponse proMomentReader({
  PlanType plan = PlanType.basic,
  bool trialEligible = true,
  bool showSubscriptionUi = true,
  bool prepaid = false,
  int phoneLimit = 0,
}) =>
    UserSubscriptionResponse(
      trialEligible: trialEligible,
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active, prepaid: prepaid),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: showSubscriptionUi,
      phoneCallQuota: PhoneCallQuota(hasAccess: phoneLimit > 0, isPaid: false, monthlyLimit: phoneLimit),
    );

/// Puts the account `reader` in [arm] (none when null), with the arm's [payload] as JSON.
Future<void> assignProMoments(String? arm, {String? payload}) async {
  ServerExperiments.instance.debugConfigure(
    keys: ServerExperiments.shown,
    session: () => const AuthSessionSnapshot(ownerUid: 'reader', generation: 1),
    fetch: (keys) async => ApiSuccess([
      if (arm != null) GeneratedExperimentAssignment(arm: arm, key: 'pro-moments', payloadJson: payload),
    ]),
    sessionChanges: () => const Stream.empty(),
    now: DateTime.now,
  );
  ServerExperiments.instance.refreshIfDue();
  for (var i = 0; i < 10; i++) {
    await Future<void>.value();
  }
}

/// Only what the recording check reads.
class FakeProMomentCapture extends ChangeNotifier implements CaptureProvider {
  @override
  RecordingState recordingState = RecordingState.stop;
  @override
  String? liveCaptureSource;
  @override
  bool isPendantBatchRecording = false;
  @override
  bool isPaused = false;
  @override
  bool isCallActive = false;
  @override
  bool pendantResumedByHand = false;

  void idle() {
    recordingState = RecordingState.stop;
    liveCaptureSource = null;
    isPendantBatchRecording = isPaused = isCallActive = pendantResumedByHand = false;
  }

  /// An Omi that records because it is worn.
  void worn([String source = 'omi']) {
    idle();
    recordingState = RecordingState.deviceRecord;
    liveCaptureSource = source;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class FakeProMomentConnection extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool isConnected = true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Only what the recording check reads.
class FakeProMomentDevice extends ChangeNotifier implements DeviceProvider {
  @override
  bool isFirmwareUpdateInProgress = false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
