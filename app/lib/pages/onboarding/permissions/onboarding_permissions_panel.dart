import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';

import 'package:flutter_foreground_task/flutter_foreground_task.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/ui/components/omi_permission_row.dart';

/// The permissions the first-run flow and the returning-user interstitial ask for.
///
/// "Always" location is deliberately not here: it is asked by the feature that needs it
/// (Settings → Permissions), never during first run (docs/ux-contract.md §15).
///
/// [bluetooth] is asked as the app opens; the first-run step shows it again only when it was not
/// allowed. The returning-user interstitial does not list it.
enum OnboardingPermission { bluetooth, background, location, notifications }

/// Reads and requests [OnboardingPermission]s. The default reads the platform directly and requests
/// through [OnboardingProvider] (which keeps its telemetry and flags); tests pass a fake.
abstract class OnboardingPermissionsSource {
  List<OnboardingPermission> get permissions;
  Future<OmiPermissionStatus> status(OnboardingPermission permission);
  Future<void> request(OnboardingPermission permission);
}

class PlatformOnboardingPermissionsSource implements OnboardingPermissionsSource {
  PlatformOnboardingPermissionsSource(this.provider);

  final OnboardingProvider provider;

  @override
  List<OnboardingPermission> get permissions => [
        if (Platform.isAndroid) OnboardingPermission.background,
        OnboardingPermission.location,
        OnboardingPermission.notifications,
      ];

  @override
  Future<OmiPermissionStatus> status(OnboardingPermission permission) async {
    switch (permission) {
      case OnboardingPermission.bluetooth:
        if (Platform.isIOS) {
          // iOS 18+ (AccessorySetupKit): no Bluetooth permission exists; the accessory sheet
          // authorizes each device when it is paired.
          if (await AccessorySetup.instance.isActive()) return OmiPermissionStatus.granted;
          return OmiPermissionStatus.fromStatus(await Permission.bluetooth.status);
        }
        final scan = OmiPermissionStatus.fromStatus(await Permission.bluetoothScan.status);
        final connect = OmiPermissionStatus.fromStatus(await Permission.bluetoothConnect.status);
        if (scan == OmiPermissionStatus.granted && connect == OmiPermissionStatus.granted) {
          return OmiPermissionStatus.granted;
        }
        return scan == OmiPermissionStatus.blocked || connect == OmiPermissionStatus.blocked
            ? OmiPermissionStatus.blocked
            : OmiPermissionStatus.askable;
      case OnboardingPermission.background:
        final granted = await FlutterForegroundTask.isIgnoringBatteryOptimizations;
        return granted ? OmiPermissionStatus.granted : OmiPermissionStatus.askable;
      case OnboardingPermission.location:
        if (await Permission.location.serviceStatus.isDisabled) return OmiPermissionStatus.serviceOff;
        return OmiPermissionStatus.fromStatus(await Permission.locationWhenInUse.status);
      case OnboardingPermission.notifications:
        return OmiPermissionStatus.fromStatus(await Permission.notification.status);
    }
  }

  @override
  Future<void> request(OnboardingPermission permission) async {
    switch (permission) {
      case OnboardingPermission.bluetooth:
        await provider.askForBluetoothPermissions();
      case OnboardingPermission.background:
        await provider.askForBackgroundPermissions();
      case OnboardingPermission.location:
        await provider.askForLocationPermissions();
      case OnboardingPermission.notifications:
        await provider.askForNotificationPermissions();
    }
  }
}

/// [source], or the platform source over the ambient [OnboardingProvider].
OnboardingPermissionsSource resolveOnboardingPermissionsSource(
  BuildContext context,
  OnboardingPermissionsSource? source,
) =>
    source ?? PlatformOnboardingPermissionsSource(context.read<OnboardingProvider>());
