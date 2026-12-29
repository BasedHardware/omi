import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/on_device/on_device_components.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/settings/transcription/cloud_balance.dart';
import 'package:omi/pages/settings/widgets/plans/plan_display_name.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/experiments/paywall_experiment.dart';
import 'package:omi/services/experiments/superwall_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';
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
  UserSubscriptionResponse? subscription,
  UsageProvider? usage,
  @visibleForTesting bool? superwallPlatformSupported,
  @visibleForTesting bool Function(String key)? readSuperwallCached,
  @visibleForTesting ValueListenable<String?>? settledIdentity,
}) {
  var popped = false;
  final listenable = usage == null ? null : Listenable.merge([usage, SuperwallGate.stateRevision]);
  return showOmiSheet<FreeCapChoice>(
    context: context,
    title: context.l10n.planChoiceRowTitle,
    padding: EdgeInsets.zero,
    builder: (sheetContext) {
      FreeCapSheet sheet() {
        final resolvedBody = _freeCapBodyCopy(sheetContext, subscription: subscription, usage: usage);
        return FreeCapSheet(
          offer: usage == null
              ? null
              : freeCapUpgradeOffer(
                  usage,
                  superwallPlatformSupported: superwallPlatformSupported,
                  readSuperwallCached: readSuperwallCached,
                  settledIdentity: settledIdentity,
                ),
          loading: usage != null && freeCapPricesLoading(usage),
          body: resolvedBody,
          omitBody: resolvedBody == null,
          onChoice: (choice) {
            if (popped || ModalRoute.of(sheetContext)?.isCurrent != true) return;
            popped = true;
            Navigator.of(sheetContext).pop(choice);
          },
        );
      }

      return AllowanceBlockObservation(
        subscription: subscription,
        source: AllowanceBlockShownSource.freeCap,
        child: listenable == null ? sheet() : ListenableBuilder(listenable: listenable, builder: (_, __) => sheet()),
      );
    },
  );
}

/// The offer Upgrade opens: the price it starts on, and the free-trial length when that page sells a
/// verified trial. A trial-eligible reader gets the trial paywall (Stripe: its own trial when not
/// routed to Superwall; Google Play: Play's verified trial for the yearly plan); Superwall-routed
/// readers keep the plain catalog price and `"Upgrade to Omi Pro"` because Superwall's remote
/// paywall terms are not verified here. Null until those prices have loaded.
typedef FreeCapOffer = ({PaywallPrice price, int? trialDays});

FreeCapOffer? freeCapUpgradeOffer(
  UsageProvider usage, {
  @visibleForTesting bool? superwallPlatformSupported,
  @visibleForTesting bool Function(String key)? readSuperwallCached,
  @visibleForTesting ValueListenable<String?>? settledIdentity,
}) {
  final sub = usage.subscription?.subscription;
  if (sub == null ||
      usage.codePending ||
      sub.plan.isPaid ||
      sub.plan.isUnknown ||
      sub.cancelAtPeriodEnd ||
      usage.subscription?.paymentIssue?.isTrialChargeDeclined == true ||
      (usage.buysThroughPlay && !usage.playBilledPurchaser)) {
    return null;
  }
  final offer = PaywallOffer.forUsage(usage);
  final price = offer?.yearly ?? offer?.monthly;
  if (price == null) return null;
  final eligible =
      !usage.subscriptionStale && usage.subscription?.trialEligible == true && usage.subscription?.paymentIssue == null;
  final int? trialDays;
  if (usage.playBilledPurchaser) {
    final playTrial = price.trialDisplay;
    trialDays =
        eligible && playTrial != null && playTrial.isNotEmpty && (price.trialDays ?? 0) > 0 ? price.trialDays : null;
  } else {
    final superwallEligible = SuperwallGate.eligible(
      showSubscriptionUI: usage.showSubscriptionUI,
      paid: false,
      trialEligible: eligible,
      buysThroughPlay: usage.buysThroughPlay,
      playBilledPurchaser: usage.playBilledPurchaser,
      billingProviderUnknown: usage.billingProviderUnknown,
      platformSupported: superwallPlatformSupported ?? SuperwallService.platformSupported,
    );
    final routesToSuperwall = superwallEligible &&
        SuperwallGate.mayRouteToSuperwall(
          SharedPreferencesUtil().uid,
          readCached: readSuperwallCached,
          identity: settledIdentity,
        );
    trialDays = !routesToSuperwall &&
            eligible &&
            price.interval == 'year' &&
            PaywallExperiment.current.variant == PaywallVariant.trial
        ? TrialPaywallPage.trialDays
        : null;
  }
  return (price: price, trialDays: trialDays);
}

/// The reader's prices are still on their way (Play's offers for a Play-billed reader, the server
/// catalog otherwise). Declined trial charges open the card portal directly, never waiting on plans.
bool freeCapPricesLoading(UsageProvider usage) {
  if (usage.subscription?.paymentIssue?.isTrialChargeDeclined == true) return false;
  return usage.billingProviderPending || (usage.playBilledPurchaser ? usage.playOffersLoading : usage.isLoadingPlans);
}

/// Fetches the prices the sheet's offer line and the paywall behind Upgrade read, only when they are
/// missing: Play's offers for a Play-billed reader, the server catalog otherwise.
void loadFreeCapPrices(UsageProvider usage) {
  if (usage.subscription?.paymentIssue?.isTrialChargeDeclined == true) return;
  if (usage.playBilledPurchaser) {
    if (usage.playOffers == null) usage.retryPlayOffers();
  } else if (!usage.billingProviderUnknown && !usage.buysThroughPlay && usage.availablePlans == null) {
    unawaited(usage.loadAvailablePlans());
  }
}

String? _freeCapBodyCopy(
  BuildContext context, {
  UserSubscriptionResponse? subscription,
  UsageProvider? usage,
}) {
  final l10n = context.l10n;
  final sub = usage?.subscription ?? subscription;
  final issue = sub?.paymentIssue;
  if (issue != null && issue.isTrialChargeDeclined) {
    if (usage?.buysThroughPlay == true) {
      return l10n.playStripePlanPaused(planDisplayName(issue.plan, sub!.availablePlans, l10n));
    }
    return l10n.trialChargeDeclinedMessage;
  }
  final allowance = sub?.transcriptionAllowance;
  if (allowance != null && allowance.isManaged && allowance.reason == 'support_credit') {
    return cloudBalanceOutsidePlan(context, sub!);
  }
  return l10n.freeCapBody;
}

class FreeCapSheet extends StatefulWidget {
  const FreeCapSheet({
    super.key,
    required this.onChoice,
    this.offer,
    this.loading = false,
    this.body,
    this.omitBody = false,
  });

  /// What Upgrade opens, from [freeCapUpgradeOffer]. Null: no line, except one held empty while
  /// [loading] so nothing moves when the price arrives.
  final FreeCapOffer? offer;
  final bool loading;
  final String? body;
  final bool omitBody;
  final ValueChanged<FreeCapChoice> onChoice;

  @override
  State<FreeCapSheet> createState() => _FreeCapSheetState();
}

class _FreeCapSheetState extends State<FreeCapSheet> {
  bool _chosen = false;

  void _choose(FreeCapChoice choice) {
    if (_chosen || (widget.loading && choice == FreeCapChoice.upgrade)) return;
    _chosen = true;
    widget.onChoice(choice);
  }

  String _upgradeLabel(BuildContext context) {
    final l10n = context.l10n;
    final offer = widget.offer;
    final trialDays = offer?.trialDays;
    if (widget.loading || offer == null || trialDays == null || trialDays <= 0) {
      return l10n.upgradeToPro;
    }
    final trialPrice = offer.price.trialDisplay;
    if (trialPrice != null && trialPrice.isNotEmpty) {
      return l10n.paywallTrialCta(trialPrice);
    }
    // Google Play prices carry Play's formatted display string; never invent an app-formatted zero.
    if (offer.price.display != null) {
      return l10n.upgradeToPro;
    }
    return l10n.paywallTrialCta(formatBillingPrice(0, offer.price.currency));
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final offer = widget.offer;
    final largeText = MediaQuery.textScalerOf(context).scale(1) > 1.6;
    final bodyText = widget.omitBody ? null : (widget.body ?? l10n.freeCapBody);
    final body = bodyText == null
        ? null
        : Text(bodyText, style: OmiType.callout.copyWith(color: OmiColors.textSecondary, height: 1.4));
    final benefits = [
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
    ];
    return SingleChildScrollView(
      padding: const EdgeInsets.only(bottom: OmiSpacing.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (!largeText) ...[
                  if (body != null) ...[
                    body,
                    const SizedBox(height: OmiSpacing.lg),
                  ] else
                    const SizedBox(height: OmiSpacing.sm),
                ] else
                  const SizedBox(height: OmiSpacing.md),
                Column(
                  key: const Key('free_cap_pro'),
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(l10n.omiProPlanName, style: OmiType.headline),
                    const SizedBox(height: OmiSpacing.sm),
                    if (!largeText) ...[
                      ...benefits,
                      const SizedBox(height: OmiSpacing.sm),
                    ],
                    OmiButton(
                      key: const Key('free_cap_upgrade'),
                      label: _upgradeLabel(context),
                      expand: true,
                      maxLines: null,
                      isLoading: widget.loading,
                      onPressed: () => _choose(FreeCapChoice.upgrade),
                    ),
                    if (offer != null || widget.loading) ...[
                      const SizedBox(height: OmiSpacing.xs),
                      ExcludeSemantics(
                        excluding: offer == null || widget.loading,
                        child: Text(
                          offer == null || widget.loading ? '' : _offerLabel(context, offer),
                          key: const Key('free_cap_price'),
                          textAlign: TextAlign.center,
                          style: OmiType.footnote,
                        ),
                      ),
                    ],
                    if (largeText) ...[
                      if (body != null) ...[
                        const SizedBox(height: OmiSpacing.md),
                        body,
                        const SizedBox(height: OmiSpacing.sm),
                      ] else
                        const SizedBox(height: OmiSpacing.md),
                      ...benefits,
                    ],
                  ],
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
                onTap: () => _choose(FreeCapChoice.transcribeOnPhone),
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
