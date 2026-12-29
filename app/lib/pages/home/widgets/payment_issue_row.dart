import 'dart:async';

import 'package:flutter/material.dart';

import 'package:intl/intl.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/home/widgets/monthly_switch_sheet.dart';
import 'package:omi/pages/settings/payment_webview_page.dart';
import 'package:omi/pages/settings/widgets/plans/plan_display_name.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Reports the `yearly-decline-step-down` arm when the row shows; tests swap in a fake.
void Function(String key, String arm) paymentIssueRecordExposure = AnalyticsManager().recordFeatureFlagExposure;

/// Where a paid plan is cancelled, as the copy names it: "Settings > Plan & Usage".
String planSettingsPath(AppLocalizations l10n) => '${l10n.settings} > ${l10n.planAndUsage}';

/// Where a plan whose charge was declined is cancelled: "Update > Manage Payment Method". Plan & Usage
/// has no Cancel for it (the stored plan is Basic); the row's Update opens the Stripe page of that
/// title, which has it.
String declinedPlanCancelPath(AppLocalizations l10n) => '${l10n.update} > ${l10n.managePaymentMethod}';

/// A Unix-seconds moment as the reader's short local date, e.g. "Dec 12".
String shortLocalDate(int seconds, String locale) =>
    DateFormat.MMMd(locale).format(DateTime.fromMillisecondsSinceEpoch(seconds * 1000));

/// Home's one row for a declined charge: a red card icon, what happened, and a tap that updates it.
///
/// Shown only while the subscription response carries a payment issue (the plan's Stripe
/// subscription is past_due or unpaid with an open invoice) and subscription UI is allowed.
/// A declined first charge after a free trial has its own line (the plan did not start) and
/// only Update; it offers the monthly switch only in the `auto_monthly` arm of the
/// `yearly-decline-step-down` test. In that arm, once the server announced that it will move the
/// plan to monthly by itself, the line says so: the yearly amount that failed, the date, the monthly
/// amount and the two ways out. The row reports the account's arm as the test's exposure.
/// Update opens Stripe's billing portal, where the card is changed and the invoice paid; on
/// return the subscription is fetched again, so a paid invoice removes the row. A declined yearly
/// renewal also offers Switch to Monthly: tapping the row then asks which, and the switch to the
/// same plan at its monthly price is confirmed in its own sheet.
/// A renewal in grace still has paid access. On a Play build the row stays neutral and opens nothing.
class PaymentIssueRow extends StatefulWidget {
  const PaymentIssueRow({super.key, this.portalPage, this.applyMonthlySwitch, this.invoiceOnly = false});

  /// The plans sheet resolves an existing invoice without enrolling another offer.
  final bool invoiceOnly;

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
    // Grace can end without changing the payment issue. Watch access and the Play gate too.
    final (issue, playBuild, hasPaidPlan) = context.select<UsageProvider?, (PaymentIssue?, bool, bool)>(
      (usage) => usage?.showSubscriptionUI == true
          ? (
              usage?.subscription?.paymentIssue,
              usage?.buysThroughPlay == true,
              usage?.subscription?.subscription.plan.isPaid == true
            )
          : (null, false, false),
    );
    if (issue == null) {
      _shownIssue = null;
      return const SizedBox.shrink();
    }
    // A build that sells through Google Play opens no Stripe page and offers no charged switch.
    final offer = playBuild || widget.invoiceOnly || !issue.offersMonthlySwitch ? null : issue.monthlySwitch;
    final trialCharge = issue.isTrialChargeDeclined ? 1 : null;
    final test = widget.invoiceOnly ? null : issue.autoMonthly;
    if (_shownIssue != issue) {
      _shownIssue = issue;
      final monthlyShown = offer != null;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _shownIssue == issue) {
          const TypedEvents().emit(SubscriptionPaymentIssueShown(trialChargeDeclined: trialCharge));
          if (monthlyShown) const TypedEvents().emit(const SubscriptionPaymentIssueMonthlyShown());
          if (test != null) paymentIssueRecordExposure(PaymentIssueAutoMonthly.experimentKey, test.arm);
        }
      });
    }
    final l10n = context.l10n;
    final plans = context.read<UsageProvider>().subscription?.availablePlans ?? const <SubscriptionPlan>[];
    final planName = planDisplayName(issue.plan, plans, l10n);
    final inGrace = issue.status == 'past_due' && hasPaidPlan && !issue.isTrialChargeDeclined;
    // A Play build keeps its one neutral line: it names no price and no way to pay.
    final String message;
    if (playBuild) {
      message = inGrace ? planName : l10n.playStripePlanPaused(planName);
    } else if (test != null && test.announcesMove) {
      final notice = l10n.paymentDeclinedAutoMonthlyMessage(
        formatBillingPrice(test.yearlyAmount!, test.currency!),
        shortLocalDate(test.moveNotBefore!, l10n.localeName),
        formatBillingPrice(test.monthlyAmount!, test.currency!),
        declinedPlanCancelPath(l10n),
      );
      // Keep the scheduled charge visible on Home, even when there is no switch offer to tap.
      message = inGrace ? '${l10n.paymentDeclinedKeepPlanMessage(planName)}\n$notice' : notice;
    } else if (inGrace) {
      message = l10n.paymentDeclinedKeepPlanMessage(planName);
    } else if (offer != null) {
      message = l10n.paymentDeclinedMonthlyMessage(planName, formatBillingPrice(offer.amount, offer.currency));
    } else if (issue.isTrialChargeDeclined) {
      message = l10n.trialChargeDeclinedMessage;
    } else {
      message = l10n.paymentDeclinedMessage(planName);
    }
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

  /// A declined yearly charge has two ways back: update the card, or switch to the monthly price.
  Future<void> _chooseAction(BuildContext context, PaymentIssue issue, String message) {
    final l10n = context.l10n;
    final trialCharge = issue.isTrialChargeDeclined ? 1 : null;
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
              _openPortal(context, trialCharge);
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
  final account = usage.accountSession;
  final url = (await usage.openCustomerPortal())?['url'];
  if (usage.accountSession != account || usage.buysThroughPlay) return;
  if (url == null || url.isEmpty) {
    if (context.mounted) OmiFeedback.error(context, l10n.couldNotOpenPaymentSettings);
    return;
  }
  if (!context.mounted) return;
  void onLoaded() =>
      const TypedEvents().emit(SubscriptionPaymentIssuePortalOpened(trialChargeDeclined: trialChargeDeclined));
  await navigator.push(
    omiPageRoute(
      fullWindow: true,
      builder: (_) =>
          portalPage?.call(url, onLoaded) ??
          PaymentWebViewPage(checkoutUrl: url, title: l10n.managePaymentMethod, onLoaded: onLoaded),
    ),
  );
  if (usage.accountSession == account) await usage.fetchSubscription(fresh: true);
}
