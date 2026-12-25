// Keep local audio refusals across sign-out without retaining the user's ID.
// Normalize the history off the UI isolate and discard stale worker results.
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:omi/services/wals/recording_upload_counts.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:shared_preferences/shared_preferences.dart';

const recordingWaitsKey = 'recordingCustodyWaitsV2';

bool isRecordingWaitsKey(String key) => key == recordingWaitsKey || key.startsWith('$recordingWaitsKey.');

/// A late upload refusal can add a new park while the worker is processing
/// the previous value. Only mutate the exact snapshot that was inspected.
Future<void> retainRecordingParks(SharedPreferences prefs) async {
  for (final key in prefs.getKeys().where(isRecordingWaitsKey)) {
    while (true) {
      final raw = prefs.get(key);
      final input = raw is String ? _ParkInput(raw) : null;
      final park = input != null
          ? await offUiIsolate(input.decode,
              size: input.raw.length, threshold: 0, debugName: 'recording_parks_sign_out')
          : null;
      if (prefs.get(key) != raw) continue;
      if (park == null || (key != recordingWaitsKey && key != park.key)) {
        await prefs.remove(key);
      } else if (key == recordingWaitsKey) {
        // A scoped row always supersedes the older shared key.
        if (!prefs.containsKey(park.key) && !await prefs.setString(park.key, park.value)) {
          throw StateError('Could not migrate recording refusals');
        }
        if (prefs.get(key) != raw) continue;
        await prefs.remove(key);
      } else if (raw != park.value) {
        await prefs.setString(key, park.value);
      }
      break;
    }
  }
}

// The worker must only receive the serialized row, never the preferences cache.
final class _ParkInput {
  const _ParkInput(this.raw);
  final String raw;

  ({String key, String value})? decode() {
    final digest = RegExp(r'^[0-9a-f]{64}$');
    try {
      final data = jsonDecode(raw);
      if (data is! Map || data['waits'] is! Map) return null;
      final owner = data['owner'];
      final hash =
          owner is String && owner.isNotEmpty ? sha256.convert(utf8.encode(owner)).toString() : data['ownerHash'];
      if (hash is! String || !digest.hasMatch(hash)) return null;
      final waits = <String, List<int>>{};
      final holds = <String, List<Object>>{};
      final disabled = data['accountDisabled'];
      final counts = data['counts'];
      final reasons = counts is Map ? counts['stops'] : null;
      final stops = <String, String>{};
      for (final entry in (data['waits'] as Map).entries) {
        final id = entry.key;
        final tuple = entry.value;
        if (id is! String || !digest.hasMatch(id) || tuple is! List || tuple.firstOrNull != -1) continue;
        if ((tuple.length != 2 && tuple.length != 3) || !tuple.every((value) => value is int)) continue;
        waits[id] = tuple.cast<int>();
        if (reasons is Map) {
          if (UploadStop.parse(reasons[id]) case final stop?) stops[id] = stop.code;
        }
        if (disabled is! Map) continue;
        if (disabled[id] case [String fingerprint, int nextMs] when digest.hasMatch(fingerprint)) {
          holds[id] = [fingerprint, nextMs];
        }
      }
      if (waits.isEmpty) return null;
      return (
        key: '$recordingWaitsKey.$hash',
        value: jsonEncode({
          'ownerHash': hash,
          'waits': waits,
          if (holds.isNotEmpty) 'accountDisabled': holds,
          if (stops.isNotEmpty) 'counts': {'stops': stops},
        }),
      );
    } on FormatException {
      return null;
    }
  }
}
