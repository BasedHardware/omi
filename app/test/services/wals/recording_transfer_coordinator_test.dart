import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/experiments/background_sync_pacing_gate.dart';
import 'package:omi/services/wals/backlog_pacing.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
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
          backlogPacing: _FakeBacklogPacing(BacklogPacing.normal),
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

    test('liveTailDurable: a phone file that closes during a background pass drains when the window closes', () async {
      final harness = _TransferHarness(backlog: ['file-1']);
      addTearDown(harness.dispose);
      harness.coordinator.setForeground(false);

      final firstGate = harness.drainGate = Completer<void>();
      final first = harness.coordinator.wake(WakeTrigger.liveTailDurable);
      while (harness.liveCaptureDrainPasses < 1) {
        await _settle();
      }
      harness.backlog.add('file-2');
      final second = harness.coordinator.wake(WakeTrigger.liveTailDurable);
      // The last file of the recording: nothing closes after it to wake the coordinator again.
      harness.backlog.add('file-3');
      final third = harness.coordinator.wake(WakeTrigger.liveTailDurable);
      firstGate.complete();
      await Future.wait([first, second, third]);
      await harness.coordinator.waitUntilIdle();
      expect(harness.drainedWalIds, ['file-1'], reason: 'both later files wait for the window');
      expect(harness.backlog, ['file-2', 'file-3']);

      harness.scheduledLiveTailWindows.single.callback();
      await harness.coordinator.waitUntilIdle();

      expect(harness.drainedWalIds, ['file-1', 'file-2', 'file-3'],
          reason: 'one deferred pass drains everything the window held');
      expect(harness.liveCaptureDrainPasses, 2);
      expect(harness.discoveryPasses, 0, reason: 'a ready phone file never starts device discovery');
      expect(harness.backlog, isEmpty);
    });

    group('background sync pacing', () {
      setUp(() {
        // Production reads the kill switch from PostHog; these tests answer it directly.
        BackgroundSyncPacingGate.readFlag = (_) => false;
      });

      tearDown(() {
        BackgroundSyncPacingGate.readFlag = null;
      });

      test('background durable live tails drain at once, then at most once a minute', () async {
        final harness = _TransferHarness(backlog: ['file-1']);
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);

        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        expect(harness.drainedWalIds, ['file-1']);
        expect(harness.scheduledLiveTailWindows.single.delay, const Duration(minutes: 1));

        harness.backlog.add('file-2');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.backlog.add('file-3');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        await harness.coordinator.waitUntilIdle();
        expect(harness.drainedWalIds, ['file-1'], reason: 'nothing drains inside the window');
        expect(harness.backlog, ['file-2', 'file-3']);

        harness.scheduledLiveTailWindows.first.callback();
        await harness.coordinator.waitUntilIdle();

        expect(harness.drainedWalIds, ['file-1', 'file-2', 'file-3']);
        expect(harness.liveCaptureDrainPasses, 2);
        expect(harness.scheduledLiveTailWindows, hasLength(2), reason: 'the deferred pass opens the next window');
      });

      test('a window that closes with nothing new starts no pass', () async {
        final harness = _TransferHarness();
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);

        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.scheduledLiveTailWindows.single.callback();
        await harness.coordinator.waitUntilIdle();

        expect(harness.liveCaptureDrainPasses, 1);
        expect(harness.scheduledLiveTailWindows, hasLength(1));
      });

      test("a file that closes while the window's pass is still running drains right after it", () async {
        final harness = _TransferHarness(backlog: ['file-1']);
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);
        final gate = harness.drainGate = Completer<void>();

        final first = harness.coordinator.wake(WakeTrigger.liveTailDurable);
        while (harness.liveCaptureDrainPasses < 1) {
          await _settle();
        }
        harness.backlog.add('file-2');
        // Joins the running pass; the window that closes here re-arms behind it.
        unawaited(harness.coordinator.wake(WakeTrigger.liveTailDurable));
        harness.scheduledLiveTailWindows.first.callback();
        expect(harness.scheduledLiveTailWindows, hasLength(2),
            reason: 'the closed window re-arms behind the running pass');

        gate.complete();
        await first;
        await harness.coordinator.waitUntilIdle();

        expect(harness.drainedWalIds, ['file-1', 'file-2']);
        expect(harness.liveCaptureDrainPasses, 2);
        expect(harness.maximumConcurrentDrains, 1);
      });

      test('a warm unplugged phone stretches the next background live-tail window to five minutes', () async {
        final pacing = _FakeBacklogPacing(BacklogPacing.paced);
        final harness = _TransferHarness(backlogPacing: pacing);
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);

        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        expect(harness.scheduledLiveTailWindows.single.delay, const Duration(minutes: 1),
            reason: 'the reading taken as a window opens sizes the next one');
        expect(harness.coordinator.backgroundBacklogInterval, const Duration(minutes: 5));

        harness.backlog.add('file-2');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.scheduledLiveTailWindows.first.callback();
        await harness.coordinator.waitUntilIdle();

        expect(harness.drainedWalIds, ['wal-1', 'file-2']);
        expect(harness.scheduledLiveTailWindows.last.delay, const Duration(minutes: 5));

        pacing.value = BacklogPacing.normal;
        harness.backlog.add('file-3');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.scheduledLiveTailWindows.last.callback();
        await harness.coordinator.waitUntilIdle();

        expect(harness.drainedWalIds, ['wal-1', 'file-2', 'file-3']);
        expect(harness.coordinator.backgroundBacklogInterval, const Duration(minutes: 1),
            reason: 'the cooler reading is in');
        expect(harness.scheduledLiveTailWindows.last.delay, const Duration(minutes: 5),
            reason: 'an open window keeps the interval it was armed with');

        harness.backlog.add('file-4');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.scheduledLiveTailWindows.last.callback();
        await harness.coordinator.waitUntilIdle();

        expect(harness.drainedWalIds, ['wal-1', 'file-2', 'file-3', 'file-4']);
        expect(harness.scheduledLiveTailWindows.last.delay, const Duration(minutes: 1),
            reason: 'a cooler phone returns to one minute');
      });

      test('a pacing read that fails keeps the window at one minute', () async {
        final harness = _TransferHarness(backlogPacing: _FailingBacklogPacing());
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);

        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.backlog.add('file-2');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.scheduledLiveTailWindows.single.callback();
        await harness.coordinator.waitUntilIdle();

        expect(harness.coordinator.backgroundBacklogInterval, const Duration(minutes: 1));
        expect(harness.scheduledLiveTailWindows, hasLength(2));
        expect(harness.scheduledLiveTailWindows.last.delay, const Duration(minutes: 1));
        expect(harness.drainedWalIds, ['wal-1', 'file-2']);
      });

      test('the foreground drops the window, and its wake drains what the window held', () async {
        final harness = _TransferHarness();
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.backlog.add('file-2');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        final droppedWindow = harness.scheduledLiveTailWindows.single;

        harness.coordinator.setForeground(true);
        await harness.coordinator.wake(WakeTrigger.foregrounded);
        expect(harness.drainedWalIds, ['wal-1', 'file-2']);
        expect(harness.drainPasses, 1, reason: 'a foreground pass drains the whole backlog');
        expect(harness.discoveryPasses, 1);

        droppedWindow.callback();
        await harness.coordinator.waitUntilIdle();
        expect(harness.liveCaptureDrainPasses, 1, reason: 'the dropped window cannot start a pass');
      });

      test('foreground durable live tails are never paced', () async {
        final harness = _TransferHarness(backlog: []);
        addTearDown(harness.dispose);
        for (final file in ['file-1', 'file-2', 'file-3']) {
          harness.backlog.add(file);
          await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        }

        expect(harness.drainedWalIds, ['file-1', 'file-2', 'file-3']);
        expect(harness.liveCaptureDrainPasses, 3, reason: 'every foreground live tail gets its own pass');
        expect(harness.scheduledLiveTailWindows, isEmpty);
      });

      test('a ready mobile batch is not held by an open live-tail window', () async {
        final harness = _TransferHarness();
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);

        harness.backlog.add('due-mobile-batch');
        await harness.coordinator.wake(WakeTrigger.mobileBatchReady);

        expect(harness.drainedWalIds, ['wal-1', 'due-mobile-batch']);
      });

      test('the kill switch returns every background durable live tail to its own pass', () async {
        BackgroundSyncPacingGate.readFlag = (_) => true;
        final harness = _TransferHarness(backlog: ['file-1']);
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        expect(harness.drainedWalIds, ['file-1']);
        harness.backlog.add('file-2');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        expect(harness.drainedWalIds, ['file-1', 'file-2'], reason: 'no window holds the second file');
        harness.backlog.add('file-3');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);

        expect(harness.drainedWalIds, ['file-1', 'file-2', 'file-3']);
        expect(harness.liveCaptureDrainPasses, 3, reason: 'every background live tail gets its own pass');
        expect(harness.scheduledLiveTailWindows, isEmpty);
      });

      test('dispose invalidates a pending live-tail window so it cannot start another pass', () async {
        final harness = _TransferHarness();
        addTearDown(harness.dispose);
        harness.coordinator.setForeground(false);
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        harness.backlog.add('file-2');
        await harness.coordinator.wake(WakeTrigger.liveTailDurable);
        final pending = harness.scheduledLiveTailWindows.single;

        harness.coordinator.dispose();
        pending.callback();
        await harness.coordinator.waitUntilIdle();

        expect(harness.drainedWalIds, ['wal-1']);
        expect(harness.backlog, ['file-2']);
      });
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
    BacklogPacingSource? backlogPacing,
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
      clock: () => DateTime.utc(2026, 1, 1),
      scheduleCooldown: (delay, callback) => scheduledCooldowns.add(_ScheduledCooldown(delay, callback)),
      scheduleLiveTailWindow: (delay, callback) => scheduledLiveTailWindows.add(_ScheduledCooldown(delay, callback)),
      // The production source reads the phone battery channel; a plain reading keeps the harness off it.
      backlogPacing: backlogPacing ?? _FakeBacklogPacing(BacklogPacing.normal),
      acquireTransferLease: acquireTransferLease,
      onConnectivityRestored: () async {
        retryBudgetResets++;
      },
    );
  }

  final bool _autoUploadEnabled;
  final StreamController<bool> connectivity = StreamController<bool>.broadcast(sync: true);
  final StreamController<void> network = StreamController<void>.broadcast(sync: true);
  bool pendingWork = false;
  final List<String> backlog;
  final List<String> drainedWalIds;
  final List<_ScheduledCooldown> scheduledCooldowns = [];
  final List<_ScheduledCooldown> scheduledLiveTailWindows = [];
  late final RecordingTransferCoordinator coordinator;

  Completer<void>? reconcileGate;
  Completer<void>? drainGate;
  bool reconcileFails = false;
  bool drainFails = false;
  bool drainThrows = false;
  bool drainNeedsReconciliation = false;
  bool drainContended = false;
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
  }

  Future<void> _refreshPending() async {
    pendingRefreshes++;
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
      return const RecordingTransferDrainResult(attempted: true, failed: false, needsReconciliation: false);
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

class _FakeBacklogPacing implements BacklogPacingSource {
  _FakeBacklogPacing(this.value);

  BacklogPacing value;

  @override
  Future<BacklogPacing> read() async => value;
}

class _FailingBacklogPacing implements BacklogPacingSource {
  @override
  Future<BacklogPacing> read() async => throw StateError('power snapshot unavailable');
}
