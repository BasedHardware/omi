// Runs the custody state machine in shadow (SCA-9544 Stage 1): applies its kill switch, reads the rows
// it has not seen and reports, at most once a UTC day, how often it disagreed with the legacy fields.
// Nothing here or downstream changes capture, upload, deletion, notifications or any screen.
import 'package:flutter/widgets.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart' show CustodyShadowReport;
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/debug_log_manager.dart';

/// One bounded pass on the SQLite worker; [on] null leaves the stored switch as it is.
/// [read] false reads no unseen rows.
typedef CustodyShadowPass = Future<CustodyShadowReport?> Function(
    {bool? on, required bool read, required bool takeCounts});

abstract final class CustodyShadow {
  /// Operational kill switch. True stops the shadow columns and pendant ranges from being written;
  /// false or absent keeps them on; unreadable keeps the last answer, which the store remembers.
  static const killSwitchFlag = 'mobile-custody-shadow-off';
  static const _lastDayKey = 'wal_custody_shadow_utc_day';

  static Future<void> run(
    CustodyShadowPass pass, {
    Future<bool?> Function(String)? readFlag,
    void Function(RegisteredEvent)? emit,
    bool Function()? foreground,
    DateTime Function() now = DateTime.now,
  }) async {
    try {
      final prefs = SharedPreferencesUtil();
      final session = prefs.accountSession, identity = AnalyticsManager.identityEpoch;
      bool? killed;
      try {
        killed = await (readFlag ??
                (key) => AnalyticsManager().resolvedBooleanFeatureFlag(key, refresh: false))(killSwitchFlag)
            .timeout(const Duration(seconds: 1));
      } catch (_) {
        // Unresolved: the store keeps its last answer.
      }
      final resumed = foreground ?? () => WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed;
      var report = await pass(on: killed == null ? null : !killed, read: resumed(), takeCounts: false);
      // History is read only in the foreground. What is left waits for the next launch.
      while (report != null && report.remaining > 0 && resumed()) {
        final before = report.remaining;
        report = await pass(on: null, read: true, takeCounts: false);
        if (report == null || report.remaining >= before) break; // switched off, or no progress
      }
      if (killed == true || report == null) return;

      final day = now().millisecondsSinceEpoch ~/ Duration.millisecondsPerDay;
      // One account's totals never go out under another's identity.
      bool sameAccount() => session == prefs.accountSession && identity == AnalyticsManager.identityEpoch;
      if (!sameAccount() ||
          !AnalyticsManager.trackingEnabled ||
          !prefs.getBool('product_analytics_enabled', defaultValue: true) ||
          prefs.getInt(_lastDayKey) >= day ||
          !await prefs.saveInt(_lastDayKey, day)) {
        return;
      }
      report = await pass(on: null, read: false, takeCounts: true);
      if (report == null || !sameAccount()) return;
      DebugLogManager.logEvent('wal_custody_shadow', {
        'checked': report.checked,
        'mismatched': report.mismatched,
        'pairs': report.pairs,
      });
      (emit ?? const TypedEvents().emit)(event(report));
    } catch (_) {
      // The shadow must never affect the ledger it watches.
    }
  }

  /// The `WalSqliteOp.custodyShadow` arguments for the signed-in account and its paired pendant.
  static List<Object?> arguments(bool? on, bool read, bool takeCounts) {
    final prefs = SharedPreferencesUtil();
    final uid = prefs.uid, device = prefs.accountSavedDevice.id;
    return [
      on,
      uid.isEmpty ? null : uid,
      [if (device.isNotEmpty) device],
      read,
      takeCounts,
    ];
  }

  @visibleForTesting
  static WalCustodyShadowDaily event(CustodyShadowReport report) {
    final backlog = report.backlog;
    int minutes(int seconds) => (seconds / 60).round();
    final pairs = report.pairs.entries.toList()..sort((a, b) => b.value.compareTo(a.value));
    final top = pairs.isEmpty ? null : pairs.first.key.split('>').map(CustodyState.parse).toList();
    return WalCustodyShadowDaily(
      checkedCount: report.checked,
      mismatchCount: report.mismatched,
      unsafeReleaseCount: report.unsafeReleases,
      unprojectedRows: backlog.unprojectedRows,
      topMismatchFrom: top == null ? null : _from[top.first],
      topMismatchTo: top == null ? null : _to[top.last],
      legacyPhoneBacklogMinutes: minutes(report.legacyPhoneSeconds),
      phoneBacklogMinutes: minutes(backlog.phoneSeconds),
      serverProcessingMinutes: minutes(backlog.serverProcessingSeconds),
      waitingServerMinutes: minutes(backlog.waitingServerSeconds),
      needsUserMinutes: minutes(backlog.needsUserSeconds),
      phoneOnlyMinutes: minutes(backlog.phoneOnlySeconds),
      pendantUnreadRecords: backlog.pendantRecords,
    );
  }

  // Generated in the declaration order of [CustodyState].
  static final _from = Map.fromIterables(CustodyState.values, WalCustodyShadowDailyTopMismatchFrom.values);
  static final _to = Map.fromIterables(CustodyState.values, WalCustodyShadowDailyTopMismatchTo.values);
}
