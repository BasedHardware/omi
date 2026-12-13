// Binds firmware evidence to the existing Omi transport and its connection epoch.
// Never connects, scans, or reuses evidence from a replaced/reconnected peer.
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/utils/bootloader_fingerprint.dart';
import 'package:omi/utils/device.dart';

({DeviceConnection connection, bool Function() isCurrent})? _captureFirmwareLink(
    DeviceConnection? Function(String) connectionFor, String deviceId) {
  final connection = connectionFor(deviceId);
  if (connection == null ||
      connection.status != DeviceConnectionState.connected ||
      connection.device.id != deviceId ||
      connection.transport.deviceId != deviceId) {
    return null;
  }
  final epoch = connection.connectionEpoch;
  final transport = connection.transport;
  return (
    connection: connection,
    isCurrent: () =>
        identical(connectionFor(deviceId), connection) &&
        identical(connection.transport, transport) &&
        connection.status == DeviceConnectionState.connected &&
        connection.connectionEpoch == epoch &&
        connection.device.id == deviceId &&
        transport.deviceId == deviceId,
  );
}

/// Does not connect or scan. Only the existing live peer may supply evidence.
FirmwareDeviceSession? captureFirmwareDeviceSession(DeviceService service, String deviceId) {
  final link = _captureFirmwareLink(service.connectionFor, deviceId);
  if (link == null) return null;
  final connection = link.connection;
  return FirmwareDeviceSession(
    deviceId: deviceId,
    isCurrent: link.isCurrent,
    readFingerprint: () async {
      if (connection is! OmiDeviceConnection) return null;
      return connection.transport
          .readCharacteristic('19b10040-e8f2-537e-4f6c-d104768a1214', '19b10043-e8f2-537e-4f6c-d104768a1214');
    },
  );
}

final _omiFirmwareVersionCore = RegExp(r'^\d+\.\d+\.\d+(?:[-+]|$)');

String? normalizeOmiFirmwareRevision(String? raw) {
  final value = raw?.trim().replaceFirst(RegExp(r'\u0000+$'), '').trim();
  if (value == null || !_omiFirmwareVersionCore.hasMatch(value)) return null;
  return DeviceUtils.isValidFirmwareVersion(value) ? value : null;
}

/// Reports a DIS firmware revision from an already connected Omi BLE device.
Future<String?> readConnectedFirmwareRevision(String deviceId, DeviceConnection? Function(String) connectionFor) async {
  try {
    final link = _captureFirmwareLink(connectionFor, deviceId);
    final connection = link?.connection;
    if (link == null ||
        connection is! OmiDeviceConnection ||
        connection.device.type != DeviceType.omi ||
        connection.device.locator?.kind != TransportKind.bluetooth) {
      return null;
    }
    final bytes = await connection.transport
        .readCharacteristic(deviceInformationServiceUuid, firmwareRevisionCharacteristicUuid)
        .timeout(const Duration(seconds: 3));
    if (!link.isCurrent()) return null;
    return normalizeOmiFirmwareRevision(String.fromCharCodes(bytes));
  } catch (_) {
    return null;
  }
}

/// The installed-bootloader digest the connected pendant reports, or null when unknown (older
/// firmware, no live connection, or a failed read). Never inferred from the firmware version.
Future<String?> readConnectedBootloaderSha256(String deviceId) async {
  try {
    final session = captureFirmwareDeviceSession(ServiceManager.instance().device, deviceId);
    return await session?.readBootloaderSha256();
  } catch (_) {
    return null;
  }
}
