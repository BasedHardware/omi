import 'dart:async';
import 'dart:io';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:flutter_foreground_task/flutter_foreground_task.dart';
import 'package:geolocator/geolocator.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/pages/episodes/live_preview_setup_row.dart' show openLivePreviewSettings;
import 'package:omi/pages/onboarding/permissions/onboarding_permission_decision.dart'
    show requestNearbyDevicesPermission, requestPermissions;
import 'package:omi/services/chat_location_service.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/live_preview/live_preview_setup.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/ui/ui.dart';

class PermissionsPage extends StatefulWidget {
  const PermissionsPage({super.key});

  @override
  State<PermissionsPage> createState() => _PermissionsPageState();
}

class _PermissionsPageState extends State<PermissionsPage> with WidgetsBindingObserver {
  bool _isLoading = true;
  bool _notificationsGranted = false;
  bool _locationGranted = false;
  bool _chatLocationEnabled = true;
  bool _microphoneGranted = false;
  LivePreviewPermission _speechPermission = LivePreviewPermission.unknown;
  final _speechSetup = LivePreviewSetup.instance;
  bool _bluetoothGranted = false;
  bool _backgroundGranted = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _checkPermissions();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _checkPermissions();
    }
  }

  Future<void> _checkPermissions() async {
    await AccessorySetup.instance.isActive();
    final notifications = await Permission.notification.isGranted;
    final location = await Permission.location.isGranted;
    final microphone = await Permission.microphone.isGranted;
    final speech = Platform.isIOS ? await _speechSetup.permission() : LivePreviewPermission.unknown;
    bool bluetooth;
    if (Platform.isIOS) {
      bluetooth = await Permission.bluetooth.isGranted;
    } else {
      final scan = await Permission.bluetoothScan.isGranted;
      final connect = await Permission.bluetoothConnect.isGranted;
      bluetooth = scan && connect;
    }

    bool background = false;
    if (Platform.isAndroid) {
      background = await FlutterForegroundTask.isIgnoringBatteryOptimizations;
    }

    if (mounted) {
      setState(() {
        _speechPermission = speech;
        _notificationsGranted = notifications;
        _locationGranted = location;
        _chatLocationEnabled = ChatLocationService.instance.isEnabled;
        _microphoneGranted = microphone;
        _bluetoothGranted = bluetooth;
        _backgroundGranted = background;
        _isLoading = false;
      });
    }
  }

  Future<void> _handlePermissionTap(Permission permission, bool isGranted, String name) async {
    if (isGranted) {
      await openAppSettings();
    } else {
      final answer = await requestPermissions([permission]);
      if (answer.needsSettings) {
        await openAppSettings();
      }
      await _checkPermissions();
      PlatformManager.instance.analytics.permissionChanged(permission: name, granted: answer.granted);
    }
  }

  Future<void> _handleSpeechTap() async {
    if (_speechPermission == LivePreviewPermission.notDetermined) {
      await _speechSetup.request();
      await _checkPermissions();
      return;
    }
    unawaited(_speechSetup.prepareAsset());
    await openLivePreviewSettings(context, _speechSetup);
  }

  Future<void> _handleBluetoothTap() async {
    if (_bluetoothGranted) {
      await openAppSettings();
    } else {
      if (Platform.isIOS) {
        final status = await Permission.bluetooth.request();
        if (status.isPermanentlyDenied) {
          await openAppSettings();
        }
      } else if ((await requestNearbyDevicesPermission()).needsSettings) {
        await openAppSettings();
      }
      await _checkPermissions();
      PlatformManager.instance.analytics.permissionChanged(permission: 'bluetooth', granted: _bluetoothGranted);
    }
  }

  Future<void> _handleBackgroundTap() async {
    if (_backgroundGranted) {
      await openAppSettings();
    } else {
      await FlutterForegroundTask.requestIgnoreBatteryOptimization();
      await _checkPermissions();
      PlatformManager.instance.analytics.permissionChanged(permission: 'background', granted: _backgroundGranted);
    }
  }

  Future<void> _handleLocationTap() async {
    if (_locationGranted) {
      await openAppSettings();
    } else {
      if (await Permission.location.serviceStatus.isDisabled) {
        await Geolocator.openLocationSettings();
        await _checkPermissions();
        PlatformManager.instance.analytics.permissionChanged(permission: 'location', granted: _locationGranted);
        return;
      }
      final answer = await requestPermissions(const [Permission.locationWhenInUse]);
      if (answer.granted && Platform.isIOS) {
        // iOS-only: chain Always so background location updates work.
        await Permission.locationAlways.request();
      } else if (answer.needsSettings) {
        await openAppSettings();
      }
      await _checkPermissions();
      if (_locationGranted) {
        unawaited(ChatLocationService.instance.refreshIfNeeded(force: true));
      }
      PlatformManager.instance.analytics.permissionChanged(permission: 'location', granted: _locationGranted);
    }
  }

  Future<void> _setChatLocationEnabled(bool enabled) async {
    setState(() => _chatLocationEnabled = enabled);
    await ChatLocationService.instance.setEnabled(enabled);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(context.l10n.permissions)),
      body: _isLoading
          ? const OmiLoadingState()
          : ListView(
              padding: const EdgeInsets.all(OmiSpacing.md),
              children: [
                OmiSettingsGroup(
                  footer: context.l10n.permissionsPageDescription,
                  children: [
                    _buildPermissionRow(
                      icon: FontAwesomeIcons.solidBell,
                      title: context.l10n.notifications,
                      isGranted: _notificationsGranted,
                      onTap: () =>
                          _handlePermissionTap(Permission.notification, _notificationsGranted, 'notifications'),
                    ),
                    _buildPermissionRow(
                      icon: FontAwesomeIcons.locationArrow,
                      title: context.l10n.location,
                      isGranted: _locationGranted,
                      onTap: _handleLocationTap,
                    ),
                    // iOS 18+ (AccessorySetupKit): no Bluetooth permission exists; iOS lists the
                    // app's devices under Settings → the app → Accessories instead.
                    if (AccessorySetup.instance.isActiveSync != true)
                      _buildPermissionRow(
                        icon: FontAwesomeIcons.bluetooth,
                        title: context.l10n.bluetooth,
                        isGranted: _bluetoothGranted,
                        onTap: _handleBluetoothTap,
                      ),
                    _buildPermissionRow(
                      icon: FontAwesomeIcons.microphone,
                      title: context.l10n.microphone,
                      isGranted: _microphoneGranted,
                      onTap: () => _handlePermissionTap(Permission.microphone, _microphoneGranted, 'microphone'),
                    ),
                    if (Platform.isIOS)
                      _buildPermissionRow(
                        icon: FontAwesomeIcons.solidClosedCaptioning,
                        title: context.l10n.speechRecognition,
                        isGranted: _speechPermission == LivePreviewPermission.authorized,
                        onTap: _handleSpeechTap,
                      ),
                    if (Platform.isAndroid)
                      _buildPermissionRow(
                        icon: FontAwesomeIcons.batteryFull,
                        title: context.l10n.backgroundActivity,
                        isGranted: _backgroundGranted,
                        onTap: _handleBackgroundTap,
                      ),
                  ],
                ),
                if (_locationGranted) ...[
                  const SizedBox(height: OmiSpacing.lg),
                  OmiSettingsGroup(
                    children: [
                      OmiSettingsRow.toggle(
                        key: const ValueKey('permissions_use_location_in_chat'),
                        title: context.l10n.useLocationInChat,
                        subtitle: context.l10n.useLocationInChatDesc,
                        value: _chatLocationEnabled,
                        onChanged: _setChatLocationEnabled,
                      ),
                    ],
                  ),
                ],
              ],
            ),
    );
  }

  Widget _buildPermissionRow({
    required FaIconData icon,
    required String title,
    required bool isGranted,
    required VoidCallback onTap,
  }) {
    return OmiSettingsRow(
      leading: FaIcon(icon),
      title: title,
      onTap: onTap,
      showChevron: true,
      // "Enable" is the call to action, so it reads brighter than the settled "Enabled".
      trailing: Text(
        isGranted ? context.l10n.permissionEnabled : context.l10n.permissionEnable,
        style: OmiType.subhead.copyWith(color: isGranted ? OmiColors.textSecondary : OmiColors.textPrimary),
      ),
    );
  }
}
