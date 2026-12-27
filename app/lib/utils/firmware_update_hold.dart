// Remembers, per pendant, a firmware release that uploaded but did not install.
//
// Some original CV1 pendants run a stock bootloader that rejects new application
// images: the upload completes, the pendant restarts and comes back on its old
// version with its data intact. Offering the same release again would repeat a
// slow upload that cannot succeed, so the app holds that release for that
// pendant and presents it as the newest firmware the device supports.
//
// The hold only suppresses repeat offers. It is not a safety boundary: losing it
// (reinstall, another phone) costs one more harmless attempt.
//
// Firmware 3.0.21 is the last version those stock pendants run, and an update over
// Bluetooth cannot replace the bootloader. A pendant still on it after one rejection
// will reject every later release too, so no release is offered to it again. On any
// other firmware only the held release is withheld and a newer one is offered.
import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';

class FirmwareUpdateHold {
  FirmwareUpdateHold(this._prefs);

  static const String storageKey = 'firmwareUpdateHoldsV1';

  /// Bound on remembered pendants; the oldest entries are dropped first.
  static const int maxEntries = 16;

  static const String _stockBootloaderFirmware = '3.0.21';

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

  /// Whether [version] is withheld from [device]; see [isHeld].
  static Future<bool> heldFor(BtDevice device, String version) async =>
      (await load()).isHeld(deviceId: device.id, version: version, currentFirmware: device.firmwareRevision);

  /// Whether [version] names a release that [device] has not refused. Synchronous, for widget builds.
  static bool mayOffer(BtDevice? device, String version) {
    if (version.isEmpty) return false;
    final prefs = SharedPreferencesUtil.rawPreferences;
    return device == null ||
        prefs == null ||
        !FirmwareUpdateHold(prefs)
            .isHeld(deviceId: device.id, version: version, currentFirmware: device.firmwareRevision);
  }

  /// True when [version] already failed to install on [deviceId], or when the pendant rejected any
  /// release and still runs the stock firmware ([currentFirmware]).
  bool isHeld({required String deviceId, required String version, required String currentFirmware}) {
    final held = heldVersion(deviceId);
    if (held == null || version.trim().isEmpty) return false;
    return held == _normalize(version) || _normalize(currentFirmware) == _stockBootloaderFirmware;
  }

  /// Records that [version] uploaded to [deviceId] but the pendant kept its old firmware.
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

  /// Forgets the hold for [deviceId], for example after a successful install.
  Future<void> clear(String deviceId) async {
    final holds = _read();
    if (holds.remove(deviceId) == null) return;
    await _prefs.setString(storageKey, jsonEncode(holds));
  }
}
