import 'dart:async';

// This page presents the live terms for an annual trial ending soon.
// Every plan action is bound to the exact trial end returned by the preview.
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import 'package:omi/backend/http/api/payment.dart' as payment_api;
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
    required this.annualFirstChargeTerms,
    required this.monthlyTerms,
    required this.monthlyPriceId,
  });

  final int trialEnd;
  final String trialEndLocalDateTime;
  final String trialEndLocalDate;
  final String annualFirstChargeTerms;
  final String monthlyTerms;
  final String monthlyPriceId;

  static TrialEndingReminderPreview? fromJson(Map<String, dynamic>? json) {
    if (json == null ||
        json['trial_end'] is! int ||
        json['trial_end_local_datetime'] is! String ||
        json['trial_end_local_date'] is! String ||
        json['annual_first_charge_terms'] is! String ||
        json['monthly_terms'] is! String ||
        json['monthly_price_id'] is! String) {
      return null;
    }
    return TrialEndingReminderPreview(
      trialEnd: json['trial_end'] as int,
      trialEndLocalDateTime: json['trial_end_local_datetime'] as String,
      trialEndLocalDate: json['trial_end_local_date'] as String,
      annualFirstChargeTerms: json['annual_first_charge_terms'] as String,
      monthlyTerms: json['monthly_terms'] as String,
      monthlyPriceId: json['monthly_price_id'] as String,
    );
  }
}

typedef TrialReminderPreviewLoader = Future<Map<String, dynamic>?> Function(int trialEnd);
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

  String get _fallbackDate => DateFormat('MMM d, y').format(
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
      final preview = TrialEndingReminderPreview.fromJson(response);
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
    if (preview == null) return;
    setState(() => _state = TrialReminderScreenState.switching);
    try {
      final result = await payment_api.upgradeSubscription(
        priceId: preview.monthlyPriceId,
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
        appBar: AppBar(
          leading: const OmiBackButton(),
          title: const Text('Manage your trial'),
        ),
        body: TrialEndingReminderScreen(
          state: _state,
          preview: _preview,
          failureDate: _preview?.trialEndLocalDate ?? _fallbackDate,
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
    if (state == TrialReminderScreenState.loading) {
      return const Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            CircularProgressIndicator(),
            SizedBox(height: 16),
            Text('Loading your plan…'),
          ],
        ),
      );
    }
    if (state == TrialReminderScreenState.loadFailed || preview == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(OmiSpacing.xl),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(
                Icons.refresh_rounded,
                color: OmiColors.textSecondary,
                size: 32,
              ),
              const SizedBox(height: OmiSpacing.md),
              Text(
                'We couldn’t load your current plan. Refresh to check whether the trial has changed.',
                textAlign: TextAlign.center,
                style: OmiType.body.copyWith(color: OmiColors.textSecondary),
              ),
              const SizedBox(height: OmiSpacing.lg),
              OmiButton.secondary(
                label: 'Try Again',
                onPressed: onRetry,
                size: OmiButtonSize.compact,
              ),
            ],
          ),
        ),
      );
    }

    final facts = preview!;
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
          'Your Omi Pro trial ends ${facts.trialEndLocalDateTime}.',
          style: OmiType.headline.copyWith(color: OmiColors.textPrimary),
        ),
        const SizedBox(height: OmiSpacing.lg),
        _TermsCard(
          title: 'Annual',
          detail: '${facts.annualFirstChargeTerms} on ${facts.trialEndLocalDate}.',
        ),
        const SizedBox(height: OmiSpacing.md),
        _TermsCard(
          title: 'Monthly',
          detail: '${facts.monthlyTerms}, starting ${facts.trialEndLocalDate}.',
        ),
        const SizedBox(height: OmiSpacing.md),
        Container(
          padding: const EdgeInsets.all(OmiSpacing.md),
          decoration: BoxDecoration(
            color: OmiColors.surface1,
            borderRadius: OmiRadius.lgAll,
          ),
          child: Text(
            'No charge today. Your current Omi Pro trial access continues through ${facts.trialEndLocalDateTime}.',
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
            text:
                'We couldn’t confirm the change. Check your plan status or try again; the annual charge may still be scheduled for $failureDate.',
          ),
        ],
        if (finished) ...[
          const SizedBox(height: OmiSpacing.md),
          _StatusMessage(
            icon: Icons.check_circle_outline_rounded,
            color: OmiColors.success,
            text: state == TrialReminderScreenState.switched
                ? 'Your plan will switch to Monthly at the end of your trial. No charge today. Your trial access continues through ${facts.trialEndLocalDateTime}.'
                : 'Your trial is canceled. You won’t be charged for the annual plan, and your Omi Pro access continues through ${facts.trialEndLocalDateTime}.',
          ),
        ],
        if (!finished) ...[
          const SizedBox(height: OmiSpacing.lg),
          OmiButton(
            label: 'Switch to Monthly',
            onPressed: busy ? null : onSwitchToMonthly,
            isLoading: state == TrialReminderScreenState.switching,
            expand: true,
          ),
          const SizedBox(height: OmiSpacing.sm),
          OmiButton.secondary(
            label: 'Cancel',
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
        padding: const EdgeInsets.all(OmiSpacing.md),
        decoration: BoxDecoration(
          color: OmiColors.surface1,
          borderRadius: OmiRadius.lgAll,
          border: Border.all(color: OmiColors.border),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Container(
              width: 38,
              height: 38,
              decoration: BoxDecoration(
                color: OmiColors.surface2,
                borderRadius: OmiRadius.mdAll,
              ),
              child: Icon(
                Icons.notifications_none_rounded,
                color: OmiColors.textPrimary,
                size: 21,
              ),
            ),
            const SizedBox(width: OmiSpacing.md),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Omi',
                    style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                  ),
                  const SizedBox(height: 3),
                  Text(
                    'Your Omi Pro trial ends in 2 days',
                    style: OmiType.subhead.copyWith(
                      color: OmiColors.textPrimary,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    body,
                    style: OmiType.footnote.copyWith(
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
