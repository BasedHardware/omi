import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The apps this person pays for, with a way to stop each one. An app's own page is gone once the app is
/// no longer offered, so its subscription must be reachable here. Nothing shows without a subscription; a list
/// that could not be read says so.
class AppSubscriptionsSection extends StatefulWidget {
  final Future<ApiResult<List<GeneratedPaidAppSubscription>>> Function() load;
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
  bool _unread = false;
  String? _cancelling;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final result = await widget.load();
    if (!mounted) return;
    setState(() {
      switch (result) {
        case ApiSuccess(:final data):
          _rows = data;
          _unread = false;
        case ApiFailure(:final problem):
          // An older server does not have this list at all.
          _unread = problem.kind != ApiProblemKind.notFound;
      }
    });
  }

  Future<void> _cancel(GeneratedPaidAppSubscription row) async {
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.cancelSubscriptionQuestion,
      // Only what is true of the billing: an app that is gone gives no access until then.
      message: _endsOn(row.currentPeriodEnd),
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
      OmiFeedback.confirm(context, l10n.cancelled);
      // The confirmed answer, not a new read: the list can lag a moment behind it.
      setState(() {
        _rows = [
          for (final other in _rows)
            if (other.appId != row.appId)
              other
            else if (scheduled)
              GeneratedPaidAppSubscription.fromJson({
                ...row.toJson(),
                'ends': true,
                'current_period_end': result?['current_period_end'] ?? row.currentPeriodEnd,
              }),
        ];
      });
    } else {
      OmiFeedback.error(context, l10n.failedToCancelSubscription);
      await _load();
    }
    if (mounted) setState(() => _cancelling = null);
  }

  String? _endsOn(int? seconds) => seconds == null
      ? null
      : context.l10n.endsOnDate(OmiDateFormat.of(context).date(DateTime.fromMillisecondsSinceEpoch(seconds * 1000)));

  @override
  Widget build(BuildContext context) {
    if (_rows.isEmpty && !_unread) return const SizedBox.shrink();
    final l10n = context.l10n;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        OmiSectionHeader(l10n.appSubscriptions),
        for (final row in _rows) _buildRow(context, row),
        if (_unread) ...[
          Semantics(
            liveRegion: true,
            child: Text(
              l10n.couldNotLoadAppSubscriptions,
              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
            ),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Align(
            alignment: AlignmentDirectional.centerStart,
            child: OmiButton.secondary(label: l10n.tryAgain, size: OmiButtonSize.compact, onPressed: _load),
          ),
          const SizedBox(height: OmiSpacing.sm),
        ],
      ],
    );
  }

  Widget _buildRow(BuildContext context, GeneratedPaidAppSubscription row) {
    final l10n = context.l10n;
    final price = formatBillingPrice(row.amount, row.currency);
    final end = row.ends ? _endsOn(row.currentPeriodEnd) : null;
    final detail = end ?? (row.interval == 'month' ? '$price ${l10n.perMonthLabel}' : price);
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
