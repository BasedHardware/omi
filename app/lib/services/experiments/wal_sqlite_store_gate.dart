import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Operational kill switch for the SQLite WAL index (SCA-6336, SCA-7213).
/// False/missing/offline/error keeps `wal_index.sqlite` authoritative (ops_kill);
/// true makes the next foreground launch write every SQLite row back to
/// wals.json (and checkpoints back to their pendant_ring_custody JSON files) and return to
/// the JSON writers. Flip it before a code rollback so no row is lost.
///
/// The index is chosen before analytics may have settled, so the last resolved
/// value is remembered on the phone: a launch whose flags have not loaded yet
/// uses the previous launch's answer, and [remember] records the answer once
/// they have, so a flip takes effect on the next launch at the latest.
abstract final class WalSqliteStoreGate {
  static const killSwitchFlag = 'wal_sqlite_store_off';
  static const _rememberedKey = 'walSqliteStoreOffRemembered';

  static Future<bool?> _resolved(String key) => AnalyticsManager().resolvedBooleanFeatureFlag(key, refresh: false);

  static Future<bool> sqliteStoreAllowed({Future<bool?> Function(String)? readFlag}) async {
    final killed = await _read(readFlag);
    if (killed != null) return !killed;
    try {
      return !SharedPreferencesUtil().getBool(_rememberedKey);
    } catch (_) {
      return true;
    }
  }

  /// Records the resolved flag for the next launch; unresolved reads change nothing.
  static Future<void> remember({Future<bool?> Function(String)? readFlag}) => _read(readFlag);

  static Future<bool?> _read(Future<bool?> Function(String)? readFlag) async {
    try {
      final killed = await (readFlag ?? _resolved)(killSwitchFlag).timeout(const Duration(seconds: 1));
      if (killed != null) SharedPreferencesUtil().saveBool(_rememberedKey, killed);
      return killed;
    } catch (_) {
      return null;
    }
  }
}
