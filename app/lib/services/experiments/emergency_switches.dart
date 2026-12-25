// The emergency on/off switches, for a phone whose person turned usage analytics off.
//
// With analytics on, every switch arrives with the account's flag snapshot. With analytics off none
// arrives, so a feature Omi had to stop would keep running there. This asks Omi's server for the
// switches that are the same for everyone, and nothing else. The request names the phone's system
// (`ios` or `android`) and carries no account, phone id, app version or body. Answers stay in memory.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import 'package:omi/env/env.dart';

abstract final class EmergencySwitches {
  static const refreshInterval = Duration(minutes: 10);
  static const _timeout = Duration(seconds: 5);

  /// The same list as the server's, so no server answer can turn on anything else.
  @visibleForTesting
  static const keys = {
    'listen_foreground_legacy',
    'mobile-battery-display-guard-off',
    'mobile-cv1-wal-repair-off',
    'mobile-free-tier-on-device-stt-disabled',
    'mobile-held-replay-backoff-disabled',
    'mobile-legacy-pause-ring-drop-off',
    'mobile-local-preview-disabled',
    'mobile-on-device-queue-isolation-disabled',
    'mobile-on-device-runner-disabled',
    'mobile-parked-recording-recheck-off',
    'mobile-phone-first-disabled',
    'mobile-phone-mic-disabled',
    'mobile-ring-legacy-backoff-off',
    'mobile-ring-legacy-dedup-off',
    'mobile-ring-legacy-resync-off',
    'mobile-ring-legacy-windows-off',
    'mobile-ring-raw-record-off',
    'mobile-speaker-whole-voice-default-off',
    'mobile-speech-analyzer-disabled',
    'mobile-wal-delta-index-off',
    'mobile-wal-source-positions-off',
    'mobile-wal-temporary-503-retry-off',
    'pendant_stop_question_off',
    'task_presence_identity_key',
    'wal_sqlite_store_off',
    'wal_worker_mutations_off',
  };

  static Map<String, bool> _answers = const {};
  static DateTime? _readAt;
  static Future<bool>? _inFlight;

  /// Sends the whole request. Tests replace it to see exactly what leaves the phone.
  @visibleForTesting
  static http.Client Function() newClient = http.Client.new;

  /// True or false as Omi set it for everyone; null while unknown, or for a key that is no emergency switch.
  static bool? answer(String key) => _answers[key];

  /// Reads the switches at most once per [refreshInterval]. A failed read keeps the last answers.
  static Future<bool> refresh() {
    final read = _readAt;
    if (read != null && DateTime.now().difference(read) < refreshInterval) return Future.value(true);
    return _inFlight ??= _read().whenComplete(() => _inFlight = null);
  }

  static Future<bool> _read() async {
    http.Client? client;
    try {
      client = newClient();
      final system = Platform.isIOS ? 'ios' : 'android';
      final response =
          await client.get(Uri.parse('${Env.apiBaseUrl}v1/flags/emergency?platform=$system')).timeout(_timeout);
      if (response.statusCode != 200) return false;
      final body = jsonDecode(response.body) as Map<String, dynamic>;
      // Without a version the server could not read its own switches: its empty list lifts no stop.
      if (body['version'] is! int) return false;
      final switches = body['switches'] as Map<String, dynamic>;
      _answers = Map.unmodifiable({
        for (final MapEntry(:key, :value) in switches.entries)
          if (keys.contains(key) && value is bool) key: value,
      });
      _readAt = DateTime.now();
      return true;
    } catch (_) {
      return false;
    } finally {
      client?.close();
    }
  }

  /// As if [refreshInterval] had passed; the answers stay.
  @visibleForTesting
  static void nextReadDueForTesting() => _readAt = null;

  @visibleForTesting
  static void resetForTesting() {
    _answers = const {};
    _readAt = null;
    _inFlight = null;
    newClient = http.Client.new;
  }
}
