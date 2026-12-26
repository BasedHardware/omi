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
  int _generation = 0;
  bool _unread = false;
  String? _cancelling;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<bool> _load() async {
    final generation = ++_generation;
    final ApiResult<List<GeneratedPaidAppSubscription>> result;
    try {
      result = await widget.load();
    } on Exception {
      if (mounted && generation == _generation) setState(() => _unread = true);
      return false;
    }
    if (!mounted || generation != _generation) return false;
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
    return result is ApiSuccess;
  }

  String _name(GeneratedPaidAppSubscription row) {
    final duplicate = _rows.any((other) => other.appId != row.appId && other.name == row.name);
    return duplicate ? '${row.name} · ${row.appId}' : row.name;
  }

  Future<void> _cancel(List<GeneratedPaidAppSubscription> purchases) async {
    final row = purchases.first;
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.cancelAllAppSubscriptions(_name(row)),
      message: purchases.length == 1
          ? _endsOn(row.currentPeriodEnd) ?? formatBillingPrice(row.amount, row.currency)
          : purchases.map((p) => _detail(p, showEnd: true)).join('\n'),
      confirmLabel: l10n.cancelSubscriptionButton,
      cancelLabel: l10n.keepSubscription,
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _cancelling = row.appId);
    try {
      final result = await widget.cancel(row.appId);
      if (!mounted) return;
      final scheduled = result?['cancel_at_period_end'];
      if (result?['status'] != 'success' || scheduled is! bool) {
        throw const FormatException('Unconfirmed app cancellation');
      }
      // Ignore reads started before confirmation. DELETE has one date for the whole app and
      // can include an unpaid renewal, so keep only dates confirmed by the purchase list.
      _generation++;
      final updated = [
        for (final other in _rows)
          if (other.appId != row.appId)
            other
          else if (scheduled)
            GeneratedPaidAppSubscription.fromJson({
              ...other.toJson(),
              'ends': true,
            }),
      ];
      setState(() => _rows = updated);
      OmiFeedback.confirm(context, l10n.cancelled);
    } on Exception {
      if (!mounted) return;
      final refreshed = await _load();
      if (!mounted) return;
      if (refreshed && !_rows.any((other) => other.appId == row.appId && !other.ends)) {
        OmiFeedback.confirm(context, l10n.cancelled);
      } else {
        OmiFeedback.error(context, l10n.failedToCancelSubscription);
      }
    } finally {
      if (mounted) setState(() => _cancelling = null);
    }
  }

  String? _endsOn(int? seconds) => seconds == null
      ? null
      : context.l10n.endsOnDate(OmiDateFormat.of(context).date(DateTime.fromMillisecondsSinceEpoch(seconds * 1000)));

  @override
  Widget build(BuildContext context) {
    if (_rows.isEmpty && !_unread) return const SizedBox.shrink();
    final l10n = context.l10n;
    final groups = <String, List<GeneratedPaidAppSubscription>>{};
    for (final row in _rows) {
      (groups[row.appId] ??= []).add(row);
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        OmiSectionHeader(l10n.appSubscriptions),
        for (final purchases in groups.values) _buildRow(context, purchases),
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

  String _detail(GeneratedPaidAppSubscription row, {required bool showEnd}) {
    final price = formatBillingPrice(row.amount, row.currency);
    final end = showEnd ? _endsOn(row.currentPeriodEnd) : null;
    if (end != null) return '$price · $end';
    if (row.ends) return '$price · ${context.l10n.cancelled}';
    return row.interval == 'month' ? '$price ${context.l10n.perMonthLabel}' : price;
  }

  Widget _buildRow(BuildContext context, List<GeneratedPaidAppSubscription> purchases) {
    final l10n = context.l10n;
    final row = purchases.first;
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
          Text(_name(row), style: OmiType.headline),
          const SizedBox(height: OmiSpacing.xxs),
          for (final purchase in purchases)
            Text(
              purchases.length == 1 && purchase.ends && purchase.currentPeriodEnd != null
                  ? _endsOn(purchase.currentPeriodEnd)!
                  : _detail(purchase, showEnd: purchase.ends),
              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
            ),
          if (purchases.any((p) => !p.ends)) ...[
            const SizedBox(height: OmiSpacing.sm),
            OmiButton.secondary(
              label: l10n.cancelSubscription,
              size: OmiButtonSize.compact,
              isLoading: _cancelling == row.appId,
              onPressed: _cancelling == null ? () => _cancel(purchases) : null,
            ),
          ],
        ],
      ),
    );
  }
}
