import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/utils/reliability_experiments.dart';

// SCA-9445 review F8: the park was checked before the drain, not at the request. A pass already queued on
// the upload mutex when the phone parked still sent, and so did its later batches and receipt reads.

/// A file whose size read waits for the test (the gate's async sizing before dispatch).
class _SlowFile implements File {
  _SlowFile(this.path, this.size);
  @override
  final String path;
  final Future<int> size;
  @override
  Future<int> length() => size;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.omi.me/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() => Env.init(_Env()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
  });

  late RecordingTransferCoordinator coordinator;
  SyncUploadGate gateSending(List<String> sent, Completer<UploadFilesResult> firstReply) => SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => null,
        telemetryEmitter: (_, __) {},
        dispatchHeld: () => coordinator.holdActiveDispatch(),
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) {
          sent.add(files.single.path);
          return sent.length == 1 ? firstReply.future : Future.value(UploadFilesResult.queued('job-${sent.length}'));
        },
      );

  test('battery-RC4 delayed background dispatch rechecks auto-sync and resumes each pending WAL once', () async {
    final pacing = Completer<bool>();
    final waiting = Completer<void>();
    final sent = <String>[];
    var allowed = true;
    final gate = gateSending(sent, Completer<UploadFilesResult>()..complete(UploadFilesResult.queued('job-1')));
    final pending = [File('a.bin'), File('b.bin')];
    Future<RecordingTransferDrainResult> drain() async {
      while (pending.isNotEmpty) {
        await gate.upload([pending.first]);
        pending.removeAt(0);
      }
      return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: false);
    }

    coordinator = RecordingTransferCoordinator(
      reconcile: () async {},
      discover: () async {},
      refreshPending: () async {},
      drain: drain,
      drainParkedBurst: drain,
      autoUploadEnabled: () => allowed,
      backlogPaced: () {
        if (!waiting.isCompleted) waiting.complete();
        return pacing.future;
      },
      scheduleCooldown: (_, __) => fail('a policy hold should not retry'),
    );
    addTearDown(coordinator.dispose);
    coordinator.setForeground(false);
    final burst = coordinator.wake(WakeTrigger.parkedUplinkBurst);
    await waiting.future;
    allowed = false;
    pacing.complete(false);
    await burst;
    expect(sent, isEmpty);
    expect(pending, hasLength(2));
    allowed = true;
    coordinator.setForeground(true);
    await Future.wait([coordinator.wake(WakeTrigger.foregrounded), coordinator.wake(WakeTrigger.parkedUplinkUnparked)]);
    expect(sent, ['a.bin', 'b.bin']);
    expect(pending, isEmpty);
  });

  test('a pass queued on the upload mutex when the park begins sends nothing; the request in flight finishes',
      () async {
    final sent = <String>[];
    final dispatched = Completer<void>();
    final queued = Completer<void>();
    final inFlight = Completer<UploadFilesResult>();
    final gate = gateSending(sent, inFlight);
    var parked = false;
    var receiptReads = 0;
    var stoppedBy = '';
    // Like LocalWalSync: one request per batch; an account-wide stop ends the pass with the WALs still pending.
    Future<RecordingTransferDrainResult> drain() async {
      for (final path in ['/wals/batch-1.bin', '/wals/batch-2.bin']) {
        try {
          final upload = gate.upload([File(path)]);
          if (!queued.isCompleted) queued.complete();
          await upload;
        } on SyncRateLimitedException catch (stop) {
          stoppedBy = stop.reasonCode ?? '';
          break;
        }
      }
      return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: true);
    }

    coordinator = RecordingTransferCoordinator(
      reconcile: () async => receiptReads++,
      discover: () async {},
      refreshPending: () async {},
      drain: drain,
      drainLiveCapture: drain,
      autoUploadEnabled: () => true,
      scheduleCooldown: (_, __) => fail('a held pass is not a retry'),
    );
    addTearDown(coordinator.dispose);
    coordinator.setForeground(false);
    coordinator.holdsBacklogForParkedUplink = () => parked;

    // File sizing is asynchronous. Wait for dispatch before queuing the competing pass.
    final burstUpload = gate.upload([File('/wals/in-flight.bin')], onDispatch: () => dispatched.complete());
    await dispatched.future;
    final pass = coordinator.wake(WakeTrigger.mobileBatchReady);
    await queued.future;
    expect(sent, ['/wals/in-flight.bin'], reason: 'the pass waits on the upload mutex');
    final readsBeforePark = receiptReads;

    parked = true;
    inFlight.complete(UploadFilesResult.queued('job-in-flight'));
    expect((await burstUpload).jobId, 'job-in-flight', reason: 'a dispatched request finishes');
    await pass;

    expect(sent, ['/wals/in-flight.bin'], reason: 'neither batch of the parked pass is sent');
    expect(stoppedBy, 'parked_uplink');
    expect(receiptReads, readsBeforePark, reason: 'no receipt read after the held drain');
    expect(coordinator.heldDispatches, 1);
  });

  test('the burst, an unparked pass and the foreground still send through the gate', () async {
    final sent = <String>[];
    final gate = gateSending(sent, Completer<UploadFilesResult>()..complete(UploadFilesResult.queued('job-1')));
    var parked = true;
    Future<RecordingTransferDrainResult> drain() async {
      await gate.upload([File('/wals/${sent.length}.bin')]);
      return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: false);
    }

    coordinator = RecordingTransferCoordinator(
      reconcile: () async {},
      discover: () async {},
      refreshPending: () async {},
      drain: drain,
      drainLiveCapture: drain,
      drainParkedBurst: drain,
      autoUploadEnabled: () => true,
      scheduleCooldown: (_, __) {},
    );
    addTearDown(coordinator.dispose);
    coordinator.setForeground(false);
    coordinator.holdsBacklogForParkedUplink = () => parked;
    await coordinator.wake(WakeTrigger.parkedUplinkBurst);
    expect(sent, hasLength(1), reason: 'the burst window sends');
    await coordinator.wake(WakeTrigger.manualRingUpload);
    expect(sent, hasLength(2), reason: "the user's own ring upload sends");
    parked = false;
    await coordinator.wake(WakeTrigger.parkedUplinkUnparked);
    expect(sent, hasLength(3), reason: 'End and risk unpark first, so their tails send');
    parked = true;
    coordinator.setForeground(true);
    await coordinator.wake(WakeTrigger.mobileBatchReady);
    expect(sent, hasLength(4), reason: 'the foreground is never held');
    expect(await gate.upload([File('/wals/no-pass.bin')]), isA<UploadFilesResult>(),
        reason: 'an upload outside any coordinator pass is not the park\'s to hold');
  });

  testWidgets('receipt reads during a long drain stop once the park begins', (tester) async {
    ReliabilityExperiments.overrideForTesting({'receipt_check_during_drain'});
    addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
    final upload = Completer<RecordingTransferDrainResult>();
    var parked = false, reads = 0;
    final coordinator = RecordingTransferCoordinator(
      reconcile: () async => reads++,
      discover: () async {},
      refreshPending: () async {},
      drain: () => upload.future,
      hasAcceptedJobs: () => true,
      autoUploadEnabled: () => true,
      scheduleCooldown: (_, __) {},
    );
    addTearDown(coordinator.dispose);
    coordinator.setForeground(false);
    coordinator.holdsBacklogForParkedUplink = () => parked;
    final pass = coordinator.wake(WakeTrigger.periodic);
    await tester.pump();
    await tester.pump(const Duration(seconds: 20));
    final readsBeforePark = reads;
    expect(readsBeforePark, greaterThan(1), reason: 'receipts are read while the upload runs');
    parked = true;
    await tester.pump(const Duration(minutes: 5));
    expect(reads, readsBeforePark, reason: 'no receipt read while parked');
    upload.complete(const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: true));
    await tester.pump();
    await pass;
    expect(reads, readsBeforePark, reason: 'nor after the drain');
  });

  // Astra pre-release review of #28889, finding 3: the windows left after the mutex check.
  test('battery-RC4 a park that begins while the gate sizes the request sends nothing', () async {
    final sent = <String>[];
    var parked = false;
    final gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      telemetryEmitter: (_, __) {},
      dispatchHeld: () => parked,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        sent.add(files.single.path);
        return UploadFilesResult.queued('job');
      },
    );
    final size = Completer<int>();
    final upload = gate.upload([_SlowFile('/wals/batch.bin', size.future)]);
    await pumpEventQueue();
    parked = true; // The pass held the mutex unparked; the park begins during the size read.
    size.complete(80);
    await expectLater(upload, throwsA(isA<SyncParkedUplinkHeldException>()));
    expect(sent, isEmpty);
  });

  test('a park that begins during the post-drain refresh reads no receipts', () async {
    var parked = false, drained = false, inRefresh = false, reads = 0, readsAtPark = -1;
    final refreshing = Completer<void>();
    Future<RecordingTransferDrainResult> drain() async {
      drained = true;
      return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: true);
    }

    coordinator = RecordingTransferCoordinator(
      reconcile: () async => reads++,
      discover: () async {},
      refreshPending: () {
        if (!drained || inRefresh) return Future.value();
        parked = true; // The park begins during the post-drain refresh.
        inRefresh = true;
        readsAtPark = reads;
        return refreshing.future;
      },
      drain: drain,
      drainLiveCapture: drain,
      autoUploadEnabled: () => true,
      scheduleCooldown: (_, __) => fail('a held pass is not a retry'),
    );
    addTearDown(coordinator.dispose);
    coordinator.setForeground(false);
    coordinator.holdsBacklogForParkedUplink = () => parked;
    final pass = coordinator.wake(WakeTrigger.mobileBatchReady);
    await pumpEventQueue();
    expect(inRefresh, isTrue, reason: 'the pass is in its post-drain refresh');
    refreshing.complete();
    await pass;
    expect(reads, readsAtPark, reason: 'no receipt read once the park began');
    expect(coordinator.heldDispatches, 1);
  });
}
