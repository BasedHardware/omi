import 'package:flutter/material.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/pages/on_device/on_device_components.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/pages/held_audio/allowance_block_observation.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

// The free plan's monthly-cap sheet. It owns only the layout and the reader's choice; what each
// choice opens, and how often the sheet may show, belong to FreemiumSwitchHandler.

enum FreeCapChoice { upgrade, transcribeOnPhone }

/// The free plan's one prompt at the monthly cloud cap (David, 2026-11-16): Omi Pro first and
/// primary, transcribing on this phone second. Returns the reader's choice, or null when they close
/// the sheet. Capture is never interrupted; the sheet waits for it to stop.
/// [usage] supplies the price shown under Upgrade, and redraws it once the plans arrive.
Future<FreeCapChoice?> showFreeCapSheet(
  BuildContext context, {
  required int capMinutes,
  UserSubscriptionResponse? subscription,
  UsageProvider? usage,
}) {
  return showOmiSheet<FreeCapChoice>(
    context: context,
    builder: (sheetContext) {
      FreeCapSheet sheet() => FreeCapSheet(
            capMinutes: capMinutes,
            price: usage == null ? null : freeCapUpgradePrice(usage),
            onChoice: (choice) => Navigator.of(sheetContext).pop(choice),
          );
      return AllowanceBlockObservation(
        subscription: subscription,
        source: AllowanceBlockShownSource.freeCap,
        child: usage == null ? sheet() : ListenableBuilder(listenable: usage, builder: (_, __) => sheet()),
      );
    },
  );
}

/// The price of the plan Upgrade opens with selected: the paywall and the plans sheet both start on
/// yearly (monthly only when the catalog has no yearly price). Play's own price for a Play-billed
/// reader. Null until those prices have loaded.
PaywallPrice? freeCapUpgradePrice(UsageProvider usage) {
  final offer = PaywallOffer.forUsage(usage);
  return offer?.yearly ?? offer?.monthly;
}

class FreeCapSheet extends StatelessWidget {
  const FreeCapSheet({super.key, required this.capMinutes, required this.onChoice, this.price});

  /// The plan's monthly cloud minutes, as the title states them.
  final int capMinutes;

  /// What Upgrade's plan costs, from [freeCapUpgradePrice]; nothing is shown while it is null.
  final PaywallPrice? price;
  final ValueChanged<FreeCapChoice> onChoice;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return SingleChildScrollView(
      padding: const EdgeInsets.only(bottom: OmiSpacing.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Semantics(header: true, child: Text(l10n.freeCapTitle(capMinutes), style: OmiType.title2)),
          const SizedBox(height: OmiSpacing.xs),
          Text(l10n.freeCapBody, style: OmiType.callout.copyWith(color: OmiColors.textSecondary, height: 1.4)),
          const SizedBox(height: OmiSpacing.lg),
          Container(
            key: const Key('free_cap_pro'),
            padding: const EdgeInsets.all(OmiSpacing.md),
            decoration: BoxDecoration(
              color: OmiColors.surface2,
              borderRadius: OmiRadius.lgAll,
              border: Border.all(color: OmiColors.textPrimary, width: 2),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(l10n.omiProPlanName, style: OmiType.headline),
                const SizedBox(height: OmiSpacing.sm),
                for (final line in [l10n.freeCapProUnlimited, l10n.freeCapProAccuracy, l10n.freeCapProWaiting])
                  Padding(
                    padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
                    child: Row(
                      children: [
                        Icon(Icons.check, size: 16, color: OmiColors.textPrimary),
                        const SizedBox(width: OmiSpacing.sm),
                        Expanded(child: Text(line, style: OmiType.subhead)),
                      ],
                    ),
                  ),
                const SizedBox(height: OmiSpacing.sm),
                OmiButton(
                  key: const Key('free_cap_upgrade'),
                  label: l10n.upgradeToPro,
                  expand: true,
                  onPressed: () => onChoice(FreeCapChoice.upgrade),
                ),
                const SizedBox(height: OmiSpacing.xs),
                // Under the button, with its line kept while the price loads, so nothing moves when it arrives.
                Text(
                  price?.recurringLabel(context) ?? '',
                  key: const Key('free_cap_price'),
                  textAlign: TextAlign.center,
                  style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                ),
              ],
            ),
          ),
          const SizedBox(height: OmiSpacing.md),
          OmiSettingsGroup(
            children: [
              OmiSettingsRow(
                key: const Key('free_cap_phone'),
                leading: Icon(onDevicePhoneIcon),
                title: l10n.onDeviceTranscribeOnPhone,
                subtitle: l10n.freeCapPhoneSubtitle,
                onTap: () => onChoice(FreeCapChoice.transcribeOnPhone),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
