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

OnboardingPermissionResultPermission? onboardingPermissionWireName(String name) {
  return switch (name) {
    'notifications' => OnboardingPermissionResultPermission.notifications,
    'location' => OnboardingPermissionResultPermission.location,
    'background' || 'background_activity' => OnboardingPermissionResultPermission.backgroundActivity,
    _ => null,
  };
}
