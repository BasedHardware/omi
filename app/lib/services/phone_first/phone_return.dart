import 'dart:io';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';

/// The way back to the cloud for a recording the server left on this phone (`kept_on_device`).
///
/// Each kept file remembers when it was kept. If the phone cannot transcribe, or has not done it
/// after [patience], the recording goes to the cloud once, for this month's minutes. A file that
/// already went back stays on the phone if the server keeps it again, so it never loops. Files kept
/// by an older build have no time stamp, so only a phone that cannot transcribe gives them back.
abstract final class PhoneReturn {
  static const _prefix = 'phoneReturn.';

  /// Sent next to [PhoneFirst.header]. [ready]: this app can give a kept recording back, so the
  /// server may leave this one here. [PhoneReturnReason.wire]: this recording came back; only the month's
  /// minutes decide.
  static const header = 'X-Omi-Phone-Return';
  static const ready = 'ready';

  static const patience = Duration(hours: 48);

  static String _key(String path) => '$_prefix${WalCoverageWaits.basename(path)}';

  static int? _read(String? path) {
    if (path == null) return null;
    final value = SharedPreferencesUtil.rawPreferences?.get(_key(path));
    return value is int ? value : null;
  }

  static PhoneReturnReason? _returned(String? path) {
    final value = _read(path);
    return PhoneReturnReason.values.where((reason) => reason.code == value).firstOrNull;
  }

  /// Keeps the first time, and never clears a return.
  static Future<void> kept(String? path, DateTime at) async {
    if (path == null || _read(path) != null) return;
    await SharedPreferencesUtil.rawPreferences?.setInt(_key(path), at.millisecondsSinceEpoch);
  }

  static bool isDue(String? path, DateTime now, {required bool phoneCannot}) {
    final at = _read(path);
    if (path == null || _returned(path) != null) return false;
    // A stamp from the future was made while the clock was wrong.
    return phoneCannot || at != null && (now.millisecondsSinceEpoch - at).abs() >= patience.inMilliseconds;
  }

  /// Marks the files before they leave the phone. The result undoes it if they did not.
  static Future<Future<void> Function()> giveBack(Iterable<String> paths, PhoneReturnReason reason) async {
    final prefs = SharedPreferencesUtil.rawPreferences;
    final before = {for (final path in paths) path: _read(path)};
    for (final path in before.keys) {
      await prefs?.setInt(_key(path), reason.code);
    }
    return () async {
      for (final MapEntry(key: path, value: at) in before.entries) {
        at == null ? await prefs?.remove(_key(path)) : await prefs?.setInt(_key(path), at);
      }
    };
  }

  static Map<String, String> headers(Iterable<File> files) {
    final reason = files.map((file) => _returned(file.path)).nonNulls.firstOrNull;
    if (reason == null && !PhoneFirst.capable) return const {};
    return {header: reason?.wire ?? ready};
  }

  /// Forgets files that are gone from the phone.
  static Future<void> prune(Directory directory) async {
    final prefs = SharedPreferencesUtil.rawPreferences;
    if (prefs == null) return;
    for (final key in prefs.getKeys().where((key) => key.startsWith(_prefix)).toList()) {
      try {
        if (!await File('${directory.path}/${key.substring(_prefix.length)}').exists()) await prefs.remove(key);
      } catch (_) {
        // Leave cleanup for a later launch.
      }
    }
  }
}

/// Why a recording went back to the cloud. The server counts returns by [wire].
enum PhoneReturnReason {
  /// The reader chose "Use This Month's Minutes".
  reader(-1, 'used'),

  /// This phone has no speech engine it may use.
  cannot(-2, 'used-cannot'),

  /// The speech engine failed on this recording.
  failed(-3, 'used-failed'),

  /// No text after [PhoneReturn.patience].
  late(-4, 'used-late');

  const PhoneReturnReason(this.code, this.wire);
  final int code;
  final String wire;
}
