import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

import 'package:geolocator/geolocator.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart' show PairingChecks;
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart' show DeviceConnectFailureShownFailureReason;
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';
import 'found_devices.dart';
import 'pairing_failure_card.dart';

/// Connect places the instructions beside the pendant and the actions in its footer.
typedef PairingRecovery = ({String title, String body, Widget actions});

class FindDevicesPage extends StatefulWidget {
  final Widget Function(BuildContext, OnboardingProvider, Widget devices, PairingRecovery? recovery) builder;
  final bool isFromOnboarding;
  final VoidCallback goNext;
  final VoidCallback? onSkip;
  final bool includeSkip;

  const FindDevicesPage({
    super.key,
    required this.goNext,
    required this.builder,
    this.includeSkip = true,
    this.isFromOnboarding = false,
    this.onSkip,
  });

  @override
  State<FindDevicesPage> createState() => _FindDevicesPageState();
}

class _FindDevicesPageState extends State<FindDevicesPage> {
  OnboardingProvider? _provider;

  @override
  void initState() {
    super.initState();
    _provider = Provider.of<OnboardingProvider>(context, listen: false);

    SchedulerBinding.instance.addPostFrameCallback((_) {
      if (widget.isFromOnboarding) {
        context.read<HomeProvider>().setupHasSpeakerProfile();
      }
      _scanDevices();
    });
  }

  @override
  dispose() {
    _provider?.cancelActiveScan();
    _provider = null;

    super.dispose();
  }

  /// On iOS a missing Bluetooth permission goes through the one global recovery prompt,
  /// [BluetoothGuidanceListener]: "Permissions required" with Open Settings. This page never draws its
  /// own Bluetooth dialog. Android shows the next step directly on Connect.
  Future<void> _scanDevices({bool userRetry = false}) async {
    await _provider?.scanDevices(
      userRetry: userRetry,
      onShowDialog: () {
        if (!mounted || defaultTargetPlatform == TargetPlatform.android) return;
        unawaited(BluetoothReadiness.instance.ensureReady(BluetoothUse.discovery));
      },
    );
  }

  Future<void> _scanAgain({bool userRetry = true}) async {
    OmiHaptics.selection();
    _provider?.cancelActiveScan();
    _provider?.enableInstructions = false;
    setState(() {});
    await _scanDevices(userRetry: userRetry);
  }

  void _showConnectionGuide() {
    PlatformManager.instance.analytics.connectionGuideOpened();
    ConnectionGuideSheet.show(context);
  }

  Future<void> _allowPermission() async {
    if (await context.read<OnboardingProvider>().requestPairingPermission() && mounted) {
      await _scanAgain();
    }
  }

  Future<void> _enableBluetooth() async {
    await BluetoothReadiness.instance.requestEnable(BluetoothUse.discovery);
  }

  /// Only Android supplies a permission pre-prompt or an adapter state here.
  /// Other connection failures stay inline beside the discovered devices.
  String? _recoveryTitle(OnboardingProvider provider) {
    final l10n = context.l10n;
    final adapter = provider.pairingAdapterState;
    if (adapter != null) {
      return switch (adapter) {
        BluetoothAdapterState.off => l10n.pairingBluetoothOffTitle,
        BluetoothAdapterState.resetting => l10n.pairingBluetoothWaitingTitle,
        _ => l10n.pairingBluetoothUnavailableTitle,
      };
    }
    final permission = provider.pairingPermissionPrompt ??
        switch (provider.pairingFailureReason) {
          DeviceConnectFailureShownFailureReason.nearbyDevicesDenied => PairingPermission.nearbyDevices,
          DeviceConnectFailureShownFailureReason.locationPermissionMissing => PairingPermission.location,
          _ => null,
        };
    return switch (permission) {
      PairingPermission.nearbyDevices => l10n.pairingNearbyDevices,
      PairingPermission.location => l10n.permissionPrimingLocationCta,
      null => null,
    };
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<OnboardingProvider>(
      builder: (context, provider, child) {
        final title = provider.isConnected ? null : _recoveryTitle(provider);
        final reason = provider.pairingFailureReason;
        final failure = reason == null || provider.isConnected
            ? null
            : PairingFailureCard(
                key: ValueKey(provider.pairingFailureVersion),
                reason: reason,
                footer: title != null,
                onDismiss: provider.dismissPairingFailure,
                onEnableBluetooth: provider.pairingAdapterState == BluetoothAdapterState.off ? _enableBluetooth : null,
                onRetry: provider.canRequestPairingPermission ? _allowPermission : _scanAgain,
                onOpenSettings: !provider.pairingBlockNeedsSettings
                    ? null
                    : provider.locationServicesOff
                        ? Geolocator.openLocationSettings
                        : openAppSettings,
                onGuide: () => ConnectionGuideSheet.show(context),
              );
        final l10n = context.l10n;
        final PairingRecovery? recovery = title == null
            ? null
            : (
                title: provider.locationServicesOff ? l10n.freshLocationOffTitle : title,
                body: provider.locationServicesOff
                    ? l10n.locationServiceDisabledDesc
                    : reason != null
                        ? pairingFailureCopy(l10n, reason,
                            needsSettings: provider.pairingBlockNeedsSettings,
                            adapterState: provider.pairingAdapterState)
                        : provider.pairingPermissionPrompt == PairingPermission.location
                            ? l10n.pairingLocationReason
                            : l10n.pairingNearbyReason,
                actions: failure ??
                    OmiButton(
                      key: const Key('omi_permission_allow'),
                      label: l10n.allow,
                      expand: true,
                      pill: true,
                      maxLines: null,
                      onPressed: _allowPermission,
                    ),
              );
        final devices = Builder(
          key: const ValueKey('devices'),
          builder: (context) => _deviceList(context, provider, recovery == null ? failure : null, recovery != null),
        );
        return widget.builder(context, provider, devices, recovery);
      },
    );
  }

  Widget _deviceList(BuildContext context, OnboardingProvider provider, Widget? failure, bool recovering) {
    final cantFind = provider.foundNothing && !recovering;
    final notNow = widget.includeSkip
        ? OmiButton.tertiary(
            key: const Key('find_devices_not_now'),
            label: context.l10n.notNow,
            onPressed: () {
              if (widget.isFromOnboarding) {
                widget.onSkip!();
              } else {
                widget.goNext();
              }
              PlatformManager.instance.analytics.useWithoutDeviceOnboardingFindDevices();
            },
          )
        : null;
    return Column(
      mainAxisAlignment: MainAxisAlignment.center,
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        // Stays mounted: it owns the connection listener. Once the scan has ended with nothing
        // found it draws nothing, so "Searching for devices" does not sit above "No Omi Found".
        FoundDevices(
          goNext: widget.goNext,
          isFromOnboarding: widget.isFromOnboarding,
          // Resume and adapter changes rescan on their own: not a retry the person asked for.
          onRescan: () => _scanAgain(userRetry: false),
          showStatus: !cantFind && failure == null && !recovering,
          failure: failure,
        ),
        // Nothing found after a while: troubleshooting first, support last (onboarding-home #13).
        // The pairing guide has no support route, so Contact Support stays as a small link.
        if (cantFind && OmiFreshScope.of(context)) ...[
          const PairingChecks(),
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(
            key: const Key('find_devices_scan_again'),
            label: context.l10n.tryAgain,
            expand: true,
            maxLines: null,
            onPressed: _scanAgain,
          ),
        ] else if (cantFind)
          OmiEmptyState(
            key: const Key('find_devices_none'),
            glyph: Assets.images.omiWithoutRopeTurnedOff.image(width: 112, height: 112),
            title: context.l10n.findDeviceNoneTitle,
            message: context.l10n.findDeviceNoneMessage,
            action: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                OmiButton(
                  key: const Key('find_devices_scan_again'),
                  labelStyle: OmiType.callout.copyWith(
                      fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily),
                  label: context.l10n.scanAgain,
                  icon: Icons.refresh,
                  onPressed: _scanAgain,
                ),
                const SizedBox(height: OmiSpacing.xs),
                OmiButton(
                  variant: OmiButtonVariant.secondary,
                  labelStyle: OmiType.callout.copyWith(
                      fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily),
                  key: const Key('find_devices_how_to_pair'),
                  label: context.l10n.howToPair,
                  onPressed: _showConnectionGuide,
                ),
                if (notNow != null) notNow,
                Center(
                  child: TextButton(
                    key: const Key('find_devices_contact_support'),
                    onPressed: () => launchUrl(Uri.parse('mailto:team@basedhardware.com')),
                    style: TextButton.styleFrom(
                      foregroundColor: OmiColors.textSecondary,
                      minimumSize: const Size(kOmiMinTapTarget, kOmiMinTapTarget),
                      textStyle:
                          OmiType.footnote.copyWith(fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily),
                    ),
                    child: Text(context.l10n.contactSupportAction),
                  ),
                ),
              ],
            ),
          )
        else if (notNow != null)
          notNow,
      ],
    );
  }
}
