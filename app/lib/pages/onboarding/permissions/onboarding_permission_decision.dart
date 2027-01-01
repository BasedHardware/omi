import 'package:flutter/foundation.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/utils/analytics/registry/events.g.dart';

/// One emission per permission per distinct decision (granted / permanently denied).
class OnboardingPermissionDecisionLog {
  final Set<String> _seen = {};

  bool claim({
    required OnboardingPermissionResultPermission permission,
    required bool granted,
    required bool permanentlyDenied,
    bool servicesDisabled = false,
  }) {
    return _seen.add('${permission.wireName}|$granted|$permanentlyDenied|$servicesDisabled');
  }
}

bool permissionStatusIsPermanentDenial(PermissionStatus status) =>
    status == PermissionStatus.permanentlyDenied || status == PermissionStatus.restricted;

/// Android, read right after a request: whether only this app's Settings page can still grant it.
/// Android shows its dialog again only while it would show a rationale, so a denial without one is
/// for good, even when permission_handler reports plain denied (it says permanently denied only after
/// it saw the earlier denial itself).
bool androidDenialNeedsSettings(PermissionStatus status, {required bool showsRationale}) =>
    !status.isGranted && (permissionStatusIsPermanentDenial(status) || !showsRationale);

/// Android 12+: asks for both Nearby devices permissions in one request, so Android shows one dialog
/// (two in a row counted one "Don't allow" twice and locked it on the first visit).
Future<({bool granted, bool needsSettings})> requestNearbyDevicesPermission() =>
    requestPermissions(const [Permission.bluetoothScan, Permission.bluetoothConnect]);

/// Asks for [permissions] in one request. [needsSettings]: the system will not show its dialog again
/// for one of them, so only this app's Settings page can grant it.
Future<({bool granted, bool needsSettings})> requestPermissions(List<Permission> permissions) async {
  final statuses = await permissions.request();
  var granted = true;
  var needsSettings = false;
  for (final permission in permissions) {
    final status = statuses[permission] ?? PermissionStatus.denied;
    if (status.isGranted) continue;
    granted = false;
    final rationale = defaultTargetPlatform != TargetPlatform.android || await permission.shouldShowRequestRationale;
    needsSettings = needsSettings || androidDenialNeedsSettings(status, showsRationale: rationale);
  }
  return (granted: granted, needsSettings: needsSettings);
}

OnboardingPermissionResultPermission? onboardingPermissionWireName(String name) {
  return switch (name) {
    'notifications' => OnboardingPermissionResultPermission.notifications,
    'location' => OnboardingPermissionResultPermission.location,
    'background' || 'background_activity' => OnboardingPermissionResultPermission.backgroundActivity,
    _ => null,
  };
}
