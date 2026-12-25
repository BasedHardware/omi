import 'dart:io';

import 'package:omi/utils/platform/platform_manager.dart';

/// Stable device-type labels returned by [ClientDeviceService.deviceProvenanceType].
///
/// The UI layer resolves these to localized strings via `context.l10n`.
enum DeviceProvenanceType { thisDevice, thisIphone, thisPhone, mac, iphone, android, other }

/// Shared stable per-installation device identity for provenance (not notifications-only).
class ClientDeviceService {
  ClientDeviceService._();
  static final ClientDeviceService instance = ClientDeviceService._();

  String get deviceIdHash => PlatformManager.instance.deviceIdHash;

  String get platform => Platform.operatingSystem;

  /// Contract: `{platform}_{hash}` — same shape as backend FCM `device_key`.
  String get clientDeviceId {
    final hash = deviceIdHash;
    if (hash.isEmpty) return '';
    return '${platform}_$hash';
  }

  /// Returns a semantic [DeviceProvenanceType] for the capture device, or null if
  /// [primaryCaptureDevice] is absent. The UI layer resolves the enum to a localized
  /// label — the service never hardcodes user-facing strings.
  DeviceProvenanceType? deviceProvenanceType({String? primaryCaptureDevice}) {
    if (primaryCaptureDevice == null || primaryCaptureDevice.isEmpty) {
      return null;
    }
    if (primaryCaptureDevice == clientDeviceId) {
      if (Platform.isIOS) return DeviceProvenanceType.thisIphone;
      if (Platform.isAndroid) return DeviceProvenanceType.thisPhone;
      return DeviceProvenanceType.thisDevice;
    }
    final platformPrefix = primaryCaptureDevice.split('_').first;
    switch (platformPrefix) {
      case 'macos':
        return DeviceProvenanceType.mac;
      case 'ios':
        return DeviceProvenanceType.iphone;
      case 'android':
        return DeviceProvenanceType.android;
      default:
        return DeviceProvenanceType.other;
    }
  }

  bool memoryMatchesThisDevice({String? primaryCaptureDevice, List<String> captureDeviceIds = const []}) {
    final localId = clientDeviceId;
    if (localId.isEmpty) return false;
    if (primaryCaptureDevice == localId) return true;
    return captureDeviceIds.contains(localId);
  }
}
