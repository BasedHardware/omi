// Keeps users/{uid}.time_zone on the phone's system zone. Recaps are scheduled
// and windowed in that zone, and push registration alone left it stale for
// weeks (it runs only on a cold start with notification permission).
import 'dart:async';

import 'package:flutter_timezone/flutter_timezone.dart';

import 'package:omi/backend/http/api/notifications.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/platform/platform_service.dart';

const lastSyncedTimeZoneKey = 'lastSyncedTimeZone';

class TimeZoneSync {
  TimeZoneSync({
    Future<String?> Function()? readZone,
    Future<bool> Function(String zone)? send,
    String Function()? readUid,
    bool Function()? isPhone,
  })  : _readZone = readZone ?? _deviceZone,
        _isPhone = isPhone ?? (() => PlatformService.isMobile),
        _send = send ?? ((zone) => syncUserTimeZoneServer(timeZone: zone)),
        _readUid = readUid ?? (() => SharedPreferencesUtil().uid);

  static final instance = TimeZoneSync();

  final Future<String?> Function() _readZone;
  final Future<bool> Function(String zone) _send;
  final String Function() _readUid;
  final bool Function() _isPhone;
  Future<void>? _inFlight;

  static Future<String?> _deviceZone() async {
    try {
      return (await FlutterTimezone.getLocalTimezone()).identifier;
    } catch (_) {
      return null;
    }
  }

  /// Sends the device zone when it differs from the last one this account synced.
  Future<void> syncIfChanged() => _inFlight ??= _sync().whenComplete(() => _inFlight = null);

  Future<void> _sync() async {
    // The phone travels with the person; a desk Mac in another zone must not move the recap.
    if (!_isPhone()) return;
    final uid = _readUid();
    if (uid.isEmpty) return;
    final zone = await _readZone();
    if (zone == null || zone.isEmpty) return;
    final marker = '$uid|$zone';
    final prefs = SharedPreferencesUtil();
    if (prefs.getString(lastSyncedTimeZoneKey) == marker) return;
    if (await _send(zone)) await prefs.saveString(lastSyncedTimeZoneKey, marker);
  }
}
