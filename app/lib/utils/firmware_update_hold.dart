// A CV1 that reconnects on its known previous firmware after a forward
// install gets one attempt per app installation. Firmware revision alone
// cannot identify the bootloader. Legacy records lack the before/after
// observations, so they continue to suppress only the recorded release.
import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/utils/firmware_install_verification.dart';

class FirmwareUpdateHold {
  FirmwareUpdateHold(this._prefs);

  static const String storageKey = 'firmwareUpdateHoldsV1';

  // Keep device locks independent of the bounded release cache and its cleanup.
  static String _lockKey(String deviceId) => 'ota_locked:$deviceId';

  /// Bound on release-specific holds only.
  static const int maxEntries = 16;

  final SharedPreferences _prefs;

  static Future<FirmwareUpdateHold> load() async => FirmwareUpdateHold(await SharedPreferences.getInstance());

  Map<String, String> _read() {
    final raw = _prefs.getString(storageKey);
    if (raw == null || raw.isEmpty) return {};
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return {};
      return {
        for (final entry in decoded.entries)
          if (entry.key is String && entry.value is String) entry.key as String: entry.value as String,
      };
    } on FormatException {
      return {};
    }
  }

  static String _normalize(String version) {
    final trimmed = version.trim();
    return trimmed.startsWith('v') ? trimmed.substring(1) : trimmed;
  }

  /// The held release for [deviceId], if any.
  String? heldVersion(String deviceId) => deviceId.isEmpty ? null : _read()[deviceId];

  /// Shared by the home prompt and the firmware page.
  static Future<bool> heldFor(BtDevice device, String version) async =>
      (await load()).isHeld(deviceId: device.id, version: version);

  /// A verified rejection suppresses every offer for this pendant.
  bool isHeld({required String deviceId, required String version}) {
    if (deviceId.trim().isEmpty || _normalize(version).isEmpty) return false;
    if (_prefs.getBool(_lockKey(deviceId)) == true) return true;
    return heldVersion(deviceId) == _normalize(version);
  }

  /// Called only for a CV1 forward update with a fresh notInstalled result.
  Future<void> recordRejection({
    required String deviceId,
    required String version,
    required String fromVersion,
    required String? observedVersion,
  }) async {
    if (deviceId.trim().isEmpty || !isKnownFirmwareVersion(_normalize(version))) return;
    if (isKnownFirmwareVersion(fromVersion) && observedVersion?.trim() == fromVersion.trim()) {
      await _prefs.setBool(_lockKey(deviceId), true);
      return;
    }
    await hold(deviceId: deviceId, version: version);
  }

  /// Without a verified unchanged revision, withhold this release only.
  Future<void> hold({required String deviceId, required String version}) async {
    final normalized = _normalize(version);
    if (deviceId.isEmpty || normalized.isEmpty) return;
    final holds = _read()..remove(deviceId);
    holds[deviceId] = normalized;
    while (holds.length > maxEntries) {
      holds.remove(holds.keys.first);
    }
    await _prefs.setString(storageKey, jsonEncode(holds));
  }

  /// A successful install (including rollback) clears only a release-specific hold.
  Future<void> clear(String deviceId) async {
    final holds = _read();
    if (holds.remove(deviceId) == null) return;
    await _prefs.setString(storageKey, jsonEncode(holds));
  }
}
