import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_transfer_keep_alive.dart';
import 'package:omi/services/wals/sync_wake_scope.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart' show ringDrainRecoveryEnabled;

void main() {
  group('RecordingTransferCoordinator', () {
    testWidgets('receipt_check_during_drain off (baseline): accepted jobs are not checked while a drain is in flight',
        (tester) async {
      ReliabilityExperiments.overrideForTesting({});
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
      final upload = Completer<RecordingTransferDrainResult>();
      var polls = 0, drains = 0, asked = 0;
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async => polls++,
        discover: () async {},
        refreshPending: () async {},
        drain: () {
          drains++;
          return upload.future;
        },
        hasAcceptedJobs: () {
          asked++;
          return true;
        },
        autoUploadEnabled: () => true,
      );
      addTearDown(coordinator.dispose);
      final pass = coordinator.wake(WakeTrigger.startup);
      await tester.pump();
      expect(polls, 1, reason: 'the pass reconciles once before its drain');
      await tester.pump(const Duration(minutes: 2));
      expect(polls, 1, reason: 'no status check while the upload is in flight');
      expect(asked, 0, reason: 'no receipt timer exists');
      upload.complete(const RecordingTransferDrainResult.skipped());
      await tester.pump();
      await pass;
      await tester.pump(const Duration(minutes: 1));
      expect(polls, 1);
      expect(drains, 1);
    });

    testWidgets(
        'receipt_check_during_drain on: receipts advance during a stalled drain without overlapping polls or uploads',
        (tester) async {
      ReliabilityExperiments.overrideForTesting({'receipt_check_during_drain'});
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
      final upload = Completer<RecordingTransferDrainResult>();
      final reading = Completer<void>();
      var hasJobs = false, polls = 0, drains = 0;
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async {
          polls++;
          if (polls == 2) await reading.future;
        },
        discover: () async {},
        refreshPending: () async {},
        drain: () {
          drains++;
          return upload.future;
        },
        hasAcceptedJobs: () => hasJobs,
        autoUploadEnabled: () => true,
      );
      addTearDown(coordinator.dispose);
      final pass = coordinator.wake(WakeTrigger.startup);
      await tester.pump();
      await tester.pump(const Duration(seconds: 20));
      expect(polls, 1, reason: 'no accepted jobs yet');
      hasJobs = true;
      await tester.pump(const Duration(seconds: 20));
      expect(polls, 2, reason: 'the upload is still in flight');
      await tester.pump(const Duration(minutes: 1));
      expect(polls, 2, reason: 'a slow status GET cannot start another pass');
      reading.complete();
      await tester.pump();
      await tester.pump(const Duration(seconds: 20));
      expect(polls, 3);
      expect(drains, 1);
      upload.complete(const RecordingTransferDrainResult.skipped());
      await tester.pump();
      await pass;
      await tester.pump(const Duration(minutes: 1));
      expect(polls, 3, reason: 'receipt checks end with the drain');
    });

    test('continuing device DATA renews ordinary pass deadline; silence still times out', () async {
      final work = Completer<void>();
      final deadlines = <void Function()>[];
      final timedOut = <WakeTrigger>[];
      final coordinator = RecordingTransferCoordinator(
        reconcile: () => work.future,
        discover: () async {},
        refreshPending: () async {},
        drain: () async => const RecordingTransferDrainResult.skipped(),
        autoUploadEnabled: () => true,
        scheduleTimeout: (_, callback) => deadlines.add(callback),
        onPassTimedOut: (trigger, _) => timedOut.add(trigger),
        scheduleCooldown: (_, callback) {},
      );
      addTearDown(coordinator.dispose);
      final pass = coordinator.wake(WakeTrigger.startup);
      await _settle();
      for (var i = 0; i < 3; i++) {
        coordinator.noteDeviceProgress();
        deadlines[i]();
        await _settle();
        expect(timedOut, isEmpty);
      }
      expect(deadlines, hasLength(4), reason: 'three hours with DATA have no total pass cap');
      deadlines.last();
      await pass;
      expect(timedOut, [WakeTrigger.startup]);
      work.complete();
      await _settle();
    }, skip: !ringDrainRecoveryEnabled);
    test('connectivity restoration drains without a Bluetooth event (#7373)', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);

      harness.connectivity.add(false);
      harness.connectivity.add(true);
      await _settle();

      expect(harness.drainPasses, 1);
    });

    test('connectivity restoration drains after a successful startup pass', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);
      harness.backlog.add('wal-after-startup');
      harness.connectivity.add(false);
      harness.connectivity.add(true);
      await _settle();

      expect(harness.drainPasses, 2);
    });

    test('five concurrent wakes schedule exactly one additional serial pass', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      final reconcileGate = Completer<void>();
      harness.reconcileGate = reconcileGate;

      final firstWake = harness.coordinator.wake(WakeTrigger.startup);
      await _settle();
      expect(harness.reconcilePasses, 1);

      final concurrentWakes = List.generate(5, (_) => harness.coordinator.wake(WakeTrigger.connectivityRestored));
      reconcileGate.complete();
      await Future.wait([firstWake, ...concurrentWakes]);

      expect(harness.reconcilePasses, 2);
      expect(harness.drainPasses, 1);
      expect(harness.maximumConcurrentDrains, 1);
    });

    test('a failing reconcile still drains pending recordings', () async {
      // Reconcile only resolves jobs already on the server. When it threw, it
      // aborted the pass before the drain, so brand-new recordings stopped
      // uploading entirely for as long as the failure persisted.
      final harness = _TransferHarness()..reconcileFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);

      expect(harness.reconcilePasses, 1);
      expect(harness.drainPasses, 1);
      // Uploaded, not still waiting to be offered: the bytes left the device
      // even though reconcile could not resolve the job yet.
      expect(harness.walState, 'uploaded');
      expect(harness.walState, isNot('miss'));
    });

    test('a failing reconcile is retried on cooldown', () async {
      final harness = _TransferHarness()..reconcileFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);

      expect(harness.scheduledCooldowns, hasLength(1));
    });

    test('a failing reconcile still drains when uploads are disabled', () async {
      final harness = _TransferHarness(autoUploadEnabled: false)..reconcileFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);

      expect(harness.discoveryPasses, 1);
      expect(harness.scheduledCooldowns, hasLength(1));
    });

    test('a retryable drain failure never presents synced and schedules cooldown', () async {
      final harness = _TransferHarness()..drainFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);

      expect(harness.walState, 'miss');
      expect(harness.walState, isNot('synced'));
      expect(harness.scheduledCooldowns, hasLength(1));
      expect(harness.scheduledCooldowns.single.delay, const Duration(seconds: 5));
      expect(harness.coordinator.nextCooldownAt, DateTime.utc(2026, 1, 1, 0, 0, 5));
    });

    test('a held-only drain preserves the failure backoff without scheduling a retry', () async {
      final results = [
        const RecordingTransferDrainResult(attempted: true, failed: true, needsReconciliation: false),
        const RecordingTransferDrainResult(
          attempted: false,
          failed: false,
          needsReconciliation: false,
          heldOnly: true,
        ),
        const RecordingTransferDrainResult(attempted: true, failed: true, needsReconciliation: false),
      ].iterator;
      final cooldowns = <Duration>[];
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async {},
        refreshPending: () async {},
        drain: () async {
          expect(results.moveNext(), isTrue);
          return results.current;
        },
        autoUploadEnabled: () => true,
        scheduleCooldown: (delay, _) => cooldowns.add(delay),
      );
      addTearDown(coordinator.dispose);

      await coordinator.wake(WakeTrigger.startup);
      await coordinator.wake(WakeTrigger.userRetry);
      expect(cooldowns, [const Duration(seconds: 5)]);

      await coordinator.wake(WakeTrigger.userRetry);
      expect(cooldowns, [const Duration(seconds: 5), const Duration(seconds: 10)]);
    });

    test('a scheduled cooldown wake still runs after the app is backgrounded', () async {
      final harness = _TransferHarness()..drainFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);
      final scheduled = harness.scheduledCooldowns.single;
      harness.coordinator.setForeground(false);
      harness.drainFails = false;
      scheduled.callback();
      await _settle();

      expect(harness.reconcilePasses, 2, reason: 'the retry is no longer dropped in the background');
      expect(harness.liveCaptureDrainPasses, 1);
      expect(harness.coordinator.nextCooldownAt, isNull);
    });

    test('background failures keep retrying, then stop after a bounded streak', () async {
      final harness = _TransferHarness()..drainFails = true;
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);

      await harness.coordinator.wake(WakeTrigger.watchdog);
      for (var i = 0; i < 10 && harness.scheduledCooldowns.isNotEmpty; i++) {
        harness.scheduledCooldowns.removeAt(0).callback();
        await _settle();
      }
      expect(harness.scheduledCooldowns, isEmpty);
      expect(harness.reconcilePasses, 7, reason: 'first pass plus six background retries');
    });

    test('a network handover that never reported offline wakes a transfer pass', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);

      harness.coordinator.setForeground(false);
      harness.network.add(null);
      await _settle();

      expect(harness.reconcilePasses, 1);
      expect(harness.retryBudgetResets, 1);
      expect(harness.liveCaptureDrainPasses, 1);
    });

    test('reviewed historical audio gets a backlog pass without a manual retry or ring read', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      var manualReads = 0;
      harness.coordinator.onManualRingWake = () async {
        manualReads++;
        return true;
      };
      await harness.coordinator.wake(WakeTrigger.phoneBacklogReady);
      expect(harness.drainPasses, 1);
      expect(harness.liveCaptureDrainPasses, 0);
      expect(harness.retryBudgetResets, 0);
      expect(manualReads, 0);
    });

    test('the watchdog wakes a backlog pass only while recordings are pending', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);

      harness.coordinator.watchdogTick();
      await _settle();
      expect(harness.reconcilePasses, 0);

      harness.pendingWork = true;
      harness.coordinator.watchdogTick();
      await _settle();
      expect(harness.reconcilePasses, 1);
      expect(harness.discoveryPasses, 1, reason: 'a watchdog pass is a backlog pass, even in the background');
      expect(harness.drainPasses, 1);
    });

    test('a hung pass is abandoned at its time limit: the fence drops, nothing drains beside it', () async {
      final hang = Completer<void>();
      final timedOut = <WakeTrigger>[];
      var discoveries = 0;
      var drains = 0;
      var holds = 0;
      var releases = 0;
      var admissions = 0;
      final retries = <void Function()>[];
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () {
          discoveries++;
          return discoveries == 1 ? hang.future : Future<void>.value();
        },
        refreshPending: () async {},
        drain: () async {
          drains++;
          return const RecordingTransferDrainResult.skipped();
        },
        autoUploadEnabled: () => true,
        passTimeLimit: const Duration(seconds: 30),
        fencedPassTimeLimit: const Duration(milliseconds: 20),
        onPassTimedOut: (trigger, _) => timedOut.add(trigger),
        scheduleCooldown: (_, callback) => retries.add(callback),
        onTransferAdmitted: () => admissions++,
        acquireTransferLease: () async {
          holds++;
          return () async => releases++;
        },
      );
      addTearDown(coordinator.dispose);

      final fenced = coordinator.wake(WakeTrigger.periodic);
      expect(admissions, 1, reason: 'account admission is synchronous, before native lease acquisition');
      await _settle();
      expect(SyncWakeScope.syncOnly, true);
      expect(coordinator.wake(WakeTrigger.userRetry), same(fenced), reason: 'later wakes join the stuck pass');
      await fenced;
      await coordinator.waitUntilIdle();
      expect(timedOut, [WakeTrigger.periodic]);
      expect(SyncWakeScope.syncOnly, false, reason: 'the capture fence is released');
      expect(coordinator.hasInFlight, false, reason: 'later wakes no longer join the stuck pass');
      expect(discoveries, 1, reason: 'no second discovery runs beside the still-running body');
      expect(drains, 0);
      expect(holds - releases, 1, reason: 'the keep-alive is held while the abandoned body runs');
      expect(admissions, 1, reason: 'keeping the old body alive must not re-admit it');
      await coordinator.wake(WakeTrigger.userRetry);
      expect(admissions, 1, reason: 'no new account is admitted beside an abandoned body');
      expect(discoveries, 1, reason: 'still blocked: the gate holds until the body really exits');
      expect(drains, 0);

      hang.complete();
      await _settle();
      expect(drains, 0, reason: 'the stale body stops at its next stage boundary');
      expect(holds, releases);

      await coordinator.wake(WakeTrigger.userRetry);
      expect(admissions, 2);
      expect(discoveries, 2);
      expect(drains, 1);
    });

    test('only the OS periodic window fences live capture', () async {
      for (final trigger in WakeTrigger.values) {
        expect(RecordingTransferCoordinator.fencesLiveCapture(trigger), trigger == WakeTrigger.periodic,
            reason: '$trigger');
      }
    });

    for (final foreground in [true, false]) {
      test('durable live tails drain only phone audio with foreground=$foreground', () async {
        var discoveries = 0;
        var backlogDrains = 0;
        var liveDrains = 0;
        final coordinator = RecordingTransferCoordinator(
          reconcile: () async {},
          discover: () async {
            discoveries++;
          },
          refreshPending: () async {},
          drain: () async {
            backlogDrains++;
            return const RecordingTransferDrainResult.skipped();
          },
          drainLiveCapture: () async {
            expect(SyncWakeScope.syncOnly, isFalse);
            liveDrains++;
            return const RecordingTransferDrainResult.skipped();
          },
          autoUploadEnabled: () => true,
        );
        addTearDown(coordinator.dispose);
        coordinator.setForeground(foreground);

        await coordinator.wake(WakeTrigger.liveTailDurable);

        expect(discoveries, 0);
        expect(backlogDrains, 0);
        expect(liveDrains, 1);
      });
    }

    test('an in-flight drain finishes after the screen turns off (#5221)', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      final drainGate = Completer<void>();
      harness.drainGate = drainGate;

      final wake = harness.coordinator.wake(WakeTrigger.startup);
      await _settle();
      expect(harness.drainPasses, 1);

      harness.coordinator.setForeground(false);
      drainGate.complete();
      await wake;

      expect(harness.drainPasses, 1);
      expect(harness.walState, 'uploaded');
    });

    test('background connectivity during an in-flight drain coalesces one bounded live pass', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      final drainGate = Completer<void>();
      harness.drainGate = drainGate;

      final wake = harness.coordinator.wake(WakeTrigger.startup);
      await _settle();
      expect(harness.drainPasses, 1);

      harness.coordinator.setForeground(false);
      harness.backlog.add('wal-after-lock');
      harness.connectivity.add(false);
      harness.connectivity.add(true);
      drainGate.complete();
      await wake;
      await _settle();

      expect(harness.reconcilePasses, 2);
      expect(harness.discoveryPasses, 1);
      expect(harness.drainPasses, 1);
      expect(harness.liveCaptureDrainPasses, 1);
      expect(harness.retryBudgetResets, 1);
      expect(harness.drainedWalIds, ['wal-1', 'wal-after-lock']);
      expect(harness.backlog, isEmpty);
    });

    test('a coalesced extra pass is dropped when the screen turns off mid-drain (#5221)', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      final drainGate = Completer<void>();
      harness.drainGate = drainGate;

      final wake = harness.coordinator.wake(WakeTrigger.startup);
      await _settle();
      unawaited(harness.coordinator.wake(WakeTrigger.deviceConnected));
      harness.coordinator.setForeground(false);
      harness.backlog.add('wal-after-lock');
      drainGate.complete();
      await wake;
      await _settle();

      expect(harness.reconcilePasses, 1);
      expect(harness.drainPasses, 1);
      expect(harness.drainedWalIds, ['wal-1']);
      expect(harness.backlog, ['wal-after-lock']);
    });

    test('cancel retires the manual upload authorization while its reader settles', () async {
      final ring = Completer<bool>();
      final harness = _TransferHarness(autoUploadEnabled: false);
      addTearDown(harness.dispose);
      final coordinator = harness.coordinator..onManualRingWake = () => ring.future;

      final manual = coordinator.wake(WakeTrigger.userRetry);
      await coordinator.waitUntilIdle();
      expect(harness.drainedWalIds, ['wal-1']);

      coordinator.cancelManualRingSync();
      harness.backlog.add('late-ring-wal');
      ring.complete(true);
      await manual;

      expect(harness.drainPasses, 1);
      expect(harness.backlog, ['late-ring-wal']);
    });

    test('a transfer pass acquires keep-alive and releases it when the pass ends', () async {
      var acquired = 0;
      var released = 0;
      final harness = _TransferHarness(
        acquireTransferLease: () async {
          acquired++;
          return () async => released++;
        },
      );
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);

      expect(acquired, 1);
      expect(released, 1);
    });

    test('keep-alive is released when a pass throws', () async {
      var released = 0;
      final harness = _TransferHarness(
        acquireTransferLease: () async => () async => released++,
      )..drainThrows = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);

      expect(released, 1);
      expect(harness.scheduledCooldowns, hasLength(1));
    });

    test('a refused Android lease leaves WALs queued until a later wake', () async {
      final refused = Completer<void>();
      var starts = 0;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => true,
        start: () async {
          starts++;
          if (starts == 1) await refused.future;
          throw StateError('foreground-service quota exhausted');
        },
      );
      late final _TransferHarness harness;
      harness = _TransferHarness(
        acquireTransferLease: () => keepAlive.acquireForTransfer(
          foreground: harness.coordinator.foregroundState,
          onBackgroundLeaseLost: harness.coordinator.cancelUnprotectedPass,
        ),
      );
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);

      final initial = harness.coordinator.wake(WakeTrigger.watchdog);
      final coalesced = harness.coordinator.wake(WakeTrigger.connectivityRestored);
      refused.complete();
      await Future.wait([initial, coalesced]);
      expect(starts, 1);
      expect(harness.drainedWalIds, isEmpty);
      expect(harness.backlog, ['wal-1']);
      expect(harness.scheduledCooldowns, isEmpty);

      harness.coordinator.setForeground(true);
      await harness.coordinator.wake(WakeTrigger.userRetry);
      expect(starts, 2);
      expect(keepAlive.isHeld, isFalse);
      expect(harness.drainedWalIds, ['wal-1']);
    });

    test('an expired Android lease stops a background pass before its next WAL stage', () async {
      Future<dynamic> Function(MethodCall)? nativeHandler;
      final keepAlive = SyncTransferKeepAlive(
        isAndroid: () => true,
        start: () async {},
        stop: () async {},
        installNativeHandler: (handler) => nativeHandler = handler,
      );
      final gate = Completer<void>();
      late final _TransferHarness harness;
      harness = _TransferHarness(
        acquireTransferLease: () => keepAlive.acquireForTransfer(
          foreground: harness.coordinator.foregroundState,
          onBackgroundLeaseLost: harness.coordinator.cancelUnprotectedPass,
        ),
      )..reconcileGate = gate;
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);

      final pass = harness.coordinator.wake(WakeTrigger.watchdog);
      await Future<void>.delayed(Duration.zero);
      expect(harness.reconcilePasses, 1);
      await nativeHandler!(const MethodCall('expired', {'generation': 0, 'reason': 'timeout'}));
      gate.complete();
      await pass;
      expect(harness.discoveryPasses, 0);
      expect(harness.drainPasses, 0);
      expect(harness.backlog, ['wal-1']);
    });

    for (final hook in ['start', 'finish']) {
      test('a failing keep-alive $hook hook reports to the caller once without an unhandled error', () async {
        final sentinel = StateError('keep-alive $hook hook failed');
        var hookCalls = 0;
        Future<void> failingOnceHook() async {
          hookCalls++;
          if (hookCalls == 1) throw sentinel;
        }

        final harness = _TransferHarness(
          acquireTransferLease: () async {
            if (hook == 'start') await failingOnceHook();
            return hook == 'finish' ? failingOnceHook : () async {};
          },
        );
        addTearDown(harness.dispose);

        Object? callerError;
        Object? secondWakeError;
        final outcome = await _runInGuardedZone(() async {
          try {
            await harness.coordinator.wake(WakeTrigger.startup);
          } catch (e) {
            callerError = e;
          }
          if (hook == 'finish') harness.backlog.add('wal-after-hook-failure');
          try {
            await harness.coordinator.wake(WakeTrigger.startup);
          } catch (e) {
            secondWakeError = e;
          }
        });

        expect(outcome.harnessError, isNull);
        expect(callerError, same(sentinel));
        expect(secondWakeError, isNull);
        expect(hookCalls, 2);
        if (hook == 'start') {
          expect(harness.drainedWalIds, ['wal-1']);
        } else {
          expect(harness.drainedWalIds, ['wal-1', 'wal-after-hook-failure']);
        }
        expect(harness.coordinator.hasInFlight, isFalse);
        expect(outcome.unhandled, isEmpty);
      });
    }

    test('background connectivity re-arms retries and runs one live-capture-only drain', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);

      harness.coordinator.setForeground(false);
      harness.connectivity.add(false);
      harness.connectivity.add(true);
      await _settle();

      expect(harness.reconcilePasses, 1);
      expect(harness.retryBudgetResets, 1);
      expect(harness.discoveryPasses, 0);
      expect(harness.drainPasses, 0);
      expect(harness.liveCaptureDrainPasses, 1);

      harness.coordinator.setForeground(true);
      await harness.coordinator.wake(WakeTrigger.foregrounded);

      expect(harness.discoveryPasses, 1);
      expect(harness.drainPasses, 0, reason: 'background live drain already consumed the backlog');
    });

    test('data-stalled background wake runs the bounded live-capture drain without device discovery', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);

      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.dataStalled);

      expect(harness.reconcilePasses, 1);
      expect(harness.discoveryPasses, 0);
      expect(harness.liveCaptureDrainPasses, 1);
      expect(harness.drainPasses, 0);
    });

    test('socket reconnect in background drains the live-capture backlog', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);

      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.socketReconnected);

      expect(harness.discoveryPasses, 0);
      expect(harness.liveCaptureDrainPasses, 1);
      expect(harness.drainedWalIds, ['wal-1']);
    });

    test('a due mobile batch wakes only the phone drain while a background pass is finishing', () async {
      final finishing = Completer<void>();
      final finishEntered = Completer<void>();
      final harness = _TransferHarness(
          acquireTransferLease: () async => () async {
                if (!finishEntered.isCompleted) finishEntered.complete();
                await finishing.future;
              });
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      final current = harness.coordinator.wake(WakeTrigger.socketReconnected);
      await finishEntered.future;
      harness.backlog.add('due-mobile-batch');
      unawaited(harness.coordinator.wake(WakeTrigger.mobileBatchReady));
      finishing.complete();
      await current;
      await harness.coordinator.waitUntilIdle();
      expect(harness.discoveryPasses, 0);
      expect(harness.drainPasses, 0);
      expect(harness.liveCaptureDrainPasses, 2);
      expect(harness.drainedWalIds, ['wal-1', 'due-mobile-batch']);
    });

    for (final background in [true, false]) {
      test('a ready phone wake survives ${background ? 'backgrounding' : 'manual ring cancellation'}', () async {
        final harness = _TransferHarness(backlog: ['file-1']);
        addTearDown(harness.dispose);
        final gate = harness.drainGate = Completer<void>();
        final current = harness.coordinator.wake(WakeTrigger.startup);
        await _settle();
        expect(harness.drainPasses, 1);

        harness.backlog.add('released-phone-wal');
        unawaited(harness.coordinator.wake(WakeTrigger.mobileBatchReady));
        if (background) {
          unawaited(harness.coordinator.wake(WakeTrigger.userRetry));
          harness.coordinator.setForeground(false);
        } else {
          unawaited(harness.coordinator.wake(WakeTrigger.manualRingUpload));
          harness.coordinator.cancelManualRingSync();
        }

        harness.drainGate = null;
        gate.complete();
        await current;
        await harness.coordinator.waitUntilIdle();
        expect(harness.drainedWalIds, ['file-1', 'released-phone-wal']);
        expect(harness.liveCaptureDrainPasses, 1);
        expect(harness.maximumConcurrentDrains, 1);
      });
    }

    for (final trigger in [WakeTrigger.mobileBatchReady, WakeTrigger.periodic]) {
      test('${trigger.name}: a phone file that closes during the second background pass', () async {
        final harness = _TransferHarness(backlog: ['file-1']);
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);
        int passes() => harness.liveCaptureDrainPasses + harness.drainPasses;

        final firstGate = harness.drainGate = Completer<void>();
        final first = harness.coordinator.wake(trigger);
        while (passes() < 1) {
          await _settle();
        }
        harness.backlog.add('file-2');
        unawaited(harness.coordinator.wake(trigger));
        final secondGate = harness.drainGate = Completer<void>();
        firstGate.complete();
        while (passes() < 2) {
          await _settle();
        }
        // The last file of the recording: nothing closes after it to wake the coordinator again.
        harness.backlog.add('file-3');
        unawaited(harness.coordinator.wake(trigger));
        if (trigger == WakeTrigger.mobileBatchReady) {
          unawaited(harness.coordinator.wake(WakeTrigger.manualRingUpload));
        }
        harness.drainGate = null;
        secondGate.complete();
        await first;
        await harness.coordinator.waitUntilIdle();

        if (trigger != WakeTrigger.periodic) {
          expect(harness.drainedWalIds, ['file-1', 'file-2', 'file-3']);
          expect(harness.discoveryPasses, 0, reason: 'a ready phone file never starts device discovery');
        } else {
          // Why a ready phone file is never announced with the periodic wake: its third pass is dropped.
          expect(harness.drainedWalIds, ['file-1', 'file-2']);
          expect(harness.backlog, ['file-3']);
        }
      });
    }

    test('the second background drain only claims ready wakes in its pending snapshot', () async {
      final backlog = ['file-1'];
      final drained = <String>[];
      var snapshot = <String>[];
      var pacedPasses = 0;
      late final RecordingTransferCoordinator coordinator;

      Future<RecordingTransferDrainResult> drain() async {
        drained.addAll(snapshot);
        backlog.removeWhere(snapshot.contains);
        return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: false);
      }

      coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async {},
        refreshPending: () async => snapshot = List.of(backlog),
        drain: drain,
        drainLiveCapture: drain,
        autoUploadEnabled: () => true,
        backlogPaced: () async {
          if (++pacedPasses == 1) {
            backlog.add('file-2');
            unawaited(coordinator.wake(WakeTrigger.periodic));
          } else {
            backlog.add('released-after-refresh');
            unawaited(coordinator.wake(WakeTrigger.mobileBatchReady));
            unawaited(coordinator.wake(WakeTrigger.manualRingUpload));
          }
          return false;
        },
      );
      addTearDown(coordinator.dispose);
      coordinator.setForeground(false);

      await coordinator.wake(WakeTrigger.periodic);
      await coordinator.waitUntilIdle();
      expect(drained, ['file-1', 'file-2', 'released-after-refresh']);
      expect(pacedPasses, 2);
    });

    test('startup resumes a pending backlog once without loss or duplication', () async {
      final sharedBacklog = <String>['pending-wal'];
      final drainedWalIds = <String>[];
      final firstProcess = _TransferHarness(backlog: sharedBacklog, drainedWalIds: drainedWalIds);
      addTearDown(firstProcess.dispose);

      await firstProcess.coordinator.wake(WakeTrigger.startup);
      expect(drainedWalIds, ['pending-wal']);
      expect(sharedBacklog, isEmpty);

      final restartedProcess = _TransferHarness(backlog: sharedBacklog, drainedWalIds: drainedWalIds);
      addTearDown(restartedProcess.dispose);
      await restartedProcess.coordinator.wake(WakeTrigger.startup);

      expect(drainedWalIds, ['pending-wal']);
      expect(restartedProcess.drainPasses, 0);
    });

    test('auto-sync opt-out still reconciles and reports pending, while retry uploads', () async {
      final harness = _TransferHarness(autoUploadEnabled: false);
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);
      expect(harness.reconcilePasses, 1);
      expect(harness.discoveryPasses, 1);
      expect(harness.pendingRefreshes, 1);
      expect(harness.drainPasses, 0);

      await harness.coordinator.wake(WakeTrigger.userRetry);
      expect(harness.drainPasses, 1);
    });

    test('with auto-upload off, a user Sync keeps uploading through its cooldown retry (#27618)', () async {
      // Custom STT turns automatic upload off. A rate limit ends the user's pass as a retryable
      // failure; the cooldown retry used to stop at the upload gate, stranding the backlog.
      final harness = _TransferHarness(autoUploadEnabled: false)..drainFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.userRetry);
      expect(harness.drainPasses, 1);
      final retry = harness.scheduledCooldowns.single;

      harness.drainFails = false;
      retry.callback();
      await harness.coordinator.waitUntilIdle();

      expect(harness.drainPasses, 2, reason: 'the retry continues the Sync the user started');
      expect(harness.coordinator.nextCooldownAt, isNull);
    });

    test('with auto-upload off, a user Sync is owed only until a clean backlog pass', () async {
      final harness = _TransferHarness(autoUploadEnabled: false)..drainFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.userRetry);
      harness.drainFails = false;
      harness.scheduledCooldowns.single.callback();
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainPasses, 2);

      await harness.coordinator.wake(WakeTrigger.watchdog);
      expect(harness.drainPasses, 2, reason: 'finished: automatic wakes are gated again');
      expect(harness.liveCaptureDrainPasses, 0);
    });

    test('with auto-upload off, an owed user Sync resumes on a later wake after a background live-only pass', () async {
      final harness = _TransferHarness(autoUploadEnabled: false)..drainFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.userRetry);
      final retry = harness.scheduledCooldowns.single;
      harness.coordinator.setForeground(false);
      harness.drainFails = false;
      retry.callback();
      await harness.coordinator.waitUntilIdle();
      expect(harness.liveCaptureDrainPasses, 1, reason: 'the background retry drains phone audio only');

      harness.backlog.add('wal-older'); // historical audio a live-capture drain does not take
      harness.coordinator.setForeground(true);
      await harness.coordinator.wake(WakeTrigger.foregrounded);
      expect(harness.drainPasses, 2, reason: 'the backlog is still owed to the user');
    });

    test('with auto-upload off, a user Sync deferred behind an abandoned pass still runs on its retry', () async {
      final hang = Completer<void>();
      var discoveries = 0;
      var drains = 0;
      final retries = <void Function()>[];
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () {
          discoveries++;
          return discoveries == 1 ? hang.future : Future<void>.value();
        },
        refreshPending: () async {},
        drain: () async {
          drains++;
          return const RecordingTransferDrainResult.skipped();
        },
        autoUploadEnabled: () => false,
        fencedPassTimeLimit: const Duration(milliseconds: 20),
        scheduleCooldown: (_, callback) => retries.add(callback),
      );
      addTearDown(coordinator.dispose);

      await coordinator.wake(WakeTrigger.periodic);
      await coordinator.waitUntilIdle();
      final before = retries.length;
      await coordinator.wake(WakeTrigger.userRetry);
      expect(drains, 0, reason: 'the abandoned body still owns the transfer');
      expect(retries.length, before + 1, reason: 'the user Sync is deferred to a retry');

      hang.complete();
      await _settle();
      retries.last();
      await coordinator.waitUntilIdle();
      expect(drains, 1, reason: 'the retry carries the Sync the user started');
    });

    test('with auto-upload off, the watchdog resumes an owed user Sync and only an owed one', () async {
      final harness = _TransferHarness(autoUploadEnabled: false)
        ..drainFails = true
        ..pendingWork = true;
      addTearDown(harness.dispose);

      harness.coordinator.watchdogTick();
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainPasses, 0, reason: 'nobody asked for a Sync');

      await harness.coordinator.wake(WakeTrigger.userRetry);
      final retry = harness.scheduledCooldowns.single;
      harness.coordinator.setForeground(false);
      harness.drainFails = false;
      retry.callback();
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainPasses, 1, reason: 'the background retry left the backlog, with no cooldown pending');

      harness.backlog.add('wal-older'); // historical audio a live-capture drain does not take
      harness.coordinator.setForeground(true);
      harness.coordinator.watchdogTick();
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainPasses, 2, reason: 'the owed Sync resumes');

      harness.coordinator.watchdogTick();
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainPasses, 2, reason: 'finished: the watchdog is gated again');
    });

    test('cancelling retires an owed user Sync', () async {
      final harness = _TransferHarness(autoUploadEnabled: false)..drainFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.userRetry);
      final retry = harness.scheduledCooldowns.single;
      harness.coordinator.cancelManualRingSync();
      harness.drainFails = false;
      retry.callback();
      await harness.coordinator.waitUntilIdle();

      expect(harness.drainPasses, 1, reason: 'a cancelled Sync does not come back on its retry');
    });

    test('uploaded WALs resolve before the drain can offer bytes again', () async {
      final harness = _TransferHarness()..uploadedWalAwaitingReconcile = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.connectivityRestored);

      expect(harness.reconciledUploadedWal, isTrue);
      expect(harness.reofferedUploadedWal, isFalse);
    });

    test('partial drain failure still reconciles uploaded WALs before retry', () async {
      final harness = _TransferHarness()
        ..drainFails = true
        ..drainNeedsReconciliation = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);

      // Initial reconcile + post-drain reconcile for uploaded WALs.
      expect(harness.reconcilePasses, 2);
      expect(harness.scheduledCooldowns, hasLength(1));
    });

    test('contended drain schedules retry instead of clearing as success', () async {
      final harness = _TransferHarness()..drainContended = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);

      expect(harness.drainPasses, 1);
      expect(harness.scheduledCooldowns, hasLength(1));
      expect(harness.coordinator.nextCooldownAt, DateTime.utc(2026, 1, 1, 0, 0, 5));
    });

    test('waitUntilIdle observes an unawaited injected cooldown wake', () async {
      final harness = _TransferHarness()..drainFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);
      expect(harness.drainPasses, 1);
      expect(harness.scheduledCooldowns, hasLength(1));

      harness.drainFails = false;
      harness.scheduledCooldowns.single.callback();
      expect(harness.coordinator.hasInFlight, isTrue);
      await harness.coordinator.waitUntilIdle();
      expect(harness.coordinator.hasInFlight, isFalse);
      expect(harness.drainPasses, 2);
    });

    test('dispose invalidates a pending injected cooldown so it cannot start a new drain', () async {
      final harness = _TransferHarness()..drainFails = true;
      addTearDown(harness.dispose);

      await harness.coordinator.wake(WakeTrigger.startup);
      final pending = harness.scheduledCooldowns.single;
      harness.coordinator.dispose();
      pending.callback();
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainPasses, 1);
    });
  });

  group('background live-tail coalescing (SCA-7171)', () {
    test('at most one live-tail pass per 60 s in the background, on one deferred timer', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);

      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      expect(harness.liveCaptureDrainPasses, 1);

      harness.backlog.add('file-2');
      harness.now = harness.now.add(const Duration(seconds: 5));
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      harness.backlog.add('file-3');
      harness.now = harness.now.add(const Duration(seconds: 10));
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      await harness.coordinator.waitUntilIdle();

      expect(harness.liveCaptureDrainPasses, 1, reason: 'wakes inside the window start no pass');
      expect(harness.deferredWakes, hasLength(1), reason: 'one timer for the whole window');
      expect(harness.deferredWakes.single.delay, const Duration(seconds: 55));
      expect(harness.coordinator.hasDeferredLiveTail, isTrue);

      harness.now = harness.now.add(const Duration(seconds: 45));
      harness.deferredWakes.single.callback();
      await harness.coordinator.waitUntilIdle();
      expect(harness.liveCaptureDrainPasses, 2);
      expect(harness.drainedWalIds, ['file-1', 'file-2', 'file-3']);
      expect(harness.discoveryPasses, 0, reason: 'a ready phone file never starts device discovery');
      expect(harness.coordinator.hasDeferredLiveTail, isFalse);
    });

    test('the window restarts from the deferred pass', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      harness.now = harness.now.add(const Duration(seconds: 1));
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      harness.now = harness.now.add(const Duration(seconds: 59));
      harness.backlog.add('file-2');
      harness.deferredWakes.single.callback();
      await harness.coordinator.waitUntilIdle();
      expect(harness.liveCaptureDrainPasses, 2);

      harness.backlog.add('file-3');
      harness.now = harness.now.add(const Duration(seconds: 30));
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      expect(harness.liveCaptureDrainPasses, 2);
      expect(harness.deferredWakes, hasLength(2));
      expect(harness.deferredWakes.last.delay, const Duration(seconds: 30));
    });

    test('a wake after the window runs at once', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      harness.backlog.add('file-2');
      harness.now = harness.now.add(RecordingTransferCoordinator.backgroundLiveTailInterval);
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      expect(harness.liveCaptureDrainPasses, 2);
      expect(harness.deferredWakes, isEmpty);
    });

    test('foreground live-tail wakes are never coalesced', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      addTearDown(harness.dispose);
      for (var i = 0; i < 3; i++) {
        harness.backlog.add('file-${i + 2}');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      }
      expect(harness.liveCaptureDrainPasses, 3);
      expect(harness.deferredWakes, isEmpty);
    });

    test('other background triggers inside the window are unchanged', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      harness.backlog.add('batch-1');
      await harness.coordinator.wake(WakeTrigger.mobileBatchReady);
      harness.backlog.add('ring-1');
      await harness.coordinator.wake(WakeTrigger.ringChunkDurable);
      expect(harness.liveCaptureDrainPasses, 2);
      expect(harness.drainPasses, 1);
      expect(harness.deferredWakes, isEmpty);
    });

    test('returning to the foreground flushes a deferred live tail promptly and retires the timer', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      harness.backlog.add('file-2');
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      expect(harness.coordinator.hasDeferredLiveTail, isTrue);

      harness.coordinator.setForeground(true);
      await _flushEventQueue();
      await harness.coordinator.waitUntilIdle();
      expect(harness.liveCaptureDrainPasses, 2);
      expect(harness.drainedWalIds, ['file-1', 'file-2']);
      expect(harness.coordinator.hasDeferredLiveTail, isFalse);

      harness.backlog.add('file-3');
      harness.deferredWakes.single.callback();
      await harness.coordinator.waitUntilIdle();
      expect(harness.liveCaptureDrainPasses, 2, reason: 'the superseded timer starts nothing');
    });

    test('a pending live tail survives an in-flight background pass via the deferred timer', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      final gate = harness.drainGate = Completer<void>();
      final first = harness.coordinator.wake(WakeTrigger.liveTailDurable);
      await _settle();
      harness.backlog.add('file-2');
      final joined = harness.coordinator.wake(WakeTrigger.liveTailDurable);
      expect(identical(joined, first), isTrue, reason: 'a deferred wake joins the running pass');
      harness.drainGate = null;
      gate.complete();
      await first;
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainedWalIds, ['file-1']);
      harness.deferredWakes.single.callback();
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainedWalIds, ['file-1', 'file-2']);
    });

    test('dispose retires a deferred live tail', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      harness.backlog.add('file-2');
      await harness.coordinator.wake(WakeTrigger.liveTailDurable);
      await harness.dispose();
      expect(harness.coordinator.hasDeferredLiveTail, isFalse);
      harness.deferredWakes.single.callback();
      await _flushEventQueue();
      expect(harness.liveCaptureDrainPasses, 1);
    });

    testWidgets('without an injected scheduler the deferred wake rides a real timer, cancelled on dispose',
        (tester) async {
      var now = DateTime.utc(2026, 1, 1);
      var liveDrains = 0;
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async {},
        refreshPending: () async {},
        drain: () async => const RecordingTransferDrainResult.skipped(),
        drainLiveCapture: () async {
          liveDrains++;
          return const RecordingTransferDrainResult.skipped();
        },
        autoUploadEnabled: () => true,
        clock: () => now,
      );
      coordinator.setForeground(false);
      await coordinator.wake(WakeTrigger.liveTailDurable);
      await coordinator.wake(WakeTrigger.liveTailDurable);
      expect(liveDrains, 1);
      now = now.add(const Duration(seconds: 60));
      await tester.pump(const Duration(seconds: 60));
      await tester.pump();
      expect(liveDrains, 2);

      await coordinator.wake(WakeTrigger.liveTailDurable);
      coordinator.dispose();
      await tester.pump(const Duration(seconds: 61));
      expect(liveDrains, 2, reason: 'dispose cancels the pending timer');
    });
  });

  group('thermal backlog pacing (SCA-7171)', () {
    test('a paced background backlog wake drains recent phone audio only', () async {
      var asked = 0;
      final harness = _TransferHarness(backlogPaced: () async {
        asked++;
        return true;
      });
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.watchdog);
      expect(asked, 1);
      expect(harness.drainPasses, 0);
      expect(harness.liveCaptureDrainPasses, 1);
      expect(harness.discoveryPasses, 1, reason: 'only the drain changes');
    });

    test('an unpaced background backlog wake drains the whole backlog', () async {
      final harness = _TransferHarness(backlogPaced: () async => false);
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.periodic);
      expect(harness.drainPasses, 1);
      expect(harness.liveCaptureDrainPasses, 0);
    });

    test('the foreground never asks for pacing', () async {
      var asked = 0;
      final harness = _TransferHarness(backlogPaced: () async {
        asked++;
        return true;
      });
      addTearDown(harness.dispose);
      await harness.coordinator.wake(WakeTrigger.deviceConnected);
      expect(asked, 0);
      expect(harness.drainPasses, 1);
    });

    test('a phone-file wake already drains live capture and never asks', () async {
      var asked = 0;
      final harness = _TransferHarness(backlogPaced: () async {
        asked++;
        return true;
      });
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.mobileBatchReady);
      expect(asked, 0);
      expect(harness.liveCaptureDrainPasses, 1);
    });

    test('a failing pacing read drains normally', () async {
      final harness = _TransferHarness(backlogPaced: () async => throw StateError('channel'));
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.watchdog);
      expect(harness.drainPasses, 1);
      expect(harness.scheduledCooldowns, isEmpty, reason: 'not a retry signal');
    });
  });

  group('locked_uplink_park hold through dispatch (SCA-9445)', () {
    // Each await of a background pass, paused by a completer while the park begins. Whatever stage the
    // park lands in, the pass must start no upload afterwards: neither the backlog drain nor a live drain.
    final cases = <(String, WakeTrigger)>[
      ('connectivity', WakeTrigger.connectivityRestored),
      ('reconcile', WakeTrigger.watchdog),
      ('reconcile', WakeTrigger.mobileBatchReady),
      ('reconcile', WakeTrigger.liveTailDurable),
      ('discover', WakeTrigger.watchdog),
      ('discover', WakeTrigger.ringChunkDurable),
      ('refresh', WakeTrigger.watchdog),
      ('refresh', WakeTrigger.mobileBatchReady),
      ('pacing', WakeTrigger.periodic),
    ];
    for (final (stage, trigger) in cases) {
      test('parking during the $stage await of a ${trigger.name} pass dispatches nothing', () async {
        final paceGate = Completer<bool>();
        final harness = _TransferHarness(backlogPaced: stage == 'pacing' ? () => paceGate.future : null);
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);
        var parked = false;
        harness.coordinator.holdsBacklogForParkedUplink = () => parked;
        final gate = Completer<void>();
        switch (stage) {
          case 'connectivity':
            harness.connectivityGate = gate;
          case 'reconcile':
            harness.reconcileGate = gate;
          case 'discover':
            harness.discoverGate = gate;
          case 'refresh':
            harness.refreshGate = gate;
        }
        final pass = harness.coordinator.wake(trigger);
        await pumpEventQueue();
        final reconcilesBeforePark = harness.reconcilePasses;
        parked = true;
        if (stage == 'pacing') {
          paceGate.complete(false);
        } else {
          gate.complete();
        }
        await pass;
        expect(harness.drainPasses + harness.liveCaptureDrainPasses, 0, reason: 'no upload starts once parked');
        expect(harness.reconcilePasses, reconcilesBeforePark, reason: 'no HTTP reconcile starts once parked');
        expect(harness.coordinator.heldDispatches, 1);
        expect(harness.scheduledCooldowns, isEmpty, reason: 'a held pass is not a retry');
      });
    }

    test('across park toggles, uploads happen only in burst windows, unpark and foreground', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      var parked = true;
      harness.coordinator.holdsBacklogForParkedUplink = () => parked;
      final dispatchedBy = <WakeTrigger>[];
      Future<void> wake(WakeTrigger trigger) async {
        final before = harness.drainPasses + harness.liveCaptureDrainPasses + harness.reconcilePasses;
        harness.backlog.add('wal-${dispatchedBy.length}-${trigger.name}');
        await harness.coordinator.wake(trigger);
        if (harness.drainPasses + harness.liveCaptureDrainPasses + harness.reconcilePasses > before) {
          dispatchedBy.add(trigger);
        }
      }

      for (var i = 0; i < 3; i++) {
        await wake(WakeTrigger.mobileBatchReady);
        await wake(WakeTrigger.liveTailDurable);
        await wake(WakeTrigger.watchdog);
        await wake(WakeTrigger.socketReconnected);
        await wake(WakeTrigger.parkedUplinkBurst);
      }
      parked = false;
      await wake(WakeTrigger.parkedUplinkUnparked);
      parked = true;
      await wake(WakeTrigger.mobileBatchReady);
      harness.coordinator.setForeground(true);
      await wake(WakeTrigger.mobileBatchReady);
      expect(dispatchedBy, [
        WakeTrigger.parkedUplinkBurst,
        WakeTrigger.parkedUplinkBurst,
        WakeTrigger.parkedUplinkBurst,
        WakeTrigger.parkedUplinkUnparked,
        WakeTrigger.mobileBatchReady,
      ]);
    });

    test('a held wake with no local work takes no transfer lease; discovery and unparked wakes still do', () async {
      var leases = 0, releases = 0;
      final harness = _TransferHarness(acquireTransferLease: () async {
        leases++;
        return () async => releases++;
      });
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      var parked = true;
      harness.coordinator.holdsBacklogForParkedUplink = () => parked;
      for (final trigger in [
        WakeTrigger.mobileBatchReady,
        WakeTrigger.liveTailDurable,
        WakeTrigger.socketReconnected,
        WakeTrigger.dataStalled,
      ]) {
        await harness.coordinator.wake(trigger);
      }
      expect(leases, 0, reason: 'a pure held no-op starts no keep-alive service');
      expect(harness.coordinator.heldDispatches, 4);
      await harness.coordinator.wake(WakeTrigger.ringChunkDurable);
      expect(leases, 1, reason: 'device custody discovery is never skipped');
      expect(harness.discoveryPasses, 1);
      await harness.coordinator.wake(WakeTrigger.connectivityRestored);
      expect(leases, 2, reason: 'connectivity recovery still runs');
      parked = false;
      await harness.coordinator.wake(WakeTrigger.mobileBatchReady);
      expect(leases, 3);
      expect(harness.liveCaptureDrainPasses, 1);
      expect(releases, leases, reason: 'every acquired lease is released');
    });

    test('the drain seam holds at its dispatch edge when parking lands inside the drain', () async {
      late RecordingTransferCoordinator coordinator;
      final drainGate = Completer<void>();
      var parked = false;
      var dispatched = 0, held = 0;
      coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async {},
        refreshPending: () async {},
        drain: () async {
          await drainGate.future; // e.g. prepareToUpload or a legacy repair inside SyncProvider._drainWals
          if (coordinator.holdActiveDispatch()) {
            held++;
            return const RecordingTransferDrainResult.held();
          }
          dispatched++;
          return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: false);
        },
        autoUploadEnabled: () => true,
        scheduleCooldown: (_, __) => fail('a held drain is not a retry'),
      );
      addTearDown(coordinator.dispose);
      coordinator.setForeground(false);
      coordinator.holdsBacklogForParkedUplink = () => parked;
      final pass = coordinator.wake(WakeTrigger.watchdog);
      await pumpEventQueue();
      parked = true;
      drainGate.complete();
      await pass;
      expect((dispatched, held), (0, 1));
      expect(coordinator.heldDispatches, 1);
      expect(coordinator.holdActiveDispatch(), isFalse, reason: 'no pass owns the seam now');
    });

    test('without a park hold every stage runs exactly as before', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.watchdog);
      await harness.coordinator.wake(WakeTrigger.mobileBatchReady);
      expect(harness.reconcilePasses, 2);
      expect(harness.drainPasses, 1);
      expect(harness.liveCaptureDrainPasses, 0, reason: 'the backlog pass drained the only WAL');
      expect(harness.coordinator.heldDispatches, 0);
    });
  });

  group('locked_uplink_park upload hold (SCA-7213, SCA-7247)', () {
    test('parking during the asynchronous pacing read holds the backlog drain', () async {
      final pacingStarted = Completer<void>();
      final pacingResult = Completer<bool>();
      final harness = _TransferHarness(backlogPaced: () {
        if (!pacingStarted.isCompleted) pacingStarted.complete();
        return pacingResult.future;
      });
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);

      final pass = harness.coordinator.wake(WakeTrigger.watchdog);
      await pacingStarted.future;
      expect(harness.coordinator.hasActiveBackgroundBacklogPass, isTrue);
      harness.coordinator.holdsBacklogForParkedUplink = () => true;
      pacingResult.complete(false);
      await pass;

      expect(harness.drainPasses, 0);
      expect(harness.liveCaptureDrainPasses, 0,
          reason: 'a held pass uploads nothing, not even the live tail (SCA-9445)');
      expect(harness.discoveryPasses, 1);
      expect(harness.coordinator.heldDispatches, 1);
      expect(harness.coordinator.hasActiveBackgroundBacklogPass, isFalse);
    });

    test('unparking resumes backlog without device discovery', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.parkedUplinkUnparked);

      expect(harness.drainPasses, 1);
      expect(harness.liveCaptureDrainPasses, 0);
      expect(harness.discoveryPasses, 0);
    });

    test('a parked uplink holds background HTTP reconcile and uploads while preserving device discovery', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator.holdsBacklogForParkedUplink = () => true;
      harness.coordinator.setForeground(false);
      for (final trigger in [
        WakeTrigger.ringChunkDurable,
        WakeTrigger.watchdog,
        WakeTrigger.periodic,
        WakeTrigger.liveTailDurable,
        WakeTrigger.mobileBatchReady,
        WakeTrigger.connectivityRestored,
      ]) {
        harness.backlog.add('wal-${trigger.name}');
        await harness.coordinator.wake(trigger);
      }
      expect(harness.retryBudgetResets, 1, reason: 'local retry-budget reset still runs on connectivity restore');
      expect(harness.reconcilePasses, 0, reason: 'HTTP reconcile waits for parked burst or unpark');
      expect(harness.drainPasses, 0);
      expect(harness.liveCaptureDrainPasses, 0, reason: 'live-capture WALs wait for parked burst or unpark');
      expect(harness.discoveryPasses, 3, reason: 'device custody discovery on backlog wakes is never held');
    });

    test('the parked burst drains the held backlog without device discovery', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator.holdsBacklogForParkedUplink = () => true;
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.parkedUplinkBurst);
      expect(harness.drainPasses, 1);
      expect(harness.liveCaptureDrainPasses, 0);
      expect(harness.discoveryPasses, 0);
    });

    test('the parked burst still respects thermal pacing', () async {
      final harness = _TransferHarness(backlogPaced: () async => true);
      addTearDown(harness.dispose);
      harness.coordinator.holdsBacklogForParkedUplink = () => true;
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.parkedUplinkBurst);
      expect(harness.drainPasses, 0);
      expect(harness.liveCaptureDrainPasses, 1);
    });

    test('manual ring upload, the foreground and an unparked uplink are never held', () async {
      var parked = true;
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator.holdsBacklogForParkedUplink = () => parked;
      await harness.coordinator.wake(WakeTrigger.deviceConnected);
      expect(harness.drainPasses, 1, reason: 'foreground');
      harness.coordinator.setForeground(false);
      harness.backlog.add('wal-2');
      await harness.coordinator.wake(WakeTrigger.manualRingUpload);
      expect(harness.drainPasses, 2, reason: 'user-requested');
      parked = false;
      harness.backlog.add('wal-3');
      await harness.coordinator.wake(WakeTrigger.watchdog);
      expect(harness.drainPasses, 3, reason: 'unparked');
    });

    test('no hold installed or a failing hold read drains normally', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);
      await harness.coordinator.wake(WakeTrigger.watchdog);
      expect(harness.drainPasses, 1);
      harness.coordinator.holdsBacklogForParkedUplink = () => throw StateError('disposed');
      harness.backlog.add('wal-2');
      await harness.coordinator.wake(WakeTrigger.watchdog);
      expect(harness.drainPasses, 2);
      expect(harness.scheduledCooldowns, isEmpty);
    });

    test('parkedUplinkBurst uses drainParkedBurst in background when configured', () async {
      var parkedBurstDrains = 0;
      var ordinaryDrains = 0;
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async {},
        refreshPending: () async {},
        drain: () async {
          ordinaryDrains++;
          return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: false);
        },
        drainParkedBurst: () async {
          parkedBurstDrains++;
          return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: false);
        },
        autoUploadEnabled: () => true,
      );
      addTearDown(coordinator.dispose);
      coordinator.setForeground(false);
      await coordinator.wake(WakeTrigger.parkedUplinkBurst);
      expect(parkedBurstDrains, 1);
      expect(ordinaryDrains, 0);

      coordinator.setForeground(true);
      await coordinator.wake(WakeTrigger.parkedUplinkBurst);
      expect(parkedBurstDrains, 1);
      expect(ordinaryDrains, 1, reason: 'foreground burst uses ordinary drain');
    });
  });

  group('charging drain', () {
    test('a parked phone drains its whole backlog when plugged in, without discovery or the burst budget', () async {
      var budgeted = 0;
      var unbudgeted = 0;
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async => fail('uploads only what is on the phone'),
        refreshPending: () async {},
        drain: () async {
          unbudgeted++;
          return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: false);
        },
        drainParkedBurst: () async {
          budgeted++;
          return const RecordingTransferDrainResult.skipped();
        },
        backlogPaced: () async => false,
        autoUploadEnabled: () => true,
      )
        ..holdsBacklogForParkedUplink = (() => true)
        ..charging = () => true;
      addTearDown(coordinator.dispose);
      coordinator.setForeground(false);
      await coordinator.wake(WakeTrigger.chargingStarted);
      expect((unbudgeted, budgeted), (1, 0));
      expect(coordinator.heldDispatches, 0);
    });

    test('unplugging during the drain holds its next dispatch', () async {
      var charging = true;
      final held = <bool>[];
      late final RecordingTransferCoordinator coordinator;
      coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async {},
        refreshPending: () async {},
        drain: () async {
          held.add(coordinator.holdActiveDispatch());
          charging = false;
          held.add(coordinator.holdActiveDispatch());
          return const RecordingTransferDrainResult.held();
        },
        autoUploadEnabled: () => true,
      )
        ..holdsBacklogForParkedUplink = (() => true)
        ..charging = () => charging;
      addTearDown(coordinator.dispose);
      coordinator.setForeground(false);
      await coordinator.wake(WakeTrigger.chargingStarted);
      expect(held, [false, true]);
    });

    test('a plug-in during a parked burst is not lost', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      harness.coordinator
        ..holdsBacklogForParkedUplink = (() => true)
        ..charging = (() => true)
        ..setForeground(false);
      harness.drainGate = Completer<void>();
      final burst = harness.coordinator.wake(WakeTrigger.parkedUplinkBurst);
      await _settle();
      harness.backlog.add('wal-2');
      unawaited(harness.coordinator.wake(WakeTrigger.chargingStarted));
      harness.drainGate!.complete();
      await burst;
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainPasses, 2);
      expect(harness.backlog, isEmpty);
    });

    test('while parked the watchdog reads no inventory, and resumes the drain while charging', () async {
      var charging = false;
      var inventoryReads = 0;
      final passes = <String>[];
      final coordinator = RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async => passes.add('discover'),
        refreshPending: () async {},
        drain: () async {
          passes.add('drain');
          return const RecordingTransferDrainResult.skipped();
        },
        autoUploadEnabled: () => true,
        hasPendingWork: () {
          inventoryReads++;
          return true;
        },
      )
        ..holdsBacklogForParkedUplink = (() => true)
        ..charging = () => charging;
      addTearDown(coordinator.dispose);
      coordinator
        ..setForeground(false)
        ..watchdogTick();
      await coordinator.waitUntilIdle();
      expect(inventoryReads, 0);
      expect(passes, isEmpty);

      charging = true;
      coordinator.watchdogTick();
      await coordinator.waitUntilIdle();
      expect(passes, ['drain']);

      charging = false;
      passes.clear();
      coordinator
        ..setForeground(true)
        ..watchdogTick();
      await coordinator.waitUntilIdle();
      expect(passes, ['discover', 'drain'], reason: 'the foreground watchdog is unchanged');
    });
  });

  group('post-drain refresh (SCA-7213)', () {
    test('a drain that already refreshed is not followed by a second identical refresh', () async {
      final harness = _TransferHarness()..drainRefreshes = true;
      addTearDown(harness.dispose);
      await harness.coordinator.wake(WakeTrigger.foregrounded);
      expect(harness.drainPasses, 1);
      expect(harness.pendingRefreshes, 1, reason: 'only the pre-drain snapshot');
    });

    test('a drain that did not refresh is still followed by one', () async {
      final harness = _TransferHarness();
      addTearDown(harness.dispose);
      await harness.coordinator.wake(WakeTrigger.foregrounded);
      expect(harness.drainPasses, 1);
      expect(harness.pendingRefreshes, 2);
    });
  });
}

Future<void> _settle() => Future<void>.delayed(Duration.zero);

Future<void> _flushEventQueue() async {
  await Future<void>.delayed(Duration.zero);
  await Future<void>.delayed(Duration.zero);
}

Future<({List<Object> unhandled, Object? harnessError})> _runInGuardedZone(Future<void> Function() body) async {
  final unhandled = <Object>[];
  final done = Completer<void>();
  Object? harnessError;
  runZonedGuarded(() async {
    try {
      await body();
    } catch (e) {
      harnessError = e;
    } finally {
      await _flushEventQueue();
      done.complete();
    }
  }, (error, stackTrace) => unhandled.add(error));
  await done.future;
  return (unhandled: unhandled, harnessError: harnessError);
}

class _ScheduledCooldown {
  const _ScheduledCooldown(this.delay, this.callback);

  final Duration delay;
  final void Function() callback;
}

class _TransferHarness {
  _TransferHarness({
    bool autoUploadEnabled = true,
    List<String>? backlog,
    List<String>? drainedWalIds,
    AcquireTransferLease? acquireTransferLease,
    RecordingTransferBacklogPaced? backlogPaced,
  })  : _autoUploadEnabled = autoUploadEnabled,
        backlog = backlog ?? <String>['wal-1'],
        drainedWalIds = drainedWalIds ?? <String>[] {
    coordinator = RecordingTransferCoordinator(
      reconcile: _reconcile,
      discover: _discover,
      refreshPending: _refreshPending,
      drain: _drain,
      drainLiveCapture: _drainLiveCapture,
      autoUploadEnabled: () => _autoUploadEnabled,
      connectivityChanges: connectivity.stream,
      networkChanges: network.stream,
      hasPendingWork: () => pendingWork,
      initiallyConnected: true,
      clock: () => now,
      scheduleCooldown: (delay, callback) => scheduledCooldowns.add(_ScheduledCooldown(delay, callback)),
      scheduleDeferredWake: (delay, callback) => deferredWakes.add(_ScheduledCooldown(delay, callback)),
      backlogPaced: backlogPaced,
      acquireTransferLease: acquireTransferLease,
      onConnectivityRestored: () async {
        retryBudgetResets++;
        final gate = connectivityGate;
        if (gate != null) await gate.future;
      },
    );
  }

  Completer<void>? connectivityGate;
  Completer<void>? discoverGate;
  Completer<void>? refreshGate;

  final bool _autoUploadEnabled;
  final StreamController<bool> connectivity = StreamController<bool>.broadcast(sync: true);
  final StreamController<void> network = StreamController<void>.broadcast(sync: true);
  bool pendingWork = false;
  final List<String> backlog;
  final List<String> drainedWalIds;
  final List<_ScheduledCooldown> scheduledCooldowns = [];
  final List<_ScheduledCooldown> deferredWakes = [];
  DateTime now = DateTime.utc(2026, 1, 1);
  late final RecordingTransferCoordinator coordinator;

  Completer<void>? reconcileGate;
  Completer<void>? drainGate;
  bool reconcileFails = false;
  bool drainFails = false;
  bool drainThrows = false;
  bool drainNeedsReconciliation = false;
  bool drainContended = false;
  bool drainRefreshes = false;
  bool uploadedWalAwaitingReconcile = false;
  bool reconciledUploadedWal = false;
  bool reofferedUploadedWal = false;
  String walState = 'miss';
  int reconcilePasses = 0;
  int discoveryPasses = 0;
  int pendingRefreshes = 0;
  int drainPasses = 0;
  int liveCaptureDrainPasses = 0;
  int retryBudgetResets = 0;
  int _concurrentDrains = 0;
  int maximumConcurrentDrains = 0;

  Future<void> _reconcile() async {
    reconcilePasses++;
    if (reconcileFails) {
      throw StateError('reconcile pass failed');
    }
    if (uploadedWalAwaitingReconcile) {
      uploadedWalAwaitingReconcile = false;
      reconciledUploadedWal = true;
    }
    final gate = reconcileGate;
    if (gate != null) await gate.future;
  }

  Future<void> _discover() async {
    discoveryPasses++;
    final gate = discoverGate;
    if (gate != null) await gate.future;
  }

  Future<void> _refreshPending() async {
    pendingRefreshes++;
    final gate = refreshGate;
    if (gate != null) await gate.future;
  }

  Future<RecordingTransferDrainResult> _drain() async {
    return _drainBacklog(liveCaptureOnly: false);
  }

  Future<RecordingTransferDrainResult> _drainLiveCapture() async {
    return _drainBacklog(liveCaptureOnly: true);
  }

  Future<RecordingTransferDrainResult> _drainBacklog({required bool liveCaptureOnly}) async {
    if (backlog.isEmpty) return const RecordingTransferDrainResult.skipped();
    if (liveCaptureOnly) {
      liveCaptureDrainPasses++;
    } else {
      drainPasses++;
    }
    _concurrentDrains++;
    maximumConcurrentDrains = maximumConcurrentDrains < _concurrentDrains ? _concurrentDrains : maximumConcurrentDrains;
    // Claim the backlog at pass start so a WAL added while this drain is gated
    // can only appear in drainedWalIds if a second pass starts (#5221).
    final claimed = List<String>.from(backlog);
    try {
      final gate = drainGate;
      if (gate != null) await gate.future;
      if (drainThrows) {
        throw StateError('drain pass failed');
      }
      if (drainContended) {
        return const RecordingTransferDrainResult.contended();
      }
      if (uploadedWalAwaitingReconcile) reofferedUploadedWal = true;
      if (drainFails) {
        // This mirrors LocalWalSyncImpl's normal-return failure: the WAL stays
        // retryable and is not surfaced as synced.
        walState = 'miss';
        return RecordingTransferDrainResult(
          attempted: true,
          failed: true,
          needsReconciliation: drainNeedsReconciliation,
        );
      }
      drainedWalIds.addAll(claimed);
      backlog.removeWhere(claimed.contains);
      walState = 'uploaded';
      return RecordingTransferDrainResult(
        attempted: true,
        failed: false,
        needsReconciliation: false,
        refreshed: drainRefreshes,
      );
    } finally {
      _concurrentDrains--;
    }
  }

  Future<void> dispose() async {
    coordinator.dispose();
    await connectivity.close();
    await network.close();
  }
}
