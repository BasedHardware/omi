import 'dart:async';
import 'dart:io';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal_backlog_telemetry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/sync_reconciler.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/l10n/app_localizations_en.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _CountingPoller extends SyncJobPoller {
  _CountingPoller({required DateTime Function() clock}) : super(clock: clock);
  int attempts = 0;

  @override
  Future<SyncJobFetch> fetch(String jobId, Future<SyncJobFetch> Function(String) fetcher) {
    attempts++;
    return super.fetch(jobId, fetcher);
  }
}

class _AccountSwitchListener extends _Listener {
  void Function()? onSynced;
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) => onSynced?.call();
}

Wal pending(int i) => Wal(
    timerStart: 1700000000 + i,
    codec: BleAudioCodec.opus,
    seconds: 31,
    status: WalStatus.uploaded,
    storage: WalStorage.disk,
    device: 'omi',
    filePath: 'audio_$i.bin')
  ..jobId = 'job-$i';

void main() {
  late Directory dir;
  late DateTime now;
  late SyncRateLimiter limiter;
  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    limiter = SyncRateLimiter.instance;
    limiter.clear();
    now = DateTime(2026, 10, 11);
    limiter.clockForTesting = () => now;
    SyncJobPoller.instance.resetForTesting(clock: () => now);
    dir = await Directory.systemTemp.createTemp('sync_poll_storm_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (call) async => dir.path);
    await WalFileManager.init();
  });
  tearDown(() async {
    limiter.clear();
    limiter.clockForTesting = null;
    SyncJobPoller.instance.resetForTesting();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    await dir.delete(recursive: true);
  });

  test('partial failure paces exhausted files across network reset and restart without releasing audio', () async {
    SharedPreferencesUtil().uid = 'owner';
    RecordingWaitDeferrals open() => RecordingWaitDeferrals(() => now, persist: true);
    final waits = open();
    await waits.defer({'wal:private.bin'}, null, park: true);
    final gate = SyncUploadGate(
      limiter: limiter,
      clock: () => now,
      uploader: uploadLocalFilesV2,
      fairUseStatusLoader: () async => {'stage': 'none'},
      recordingWaits: waits,
    );
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      persistWals: (_) async {},
      uploadGate: gate,
      jobStatusFetcher: (_) async => SyncJobFetch(
          syncJobFetchOutcomeForStatusCode(200),
          SyncJobStatusResponse.fromJson({
            'job_id': 'job-1',
            'status': 'partial_failure',
            'total_segments': 2,
            'processed_segments': 2,
            'successful_segments': 1,
            'failed_segments': 1,
          })),
    );
    final wal = pending(1)..retryCount = walMaxAutoRetries - 1;
    final sibling = pending(2)..jobId = wal.jobId;
    sync.testWals = [wal, sibling];
    await sync.reconcileUploadedWals();
    expect(wal.status, WalStatus.miss);
    expect(sibling.status, WalStatus.miss);
    expect(await sync.resetExhaustedAutoRetries(), 1);
    expect(open().isWaiting('wal:audio_1.bin'), isTrue);
    expect(open().isWaiting('wal:audio_2.bin'), isFalse);
    await waits.deferExhaustedJob(['private.bin']);
    now = now.add(const Duration(minutes: 30));
    expect(open().isWaiting('wal:audio_1.bin'), isFalse);
    expect(open().isWaiting('wal:private.bin'), isTrue);
  });

  test('reconnect wakes join one pass and completed passes are spaced, including transient retry', () async {
    var active = 0, maxActive = 0, calls = 0;
    var gate = Completer<SyncJobFetch>();
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        jobStatusFetcher: (id) async {
          calls++;
          active++;
          maxActive = maxActive < active ? active : maxActive;
          try {
            return await gate.future;
          } finally {
            active--;
          }
        });
    sync.testWals = [pending(0)];
    final first = sync.reconcileUploadedWals();
    await Future<void>.delayed(Duration.zero);
    final joined = [for (var i = 0; i < 30; i++) sync.reconcileUploadedWals()];
    expect(calls, 1);
    gate.complete(SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: 'job-0', status: 'processing')));
    await Future.wait([first, ...joined]);
    for (var i = 0; i < 39; i++) {
      now = now.add(const Duration(milliseconds: 500));
      await sync.reconcileUploadedWals();
    }
    expect(calls, 1, reason: 'reconnect cannot cause a pass every half second');
    now = now.add(const Duration(milliseconds: 500));
    gate = Completer<SyncJobFetch>()..complete(const SyncJobFetch(SyncJobFetchOutcome.transient));
    await sync.reconcileUploadedWals();
    expect(calls, 2);
    // Existing per-job backoff and pass pacing both remain in force.
    now = now.add(const Duration(minutes: 5));
    gate = Completer<SyncJobFetch>()
      ..complete(SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: 'job-0', status: 'completed')));
    await sync.reconcileUploadedWals();
    expect(calls, 3);
    expect(maxActive, 1);
    expect(sync.testWals.single.status, WalStatus.synced);
  });

  group('status_fetch_failure_isolated', () {
    tearDown(() => ReliabilityExperiments.overrideForTesting(null));
    late List<String> calls;
    LocalWalSyncImpl stalledFirstJob() {
      calls = <String>[];
      return LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          jobStatusFetcher: (id) async {
            calls.add(id);
            if (id == 'job-0') throw TimeoutException('stalled status GET');
            return SyncJobFetch(SyncJobFetchOutcome.ok,
                SyncJobStatusResponse(jobId: id, status: id == 'job-1' ? 'processing' : 'completed'));
          })
        ..testWals = [for (var i = 0; i < 3; i++) pending(i)];
    }

    test('on: a timed-out GET and a still-processing job do not hide a completed sibling', () async {
      ReliabilityExperiments.overrideForTesting({'status_fetch_failure_isolated'});
      final sync = stalledFirstJob();
      await sync.reconcileUploadedWals();
      expect(calls, ['job-0', 'job-1', 'job-2']);
      expect(sync.testWals.map((w) => w.status), [WalStatus.uploaded, WalStatus.uploaded, WalStatus.synced]);
    });

    test('off (baseline): a timed-out GET ends the pass before its siblings are read', () async {
      ReliabilityExperiments.overrideForTesting({});
      final sync = stalledFirstJob();
      await expectLater(sync.reconcileUploadedWals(), throwsA(isA<TimeoutException>()));
      expect(calls, ['job-0']);
      expect(sync.testWals.map((w) => w.status), [WalStatus.uploaded, WalStatus.uploaded, WalStatus.uploaded]);
    });
  });

  group('receipt_long_poll: paced status polls for jobs the wait covers', () {
    tearDown(() => ReliabilityExperiments.overrideForTesting(null));

    test('a waiting job is polled once it is a minute old, then at most once a minute', () async {
      ReliabilityExperiments.overrideForTesting({'receipt_long_poll'});
      final calls = <String>[];
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          receiptWaitFetcher: (ids, abort) => abort.then((_) => const SyncReceiptBatch({}, {})),
          jobStatusFetcher: (id) async {
            calls.add(id);
            return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing'));
          });
      final seconds = now.millisecondsSinceEpoch ~/ 1000;
      sync.testWals = [pending(0)..uploadedAt = seconds - 30, pending(1)..uploadedAt = seconds - 120];
      sync.startReceiptWait((_) async {});
      await sync.reconcileUploadedWals();
      expect(calls, ['job-1']);
      // Thirty seconds on: the newer job turns a minute old; the older one was polled 30 s ago.
      now = now.add(const Duration(seconds: 30));
      await sync.reconcileUploadedWals();
      expect(calls, ['job-1', 'job-0']);
      now = now.add(const Duration(seconds: 30));
      await sync.reconcileUploadedWals();
      expect(calls, ['job-1', 'job-0', 'job-1']);
      sync.stopReceiptWait();
      await Future<void>.delayed(Duration.zero);
    });

    test('a longer server hint outlasts the one-minute floor', () async {
      ReliabilityExperiments.overrideForTesting({'receipt_long_poll'});
      final calls = <String>[];
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          receiptWaitFetcher: (ids, abort) => abort.then((_) => const SyncReceiptBatch({}, {})),
          jobStatusFetcher: (id) async {
            calls.add(id);
            return SyncJobFetch(
                SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing', pollAfterMs: 300000));
          });
      sync.testWals = [pending(0)..uploadedAt = now.millisecondsSinceEpoch ~/ 1000 - 120];
      sync.startReceiptWait((_) async {});
      await sync.reconcileUploadedWals();
      now = now.add(const Duration(seconds: 120));
      await sync.reconcileUploadedWals();
      expect(calls, ['job-0']);
      now = now.add(const Duration(seconds: 180));
      await sync.reconcileUploadedWals();
      expect(calls, ['job-0', 'job-0']);
      sync.stopReceiptWait();
      await Future<void>.delayed(Duration.zero);
    });

    test('the foreground pass timer stops growing at one minute with the master on', () {
      ReliabilityExperiments.overrideForTesting({});
      expect([for (var i = 0; i < 7; i++) SyncReconciler.idleDelaySeconds(i)], [20, 20, 30, 45, 60, 120, 120]);
      ReliabilityExperiments.overrideForTesting({'receipt_long_poll'});
      expect([for (var i = 0; i < 7; i++) SyncReconciler.idleDelaySeconds(i)], [20, 20, 30, 45, 60, 60, 60]);
    });
  });

  group('receipt_long_poll on the GET polling path', () {
    tearDown(() => ReliabilityExperiments.overrideForTesting(null));

    for (final on in [false, true]) {
      test('GET never settles a recording reassigned to a different job (long poll $on)', () async {
        ReliabilityExperiments.overrideForTesting(on ? {'receipt_long_poll'} : {});
        late final LocalWalSyncImpl sync;
        sync = LocalWalSyncImpl(_Listener(),
            now: () => now,
            persistWals: (_) async {},
            jobStatusFetcher: (id) async {
              sync.testWals.single.jobId = 'job-reclaimed';
              return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'completed'));
            });
        sync.testWals = [pending(0)];
        await sync.reconcileUploadedWals();
        expect(sync.testWals.single.status, WalStatus.uploaded);
        expect(sync.testWals.single.jobId, 'job-reclaimed');
        expect(sync.testWals.single.syncedAt, 0);
      });

      test('receipt_long_poll=$on honors a 429 even when the file has moved', () async {
        ReliabilityExperiments.overrideForTesting(on ? {'receipt_long_poll'} : {});
        final file = pending(0);
        final sync = LocalWalSyncImpl(_Listener(),
            now: () => now,
            jobStatusFetcher: (id) async {
              file.jobId = 'job-reclaimed';
              return SyncJobFetch.throttled(
                  SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle, retryAfterSeconds: 120));
            });
        sync.testWals = [file];
        await sync.reconcileUploadedWals();
        expect(limiter.activeRetryAfterSeconds, 120);
        expect(file.status, WalStatus.uploaded);
        expect(file.jobId, 'job-reclaimed');
      });
    }

    for (final on in [false, true]) {
      test(
          on
              ? 'on: SyncReconciler.dispose detaches the phone store'
              : 'off (baseline): SyncReconciler.dispose only cancels its timer; a later poke still reconciles',
          () async {
        ReliabilityExperiments.overrideForTesting(on ? {'receipt_long_poll'} : {});
        addTearDown(() => RecordingTransferCoordinator.instance.setForeground(true));
        final calls = <String>[];
        final sync = LocalWalSyncImpl(_Listener(),
            now: () => now,
            persistWals: (_) async {},
            jobStatusFetcher: (id) async {
              calls.add(id);
              return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'completed'));
            });
        sync.testWals = [pending(0)];
        final reconciler = SyncReconciler.instance;
        // Backgrounded: attach opens no receipt wait and a pass arms no timer.
        reconciler.onBackground();
        reconciler.attach(sync, (_) async {});
        reconciler.dispose();
        await reconciler.poke();
        expect(calls, on ? isEmpty : ['job-0']);
      });
    }

    test('off (baseline): startReceiptWait creates no waiter, so every accepted job stays on GET polling', () async {
      ReliabilityExperiments.overrideForTesting({});
      final calls = <String>[];
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          jobStatusFetcher: (id) async {
            calls.add(id);
            return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing'));
          });
      sync.testWals = [pending(0), pending(1)];
      sync.startReceiptWait((_) async {});
      await sync.reconcileUploadedWals();
      sync.stopReceiptWait();
      expect(calls, ['job-0', 'job-1']);
      await expectLater(waitForSyncReceipts(['job-0'], Completer<void>().future), throwsStateError);
    });
  });

  test('first polls are immediate unless an upload explicitly supplies a poll deadline', () async {
    final poller = SyncJobPoller(clock: () => now);
    final seen = <String>[];
    Future<SyncJobFetch> fetch(String id) async {
      seen.add(id);
      return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'completed'));
    }

    await poller.fetch('restored-job', fetch);
    expect(seen, ['restored-job'], reason: 'persisted jobs have no artificial initial delay');
    poller.defer('new-upload', 90000);
    await poller.fetch('new-upload', fetch);
    now = now.add(const Duration(seconds: 89));
    await poller.fetch('new-upload', fetch);
    expect(seen, ['restored-job'], reason: 'wake triggers cannot bypass the server upload hint');
    now = now.add(const Duration(seconds: 1));
    await poller.fetch('new-upload', fetch);
    expect(seen, ['restored-job', 'new-upload'], reason: 'skipped polls do not extend the deadline');
  });

  test('singleton reset removes request budget, per-job deadlines and confirmed-missing owners', () async {
    final poller = SyncJobPoller.instance;
    Future<SyncJobFetch> missing(String _) async => const SyncJobFetch(SyncJobFetchOutcome.notFound);
    await poller.fetch('expired', missing);
    now = now.add(SyncJobPoller.missingConfirmationInterval);
    await poller.fetch('expired', missing);
    expect(() => poller.validateOwner(UploadFilesResult.queued('expired')), throwsA(isA<SyncRateLimitedException>()));
    var requests = 0;
    Future<SyncJobFetch> fetch(String id) async {
      requests++;
      return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing'));
    }

    for (var i = 0; i < 18; i++) {
      await poller.fetch('job-$i', fetch);
    }
    expect(requests, 17, reason: 'the confirmed-missing request consumes one slot');
    limiter.markLimited(retryAfterSeconds: 120, reason: RateLimitReason.edgeThrottle);
    expect(poller.beginPass(), isFalse);
    limiter.clear();
    poller.resetForTesting(clock: () => now);
    expect(limiter.isLimited, isFalse);
    expect(poller.beginPass(), isTrue);
    poller.endPass();
    poller.validateOwner(UploadFilesResult.queued('expired'));
    await poller.fetch('job-0', fetch);
    expect(requests, 18, reason: 'a new test can poll the same job at the same time');
  });

  group('park during receipt reconciliation', () {
    final coordinator = RecordingTransferCoordinator.instance;
    final reconciler = SyncReconciler.instance;
    late bool parked;
    late List<String> surfaced;

    void attach(LocalWalSyncImpl phone, {RecordingTransferDrain? drain}) {
      parked = false;
      surfaced = [];
      reconciler.onBackground();
      reconciler.attach(phone, (result) async => surfaced.addAll(result.newConversationIds));
      coordinator.holdsBacklogForParkedUplink = () => parked;
      coordinator.configure(
        reconcile: reconciler.poke,
        discover: () async {},
        refreshPending: () async {},
        drain: drain ?? () async => const RecordingTransferDrainResult.skipped(),
        hasAcceptedJobs: () => phone.hasUploadedWals,
        autoUploadEnabled: () => drain != null,
        connectivityChanges: const Stream.empty(),
        initiallyConnected: true,
      );
    }

    tearDown(() {
      coordinator.holdsBacklogForParkedUplink = null;
      coordinator.setForeground(true);
      coordinator.dispose();
      reconciler.dispose();
      ReliabilityExperiments.overrideForTesting(null);
    });

    test('a park during server cancellation holds the first status GET until unpark', () async {
      final store = PreferencesWalServerCancelStore();
      await store.save([const WalServerCancelTombstone(jobId: 'deleted', ownerUid: null, createdAt: 1)]);
      final cancelling = Completer<void>();
      final reply = Completer<SyncJobCancelResult>();
      final reads = <String>[];
      final phone = LocalWalSyncImpl(_Listener(),
          now: () => now,
          serverCancelStore: store,
          serverCancel: (_) {
            cancelling.complete();
            return reply.future;
          },
          jobStatusFetcher: (id) async {
            reads.add(id);
            return const SyncJobFetch(SyncJobFetchOutcome.transient);
          });
      phone.testWals = [pending(0)];
      attach(phone);
      final pass = coordinator.wake(WakeTrigger.periodic);
      await cancelling.future;
      parked = true;
      reply.complete(const SyncJobCancelResult(SyncJobCancelOutcome.alreadyProcessed));
      await pass;
      expect(await store.load(), isEmpty, reason: 'keep the cancellation result');
      expect(reads, isEmpty);
      parked = false;
      now = now.add(LocalWalSyncImpl.reconcilePassInterval);
      await coordinator.wake(WakeTrigger.parkedUplinkUnparked);
      expect(reads, ['job-0'], reason: 'End and storage risk unpark before waking');
    });

    testWidgets('a receipt tick keeps the first answer but issues no next GET after parking', (tester) async {
      ReliabilityExperiments.overrideForTesting({'receipt_check_during_drain'});
      final drain = Completer<RecordingTransferDrainResult>();
      final first = Completer<SyncJobFetch>();
      final reads = <String>[];
      final saved = <WalStatus>[];
      final phone = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (rows) async => saved.addAll(rows.map((w) => w.status)),
          jobStatusFetcher: (id) async {
            reads.add(id);
            if (id == 'job-0') return first.future;
            return const SyncJobFetch(SyncJobFetchOutcome.transient);
          });
      attach(phone, drain: () => drain.future);
      final pass = coordinator.wake(WakeTrigger.periodic);
      await tester.pump();
      phone.testWals = [pending(0), pending(1)];
      now = now.add(SyncJobPoller.minimumInterval);
      await tester.pump(SyncJobPoller.minimumInterval);
      expect(reads, ['job-0']);
      parked = true;
      first.complete(SyncJobFetch(
          SyncJobFetchOutcome.ok,
          SyncJobStatusResponse(
              jobId: 'job-0',
              status: 'completed',
              result: SyncLocalFilesResponse(newConversationIds: ['conv'], updatedConversationIds: []))));
      drain.complete(const RecordingTransferDrainResult.skipped());
      await tester.pump();
      await pass;
      expect(surfaced, ['conv']);
      expect(saved, [WalStatus.synced, WalStatus.uploaded]);
      expect(phone.testWals.last.jobId, 'job-1');
      expect(reads, ['job-0'], reason: 'job-1 must wait for a later window');
    });

    for (final trigger in [WakeTrigger.manualRingUpload, WakeTrigger.parkedUplinkBurst]) {
      test('${trigger.name} may still read receipts while parked', () async {
        final reads = <String>[];
        final phone = LocalWalSyncImpl(_Listener(), jobStatusFetcher: (id) async {
          reads.add(id);
          return const SyncJobFetch(SyncJobFetchOutcome.transient);
        });
        phone.testWals = [pending(0), pending(1)];
        attach(phone);
        parked = true;
        await coordinator.wake(trigger);
        expect(reads, ['job-0', 'job-1']);
      });
    }
  });

  test('50 pending jobs and five serial wakes cannot produce 250 polls', () async {
    var requests = 0;
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        jobStatusFetcher: (id) async {
          requests++;
          return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing'));
        },
        persistWals: (_) async {});
    sync.testWals = List.generate(50, pending);
    final coordinator = RecordingTransferCoordinator(
        reconcile: () async {
          await sync.reconcileUploadedWals();
        },
        drain: () async => const RecordingTransferDrainResult.skipped(),
        discover: () async {},
        refreshPending: () async {},
        autoUploadEnabled: () => false);
    addTearDown(coordinator.dispose);
    for (var i = 0; i < 5; i++) {
      await coordinator.wake(WakeTrigger.socketReconnected);
      now = now.add(const Duration(seconds: 10));
    }
    expect(requests, lessThanOrEqualTo(18), reason: 'baseline makes 50 x 5 = 250 requests in 50 seconds');
    expect(sync.testWals.every((wal) => wal.status == WalStatus.uploaded), isTrue);
  });

  test('large reconcile backlog visits only one due batch and eventually acknowledges every job', () async {
    final poller = _CountingPoller(clock: () => now);
    final summaries = <RegisteredEvent>[];
    var requests = 0;
    var maxActive = 0;
    var active = 0;
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      jobPoller: poller,
      backlogTelemetry: WalBacklogTelemetry(emit: summaries.add),
      persistWals: (_) async {},
      jobStatusFetcher: (id) async {
        requests++;
        active++;
        if (active > maxActive) maxActive = active;
        await Future<void>.delayed(Duration.zero);
        active--;
        return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'completed'));
      },
    );
    sync.testWals = List.generate(127, pending);
    for (var pass = 0; pass < 8; pass++) {
      final before = poller.attempts;
      await sync.reconcileUploadedWals();
      expect(poller.attempts - before, lessThanOrEqualTo(SyncJobPoller.maxRequestsPerMinute));
      final after = poller.attempts;
      await sync.reconcileUploadedWals();
      expect(poller.attempts, after, reason: 'budget-denied jobs never enter fetch or emit transient diagnostics');
      now = now.add(const Duration(minutes: 1));
    }
    expect(requests, 127);
    expect(poller.attempts, requests);
    expect(maxActive, 1);
    expect(sync.testWals, hasLength(127));
    expect(sync.testWals.map((wal) => wal.status), everyElement(WalStatus.synced));
    expect(sync.testWals.map((wal) => wal.syncedAt), everyElement(greaterThan(0)));
    expect(summaries.whereType<WalReconcilePollSummary>(), hasLength(7));
    expect(summaries.whereType<WalReconcilePollSummary>().fold<int>(0, (n, e) => n + e.polledJobs), 126);
    expect(summaries.first.properties, {
      'backlog_jobs': 127,
      'polled_jobs': 18,
      'transient_jobs': 0,
      'throttled_jobs': 0,
      'missing_confirmation_jobs': 0,
      'locally_deferred_jobs': 109,
    });
  });

  test('real reconciliation summarizes actual transient and throttle results without acknowledging audio', () async {
    final events = <RegisteredEvent>[];
    var requests = 0;
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      backlogTelemetry: WalBacklogTelemetry(emit: events.add),
      persistWals: (_) async {},
      jobStatusFetcher: (_) async {
        requests++;
        return requests == 2
            ? SyncJobFetch.throttled(
                SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle, retryAfterSeconds: 60))
            : const SyncJobFetch(SyncJobFetchOutcome.transient);
      },
    );
    sync.testWals = List.generate(50, pending);
    await sync.reconcileUploadedWals();
    expect(requests, 2);
    expect(events.single.properties, {
      'backlog_jobs': 50,
      'polled_jobs': 2,
      'transient_jobs': 1,
      'throttled_jobs': 1,
      'missing_confirmation_jobs': 0,
      'locally_deferred_jobs': 48,
    });
    expect(sync.testWals.map((w) => w.status), everyElement(WalStatus.uploaded));
    await sync.reconcileUploadedWals();
    expect(events, hasLength(1));
  });

  test('a synchronous account cutover during completion cannot emit the prior account poll counts', () async {
    final events = <RegisteredEvent>[];
    final listener = _AccountSwitchListener();
    final sync = LocalWalSyncImpl(
      listener,
      now: () => now,
      backlogTelemetry: WalBacklogTelemetry(emit: events.add),
      persistWals: (_) async {},
      jobStatusFetcher: (id) async =>
          SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'completed')),
    );
    listener.onSynced = sync.clearUserData;
    sync.testWals = List.generate(50, pending);
    await sync.reconcileUploadedWals();
    expect(sync.testWals, isEmpty);
    expect(sync.testRetiredWals, hasLength(50));
    expect(events, isEmpty, reason: 'the old generation cannot attribute counts to the successor identity');
  });

  test('unconfirmed missing jobs are not reported as network transients', () async {
    final events = <RegisteredEvent>[];
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      backlogTelemetry: WalBacklogTelemetry(emit: events.add),
      persistWals: (_) async {},
      jobStatusFetcher: (_) async => const SyncJobFetch(SyncJobFetchOutcome.notFound),
    );
    sync.testWals = [pending(0)];
    await sync.reconcileUploadedWals();
    expect(events.single.properties, {
      'backlog_jobs': 1,
      'polled_jobs': 1,
      'transient_jobs': 0,
      'throttled_jobs': 0,
      'missing_confirmation_jobs': 1,
      'locally_deferred_jobs': 0,
    });
    expect(sync.testWals.single.status, WalStatus.uploaded);
    await sync.reconcileUploadedWals();
    expect(events, hasLength(1), reason: 'the local confirmation cooldown is not a failed network attempt');
  });

  test('127 restored uploads recover without deleting audio or letting a queued job starve siblings', () async {
    final requests = <DateTime>[];
    final persisted = <Map<String, dynamic>>[];
    var throttle = true;
    var transient = true;
    var uploads = 0;
    final originals = <String, List<int>>{};
    final wals = List.generate(127, pending);
    wals[0].jobId = null;
    wals[1].jobId = '   ';
    wals[2].jobId = '';
    // One orphan no longer has local audio. It must remain unavailable, not
    // be acknowledged as processed or silently removed to unblock the queue.
    for (var i = 0; i < wals.length; i++) {
      if (i == 2) continue;
      final bytes = <int>[i, 1, 2, 3];
      originals[wals[i].filePath!] = bytes;
      await File('${dir.path}/${wals[i].filePath}').writeAsBytes(bytes);
    }
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      persistWals: (items) async {
        persisted
          ..clear()
          ..addAll(items.map((wal) => wal.toJson()));
      },
      uploadGate: SyncUploadGate(
        limiter: limiter,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          uploads++;
          expect(files.length, 2, reason: 'only the retained orphan files need re-upload');
          for (final file in files) {
            expect(await file.readAsBytes(), originals[file.path.split('/').last]);
          }
          return UploadFilesResult.queued('recovered-orphans');
        },
      ),
      jobStatusFetcher: (id) async {
        requests.add(now);
        if (throttle) {
          throttle = false;
          return SyncJobFetch.throttled(
              SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle, retryAfterSeconds: 120));
        }
        if (id == 'job-4' && transient) {
          transient = false;
          return const SyncJobFetch(SyncJobFetchOutcome.transient);
        }
        return SyncJobFetch(
            SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: id == 'job-3' ? 'queued' : 'completed'));
      },
    );
    sync.testWals = wals;
    await sync.reconcileUploadedWals();
    expect(requests, hasLength(1), reason: 'the first 429 stops the entire pass');
    expect(wals.take(2).every((wal) => wal.status == WalStatus.miss), isTrue);
    expect(wals[2].status, WalStatus.corrupted);
    expect(wals.skip(3).every((wal) => wal.status == WalStatus.uploaded), isTrue);
    await sync.reconcileUploadedWals();
    expect(requests, hasLength(1), reason: 'repeated wakes respect the account cooldown');

    now = now.add(const Duration(minutes: 2));
    await sync.syncAll();
    expect(uploads, 1);
    for (var pass = 0; pass < 12; pass++) {
      now = now.add(const Duration(minutes: 1));
      await sync.reconcileUploadedWals();
    }
    expect(wals.where((wal) => wal.status == WalStatus.synced), hasLength(125));
    expect(wals[2].status, WalStatus.corrupted);
    expect(wals[3].status, WalStatus.uploaded, reason: 'queued is never fabricated as successful');
    expect(wals[3].jobId, 'job-3');
    expect(wals.where((wal) => wal.status != WalStatus.corrupted).every((wal) => wal.retryCount == 0), isTrue);
    expect(persisted.map(Wal.fromJson).where((wal) => wal.status == WalStatus.synced), hasLength(125));
    for (final request in requests) {
      expect(
          requests
              .where((other) => other.isAfter(request.subtract(const Duration(minutes: 1))) && !other.isAfter(request))
              .length,
          lessThanOrEqualTo(SyncJobPoller.maxRequestsPerMinute));
    }
    for (final entry in originals.entries) {
      expect(await File('${dir.path}/${entry.key}').readAsBytes(), entry.value);
    }
  });

  LocalWalSyncImpl orphanSync(List<Map<String, dynamic>> persisted, {void Function()? onPoll}) => LocalWalSyncImpl(
        _Listener(),
        now: () => now,
        persistWals: (items) async {
          persisted
            ..clear()
            ..addAll(items.map((wal) => wal.toJson()));
        },
        jobStatusFetcher: (id) async {
          onPoll?.call();
          return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing'));
        },
      );

  Future<List<Wal>> orphanRows(int count) async {
    final rows = List.generate(count, pending)..forEach((wal) => wal.jobId = null);
    for (final wal in rows) {
      await File('${dir.path}/${wal.filePath}').writeAsBytes([1, 2, 3]);
    }
    return rows;
  }

  test('a recording admitted while orphan uploads are checked does not break recovery', () async {
    final persisted = <Map<String, dynamic>>[];
    final orphans = await orphanRows(3);
    final incoming = Wal(
        timerStart: 1700000100,
        codec: BleAudioCodec.opus,
        seconds: 31,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: 'incoming.bin');
    await File('${dir.path}/incoming.bin').writeAsBytes([9, 9, 9]);
    final sync = orphanSync(persisted);
    final wals = [...orphans];
    sync.testWals = wals;

    // The pass suspends on the first orphan's file check; the new recording is
    // appended synchronously before addExternalWal's first await.
    final pass = sync.reconcileUploadedWals();
    final admitted = sync.addExternalWal(incoming, admittedGeneration: sync.sessionGeneration);
    await expectLater(pass, completes);
    await admitted;

    expect(orphans.every((wal) => wal.status == WalStatus.miss && wal.jobId == null), isTrue,
        reason: 'retained orphan audio re-enters the upload path');
    expect(orphans.every((wal) => wal.retryCount == 0), isTrue, reason: 'recovery spends no retry budget');
    expect(sync.testWals.where((wal) => identical(wal, incoming)), hasLength(1));
    expect(incoming.status, WalStatus.miss);
    final saved = persisted.map(Wal.fromJson).toList();
    expect(saved.where((wal) => wal.filePath == 'incoming.bin'), hasLength(1), reason: 'the new recording is durable');
    for (final orphan in orphans) {
      expect(saved.singleWhere((wal) => wal.filePath == orphan.filePath).status, WalStatus.miss,
          reason: 'recovery is persisted, not only in memory');
    }
    for (final wal in [...orphans, incoming]) {
      expect(await File('${dir.path}/${wal.filePath}').exists(), isTrue, reason: 'no retained audio is deleted');
    }
  });

  test('orphan rows that changed during a file check are re-read before they move', () async {
    final persisted = <Map<String, dynamic>>[];
    var polls = 0;
    final orphans = await orphanRows(4);
    final sync = orphanSync(persisted, onPoll: () => polls++);
    final wals = [...orphans];
    sync.testWals = wals;

    final pass = sync.reconcileUploadedWals();
    orphans[0].jobId = 'job-new'; // a newer upload claimed this row
    sync.testWals.remove(orphans[1]); // retention released this row
    orphans[2].status = WalStatus.synced; // another path already finished it
    await expectLater(pass, completes);

    expect(orphans[0].status, WalStatus.uploaded, reason: 'newer upload state is never overwritten');
    expect(orphans[0].jobId, 'job-new');
    expect(orphans[1].status, WalStatus.uploaded, reason: 'a row no longer owned by this sync is left alone');
    expect(orphans[2].status, WalStatus.synced);
    expect(orphans[3].status, WalStatus.miss);
    expect(orphans.every((wal) => wal.retryCount == 0), isTrue);
    expect(polls, 1, reason: 'existing job polling still runs for the newly claimed handle');
  });

  test('an account change during an orphan file check leaves every row untouched', () async {
    final persisted = <Map<String, dynamic>>[];
    final orphans = await orphanRows(2);
    final sync = orphanSync(persisted);
    sync.testWals = [...orphans];

    final pass = sync.reconcileUploadedWals();
    sync.clearUserData();
    await expectLater(pass, completes);

    expect(orphans.every((wal) => wal.status == WalStatus.uploaded && wal.jobId == null), isTrue,
        reason: 'the retired session moves nothing');
  });

  test('shared budget, per-job cadence, server hint, fairness and sliding window', () async {
    final poller = SyncJobPoller(clock: () => now);
    final seen = <String>[];
    Future<SyncJobFetch> fetch(String id) async {
      seen.add(id);
      return SyncJobFetch(SyncJobFetchOutcome.ok,
          SyncJobStatusResponse(jobId: id, status: 'processing', pollAfterMs: id == '0' ? 90000 : null));
    }

    for (final id in poller.ordered(List.generate(50, (i) => '$i'))) {
      await poller.fetch(id, fetch);
    }
    expect(seen.length, 18);
    now = now.add(const Duration(seconds: 20));
    await poller.fetch('0', fetch);
    await poller.fetch('49', fetch);
    expect(seen.length, 18);
    now = now.add(const Duration(seconds: 40));
    final next = poller.ordered(List.generate(50, (i) => '$i'));
    expect(seen, isNot(contains(next.first)), reason: 'unpolled jobs precede jobs already polled');
    for (final id in next) {
      await poller.fetch(id, fetch);
    }
    expect(seen.length, 36);
    expect(seen.where((id) => id == '0').length, 1);
  });

  test('overlapping passes join; each job has one request in flight', () async {
    var requests = 0;
    final gate = Completer<SyncJobFetch>();
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        jobStatusFetcher: (_) {
          requests++;
          return gate.future;
        });
    sync.testWals = [pending(1)];
    final first = sync.reconcileUploadedWals();
    final second = sync.reconcileUploadedWals();
    gate.complete(const SyncJobFetch(SyncJobFetchOutcome.transient));
    await Future.wait([first, second]);
    expect(requests, 1);
  });

  test('poll 429 stops the pass and all subsequent wakes during cooldown', () async {
    var requests = 0;
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        jobStatusFetcher: (_) async {
          requests++;
          return SyncJobFetch.throttled(
              SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle, retryAfterSeconds: 120));
        });
    sync.testWals = List.generate(50, pending);
    await sync.reconcileUploadedWals();
    now = now.add(const Duration(minutes: 1));
    await sync.reconcileUploadedWals();
    expect(requests, 1);
    expect(limiter.reason, RateLimitReason.edgeThrottle);
    expect(limiter.activeRetryAfterSeconds, 60);
    now = now.add(const Duration(seconds: 59));
    await sync.reconcileUploadedWals();
    expect(requests, 1);
    expect(limiter.activeRetryAfterSeconds, 1);
    now = now.add(const Duration(seconds: 1));
    expect(limiter.isLimited, isFalse);
    await sync.reconcileUploadedWals();
    expect(requests, 2, reason: 'the real limiter expires exactly at its injected deadline');
    expect(sync.testWals.every((wal) => wal.status == WalStatus.uploaded && wal.retryCount == 0), isTrue);
  });

  test('404 requires a second missing read after five minutes; no retry spent', () async {
    var requests = 0;
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        jobStatusFetcher: (_) async {
          requests++;
          return const SyncJobFetch(SyncJobFetchOutcome.notFound);
        });
    final wal = pending(1);
    await File('${dir.path}/audio_1.bin').writeAsBytes([1, 2]);
    sync.testWals = [wal];
    await sync.reconcileUploadedWals();
    expect(wal.status, WalStatus.uploaded);
    now = now.add(const Duration(minutes: 4));
    await sync.reconcileUploadedWals();
    expect(requests, 1);
    now = now.add(const Duration(minutes: 1));
    await sync.reconcileUploadedWals();
    expect(requests, 2);
    expect(wal.status, WalStatus.miss);
    expect(wal.retryCount, 0);
    expect(wal.jobId, isNull);
  });

  test('409 content in progress pauses batch and manual uploads without failures or retries', () async {
    var uploads = 0;
    final gate = SyncUploadGate(
        limiter: limiter,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          uploads++;
          throw SyncRateLimitedException(
              kind: SyncRateLimitKind.edgeThrottle, retryAfterSeconds: 60, reasonCode: 'sync_content_in_progress');
        });
    final sync = LocalWalSyncImpl(_Listener(), uploadGate: gate, persistWals: (_) async {});
    final wal = pending(1)
      ..status = WalStatus.miss
      ..jobId = null;
    await File('${dir.path}/audio_1.bin').writeAsBytes([1, 2]);
    sync.testWals = [wal];
    final result = await sync.syncAll();
    await sync.syncWal(wal: wal);
    expect(uploads, 1);
    expect(result?.localUploadFailures, 0);
    expect(wal.retryCount, 0);
    expect(wal.status, WalStatus.miss);
    expect(wal.isSyncing, isFalse);
  });

  test('a confirmed missing 409 owner cannot be adopted again', () async {
    final poller = SyncJobPoller.instance;
    final wal = pending(1);
    await File('${dir.path}/audio_1.bin').writeAsBytes([1, 2]);
    final gate = SyncUploadGate(
        limiter: limiter,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: (files,
                {onUploadProgress,
                conversationId,
                captureEvidence,
                recordingSessionId,
                audioStartSeconds,
                audioEndSeconds,
                claimLiveCapture = false,
                geolocation}) async =>
            syncContentInProgressResult(http.Response('{"code":"sync_content_in_progress","job_id":"job-1"}', 409))!);
    final sync = LocalWalSyncImpl(_Listener(),
        jobPoller: poller,
        uploadGate: gate,
        now: () => now,
        persistWals: (_) async {},
        jobStatusFetcher: (_) async => const SyncJobFetch(SyncJobFetchOutcome.notFound));
    sync.testWals = [wal];
    await sync.reconcileUploadedWals();
    now = now.add(const Duration(minutes: 5));
    await sync.reconcileUploadedWals();
    expect(wal.status, WalStatus.miss);
    await sync.syncAll();
    expect(wal.status, WalStatus.miss);
    expect(wal.jobId, isNull);
    expect(wal.retryCount, 0);
    expect(limiter.activeRetryAfterSeconds, 60);
  });

  test('Transcribe Later confirmed 404 keeps the file and auto-uploads again', () async {
    const name = 'audio_omibatchphoneauto_opus_fs320_16000_1_fs320_1720000001.bin';
    await File('${dir.path}/$name').writeAsBytes([4, 0, 0, 0, 1, 2, 3, 4]);
    SharedPreferencesUtil().uid = 'owner';
    await SharedPreferencesUtil().saveString('batchAudioDir', dir.path);
    await SharedPreferencesUtil().saveString('localRecordingJobs', jsonEncode({name: 'expired'}));
    var uploads = 0;
    final gate = SyncUploadGate(
        limiter: limiter,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          uploads++;
          expect(files.single.existsSync(), isTrue);
          return UploadFilesResult.queued('replacement');
        });
    final sync = LocalWalSyncImpl(_Listener(),
        uploadGate: gate,
        now: () => now,
        freeDiskBytes: () async => 4 * 1024 * 1024 * 1024,
        jobStatusFetcher: (_) async => const SyncJobFetch(SyncJobFetchOutcome.notFound));
    await sync.loadForOnDeviceWorker();
    await NativeRecordingIntake(sync).scan();
    await sync.reconcileUploadedWals();
    expect(uploads, 0);
    now = now.add(const Duration(minutes: 5));
    await sync.reconcileUploadedWals();
    await sync.syncAll();
    expect(File('${dir.path}/$name').existsSync(), isTrue);
    expect(uploads, 1);
    expect((await sync.getAllWals()).single.jobId, 'replacement');
    expect(SharedPreferencesUtil().getString('localRecordingJobs'), isEmpty);
  });

  test('migrated native jobs and device jobs share one reconciliation pass and budget', () async {
    const name = 'audio_omibatchphone_opus_16000_1_fs320_1720000001.bin';
    await File('${dir.path}/$name').writeAsBytes([1, 0, 0, 0, 5]);
    SharedPreferencesUtil().uid = 'owner';
    await SharedPreferencesUtil().saveString('batchAudioDir', dir.path);
    await SharedPreferencesUtil().saveString('localRecordingJobs', jsonEncode({name: 'phone-job'}));
    var requests = 0;
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        freeDiskBytes: () => Future.value(4 * 1024 * 1024 * 1024),
        jobPoller: SyncJobPoller.instance,
        jobStatusFetcher: (id) async {
          requests++;
          return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing'));
        });
    await sync.loadForOnDeviceWorker();
    sync.testWals = List.generate(50, pending);
    await NativeRecordingIntake(sync).scan();
    await Future.wait([sync.reconcileUploadedWals(), sync.reconcileUploadedWals()]);
    expect(requests, 18);
    await sync.reconcileUploadedWals();
    expect(requests, 18);
    now = now.add(const Duration(minutes: 1));
    await sync.reconcileUploadedWals();
    expect(requests, 36);
    expect((await sync.getAllWals()).where((w) => w.filePath == name).single.jobId, 'phone-job');
  });

  test('server hint bounds a single job independently of the request budget', () async {
    final poller = SyncJobPoller(clock: () => now);
    var requests = 0;
    Future<SyncJobFetch> fetch(String id) async {
      requests++;
      return SyncJobFetch(
          SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'processing', pollAfterMs: 90000));
    }

    await poller.fetch('one', fetch);
    now = now.add(const Duration(seconds: 20));
    await poller.fetch('one', fetch);
    expect(requests, 1);
    now = now.add(const Duration(seconds: 69));
    await poller.fetch('one', fetch);
    expect(requests, 1);
    now = now.add(const Duration(seconds: 1));
    await poller.fetch('one', fetch);
    expect(requests, 2);
    expect(poller.beginPass(), isTrue);
    expect(poller.beginPass(), isFalse, reason: 'both polling owners share one pass admission');
    poller.endPass();
    expect(poller.beginPass(), isTrue);
    poller.endPass();
  });

  test('409 with owner id tracks processing job and never reoffers the same bytes', () async {
    var uploads = 0;
    var polls = 0;
    var status = 'processing';
    final gate = SyncUploadGate(
        limiter: limiter,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          uploads++;
          return syncContentInProgressResult(http.Response(
              '{"code":"sync_content_in_progress","job_id":"active-owner","poll_after_ms":120000}', 409))!;
        });
    final sync = LocalWalSyncImpl(_Listener(),
        uploadGate: gate,
        now: () => now,
        persistWals: (_) async {},
        jobStatusFetcher: (id) async {
          polls++;
          expect(id, 'active-owner');
          return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: status));
        });
    final wal = pending(1)
      ..status = WalStatus.miss
      ..jobId = null;
    await File('${dir.path}/audio_1.bin').writeAsBytes([1, 2]);
    sync.testWals = [wal];
    await sync.syncAll();
    expect(wal.status, WalStatus.uploaded);
    expect(wal.jobId, 'active-owner');
    await sync.syncAll();
    await sync.reconcileUploadedWals();
    expect(polls, 0);
    now = now.add(const Duration(minutes: 2));
    await sync.reconcileUploadedWals();
    await sync.syncAll();
    expect(polls, 1);
    expect(wal.status, WalStatus.uploaded);
    expect(File('${dir.path}/audio_1.bin').existsSync(), isTrue);
    status = 'completed';
    now = now.add(const Duration(seconds: 20));
    await sync.reconcileUploadedWals();
    expect(wal.status, WalStatus.synced);
    expect(wal.jobId, isNull);
    expect(polls, 2);
    expect(uploads, 1);
    expect(wal.retryCount, 0);
  });

  test('a shorter concurrent capacity response cannot shorten an edge throttle', () {
    limiter.markLimited(retryAfterSeconds: 120, reason: RateLimitReason.edgeThrottle);
    final edgeDeadline = limiter.until;
    limiter.markLimited(retryAfterSeconds: 60, reason: RateLimitReason.backendBusy);
    expect(limiter.until, edgeDeadline);
    expect(limiter.reason, RateLimitReason.edgeThrottle);
  });

  test('edge throttle is neutral; explicit capacity and fair-use keep distinct copy', () {
    final l = AppLocalizationsEn();
    expect(syncCooldownTitle(RateLimitReason.edgeThrottle, l), l.syncCardThrottlePaused);
    expect(syncCooldownTitle(RateLimitReason.backendBusy, l), l.syncCardBackendBusy);
    expect(syncJobFetchOutcomeForStatusCode(429), SyncJobFetchOutcome.throttled);
    expect(isSyncContentInProgressResponse(http.Response('{"code":"sync_content_in_progress"}', 409)), isTrue);
    expect(isSyncContentInProgressResponse(http.Response('{"code":"other"}', 409)), isFalse);
    expect(isSyncContentInProgressResponse(http.Response('<html/>', 409)), isFalse);
    expect(
        syncContentInProgressResult(http.Response('{"code":"sync_content_in_progress","job_id":"owner-1"}', 409))
            ?.jobId,
        'owner-1');
    expect(syncContentInProgressResult(http.Response('{"code":"sync_content_in_progress"}', 409)), isNull);
  });
}
