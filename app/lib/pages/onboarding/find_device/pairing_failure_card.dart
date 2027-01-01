import 'package:flutter/material.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';

String pairingFailureCopy(AppLocalizations l10n, DeviceConnectFailureShownFailureReason reason,
    {bool needsSettings = false, BluetoothAdapterState? adapterState}) {
  if (adapterState != null) {
    return switch (adapterState) {
      BluetoothAdapterState.off => l10n.pairingAndroidBluetoothOff,
      BluetoothAdapterState.resetting => l10n.pairingBluetoothWaiting,
      _ => l10n.pairingBluetoothUnavailable,
    };
  }
  return switch (reason) {
    DeviceConnectFailureShownFailureReason.bluetoothOff => l10n.pairingBluetoothOff,
    DeviceConnectFailureShownFailureReason.bluetoothPermissionDenied => l10n.pairingBluetoothPermission,
    DeviceConnectFailureShownFailureReason.nearbyDevicesDenied =>
      needsSettings ? l10n.pairingNearbySettings : l10n.pairingNearbyReason,
    DeviceConnectFailureShownFailureReason.locationPermissionMissing =>
      needsSettings ? l10n.pairingLocationSettings : l10n.pairingLocationReason,
    DeviceConnectFailureShownFailureReason.notFoundOrDropped => l10n.pairingNotFoundOrDropped,
    DeviceConnectFailureShownFailureReason.staleBond => l10n.pairingBondRecovery,
    DeviceConnectFailureShownFailureReason.unknown => l10n.anErrorOccurredTryAgain,
  };
}

DevicePairingSettingsOpenedFailureReason? _settingsReason(DeviceConnectFailureShownFailureReason reason) =>
    switch (reason) {
      DeviceConnectFailureShownFailureReason.bluetoothPermissionDenied =>
        DevicePairingSettingsOpenedFailureReason.bluetoothPermissionDenied,
      DeviceConnectFailureShownFailureReason.nearbyDevicesDenied =>
        DevicePairingSettingsOpenedFailureReason.nearbyDevicesDenied,
      DeviceConnectFailureShownFailureReason.locationPermissionMissing =>
        DevicePairingSettingsOpenedFailureReason.locationPermissionMissing,
      _ => null,
    };

/// Inline recovery stays beside discovery and does not expire like a toast.
/// Emit after the first displayed frame, once per presentation/reason.
class PairingFailureCard extends StatefulWidget {
  const PairingFailureCard(
      {super.key,
      required this.reason,
      required this.onDismiss,
      required this.onGuide,
      this.onRetry,
      this.footer = false,
      this.onEnableBluetooth,
      this.onOpenSettings,
      this.emit});
  final DeviceConnectFailureShownFailureReason reason;

  /// Android readiness already has a headline and instructions on the page.
  final bool footer;
  final Future<void> Function()? onEnableBluetooth;
  final VoidCallback onDismiss;
  final VoidCallback onGuide;
  final Future<void> Function()? onRetry;

  /// Opens this app's page in system Settings. Only a permission block (Bluetooth, Nearby devices, or
  /// location on Android 11 and older) shows it, as the primary action, with Try Again under it.
  final Future<void> Function()? onOpenSettings;
  final void Function(RegisteredEvent)? emit;

  @override
  State<PairingFailureCard> createState() => _PairingFailureCardState();
}

class _PairingFailureCardState extends State<PairingFailureCard> {
  @override
  void initState() {
    super.initState();
    _recordShown();
  }

  @override
  void didUpdateWidget(PairingFailureCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.reason != widget.reason) _recordShown();
  }

  void _recordShown() {
    final reason = widget.reason;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || widget.reason != reason) return;
      final platform = switch (Theme.of(context).platform) {
        TargetPlatform.iOS => DeviceConnectFailureShownPlatform.ios,
        TargetPlatform.android => DeviceConnectFailureShownPlatform.android,
        _ => DeviceConnectFailureShownPlatform.other,
      };
      (widget.emit ?? const TypedEvents().emit)(DeviceConnectFailureShown(failureReason: reason, platform: platform));
    });
  }

  Future<void> _openSettings(DevicePairingSettingsOpenedFailureReason reason) async {
    final platform = switch (Theme.of(context).platform) {
      TargetPlatform.iOS => DevicePairingSettingsOpenedPlatform.ios,
      TargetPlatform.android => DevicePairingSettingsOpenedPlatform.android,
      _ => DevicePairingSettingsOpenedPlatform.other,
    };
    (widget.emit ?? const TypedEvents().emit)(DevicePairingSettingsOpened(failureReason: reason, platform: platform));
    await widget.onOpenSettings!();
  }

  @override
  Widget build(BuildContext context) {
    final settingsReason = widget.onOpenSettings == null ? null : _settingsReason(widget.reason);
    final labelStyle = widget.footer
        ? null
        : OmiType.callout
            .copyWith(fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily);
    final actions = Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      if (settingsReason != null) ...[
        OmiButton(
            key: const Key('pairing_failure_open_settings'),
            labelStyle: labelStyle,
            maxLines: null,
            pill: widget.footer,
            label: context.l10n.openSettings,
            onPressed: () => _openSettings(settingsReason),
            expand: true),
        SizedBox(height: widget.footer ? 10 : OmiSpacing.sm),
      ],
      if (widget.onEnableBluetooth != null)
        OmiButton(
            key: const Key('pairing_failure_enable_bluetooth'),
            labelStyle: labelStyle,
            maxLines: null,
            pill: widget.footer,
            label: context.l10n.pairingTurnBluetoothOn,
            onPressed: widget.onEnableBluetooth,
            expand: true)
      else if (widget.onRetry != null)
        OmiButton(
            key: const Key('pairing_failure_retry'),
            variant: settingsReason == null ? OmiButtonVariant.primary : OmiButtonVariant.secondary,
            labelStyle: labelStyle,
            maxLines: null,
            pill: widget.footer,
            label: context.l10n.tryAgain,
            onPressed: widget.onRetry,
            expand: true),
      // Dark Connect already has a persistent Connection Guide link.
      if (!widget.footer || (settingsReason == null && OmiFreshScope.of(context))) ...[
        SizedBox(height: widget.footer ? 10 : OmiSpacing.sm),
        OmiButton(
          variant: OmiButtonVariant.secondary,
          labelStyle: labelStyle,
          maxLines: null,
          pill: widget.footer,
          key: const Key('pairing_failure_guide'),
          label: context.l10n.pairingHowTo,
          onPressed: widget.onGuide,
          expand: true,
        ),
      ],
    ]);
    if (widget.footer) return actions;
    return Material(
      color: OmiColors.surface1,
      borderRadius: OmiRadius.lgAll,
      child: Padding(
        padding: const EdgeInsets.all(OmiSpacing.md),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Padding(
              padding: const EdgeInsets.only(top: OmiSpacing.sm),
              child: ExcludeSemantics(child: Icon(Icons.error_outline, color: OmiColors.danger)),
            ),
            const SizedBox(width: OmiSpacing.sm),
            Expanded(
              child: Semantics(
                liveRegion: true,
                child: Text(pairingFailureCopy(context.l10n, widget.reason, needsSettings: settingsReason != null),
                    style: OmiType.body),
              ),
            ),
            OmiCloseButton(
              key: const Key('pairing_failure_dismiss'),
              color: OmiColors.textPrimary,
              onPressed: widget.onDismiss,
            ),
          ]),
          const SizedBox(height: OmiSpacing.sm),
          actions,
        ]),
      ),
    );
  }
}
