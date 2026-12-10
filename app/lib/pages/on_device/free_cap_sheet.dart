import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/pages/on_device/on_device_components.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/paywall_experiment.dart';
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
/// [usage] supplies the offer shown under Upgrade, and redraws it once the prices arrive.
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
            offer: usage == null ? null : freeCapUpgradeOffer(usage),
            loading: usage != null && freeCapPricesLoading(usage),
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

/// The offer Upgrade opens: the price it starts on, and the free-trial length when that page sells a
/// trial. A trial-eligible reader gets the trial paywall (Stripe: its own trial; Google Play: Play's
/// trial for the yearly plan, on the trial page and the Play plans alike); anyone else gets the plans
/// sheet's plain price. The paywall and the plans sheet both start on yearly (monthly only when there
/// is no yearly price). Null until those prices have loaded.
typedef FreeCapOffer = ({PaywallPrice price, int? trialDays});

FreeCapOffer? freeCapUpgradeOffer(UsageProvider usage) {
  final offer = PaywallOffer.forUsage(usage);
  final price = offer?.yearly ?? offer?.monthly;
  if (price == null) return null;
  final eligible = usage.subscription?.trialEligible == true;
  final int? trialDays;
  if (usage.playBilledPurchaser) {
    trialDays = eligible && (price.trialDays ?? 0) > 0 ? price.trialDays : null;
  } else {
    trialDays =
        eligible && PaywallExperiment.current.variant == PaywallVariant.trial ? TrialPaywallPage.trialDays : null;
  }
  return (price: price, trialDays: trialDays);
}

/// The reader's prices are still on their way (Play's offers for a Play-billed reader, the server
/// catalog otherwise).
bool freeCapPricesLoading(UsageProvider usage) =>
    usage.billingProviderPending || (usage.playBilledPurchaser ? usage.playOffersLoading : usage.isLoadingPlans);

/// Fetches the prices the sheet's offer line and the paywall behind Upgrade read, only when they are
/// missing: Play's offers for a Play-billed reader, the server catalog otherwise.
void loadFreeCapPrices(UsageProvider usage) {
  if (usage.playBilledPurchaser) {
    if (usage.playOffers == null) usage.retryPlayOffers();
  } else if (!usage.billingProviderUnknown && usage.availablePlans == null) {
    unawaited(usage.loadAvailablePlans());
  }
}

class FreeCapSheet extends StatelessWidget {
  const FreeCapSheet({super.key, required this.capMinutes, required this.onChoice, this.offer, this.loading = false});

  /// The plan's monthly cloud minutes, as the title states them.
  final int capMinutes;

  /// What Upgrade opens, from [freeCapUpgradeOffer]. Null: no line, except one held empty while
  /// [loading] so nothing moves when the price arrives.
  final FreeCapOffer? offer;
  final bool loading;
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
                if (offer != null || loading) ...[
                  const SizedBox(height: OmiSpacing.xs),
                  ExcludeSemantics(
                    excluding: offer == null,
                    child: Text(
                      offer == null ? '' : _offerLabel(context, offer!),
                      key: const Key('free_cap_price'),
                      textAlign: TextAlign.center,
                      style: OmiType.footnote,
                    ),
                  ),
                ],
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

  static String _offerLabel(BuildContext context, FreeCapOffer offer) {
    final days = offer.trialDays;
    return days == null ? offer.price.recurringLabel(context) : offer.price.trialLabel(context, days);
  }
}
