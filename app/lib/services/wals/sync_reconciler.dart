import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart' show AppLifecycleState;

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/receipt_waiter.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/reliability_experiments.dart';

/// Called with the conversation ids surfaced by a reconcile pass so the
/// presentation layer can fetch + show them. Provided by the provider so this
/// service never imports upward (services must not depend on providers).
typedef ConversationSurfaceCallback = Future<void> Function(SyncLocalFilesResponse result);

/// Drives [LocalWalSyncImpl.reconcileUploadedWals] off the upload critical
/// path. [RecordingTransferCoordinator] owns when a pass runs; this service
/// remains the callee that resolves already-uploaded server jobs.
///
/// All state lives in the persisted WAL list, so this survives navigation and
/// app-kill — a fresh process just `poke`s on startup and resumes. Scheduling
/// only; the WAL state transitions + persistence live in [LocalWalSyncImpl].
class SyncReconciler {
  SyncReconciler._();
  static final SyncReconciler instance = SyncReconciler._();

  LocalWalSyncImpl? _phone;
  ConversationSurfaceCallback? _onConversations;

  Timer? _timer;
  bool _running = false;
  bool _foreground = true;
  bool _openedSinceLaunch = true;
  int _idleStreak = 0;

  // Backoff while jobs are still processing server-side. Reset to fast cadence
  // whenever a pass makes progress (surfaces conversations / changes state).
  static const List<int> _backoffSecs = [20, 20, 30, 45, 60, 120];

  /// Seconds until the next foreground pass after [idleStreak] passes without progress.
  @visibleForTesting
  static int idleDelaySeconds(int idleStreak) {
    final secs = _backoffSecs[idleStreak.clamp(0, _backoffSecs.length - 1)];
    // A missed completion note needs a foreground pass at least once a minute.
    if (secs > ReceiptWaiter.backstop.inSeconds && ReliabilityExperiments.enabled('receipt_long_poll')) {
      return ReceiptWaiter.backstop.inSeconds;
    }
    return secs;
  }

  void attach(LocalWalSyncImpl phone, ConversationSurfaceCallback onConversations) {
    if (!identical(_phone, phone)) _phone?.stopReceiptWait();
    _phone = phone;
    _onConversations = onConversations;
    if (_foreground && ReliabilityExperiments.enabled('receipt_long_poll')) phone.startReceiptWait(_surface);
  }

  Future<void> _surface(SyncLocalFilesResponse result) async {
    await _onConversations?.call(result);
  }

  /// Run one reconcile pass now. Wake coalescing belongs to
  /// [RecordingTransferCoordinator], so a caller never loses a recovery event
  /// because a previous pass is in flight.
  Future<void> poke() async {
    final phone = _phone;
    final onConversations = _onConversations;
    if (phone == null) return;
    if (_running) {
      throw StateError('SyncReconciler invoked outside RecordingTransferCoordinator');
    }
    _running = true;
    try {
      final resp =
          await phone.reconcileUploadedWals(dispatchHeld: RecordingTransferCoordinator.instance.activeParkHold);
      final madeProgress = resp.newConversationIds.isNotEmpty || resp.updatedConversationIds.isNotEmpty;
      if (madeProgress) {
        _idleStreak = 0;
        try {
          await onConversations?.call(resp);
        } catch (e) {
          Logger.debug('SyncReconciler: surface callback failed: $e');
        }
      }
    } catch (e) {
      Logger.debug('SyncReconciler: reconcile pass failed: $e');
      rethrow;
    } finally {
      _running = false;
      // Re-arm on every outcome. Leaving the timer disarmed after a failed pass
      // stranded uploaded WALs until something else happened to wake the
      // coordinator.
      try {
        await _reschedule();
      } catch (e) {
        Logger.debug('SyncReconciler: reschedule failed: $e');
      }
    }
  }

  Future<bool> _hasUploaded() async => _phone?.hasUploadedWals ?? false;

  Future<void> _reschedule() async {
    _timer?.cancel();
    _timer = null;
    if (!_foreground) return;
    if (!await _hasUploaded()) {
      _idleStreak = 0;
      return; // nothing pending — go quiet until the next poke
    }
    // The first iOS resume may already have been followed by a pause.
    if (!_foreground && defaultTargetPlatform == TargetPlatform.iOS) return;
    final secs = idleDelaySeconds(_idleStreak);
    _idleStreak++;
    _timer = Timer(Duration(seconds: secs), () {
      unawaited(RecordingTransferCoordinator.instance.wake(WakeTrigger.cooldownElapsed));
    });
  }

  /// The app started with this lifecycle state. iOS also starts it in the background, for the pendant's
  /// Bluetooth, and sends no `paused` then, so only `resumed` counts as open. Until the app is opened no
  /// receipt timer or wait runs; every other wake keeps its transfer pass, which still reads receipts.
  /// The transfer coordinator is not told: its background limits on uploads must not start to apply here.
  void onLaunch(AppLifecycleState? state) {
    if (defaultTargetPlatform != TargetPlatform.iOS) return;
    _foreground = _openedSinceLaunch = state == AppLifecycleState.resumed;
  }

  /// `resumed` arrived. The first one after a launch starts the timer by itself: a signed-out owner or a
  /// slow account check may reach [onForeground] late or never. Later ones wait for [onForeground].
  void onResumed() {
    if (_openedSinceLaunch) return;
    _foreground = _openedSinceLaunch = true;
    if (!_running) unawaited(_reschedule());
  }

  /// The account check of a `resumed` finished. On iOS, if the app closed meanwhile the late answer must
  /// not count as an open, and the next `resumed` runs the check again. `inactive` is still open, for example
  /// behind a system alert.
  bool onAccountChecked(AppLifecycleState? state) {
    if (defaultTargetPlatform == TargetPlatform.iOS &&
        (state == AppLifecycleState.paused ||
            state == AppLifecycleState.hidden ||
            state == AppLifecycleState.detached)) {
      return false;
    }
    onForeground();
    return true;
  }

  /// App came to the foreground — resume fast cadence and check immediately.
  void onForeground() {
    _foreground = _openedSinceLaunch = true;
    if (ReliabilityExperiments.enabled('receipt_long_poll')) _phone?.startReceiptWait(_surface);
    _idleStreak = 0;
    RecordingTransferCoordinator.instance.setForeground(true);
    unawaited(RecordingTransferCoordinator.instance.wake(WakeTrigger.foregrounded));
  }

  /// App backgrounded — stop the reconcile timer. An in-flight Android
  /// transfer keeps its own FGS/wake lock until that pass completes or cancels
  /// (#5221); this timer must not start a new drain from screen-off.
  void onBackground() {
    _foreground = false;
    _phone?.stopReceiptWait();
    _timer?.cancel();
    _timer = null;
    RecordingTransferCoordinator.instance.setForeground(false);
  }

  @visibleForTesting
  bool get timerArmed => _timer != null;

  void dispose() {
    if (ReliabilityExperiments.enabled('receipt_long_poll')) {
      _phone?.stopReceiptWait();
      _phone = null;
    }
    _timer?.cancel();
    _timer = null;
  }
}
