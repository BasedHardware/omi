import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The apps this person pays for, with a way to stop each one. An app's own page is gone once the app is
/// no longer offered, so its subscription must be reachable here. Nothing shows without a subscription.
class AppSubscriptionsSection extends StatefulWidget {
  final Future<List<GeneratedPaidAppSubscription>?> Function() load;
  final Future<Map<String, dynamic>?> Function(String appId) cancel;

  const AppSubscriptionsSection({
    super.key,
    this.load = getPaidAppSubscriptions,
    this.cancel = cancelAppSubscription,
  });

  @override
  State<AppSubscriptionsSection> createState() => _AppSubscriptionsSectionState();
}

class _AppSubscriptionsSectionState extends State<AppSubscriptionsSection> {
  List<GeneratedPaidAppSubscription> _rows = const [];
  String? _cancelling;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final rows = await widget.load();
    if (mounted && rows != null) setState(() => _rows = rows);
  }

  Future<void> _cancel(GeneratedPaidAppSubscription row) async {
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.cancelSubscriptionQuestion,
      message: l10n.cancelSubscriptionKeepAccessMessage,
      confirmLabel: l10n.cancelSubscriptionButton,
      cancelLabel: l10n.keepSubscription,
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _cancelling = row.appId);
    final result = await widget.cancel(row.appId);
    if (!mounted) return;
    final scheduled = result?['cancel_at_period_end'];
    if (result?['status'] == 'success' && scheduled is bool) {
      OmiFeedback.confirm(context, scheduled ? l10n.subscriptionCancelledSuccessfully : l10n.cancelled);
    } else {
      OmiFeedback.error(context, l10n.failedToCancelSubscription);
    }
    await _load();
    if (mounted) setState(() => _cancelling = null);
  }

  @override
  Widget build(BuildContext context) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [for (final row in _rows) _buildRow(context, row)],
      );

  Widget _buildRow(BuildContext context, GeneratedPaidAppSubscription row) {
    final l10n = context.l10n;
    final price = formatBillingPrice(row.amount, row.currency);
    final end = row.currentPeriodEnd;
    final detail = row.ends && end != null
        ? l10n.endsOnDate(OmiDateFormat.of(context).date(DateTime.fromMillisecondsSinceEpoch(end * 1000)))
        : row.interval == 'month'
            ? '$price ${l10n.perMonthLabel}'
            : price;
    return Container(
      key: Key('app_subscription_${row.appId}'),
      margin: const EdgeInsets.only(bottom: OmiSpacing.sm),
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.lgAll,
        border: Border.all(color: OmiColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(row.name, style: OmiType.headline),
          const SizedBox(height: OmiSpacing.xxs),
          Text(detail, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
          if (!row.ends) ...[
            const SizedBox(height: OmiSpacing.sm),
            OmiButton.secondary(
              label: l10n.cancelSubscription,
              size: OmiButtonSize.compact,
              isLoading: _cancelling == row.appId,
              onPressed: _cancelling == null ? () => _cancel(row) : null,
            ),
          ],
        ],
      ),
    );
  }
}
