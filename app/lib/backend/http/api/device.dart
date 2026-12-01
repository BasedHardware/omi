import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/schema/gen/device_speech_wire.g.dart' as wire;
import 'package:omi/env/env.dart';
import 'package:omi/utils/bootloader_fingerprint.dart';
import 'package:omi/utils/device.dart';

/// `peripheral_id` for a CV1 offer: the SHA-256 of the Bluetooth identifier the app connects to
/// (Android: the identity address; iOS: the CoreBluetooth identifier), lowercased. Firmware without a
/// DIS serial (3.0.21) can be named in a release's unit allowlist this way; never the raw identifier.
String? firmwarePeripheralId(String? bleId) {
  final id = bleId?.trim().toLowerCase();
  if (id == null || id.isEmpty) return null;
  return sha256.convert(utf8.encode(id)).toString();
}

/// `device_id` for a firmware offer: the SHA-256 of the DIS serial. Never the raw serial.
String? _serialDeviceId(String? serialNumber) =>
    serialNumber == null || serialNumber.trim().isEmpty ? null : sha256.convert(utf8.encode(serialNumber)).toString();

Uri latestFirmwareVersionUri({
  required String deviceModelNumber,
  required String firmwareRevision,
  required String hardwareRevision,
  required String manufacturerName,
  String? serialNumber,
  String? deviceId,
  String? bootloaderSha256,
}) {
  final peripheralId = isCv1FirmwareModel(deviceModelNumber) ? firmwarePeripheralId(deviceId) : null;
  return Uri.parse('${Env.apiBaseUrl}v2/firmware/latest').replace(queryParameters: {
    'device_model': deviceModelNumber,
    // Measured installed-loader digest from the pendant itself; omitted when unknown.
    if (isBootloaderSha256(bootloaderSha256)) 'bootloader_sha256': bootloaderSha256!,
    'firmware_revision': firmwareRevision,
    'hardware_revision': hardwareRevision,
    'manufacturer_name': manufacturerName,
    // DIS provides the normalized serial. Never put the raw value in request logs.
    if (_serialDeviceId(serialNumber) case final deviceId?) 'device_id': deviceId,
    if (peripheralId != null) 'peripheral_id': peripheralId,
  });
}

/// The newest firmware for this device, or null when the request failed (offline, a server error): a failed
/// check is never "up to date" (ux-contract §17.2). With [noNewerAsUpToDate] (the CV1 firmware page only),
/// the server's "nothing newer" answer is [DeviceUtils.firmwareNoNewer] instead of null.
Future<Map?> getLatestFirmwareVersion({
  required String deviceModelNumber,
  required String firmwareRevision,
  required String hardwareRevision,
  required String manufacturerName,
  String? serialNumber,
  String? deviceId,
  String? bootloaderSha256,
  bool noNewerAsUpToDate = false,
}) async {
  var res = await makeApiCall(
    url: latestFirmwareVersionUri(
      deviceModelNumber: deviceModelNumber,
      firmwareRevision: firmwareRevision,
      hardwareRevision: hardwareRevision,
      manufacturerName: manufacturerName,
      serialNumber: serialNumber,
      deviceId: deviceId,
      bootloaderSha256: bootloaderSha256,
    ).toString(),
    headers: {},
    body: '',
    method: 'GET',
  );

  return latestFirmwareAnswer(res, noNewerAsUpToDate: noNewerAsUpToDate);
}

/// The 404 detail every released backend sends when it offers the device no newer release
/// (contracts/client-compat). Other 404s (unknown device, no releases) are failed checks.
const _noNewerFirmwareDetail = 'No suitable firmware update found for your device version.';

/// Model numbers the backend resolves to the CV1 pendant (backend/routers/firmware.py).
bool isCv1FirmwareModel(String deviceModelNumber) => const {'Omi CV 1', 'nrf5340'}.contains(deviceModelNumber);

/// Reads a `/v2/firmware/latest` response: the release, [DeviceUtils.firmwareNoNewer] (only with
/// [noNewerAsUpToDate]), or null. The connection check and OpenGlass OTA read every non-200 as null.
Map? latestFirmwareAnswer(http.Response? res, {bool noNewerAsUpToDate = false}) {
  if (res == null) return null;
  if (noNewerAsUpToDate && res.statusCode == 404 && _errorDetail(res.body) == _noNewerFirmwareDetail) {
    return DeviceUtils.firmwareNoNewer;
  }
  if (res.statusCode != 200) return null;

  return wire.GeneratedFirmwareVersionResponse.fromJson(jsonDecode(res.body) as Map<String, dynamic>).toJson();
}

String? _errorDetail(String body) {
  try {
    final json = jsonDecode(body);
    final detail = json is Map ? json['detail'] : null;
    return detail is String ? detail : null;
  } on FormatException {
    return null;
  }
}

/// A secure-link stable release is offered outside its pilot only to a unit that sends its serial hash.
Uri stableFirmwareVersionUri({required String deviceModelNumber, String? bootloaderSha256, String? serialNumber}) {
  return Uri.parse('${Env.apiBaseUrl}v2/firmware/stable').replace(queryParameters: {
    'device_model': deviceModelNumber,
    if (isBootloaderSha256(bootloaderSha256)) 'bootloader_sha256': bootloaderSha256!,
    if (_serialDeviceId(serialNumber) case final deviceId?) 'device_id': deviceId,
  });
}

/// The stable firmware for this model, or null when the request failed.
Future<Map?> getStableFirmwareVersion(
    {required String deviceModelNumber, String? bootloaderSha256, String? serialNumber}) async {
  var res = await makeApiCall(
    url: stableFirmwareVersionUri(
            deviceModelNumber: deviceModelNumber, bootloaderSha256: bootloaderSha256, serialNumber: serialNumber)
        .toString(),
    headers: {},
    body: '',
    method: 'GET',
  );

  if (res == null || res.statusCode != 200) {
    return null;
  }

  return wire.GeneratedFirmwareVersionResponse.fromJson(jsonDecode(res.body) as Map<String, dynamic>).toJson();
}
