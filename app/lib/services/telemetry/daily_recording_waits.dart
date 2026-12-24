import 'dart:convert';

import 'package:crypto/crypto.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/recording_park_preferences.dart';
import 'package:omi/utils/off_ui_isolate.dart';

/// One installation-day, first eligible profile only. Read persisted pacing
/// without loading a new owner into the uploader or opening any audio file.
Future<Map<String, int>?> dailyRecordingWaits(String owner, Map<String, String> reasons) async {
  final prefs = SharedPreferencesUtil();
  if (owner.isEmpty || owner != prefs.uid) return null;
  final digest = sha256.convert(utf8.encode(owner)).toString();
  final scoped = prefs.getString('$recordingWaitsKey.$digest');
  final raw = scoped.isEmpty ? prefs.getString(recordingWaitsKey) : scoped;
  final input = _SavedWaits(raw, digest, reasons);
  return offUiIsolate(input.read, size: raw.length, threshold: 1, debugName: 'daily_recording_waits');
}

final class _SavedWaits {
  const _SavedWaits(this.raw, this.digest, this.reasons);
  final String raw;
  final String digest;
  final Map<String, String> reasons;

  Map<String, int>? read() {
    final flags = {
      for (final key in ['parked', 'daily', 'account_disabled', 'privacy', 'own_key', 'temporary_503', 'unknown'])
        key: 0,
    };
    if (raw.isEmpty) return flags;
    final dynamic saved;
    try {
      saved = jsonDecode(raw);
    } on FormatException {
      return null;
    }
    if (saved is! Map || saved['waits'] is! Map) return null;
    final account = saved['owner'];
    final proof = account is String ? sha256.convert(utf8.encode(account)).toString() : saved['ownerHash'];
    if (proof != digest) return null;
    final disabled = saved['accountDisabled'];
    final digestPattern = RegExp(r'^[0-9a-f]{64}$');
    final waits = saved['waits'] as Map;
    for (final entry in waits.entries) {
      final tuple = entry.value;
      if (tuple is! List || tuple.length < 2 || tuple.length > 3 || !tuple.every((v) => v is int)) return null;
      if (!digestPattern.hasMatch(entry.key as String) || tuple[1] <= 0 || tuple[1] > 86400) return null;
      if (tuple[0] != -1) continue;
      flags['parked'] = 1;
      final hold = disabled is Map ? disabled[entry.key] : null;
      final reason = reasons[entry.key];
      if (hold case [String fingerprint, int next] when next >= 0 && digestPattern.hasMatch(fingerprint)) {
        flags['account_disabled'] = 1;
      } else if (reason != null && flags.containsKey(reason) && reason != 'parked' && reason != 'daily') {
        flags[reason] = 1;
      } else {
        flags['unknown'] = 1;
      }
    }
    final daily = saved['daily'];
    if (daily != null) {
      if (daily is! List || daily.any((id) => !waits.containsKey(id) || waits[id][0] == -1)) return null;
      if (daily.isNotEmpty) flags['daily'] = 1;
    }
    return flags;
  }
}
