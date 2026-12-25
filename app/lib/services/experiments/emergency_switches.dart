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
      final switches = (jsonDecode(response.body) as Map<String, dynamic>)['switches'] as Map<String, dynamic>;
      _answers = Map.unmodifiable({
        for (final MapEntry(:key, :value) in switches.entries)
          if (value is bool) key: value,
      });
      _readAt = DateTime.now();
      return true;
    } catch (_) {
      return false;
    } finally {
      client?.close();
    }
  }

  @visibleForTesting
  static void resetForTesting() {
    _answers = const {};
    _readAt = null;
    _inFlight = null;
    newClient = http.Client.new;
  }
}
