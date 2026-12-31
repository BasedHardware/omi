// Owns the Device Settings bottom sheet explaining why a newly paired Omi pendant's
// battery percentage is withheld until its first charge, enforcing Omi's showOmiSheet
// contract and showing the undock tip only for firmware that freezes low readings on dock.
import 'package:flutter/material.dart';

import 'package:omi/services/devices/battery_display_telemetry.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Explains why a newly paired Omi pendant's battery percentage is hidden until its
/// first charge, with typical times to a reliable reading and a full charge.
Future<void> showFirstChargeBatterySheet(
  BuildContext context, {
  required bool isCharging,
  String? firmwareRevision,
}) {
  final l10n = context.l10n;
  final showUnplugTip = firmwareFreezesLowReadingWhileCharging(firmwareRevision);
  return showOmiSheet<void>(
    context: context,
    title: l10n.batteryFirstChargeSheetTitle,
    padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, 0, OmiSpacing.lg, OmiSpacing.lg),
    builder: (sheetContext) => Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          l10n.batteryFirstChargeSheetBody,
          style: OmiType.body.copyWith(color: OmiColors.textSecondary, height: 1.45),
        ),
        const SizedBox(height: OmiSpacing.md),
        Container(
          padding: const EdgeInsets.all(OmiSpacing.md),
          decoration: BoxDecoration(
            color: OmiColors.surface2,
            borderRadius: OmiRadius.mdAll,
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _EstimateRow(
                label: l10n.batteryFirstChargeReliableLabel,
                value: l10n.batteryFirstChargeReliableValue,
              ),
              const SizedBox(height: OmiSpacing.sm),
              _EstimateRow(
                label: l10n.batteryFirstChargeFullLabel,
                value: l10n.batteryFirstChargeFullValue,
              ),
            ],
          ),
        ),
        if (showUnplugTip) ...[
          const SizedBox(height: OmiSpacing.md),
          Text(
            l10n.batteryFirstChargeUnplugTip,
            key: const Key('first_charge_battery_unplug_tip'),
            style: OmiType.footnote.copyWith(color: OmiColors.textSecondary, height: 1.4),
          ),
        ],
        const SizedBox(height: OmiSpacing.lg),
        OmiButton(
          label: l10n.gotIt,
          expand: true,
          onPressed: () => Navigator.of(sheetContext).pop(),
        ),
      ],
    ),
  );
}

class _EstimateRow extends StatelessWidget {
  const _EstimateRow({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: OmiType.caption.copyWith(color: OmiColors.textTertiary)),
        const SizedBox(height: 2),
        Text(value, style: OmiType.subhead.copyWith(color: OmiColors.textPrimary, fontWeight: FontWeight.w500)),
      ],
    );
  }
}
