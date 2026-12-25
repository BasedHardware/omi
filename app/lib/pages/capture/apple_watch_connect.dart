// Connecting an Apple Watch. It pairs through the Watch app, not Bluetooth, so neither Apple's accessory
// picker nor a Bluetooth scan finds it: the scan list (iOS 17 and older) and the Connect page's own row
// (iOS 18+) both start it here.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/pages/onboarding/apple_watch_permission_page.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/connectors/apple_watch_connection.dart';
import 'package:omi/services/devices/discovery/apple_watch_discoverer.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/widgets/apple_watch_setup_bottom_sheet.dart';

/// Connects the paired Watch [device]: asks for the Omi app to be installed or opened on it, then for
/// the microphone, and calls [onConnected] once it is the app's device and records.
Future<void> connectAppleWatch(
  BuildContext context, {
  required BtDevice device,
  required VoidCallback onConnected,
}) async {
  final provider = context.read<OnboardingProvider>();
  try {
    if (!await WatchRecorderHostAPI().isWatchReachable()) {
      if (!context.mounted) return;
      await AppleWatchSetupBottomSheet.show(
        context,
        sheet: AppleWatchSetupBottomSheet(
          deviceId: device.id,
          onConnected: () {
            if (context.mounted) unawaited(connectAppleWatch(context, device: device, onConnected: onConnected));
          },
        ),
      );
      return;
    }

    final service = ServiceManager.instance().device;
    // On iOS 18+ no scan has listed the Watch, and the service connects only devices it knows.
    service.addAuthorizedDevice(device);
    await service.ensureConnection(device.id, force: true);
    final connection = await service.ensureConnection(device.id);
    if (connection is! AppleWatchDeviceConnection) {
      Logger.debug('Apple Watch did not connect');
      if (context.mounted) OmiFeedback.info(context, context.l10n.appleWatchNotReachable);
      return;
    }

    Future<void> finish() async {
      await _saveConnectedWatch(device, provider);
      if (context.mounted) onConnected();
    }

    if (await connection.checkPermissionAndStartRecording()) {
      await finish();
      return;
    }
    if (!context.mounted) return;
    await Navigator.of(context).push(
      omiPageRoute(
        builder: (_) => AppleWatchPermissionPage(connection: connection, onPermissionGranted: finish),
      ),
    );
  } catch (e) {
    Logger.debug('Error connecting Apple Watch: $e');
    if (context.mounted) OmiFeedback.error(context, context.l10n.errorConnectingAppleWatch(readableError(e)));
  }
}

Future<void> _saveConnectedWatch(BtDevice device, OnboardingProvider provider) async {
  provider.deviceId = device.id;
  provider.deviceName = device.name;
  provider.isConnected = true;
  provider.isClicked = false;
  provider.connectingToDeviceId = null;
  // Saved first, as a tapped pendant is: scanAndConnectToDevice connects the saved device, which would
  // otherwise still be the Omi used before.
  await SharedPreferencesUtil().btDeviceSet(device);
  await provider.deviceProvider?.scanAndConnectToDevice();
}

/// "Connect Apple Watch" under Apple's accessory picker (iOS 18+), which cannot list a Watch. Draws
/// nothing unless a Watch is paired with this iPhone.
class AppleWatchConnectRow extends StatefulWidget {
  const AppleWatchConnectRow({super.key, required this.onConnected, this.enabled = true});

  final VoidCallback onConnected;

  /// False while another device is being picked or connected.
  final bool enabled;

  @override
  State<AppleWatchConnectRow> createState() => _AppleWatchConnectRowState();
}

class _AppleWatchConnectRowState extends State<AppleWatchConnectRow> with WidgetsBindingObserver {
  BtDevice? _watch;
  bool _connecting = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    unawaited(_findWatch());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // Back from the Watch app, where a Watch may just have been paired.
    if (state == AppLifecycleState.resumed) unawaited(_findWatch());
  }

  Future<void> _findWatch() async {
    final found = await AppleWatchDiscoverer().discover();
    if (mounted) setState(() => _watch = found.devices.firstOrNull);
  }

  Future<void> _connect(BtDevice watch) async {
    OmiHaptics.selection();
    setState(() => _connecting = true);
    await connectAppleWatch(context, device: watch, onConnected: widget.onConnected);
    if (mounted) setState(() => _connecting = false);
  }

  @override
  Widget build(BuildContext context) {
    final watch = _watch;
    if (watch == null) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.md),
      child: ClipRRect(
        borderRadius: OmiRadius.lgAll,
        child: Material(
          color: OmiColors.surface1,
          child: OmiSettingsRow(
            key: const Key('connect_apple_watch'),
            leading: Assets.images.appleWatch.image(width: 36, height: 36, excludeFromSemantics: true),
            title: context.l10n.pairingTitleAppleWatch,
            trailing: _connecting ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
            onTap: widget.enabled && !_connecting ? () => unawaited(_connect(watch)) : null,
          ),
        ),
      ),
    );
  }
}
