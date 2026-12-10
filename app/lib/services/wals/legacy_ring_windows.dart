// Bounded read windows for CV1 3.0.20/3.0.21 legacy ring sync, and the
// per-pass coordinator that ties the windows to the dedup receipts and the
// off-charger shutdown backoff.
//
// Legacy firmware streams the whole ring for one unbounded READ. A link that
// drops mid-read loses everything the phone had not yet stored, and 3.0.21
// frees a window at DONE whether or not the app stored it. Bounded 13-byte
// READs ([LegacyRingWindow.rungs] records) make each window a unit the phone
// stores and advances before asking for the next. See PENDANT_RING_CUSTODY.md §9.
import 'dart:math' as math;

import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/experiments/legacy_ring_fix_gates.dart';
import 'package:omi/services/wals/legacy_ring_backoff.dart';
import 'package:omi/services/wals/legacy_ring_receipts.dart';
import 'package:omi/services/wals/ring_drain_policy.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

/// The window ladder for one pendant. It climbs one rung after each window
/// that requested the full rung and advanced, and drops back to the first
/// rung on any incomplete window. Lost state restarts at the first rung.
class LegacyRingWindow {
  static const rungs = [36, 72, 144, 288, 576];

  int _rung = 0;

  int get records => rungs[_rung];

  void completed({required bool full}) {
    if (full && _rung < rungs.length - 1) _rung++;
  }

  void incomplete() => _rung = 0;
}

/// Ladders by device, kept across passes in process memory (at most
/// [maxDevices]). Not cleared on disconnect: every drop calls setDevice(null).
class LegacyRingWindows {
  static const maxDevices = 8;

  final _byDevice = <String, LegacyRingWindow>{};

  LegacyRingWindow forDevice(String deviceId) {
    final window = _byDevice.remove(deviceId) ?? LegacyRingWindow();
    _byDevice[deviceId] = window;
    while (_byDevice.length > maxDevices) {
      _byDevice.remove(_byDevice.keys.first);
    }
    return window;
  }
}

/// One windowed legacy pass. Null from [start] means the pass keeps the
/// single unbounded read.
class LegacyRingPassFix {
  LegacyRingPassFix._({
    required this.deviceId,
    required this.window,
    required this.receipts,
    required this.backoff,
    required DateTime Function() clock,
  }) : _clock = clock;

  final String deviceId;
  final LegacyRingWindow window;
  final LegacyRingReceipts? receipts;
  final LegacyRingBrownoutBackoff? backoff;
  final DateTime Function() _clock;

  DateTime? firstReadAt;
  DateTime? lastDataAt; // Set by the reader on each transfer DATA.
  DateTime? _startedAt;
  int reads = 0;
  int reachedSeq = 0;

  /// Eligible iff the pass uses legacy framing (firmware 3.0.20/3.0.21, 31-byte
  /// INFO, contract 0, caps 0), drain recovery owns the reader, and the windows
  /// switch is on. Kill switches are read once here, for the whole pass.
  static Future<LegacyRingPassFix?> start({
    required bool usesLegacyFraming,
    required String deviceId,
    required RingInfo info,
    required LegacyRingWindows windows,
    required DateTime Function() clock,
    LegacyRingBrownoutBackoff? backoff,
  }) async {
    if (!usesLegacyFraming || !ringDrainRecoveryEnabled || !LegacyRingFixGates.windows) return null;
    LegacyRingReceipts? receipts;
    if (LegacyRingFixGates.dedup) {
      try {
        receipts = LegacyRingReceipts.forPass();
        await receipts.open(deviceId);
        await receipts.reconcile(info);
      } catch (error) {
        Logger.debug('LegacyRingPassFix: receipts unavailable: $error');
        receipts = null;
      }
    }
    return LegacyRingPassFix._(
      deviceId: deviceId,
      window: windows.forDevice(deviceId),
      receipts: receipts,
      backoff: LegacyRingFixGates.backoff ? (backoff ?? LegacyRingBrownoutBackoff.shared) : null,
      clock: clock,
    );
  }

  /// The receipts view for one READ window, or null without receipts.
  LegacyReceiptRead? beginRead() {
    final store = receipts;
    return store == null || !store.active ? null : LegacyReceiptRead(store);
  }

  /// Reads [startSeq, endSeq) in windows. [read] returns the next unread seq
  /// after storing and advancing the window, or null when it did not complete.
  Future<bool> drain(int startSeq, int endSeq, bool Function() current, Future<int?> Function(int, int) read) async {
    _startedAt = _clock();
    var next = startSeq;
    reachedSeq = next;
    while (current() && next < endSeq) {
      final rung = window.records;
      final want = math.min(endSeq - next, rung);
      firstReadAt ??= _clock();
      final after = await read(next, want);
      reads++;
      if (after == null || after <= next) {
        window.incomplete();
        return false;
      }
      window.completed(full: want == rung);
      next = after;
      reachedSeq = next;
    }
    return next >= endSeq;
  }

  void logUnclean(int startSeq, int records) {
    DebugLogManager.logEvent('pendant_custody', {
      'action': 'legacy_window_unclean',
      'device': deviceId,
      'start_seq': startSeq,
      'records': records,
    });
  }

  /// Settle the backoff and report the pass.
  Future<void> finish({
    required bool complete,
    required bool linkLost,
    required bool? charging,
    required int startSeq,
    required int endSeq,
    required int downloaded,
    required int credited,
    required int deduped,
  }) async {
    final now = _clock();
    try {
      await backoff?.settlePass(
          deviceId: deviceId,
          firstReadAt: firstReadAt,
          lastDataAt: lastDataAt,
          now: now,
          complete: complete,
          linkLost: linkLost,
          charging: charging);
    } catch (error) {
      Logger.debug('LegacyRingPassFix: backoff update failed: $error');
    }
    DebugLogManager.logEvent('pendant_custody', {
      'action': 'sync_pass',
      'legacy_windowed': true,
      'start_seq': startSeq,
      'end_seq': endSeq,
      'reached_seq': reachedSeq,
      'complete': complete,
      'reads': reads,
      'window_records': window.records,
      'records_downloaded': downloaded,
      'records_credited': credited,
      'records_deduped': deduped,
      'link_lost': linkLost,
      'dedup': receipts?.active ?? false,
      if (_startedAt case final started?) 'duration_ms': now.difference(started).inMilliseconds,
    });
  }
}
