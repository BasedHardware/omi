import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/ui/components/omi_permission_row.dart';

class _FakeSource implements OnboardingPermissionsSource {
  _FakeSource(this.statuses, {this.failing = const {}, this.unreadable = const {}});

  final Map<OnboardingPermission, OmiPermissionStatus> statuses;
  final Set<OnboardingPermission> failing;
  final Set<OnboardingPermission> unreadable;
  final List<OnboardingPermission> requested = [];

  @override
  List<OnboardingPermission> get permissions => statuses.keys.toList();

  @override
  Future<OmiPermissionStatus> status(OnboardingPermission permission) async {
    if (unreadable.contains(permission)) throw Exception('status unavailable');
    return statuses[permission]!;
  }

  @override
  Future<void> request(OnboardingPermission permission) async {
    requested.add(permission);
    if (failing.contains(permission)) throw Exception('platform error');
    statuses[permission] = OmiPermissionStatus.granted;
  }
}

void main() {
  test('Continue asks for every permission still missing, in row order, then moves on', () async {
    final source = _FakeSource({
      OnboardingPermission.background: OmiPermissionStatus.askable,
      OnboardingPermission.location: OmiPermissionStatus.askable,
      OnboardingPermission.notifications: OmiPermissionStatus.askable,
    });

    await requestMissingOnboardingPermissions(source);
    expect(source.requested, [
      OnboardingPermission.background,
      OnboardingPermission.location,
      OnboardingPermission.notifications,
    ]);
  });

  test('Continue does not ask again for a permission already allowed', () async {
    final source = _FakeSource({
      OnboardingPermission.background: OmiPermissionStatus.granted,
      OnboardingPermission.location: OmiPermissionStatus.askable,
      OnboardingPermission.notifications: OmiPermissionStatus.granted,
    });

    await requestMissingOnboardingPermissions(source);
    expect(source.requested, [OnboardingPermission.location]);
  });

  test('Continue leaves blocked and service-off permissions to Settings', () async {
    final source = _FakeSource({
      OnboardingPermission.location: OmiPermissionStatus.serviceOff,
      OnboardingPermission.notifications: OmiPermissionStatus.blocked,
    });

    await requestMissingOnboardingPermissions(source);
    expect(source.requested, isEmpty);
  });

  test('a failed ask still asks the rest and moves on', () async {
    final source = _FakeSource(
      {
        OnboardingPermission.location: OmiPermissionStatus.askable,
        OnboardingPermission.notifications: OmiPermissionStatus.askable,
      },
      failing: {OnboardingPermission.location},
    );

    await requestMissingOnboardingPermissions(source);
    expect(source.requested, [OnboardingPermission.location, OnboardingPermission.notifications]);
  });

  test('Continue still asks when a permission status cannot be read', () async {
    final source = _FakeSource(
      {
        OnboardingPermission.location: OmiPermissionStatus.askable,
        OnboardingPermission.notifications: OmiPermissionStatus.askable,
      },
      unreadable: {OnboardingPermission.notifications},
    );

    await requestMissingOnboardingPermissions(source);
    expect(source.requested, [OnboardingPermission.location, OnboardingPermission.notifications]);
  });
}
