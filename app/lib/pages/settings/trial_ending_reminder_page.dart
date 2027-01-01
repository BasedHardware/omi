import 'dart:async';

// This page presents the live terms for a trial ending soon.
// Every plan action is bound to the exact trial end returned by the preview.
import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/payment.dart' as payment_api;
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/ui/ui.dart';

enum TrialReminderScreenState {
  loading,
  ready,
  switching,
  cancelling,
  switched,
  cancelled,
  failed,
  loadFailed,
}

class TrialEndingReminderPreview {
  const TrialEndingReminderPreview({
    required this.trialEnd,
    required this.trialEndLocalDateTime,
    required this.trialEndLocalDate,
    required this.planInterval,
    required this.firstChargeAmount,
    required this.recurringTerms,
    required this.monthlyTerms,
    required this.monthlyPriceId,
  });

  final int trialEnd;
  final String trialEndLocalDateTime;
  final String trialEndLocalDate;
  final String planInterval;
  final String? firstChargeAmount;
  final String? recurringTerms;
  final String? monthlyTerms;
  final String? monthlyPriceId;

  static TrialEndingReminderPreview fromResponse(wire.GeneratedTrialEndingReminderPreviewResponse response) {
    return TrialEndingReminderPreview(
      trialEnd: response.trialEnd,
      trialEndLocalDateTime: response.trialEndLocalDatetime,
      trialEndLocalDate: response.trialEndLocalDate,
      planInterval: response.planInterval,
      firstChargeAmount: response.firstChargeAmount,
      recurringTerms: response.recurringTerms,
      monthlyTerms: response.monthlyTerms,
      monthlyPriceId: response.monthlyPriceId,
    );
  }
}

typedef TrialReminderPreviewLoader = Future<wire.GeneratedTrialEndingReminderPreviewResponse?> Function(int trialEnd);
typedef TrialReminderAction = Future<bool> Function(TrialEndingReminderPreview preview);

class TrialEndingReminderPage extends StatefulWidget {
  const TrialEndingReminderPage({super.key, required this.expectedTrialEnd});

  final int expectedTrialEnd;

  @override
  State<TrialEndingReminderPage> createState() => _TrialEndingReminderPageState();
}

class _TrialEndingReminderPageState extends State<TrialEndingReminderPage> {
  TrialReminderScreenState _state = TrialReminderScreenState.loading;
  TrialEndingReminderPreview? _preview;

  String _fallbackDate(BuildContext context) => OmiDateFormat.of(context).date(
        DateTime.fromMillisecondsSinceEpoch(
          widget.expectedTrialEnd * 1000,
        ).toLocal(),
      );

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load() async {
    if (mounted) setState(() => _state = TrialReminderScreenState.loading);
    try {
      final response = await payment_api.getTrialEndingReminderPreview(
        expectedTrialEnd: widget.expectedTrialEnd,
      );
      final preview = response == null ? null : TrialEndingReminderPreview.fromResponse(response);
      if (!mounted) return;
      setState(() {
        _preview = preview;
        _state = preview == null ? TrialReminderScreenState.loadFailed : TrialReminderScreenState.ready;
      });
    } catch (_) {
      if (mounted) setState(() => _state = TrialReminderScreenState.loadFailed);
    }
  }

  Future<void> _switchToMonthly() async {
    final preview = _preview;
    if (preview == null || preview.planInterval != 'year' || preview.monthlyPriceId == null) return;
    setState(() => _state = TrialReminderScreenState.switching);
    try {
      final result = await payment_api.upgradeSubscription(
        priceId: preview.monthlyPriceId!,
        expectedTrialEnd: preview.trialEnd,
      );
      if (!mounted) return;
      setState(
        () => _state =
            result?['status'] == 'success' ? TrialReminderScreenState.switched : TrialReminderScreenState.failed,
      );
    } catch (_) {
      if (mounted) setState(() => _state = TrialReminderScreenState.failed);
    }
  }

  Future<void> _cancelTrial() async {
    final preview = _preview;
    if (preview == null) return;
    setState(() => _state = TrialReminderScreenState.cancelling);
    try {
      final cancelled = await payment_api.cancelSubscription(
        expectedTrialEnd: preview.trialEnd,
      );
      if (!mounted) return;
      setState(
        () => _state = cancelled ? TrialReminderScreenState.cancelled : TrialReminderScreenState.failed,
      );
    } catch (_) {
      if (mounted) setState(() => _state = TrialReminderScreenState.failed);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: OmiPageBar(
          leading: const OmiBackButton(),
          title: Text(context.l10n.trialReminderManageTitle),
        ),
        body: TrialEndingReminderScreen(
          state: _state,
          preview: _preview,
          failureDate: _preview?.trialEndLocalDate ?? _fallbackDate(context),
          onRetry: _load,
          onSwitchToMonthly: _switchToMonthly,
          onCancel: _cancelTrial,
        ),
      );
}

/// The rendered screen states are kept independent of network access so the full customer flow can
/// be reviewed in both appearances with the same concrete price and trial date.
class TrialEndingReminderScreen extends StatelessWidget {
  const TrialEndingReminderScreen({
    super.key,
    required this.state,
    this.preview,
    required this.failureDate,
    this.onRetry,
    this.onSwitchToMonthly,
    this.onCancel,
  });

  final TrialReminderScreenState state;
  final TrialEndingReminderPreview? preview;
  final String failureDate;
  final Future<void> Function()? onRetry;
  final Future<void> Function()? onSwitchToMonthly;
  final Future<void> Function()? onCancel;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    if (state == TrialReminderScreenState.loading) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const OmiSpinner(),
            const SizedBox(height: OmiSpacing.md),
            Text(l10n.trialReminderLoading),
          ],
        ),
      );
    }
    if (state == TrialReminderScreenState.loadFailed || preview == null) {
      return LayoutBuilder(
        builder: (context, constraints) => SingleChildScrollView(
          child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: constraints.maxHeight),
            child: Padding(
              padding: const EdgeInsets.all(OmiSpacing.xl),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Icon(
                    Icons.refresh_rounded,
                    color: OmiColors.textSecondary,
                    size: 32,
                  ),
                  const SizedBox(height: OmiSpacing.md),
                  Text(
                    l10n.trialReminderLoadFailure,
                    textAlign: TextAlign.center,
                    style: OmiType.body.copyWith(color: OmiColors.textSecondary),
                  ),
                  const SizedBox(height: OmiSpacing.lg),
                  OmiButton.secondary(
                    label: l10n.tryAgain,
                    onPressed: onRetry,
                    size: OmiButtonSize.compact,
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    final facts = preview!;
    final annualTrial = facts.planInterval == 'year';
    final busy = state == TrialReminderScreenState.switching || state == TrialReminderScreenState.cancelling;
    final finished = state == TrialReminderScreenState.switched || state == TrialReminderScreenState.cancelled;
    final failed = state == TrialReminderScreenState.failed;
    return ListView(
      padding: const EdgeInsets.fromLTRB(
        OmiSpacing.lg,
        OmiSpacing.lg,
        OmiSpacing.lg,
        OmiSpacing.xl,
      ),
      children: [
        Text(
          l10n.trialReminderHeadline(facts.trialEndLocalDateTime),
          style: OmiType.headline.copyWith(color: OmiColors.textPrimary),
        ),
        const SizedBox(height: OmiSpacing.lg),
        if (annualTrial) ...[
          _TermsCard(
            title: l10n.trialReminderAnnualLabel,
            detail: facts.firstChargeAmount != null && facts.recurringTerms != null
                ? l10n.trialReminderAnnualTerms(
                    facts.firstChargeAmount!, facts.trialEndLocalDate, facts.recurringTerms!)
                : l10n.trialReminderAnnualTermsUnavailable,
          ),
          if (facts.monthlyTerms != null) ...[
            const SizedBox(height: OmiSpacing.md),
            _TermsCard(
              title: l10n.billingMonthly,
              detail: l10n.trialReminderMonthlyRecurringTerms(facts.trialEndLocalDate, facts.monthlyTerms!),
            ),
          ],
        ] else
          _TermsCard(
            title: l10n.billingMonthly,
            detail: facts.firstChargeAmount != null && facts.recurringTerms != null
                ? l10n.trialReminderMonthlyTerms(
                    facts.firstChargeAmount!, facts.trialEndLocalDate, facts.recurringTerms!)
                : facts.recurringTerms != null
                    ? l10n.trialReminderMonthlyRecurringTerms(facts.trialEndLocalDate, facts.recurringTerms!)
                    : l10n.trialReminderMonthlyTermsUnavailable,
          ),
        const SizedBox(height: OmiSpacing.md),
        Container(
          padding: const EdgeInsets.all(OmiSpacing.md),
          decoration: BoxDecoration(
            color: OmiColors.surface1,
            borderRadius: OmiRadius.lgAll,
          ),
          child: Text(
            l10n.trialReminderNoChargeToday(facts.trialEndLocalDateTime),
            style: OmiType.subhead.copyWith(
              color: OmiColors.textSecondary,
              height: 1.4,
            ),
          ),
        ),
        if (failed) ...[
          const SizedBox(height: OmiSpacing.md),
          _StatusMessage(
            icon: Icons.error_outline_rounded,
            color: OmiColors.danger,
            text: l10n.trialReminderActionFailed(failureDate),
          ),
        ],
        if (finished) ...[
          const SizedBox(height: OmiSpacing.md),
          _StatusMessage(
            icon: Icons.check_circle_outline_rounded,
            color: OmiColors.success,
            text: state == TrialReminderScreenState.switched
                ? l10n.trialReminderSwitched(facts.trialEndLocalDateTime)
                : l10n.trialReminderCancelled(facts.trialEndLocalDateTime),
          ),
        ],
        if (!finished) ...[
          const SizedBox(height: OmiSpacing.lg),
          if (annualTrial) ...[
            OmiButton(
              label: l10n.monthlySwitchTitle,
              onPressed: busy ? null : onSwitchToMonthly,
              isLoading: state == TrialReminderScreenState.switching,
              expand: true,
            ),
            const SizedBox(height: OmiSpacing.sm),
          ],
          OmiButton.secondary(
            label: l10n.trialReminderCancelTrial,
            onPressed: busy ? null : onCancel,
            isLoading: state == TrialReminderScreenState.cancelling,
            expand: true,
          ),
        ],
      ],
    );
  }
}

class TrialEndingNotificationCard extends StatelessWidget {
  const TrialEndingNotificationCard({super.key, required this.body});

  final String body;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.all(OmiSpacing.sm),
        decoration: BoxDecoration(
          color: OmiColors.surface1,
          borderRadius: OmiRadius.mdAll,
          border: Border.all(color: OmiColors.border),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Container(
              width: 30,
              height: 30,
              decoration: BoxDecoration(
                color: OmiColors.surface2,
                borderRadius: OmiRadius.smAll,
              ),
              child: Icon(
                Icons.notifications_none_rounded,
                color: OmiColors.textPrimary,
                size: 18,
              ),
            ),
            const SizedBox(width: OmiSpacing.sm),
            Expanded(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    context.l10n.appTitle,
                    style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
                  ),
                  const SizedBox(height: OmiSpacing.xs),
                  Text(
                    context.l10n.trialReminderNotificationTitle,
                    style: OmiType.footnote.copyWith(
                      color: OmiColors.textPrimary,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: OmiSpacing.xs),
                  Text(
                    body,
                    style: OmiType.caption.copyWith(
                      color: OmiColors.textSecondary,
                      height: 1.35,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      );
}

class _TermsCard extends StatelessWidget {
  const _TermsCard({required this.title, required this.detail});

  final String title;
  final String detail;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.all(OmiSpacing.md),
        decoration: BoxDecoration(
          color: OmiColors.surface1,
          borderRadius: OmiRadius.lgAll,
          border: Border.all(color: OmiColors.border),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              title,
              style: OmiType.subhead.copyWith(color: OmiColors.textTertiary),
            ),
            const SizedBox(height: OmiSpacing.xs),
            Text(
              detail,
              style: OmiType.body.copyWith(
                color: OmiColors.textPrimary,
                height: 1.4,
              ),
            ),
          ],
        ),
      );
}

class _StatusMessage extends StatelessWidget {
  const _StatusMessage({
    required this.icon,
    required this.color,
    required this.text,
  });

  final IconData icon;
  final Color color;
  final String text;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.all(OmiSpacing.md),
        decoration: BoxDecoration(
          color: OmiColors.surface1,
          borderRadius: OmiRadius.lgAll,
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(icon, color: color, size: 20),
            const SizedBox(width: OmiSpacing.sm),
            Expanded(
              child: Text(
                text,
                style: OmiType.subhead.copyWith(
                  color: OmiColors.textPrimary,
                  height: 1.4,
                ),
              ),
            ),
          ],
        ),
      );
}
