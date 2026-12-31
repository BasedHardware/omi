import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:collection/collection.dart';
import 'package:flutter_provider_utilities/flutter_provider_utilities.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/pages/capture/apple_watch_connect.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/bee_key_store.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/ui/components/omi_permission_row.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/discovery/rayban_meta_discoverer.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/widgets/rayban_meta_setup_sheet.dart';
import 'package:omi/services/services.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';
import 'pairing_failure_card.dart';

class FoundDevices extends StatefulWidget {
  final bool isFromOnboarding;
  final VoidCallback goNext;

  const FoundDevices({
    super.key,
    required this.goNext,
    required this.isFromOnboarding,
    this.onRescan,
    this.showStatus = true,
  });

  /// Draws the "Searching for devices" / "N devices found" line. Off once a scan has ended with
  /// nothing found, where the page shows its own empty state instead.
  final bool showStatus;

  /// Scans again; offered by the pairing failure card's retry.
  final Future<void> Function()? onRescan;

  @override
  State<FoundDevices> createState() => _FoundDevicesState();
}

class _FoundDevicesState extends State<FoundDevices> with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    if (defaultTargetPlatform == TargetPlatform.android) {
      // The page starts the Android scan once, after the permission and radio checks.
      BluetoothReadiness.instance.addListener(_adapterChanged);
    } else {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) context.read<DeviceProvider>().initiateConnection('FoundDevices');
      });
    }
  }

  @override
  void dispose() {
    BluetoothReadiness.instance.removeListener(_adapterChanged);
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _adapterChanged() {
    final pairing = context.read<OnboardingProvider>();
    final blocked = pairing.pairingAdapterState;
    if (blocked == null || pairing.isConnected || pairing.isClicked || blocked == BluetoothReadiness.instance.state) {
      return;
    }
    // onRescan clears the block synchronously, including when resume and the native callback overlap.
    unawaited(widget.onRescan?.call());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    unawaited(() async {
      if (!await context.read<OnboardingProvider>().recheckPairingBlock() || !mounted) return;
      await widget.onRescan?.call();
    }());
  }

  Future<void> _allowPermission() async {
    if (await context.read<OnboardingProvider>().requestPairingPermission() && mounted) {
      await widget.onRescan?.call();
    }
  }

  Future<void> _enableBluetooth() async {
    await BluetoothReadiness.instance.requestEnable(BluetoothUse.discovery);
  }

  Future<void> _handleRayBanMetaOnboarding(BtDevice device, OnboardingProvider provider) async {
    try {
      final host = RayBanMetaHostAPI();
      final mode = await host.getAvailabilityMode();

      var needsSetup = device.id == RayBanMetaDiscoverer.setupPlaceholderId;
      if (mode == 'full' && !needsSetup) {
        final registration = await host.getRegistrationState();
        final camera = await host.getCameraPermissionStatus();
        needsSetup = registration != 'registered' || camera != 'granted';
      } else if (mode != 'full') {
        // Audio-only fallback: always explain the limitation before connecting.
        needsSetup = true;
      }

      if (needsSetup) {
        if (!mounted) return;
        final ready = await RayBanMetaSetupSheet.show(context);
        if (!ready || !mounted) return;
      }

      var target = device;
      if (device.id == RayBanMetaDiscoverer.setupPlaceholderId) {
        // Registration just completed — rescan so the real glasses replace the
        // setup placeholder, then connect to them.
        await ServiceManager.instance().device.discover(timeout: 5);
        final real = provider.deviceList.firstWhereOrNull(
          (d) => d.type == DeviceType.raybanMeta && d.id != RayBanMetaDiscoverer.setupPlaceholderId,
        );
        if (real == null) {
          // The setup finished but the glasses did not show up: say so, with Try Again (D8).
          if (mounted) {
            OmiFeedback.error(
              context,
              context.l10n.rayBanMetaNotFoundAfterSetup,
              actionLabel: context.l10n.tryAgain,
              onAction: () => ServiceManager.instance().device.discover(timeout: 5),
            );
          }
          return;
        }
        target = real;
      }

      await provider.handleTap(device: target, isFromOnboarding: widget.isFromOnboarding, goNext: widget.goNext);
    } catch (e) {
      Logger.debug('Error handling Ray-Ban Meta onboarding: $e');
      if (!mounted) return;
      OmiFeedback.error(context, context.l10n.errorConnectingRayBanMeta(readableError(e)));
    }
  }

  Future<void> _showFirmwareWarningIfNeeded(BtDevice device) async {
    // The Bee firmware gate reads this bracelet's cached "key imported" flag; make sure it is loaded.
    if (device.type == DeviceType.bee) await BeeKeyStore.warmUp(device.id);
    if (!mounted) return;
    final warningMessage = device.type == DeviceType.bee && device.isBeeFirmwareUnsupported
        ? context.l10n.beeFirmwareNeedsKey(device.name, device.firmwareRevision)
        : device.getFirmwareWarningMessage();
    if (warningMessage.isEmpty) {
      return; // No warning needed for this device type
    }

    // Critical firmware warnings (e.g. unsupported encrypted firmware) always show,
    // regardless of prior acknowledgment. Only skip for non-critical compatibility notes.
    final isCritical = device.type == DeviceType.bee && device.isBeeFirmwareUnsupported;

    if (!isCritical) {
      final prefKey = device.firmwareWarningAcknowledgedKey;
      final alreadyAcknowledged = SharedPreferencesUtil().getBool(prefKey);
      if (alreadyAcknowledged) {
        return; // User already acknowledged this warning
      }
    }

    if (!mounted) return;

    // Acknowledge-only: one "I Understand". A critical warning cannot be silenced; a compatibility
    // note offers "Don't show again".
    if (isCritical) {
      await showOmiAlert(
        context,
        title: device.getFirmwareWarningTitle(),
        message: warningMessage,
        okLabel: context.l10n.iUnderstand,
        barrierDismissible: false,
      );
      return;
    }

    var dontShowAgain = false;
    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) => OmiDialogCard(
          title: device.getFirmwareWarningTitle(),
          message: warningMessage,
          content: OmiCheckboxRow(
            label: dialogContext.l10n.dontShowAgain,
            value: dontShowAgain,
            onChanged: (value) => setDialogState(() => dontShowAgain = value),
          ),
          actions: [
            OmiDialogAction(
              label: dialogContext.l10n.iUnderstand,
              isDefault: true,
              onPressed: () {
                if (dontShowAgain) {
                  final prefKey = device.firmwareWarningAcknowledgedKey;
                  SharedPreferencesUtil().saveBool(prefKey, true);
                }
                Navigator.pop(dialogContext);
              },
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final (liveDeviceId, liveType, liveBattery, charging) =
        context.select<DeviceProvider, (String?, DeviceType?, int, bool?)>(
      (device) {
        final connected = device.connectedDevice;
        if (!device.isConnected || connected == null) return (null, null, -1, null);
        final identity = device.capabilityNormalizedDevice ?? connected;
        final type = DeviceConnectionFactory.resolveDeviceType(identity);
        return (
          connected.id,
          type,
          type == DeviceType.openglass ? device.batteryLevel : -1,
          type == DeviceType.omi ? device.observedChargingStatus : null,
        );
      },
    );
    return Consumer<OnboardingProvider>(
      builder: (context, provider, child) {
        final visibleDevices = provider.visibleDeviceList;
        final needsLocation = provider.pairingPermissionPrompt == PairingPermission.location;
        final isLiveDevice = liveDeviceId != null && liveDeviceId == provider.deviceId;
        final pairingType = isLiveDevice ? liveType : provider.deviceType;
        final showOmiStatus = isLiveDevice && pairingType == DeviceType.omi;
        final batteryPercentage = provider.isConnected && pairingType != DeviceType.omi
            ? (isLiveDevice && liveType == DeviceType.openglass ? liveBattery : provider.batteryPercentage)
            : -1;
        return MessageListener<OnboardingProvider>(
          showError: (error) {
            // The inline card owns connect-failure recovery and its shown event.
            if (error != 'DEVICE_CONNECT_FAILED') OmiFeedback.error(context, error);
          },
          showInfo: (info) {
            if (info == "DEVICE_CONNECTED") {
              // Navigator.of(context).pushAndRemoveUntil(
              //   MaterialPageRoute(
              //     builder: (context) => const HomePageWrapper(),
              //   ),
              //   (route) => false,
              // );
              if (mounted) Navigator.pop(context);
            } else {
              OmiFeedback.info(context, info);
            }
          },
          child: Column(
            mainAxisAlignment: MainAxisAlignment.start,
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              if (provider.pairingPermissionPrompt != null && !provider.isConnected)
                Padding(
                  padding: const EdgeInsets.all(OmiSpacing.lg),
                  child: OmiPermissionRow(
                    icon: needsLocation ? Icons.location_on_outlined : Icons.bluetooth,
                    title: needsLocation ? context.l10n.location : context.l10n.pairingNearbyDevices,
                    reason: needsLocation ? context.l10n.pairingLocationReason : context.l10n.pairingNearbyReason,
                    status: OmiPermissionStatus.askable,
                    onAllow: _allowPermission,
                  ),
                )
              else if (!widget.showStatus && !provider.isConnected)
                const SizedBox.shrink()
              else if (!provider.isConnected)
                Text(
                  provider.nearbyDeviceCount == 0
                      ? context.l10n.searchingForDevices
                      : context.l10n.devicesFoundNearby(provider.nearbyDeviceCount),
                  style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                )
              else if (!showOmiStatus)
                Text(context.l10n.pairingSuccessful, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
              if (provider.pairingFailureReason != null && !provider.isConnected)
                Padding(
                  padding: const EdgeInsets.all(OmiSpacing.lg),
                  child: PairingFailureCard(
                    key: ValueKey(provider.pairingFailureVersion),
                    reason: provider.pairingFailureReason!,
                    onDismiss: provider.dismissPairingFailure,
                    adapterState: provider.pairingAdapterState,
                    onEnableBluetooth:
                        provider.pairingAdapterState == BluetoothAdapterState.off ? _enableBluetooth : null,
                    onRetry: provider.canRequestPairingPermission ? _allowPermission : widget.onRescan,
                    onOpenSettings: provider.pairingBlockNeedsSettings ? openAppSettings : null,
                    onGuide: () => ConnectionGuideSheet.show(context),
                  ),
                ),
              if (visibleDevices.isNotEmpty) const SizedBox(height: 16),
              if (!provider.isConnected) ..._devicesList(provider),
              if (provider.isConnected)
                Text(
                  () {
                    final sameNameCount = provider.visibleDeviceList.where((d) => d.name == provider.deviceName).length;
                    return sameNameCount > 1
                        ? '${provider.deviceName} (${BtDevice.shortId(provider.deviceId)})'
                        : provider.deviceName;
                  }(),
                  textAlign: TextAlign.center,
                  style: OmiType.body.copyWith(fontWeight: FontWeight.w500),
                ),
              if (provider.isConnected && showOmiStatus)
                Semantics(
                  liveRegion: true,
                  child: Text(
                    switch (charging) {
                      true => context.l10n.charging,
                      false => context.l10n.deviceReadyToUse,
                      null => context.l10n.connected,
                    },
                    textAlign: TextAlign.center,
                    style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                  ),
                ),
              if (batteryPercentage > 0)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 10),
                  child: Semantics(
                    label: context.l10n.batteryLevelSemantics(batteryPercentage),
                    excludeSemantics: true,
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(
                          batteryPercentage <= 25 ? Icons.battery_alert : Icons.battery_std,
                          size: 20,
                          color: batteryPercentage <= 25 ? OmiColors.danger : OmiColors.textSecondary,
                        ),
                        const SizedBox(width: OmiSpacing.xxs),
                        Text(
                          '$batteryPercentage%',
                          style: OmiType.body.copyWith(fontWeight: FontWeight.w500),
                        ),
                      ],
                    ),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }

  _devicesList(OnboardingProvider provider) {
    return (provider.visibleDeviceList.mapIndexed((index, device) {
      bool isConnecting = provider.connectingToDeviceId == device.id;

      final label = () {
        final sameNameCount = provider.visibleDeviceList.where((d) => d.name == device.name).length;
        return sameNameCount > 1 ? '${device.name} (${device.getShortId()})' : device.name;
      }();
      final onTap = !provider.isClicked
          ? () async {
              OmiHaptics.rigid();
              if (device.type == DeviceType.appleWatch) {
                await connectAppleWatch(
                  context,
                  device: device,
                  onConnected: () => widget.isFromOnboarding ? widget.goNext() : Navigator.pop(context),
                );
              } else if (device.type == DeviceType.raybanMeta) {
                await _handleRayBanMetaOnboarding(device, provider);
              } else {
                // Handle other devices
                await provider.handleTap(
                  device: device,
                  isFromOnboarding: widget.isFromOnboarding,
                  goNext: widget.goNext,
                );

                if (!mounted) return;

                // Show firmware warning after successful connection
                if (provider.isConnected) {
                  final connectedDevice = provider.deviceProvider?.connectedDevice ?? device;
                  await _showFirmwareWarningIfNeeded(connectedDevice);
                }
              }
            }
          : null;
      if (OmiFreshScope.of(context)) {
        return Padding(
          padding: const EdgeInsets.only(bottom: 10),
          child: OmiFreshCard(
            child: OmiFreshRow(
              leading: Image.asset(
                DeviceUtils.getDeviceImagePath(
                  deviceType: device.type,
                  modelNumber: device.modelNumber,
                  deviceName: device.name,
                ),
                width: 40,
                height: 40,
              ),
              title: label,
              detail: provider.isSavedDevice(device) ? context.l10n.saved : null,
              trailing: isConnecting ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
              // Stays a button while another device connects; the tap is ignored then.
              onTap: onTap ?? () {},
            ),
          ),
        );
      }
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl, vertical: OmiSpacing.xs),
        child: Semantics(
          button: true,
          enabled: onTap != null,
          label: label,
          excludeSemantics: true,
          child: Material(
            color: OmiColors.accent,
            shape: const RoundedRectangleBorder(borderRadius: OmiRadius.lgAll),
            clipBehavior: Clip.antiAlias,
            child: InkWell(
              onTap: onTap,
              child: Row(
                children: [
                  // Device icon
                  Padding(
                    padding: const EdgeInsets.all(16.0),
                    child: Image.asset(
                      DeviceUtils.getDeviceImagePath(
                        deviceType: device.type,
                        modelNumber: device.modelNumber,
                        deviceName: device.name,
                      ),
                      width: 32,
                      height: 32,
                    ),
                  ),
                  // Device name and info
                  Expanded(
                    child: Padding(
                      padding: const EdgeInsets.symmetric(vertical: 16.0),
                      child: Row(
                        children: [
                          Expanded(
                            child: Text(
                              label,
                              textAlign: TextAlign.left,
                              overflow: TextOverflow.ellipsis,
                              style: OmiType.body.copyWith(fontWeight: FontWeight.w500, color: OmiColors.onAccent),
                            ),
                          ),
                          if (provider.isSavedDevice(device))
                            Container(
                              margin: const EdgeInsets.only(left: 8, right: 12),
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                              decoration: BoxDecoration(
                                color: OmiColors.onAccent.withValues(alpha: 0.08),
                                borderRadius: OmiRadius.smAll,
                              ),
                              child: Text(
                                context.l10n.saved,
                                style: OmiType.footnote.copyWith(
                                  fontWeight: FontWeight.w600,
                                  color: OmiColors.onAccent.withValues(alpha: 0.6),
                                ),
                              ),
                            ),
                          Padding(
                            padding: const EdgeInsets.only(right: 16.0),
                            child: isConnecting
                                ? OmiSpinner(size: OmiSpinnerSize.small, color: OmiColors.onAccent)
                                : const SizedBox.shrink(),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }).toList());
  }
}
