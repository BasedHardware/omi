import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/home/widgets/monthly_switch_sheet.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/pages/settings/widgets/plans/plan_display_name.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Home's one row for a declined charge: a red card icon, what happened, and a tap that updates it.
///
/// Shown only while the subscription response carries a payment issue (the plan's Stripe
/// subscription is past_due or unpaid with an open invoice) and subscription UI is allowed.
/// A declined first charge after a free trial has its own line (the plan did not start) and
/// only Update; it never offers the monthly switch.
/// Update opens Stripe's billing portal, where the card is changed and the invoice paid; on
/// return the subscription is fetched again, so a paid invoice removes the row. A declined yearly
/// renewal also offers Switch to Monthly: tapping the row then asks which, and the switch to the
/// same plan at its monthly price is confirmed in its own sheet.
/// On a build that sells through Google Play neither action shows: one plain line says to update the card
/// on omi.me, and nothing opens. Both actions re-check that gate when tapped.
class PaymentIssueRow extends StatefulWidget {
  const PaymentIssueRow({super.key, this.portalPage, this.applyMonthlySwitch});

  /// The page that shows the portal URL; tests swap in a plain page. Defaults to the Stripe web view.
  final Widget Function(String url, VoidCallback onLoaded)? portalPage;

  /// The monthly switch's POST; tests swap in a fake. Defaults to the payment API.
  final MonthlySwitchApplier? applyMonthlySwitch;

  @override
  State<PaymentIssueRow> createState() => _PaymentIssueRowState();
}

class _PaymentIssueRowState extends State<PaymentIssueRow> {
  PaymentIssue? _shownIssue;

  /// Set while the portal is opening, so a second tap does not open it twice.
  bool _opening = false;

  Future<void> _openPortal(BuildContext context, [int? trialChargeDeclined]) async {
    if (_opening) return;
    _opening = true;
    try {
      await openPaymentIssuePortal(context, portalPage: widget.portalPage, trialChargeDeclined: trialChargeDeclined);
    } finally {
      _opening = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    // The Play gate is watched with the issue: a refresh that only adds Play setup must hide the Stripe actions.
    final (issue, playBuild) = context.select<UsageProvider?, (PaymentIssue?, bool)>(
      (usage) => usage?.showSubscriptionUI == true
          ? (usage?.subscription?.paymentIssue, usage?.buysThroughPlay == true)
          : (null, false),
    );
    if (issue == null) {
      _shownIssue = null;
      return const SizedBox.shrink();
    }
    // A build that sells through Google Play opens no Stripe page and offers no charged switch.
    final offer = playBuild || issue.isTrialChargeDeclined ? null : issue.monthlySwitch;
    final trialCharge = issue.isTrialChargeDeclined ? 1 : null;
    if (_shownIssue != issue) {
      _shownIssue = issue;
      final monthlyShown = offer != null;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _shownIssue == issue) {
          const TypedEvents().emit(SubscriptionPaymentIssueShown(trialChargeDeclined: trialCharge));
          if (monthlyShown) const TypedEvents().emit(const SubscriptionPaymentIssueMonthlyShown());
        }
      });
    }
    final l10n = context.l10n;
    final plans = context.read<UsageProvider>().subscription?.availablePlans ?? const <SubscriptionPlan>[];
    final planName = planDisplayName(issue.plan, plans, l10n);
    final message = playBuild
        ? l10n.playStripePlanPaused(planName)
        : issue.isTrialChargeDeclined
            ? l10n.trialChargeDeclinedMessage
            : offer == null
                ? l10n.paymentDeclinedMessage(planName)
                : l10n.paymentDeclinedMonthlyMessage(planName, formatBillingPrice(offer.amount, offer.currency));
    return HomeRowShell(
      key: const ValueKey('payment_issue_row'),
      tile: HomeRowTile(child: Icon(Icons.credit_card_off_outlined, size: 20, color: OmiColors.danger)),
      title: l10n.paymentDeclinedTitle,
      // Every word here is the action: title and message wrap in full at any text size.
      titleMaxLines: null,
      subtitleWidget: Text(
        message,
        key: playBuild ? const ValueKey('payment_issue_plan_paused') : null,
        style: HomeRowShell.subtitleStyle,
      ),
      semanticsLabel: '${l10n.paymentDeclinedTitle}, $message',
      // On a Play build nothing opens, so the row is not a button.
      trailing: playBuild ? null : HomeRowShell.chevron(),
      onTap: playBuild
          ? null
          : () => offer == null ? _openPortal(context, trialCharge) : _chooseAction(context, issue, message),
    );
  }

  /// A declined yearly renewal has two ways back: update the card, or switch to the monthly price.
  Future<void> _chooseAction(BuildContext context, PaymentIssue issue, String message) {
    final l10n = context.l10n;
    return showOmiSheet<void>(
      context: context,
      title: l10n.paymentDeclinedTitle,
      builder: (sheetContext) => SingleChildScrollView(
          child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(message, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
          const SizedBox(height: OmiSpacing.lg),
          OmiButton(
            key: const ValueKey('payment_issue_update'),
            label: l10n.update,
            expand: true,
            onPressed: () {
              Navigator.of(sheetContext).pop();
              _openPortal(context);
            },
          ),
          const SizedBox(height: OmiSpacing.xs),
          OmiButton.secondary(
            key: const ValueKey('payment_issue_monthly'),
            label: l10n.monthlySwitchTitle,
            expand: true,
            // Wraps instead of truncating at the largest text sizes.
            maxLines: 2,
            // Synchronous: the sheet in front of the row is the progress, not a spinner on this button.
            onPressed: () {
              Navigator.of(sheetContext).pop();
              unawaited(
                showMonthlySwitchSheet(context, issue: issue, apply: widget.applyMonthlySwitch).catchError(
                  (Object error, StackTrace stack) {
                    OmiButton.reportOnPressedError(error, stack, label: l10n.monthlySwitchTitle);
                    return false;
                  },
                ),
              );
            },
          ),
          const SizedBox(height: OmiSpacing.md),
        ],
      )),
    );
  }
}

/// Opens Stripe's billing portal for the signed-in user, then refreshes the subscription.
///
/// The app never charges anything here: the card and the payment live on the Stripe-hosted page.
///
/// [trialChargeDeclined] is 1 when the issue is a declined first charge after a free trial; it tags the events.
Future<void> openPaymentIssuePortal(
  BuildContext context, {
  Widget Function(String url, VoidCallback onLoaded)? portalPage,
  int? trialChargeDeclined,
}) async {
  final usage = context.read<UsageProvider>();
  // A build that sells through Google Play never opens the Stripe portal, even from a row drawn before it knew.
  if (usage.buysThroughPlay) return;
  const TypedEvents().emit(SubscriptionPaymentIssueUpdateTapped(trialChargeDeclined: trialChargeDeclined));
  final navigator = Navigator.of(context);
  final l10n = context.l10n;
  final url = (await usage.openCustomerPortal())?['url'];
  if (usage.buysThroughPlay) return;
  if (url == null || url.isEmpty) {
    if (context.mounted) OmiFeedback.error(context, l10n.couldNotOpenPaymentSettings);
    return;
  }
  if (!context.mounted) return;
  void onLoaded() =>
      const TypedEvents().emit(SubscriptionPaymentIssuePortalOpened(trialChargeDeclined: trialChargeDeclined));
  await navigator.push(
    omiPageRoute(
      builder: (_) =>
          portalPage?.call(url, onLoaded) ??
          PaymentWebViewPage(checkoutUrl: url, title: l10n.managePaymentMethod, onLoaded: onLoaded),
    ),
  );
  await usage.fetchSubscription(fresh: true);
}
