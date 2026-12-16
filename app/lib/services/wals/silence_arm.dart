import 'dart:io';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';

/// The immutable file name includes a random UUID. Keep attribution separate
/// from audio custody and never re-evaluate a flag when retrying an upload.
abstract final class SilenceArm {
  static const _prefix = 'batchSilenceArm.';
  static const header = 'X-Omi-Batch-Silence-Arm';

  static Future<void> remember(String path, bool treatment) async {
    final key = '$_prefix${WalCoverageWaits.basename(path)}';
    try {
      final prefs = SharedPreferencesUtil.rawPreferences;
      if (prefs != null && !prefs.containsKey(key)) await prefs.setBool(key, treatment);
    } catch (_) {
      // Measurement failure must never stop journal publication.
    }
  }

  static bool? read(String? path) {
    if (path == null) return null;
    final value = SharedPreferencesUtil.rawPreferences?.get('$_prefix${WalCoverageWaits.basename(path)}');
    return value is bool ? value : null;
  }

  static Map<String, String> headers(Iterable<File> files) {
    final arms = files.map((file) => read(file.path)).toSet();
    // Missing or conflicting attribution is classified as unknown by sync.
    if (arms.length != 1 || arms.single == null) return const {};
    return {header: arms.single! ? 'treatment' : 'control'};
  }

  /// Retain stamps through HTTP acceptance, server retry and process restart.
  /// Only forget a stamp after the underlying phone file has gone away.
  static Future<void> prune(Directory directory) async {
    final prefs = SharedPreferencesUtil.rawPreferences;
    if (prefs == null) return;
    for (final key in prefs.getKeys().where((key) => key.startsWith(_prefix))) {
      try {
        if (!await File('${directory.path}/${key.substring(_prefix.length)}').exists()) await prefs.remove(key);
      } catch (_) {
        // Leave cleanup for a later launch.
      }
    }
  }
}
