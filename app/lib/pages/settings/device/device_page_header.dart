import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/device_widget.dart';

/// Top of the device page: the device's name, a Connected / Disconnected pill and its picture.
class DevicePageHeader extends StatelessWidget {
  const DevicePageHeader({
    super.key,
    required this.pairedDevice,
    required this.connectedDevice,
    this.listening = false,
    this.paused = false,
    this.pausePending = false,
    this.resumePending = false,
  });

  final BtDevice? pairedDevice;
  final BtDevice? connectedDevice;

  /// The device is capturing right now ("Listening"), or capture is paused on it ("Paused").
  final bool listening;
  final bool paused;

  /// The device has not confirmed the pause and may still be recording.
  final bool pausePending;

  /// It has not confirmed a Resume and may still be muted.
  final bool resumePending;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final isConnected = connectedDevice != null;
    final stateColor = isConnected && !paused
        ? OmiColors.success
        : isConnected && pausePending
            ? OmiColors.textPrimary
            : OmiColors.textSecondary;
    final stateLabel = !isConnected
        ? l10n.disconnected
        : listening
            ? '${l10n.listening} · ${l10n.connected}'
            : paused
                ? '${resumePending ? l10n.waitingForDevice : pausePending ? l10n.captureStillRecording : l10n.paused}'
                    ' · ${l10n.connected}'
                : l10n.connected;
    return Column(
      children: [
        Semantics(
          header: true,
          child: Text(
            _displayName(pairedDevice?.name, l10n.omiAppName),
            style: OmiType.title1,
            textAlign: TextAlign.center,
          ),
        ),
        const SizedBox(height: OmiSpacing.sm),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: 6),
          decoration: BoxDecoration(
            color: isConnected && !paused ? OmiColors.successSurface : OmiColors.surface2,
            borderRadius: OmiRadius.pillAll,
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (listening)
                const OmiLiveDot(size: 6)
              else
                Container(
                  width: 6,
                  height: 6,
                  decoration: BoxDecoration(color: stateColor, shape: BoxShape.circle),
                ),
              const SizedBox(width: 6),
              Flexible(
                child: Text(
                  stateLabel,
                  key: const Key('device_status_label'),
                  style: OmiType.footnote.copyWith(color: stateColor, fontWeight: FontWeight.w500),
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: OmiSpacing.md),
        // The pulsing background only runs while the device is connected, and never under
        // Reduce Motion; muting the ticker also stops it scheduling frames when it is hidden.
        ExcludeSemantics(
          child: TickerMode(
            enabled: isConnected && !MediaQuery.disableAnimationsOf(context),
            child: DeviceAnimationWidget(
              sizeMultiplier: 0.7,
              deviceType: connectedDevice?.type,
              modelNumber: connectedDevice?.modelNumber,
              isConnected: isConnected,
              deviceName: connectedDevice?.name ?? pairedDevice?.name,
              animatedBackground: isConnected,
            ),
          ),
        ),
      ],
    );
  }
}

/// The battery row: level (or "Charging") with a level-coloured icon.
class DeviceBatteryGroup extends StatelessWidget {
  const DeviceBatteryGroup({super.key, required this.batteryLevel, required this.isCharging});

  final int batteryLevel;
  final bool isCharging;

  FaIconData get _icon {
    if (batteryLevel > 75) return FontAwesomeIcons.batteryFull;
    if (batteryLevel > 50) return FontAwesomeIcons.batteryThreeQuarters;
    if (batteryLevel > 25) return FontAwesomeIcons.batteryHalf;
    if (batteryLevel > 10) return FontAwesomeIcons.batteryQuarter;
    return FontAwesomeIcons.batteryEmpty;
  }

  Color get _color {
    // Neutral until critical, as iOS shows battery.
    if (batteryLevel > 20) return OmiColors.textPrimary;
    return OmiColors.danger;
  }

  @override
  Widget build(BuildContext context) {
    return OmiSettingsGroup(
      children: [
        OmiSettingsRow(
          leading: isCharging
              ? FaIcon(FontAwesomeIcons.chargingStation, color: OmiColors.success)
              : FaIcon(_icon, color: _color),
          title: isCharging ? context.l10n.charging : context.l10n.batteryLevel,
          value: '$batteryLevel%',
        ),
      ],
    );
  }
}

/// Shown instead of the device controls while the device is not connected.
class DeviceDisconnectedMessage extends StatelessWidget {
  const DeviceDisconnectedMessage({super.key, this.message});

  /// Replaces the line asking to connect.
  final String? message;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxl, vertical: OmiSpacing.lg),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 64,
            height: 64,
            decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.lgAll),
            child: Center(child: FaIcon(FontAwesomeIcons.linkSlash, color: OmiColors.textTertiary, size: 24)),
          ),
          const SizedBox(height: OmiSpacing.lg),
          Text(context.l10n.deviceNotConnected, style: OmiType.headline, textAlign: TextAlign.center),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            message ?? context.l10n.connectDeviceMessage,
            textAlign: TextAlign.center,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.4),
          ),
        ],
      ),
    );
  }
}

/// Live Bluetooth-in / network-out data rates, shown while the device is streaming audio.
class DeviceStreamingMetrics extends StatelessWidget {
  const DeviceStreamingMetrics({super.key, required this.bleReceiveKbps, required this.wsSendKbps});

  final double bleReceiveKbps;
  final double wsSendKbps;

  @override
  Widget build(BuildContext context) {
    final style = OmiType.subhead.copyWith(color: OmiColors.textTertiary);
    return Row(
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        FaIcon(FontAwesomeIcons.bluetooth, color: OmiColors.textTertiary, size: 14),
        const SizedBox(width: 6),
        Text(context.l10n.dataRateKbps(bleReceiveKbps.toStringAsFixed(1)), style: style),
        const SizedBox(width: OmiSpacing.xl),
        FaIcon(FontAwesomeIcons.signal, color: OmiColors.textTertiary, size: 14),
        const SizedBox(width: 6),
        Text(context.l10n.dataRateKbps(wsSendKbps.toStringAsFixed(1)), style: style),
      ],
    );
  }
}

/// The device's own name, or "Omi" while none is cached (BtDevice reports a missing name as the
/// English word 'Unknown').
String _displayName(String? name, String fallback) =>
    name == null || name.trim().isEmpty || name == 'Unknown' ? fallback : name;
