import 'package:flutter/material.dart';

import 'package:omi/pages/settings/trial_ending_reminder_page.dart';
import 'package:omi/ui/ui.dart';

import '../harness.dart';

const _preview = TrialEndingReminderPreview(
  trialEnd: 1798160400,
  trialEndLocalDateTime: 'Dec 24, 2026 at 5:00 PM PST',
  trialEndLocalDate: 'Dec 24, 2026',
  planInterval: 'year',
  firstChargeAmount: 'US\$199',
  recurringTerms: 'US\$269.91 a year',
  monthlyTerms: 'US\$29.99 a month',
  monthlyPriceId: 'price_unlimited_v2_month',
);
const _monthlyPreview = TrialEndingReminderPreview(
  trialEnd: 1798160400,
  trialEndLocalDateTime: 'Dec 24, 2026 at 5:00 PM PST',
  trialEndLocalDate: 'Dec 24, 2026',
  planInterval: 'month',
  firstChargeAmount: 'US\$29.99',
  recurringTerms: 'US\$29.99 a month',
  monthlyTerms: 'US\$29.99 a month',
  monthlyPriceId: null,
);

const _notificationBody = 'Your Omi Pro trial ends Dec 24, 2026 at 5:00 PM PST. '
    'You pay US\$199 on Dec 24, 2026, then US\$269.91 a year.';

Widget _screen(TrialReminderScreenState state, {TrialEndingReminderPreview preview = _preview}) => Scaffold(
      appBar: AppBar(
        leading: const OmiBackButton(),
        title: const Text('Manage your trial'),
      ),
      body: TrialEndingReminderScreen(
        state: state,
        preview: preview,
        failureDate: preview.trialEndLocalDate,
        onRetry: () async {},
        onSwitchToMonthly: () async {},
        onCancel: () async {},
      ),
    );

final trialReminderScenarios = <AuditScenario>[
  AuditScenario(
    id: 'trial-reminder-notification',
    title: 'Three-day trial reminder notification with the discounted first charge',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'FCM notification copy with the actual first annual charge, local date and trial end time',
    run: (audit) async {
      await audit.pump(
        Scaffold(
          backgroundColor: OmiColors.surface0,
          appBar: AppBar(title: const Text('Notification preview')),
          body: Padding(
            padding: const EdgeInsets.all(OmiSpacing.lg),
            child: SingleChildScrollView(
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 220),
                child: TrialEndingNotificationCard(body: _notificationBody),
              ),
            ),
          ),
        ),
      );
      await audit.shot('Reminder notification copy and real example terms');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-loading',
    title: 'Loading current trial and Stripe terms',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'Read-only authenticated preview request is in progress',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.loading));
      await audit.shot('Loading current plan');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-ready',
    title: 'Annual and monthly terms with the trial end date',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state:
        'Eligible annual trial, exact first and recurring amounts, verified monthly amount, switch and cancel actions',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.ready));
      await audit.shot('Plan actions before selection');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-monthly',
    title: 'Monthly trial terms and cancellation only',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'Monthly trial shows its monthly price and Cancel Trial without an interval switch action',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.ready, preview: _monthlyPreview));
      await audit.shot('Monthly terms and Cancel Trial');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-switching',
    title: 'Switch to Monthly request in progress',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'Authenticated switch request is pending; duplicate actions are disabled',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.switching));
      await audit.shot('Switch request pending');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-cancelling',
    title: 'Cancel request in progress',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'Authenticated cancellation request is pending; duplicate actions are disabled',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.cancelling));
      await audit.shot('Cancel request pending');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-switched',
    title: 'Monthly switch confirmed for trial end',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'Switch is confirmed at trial end with no charge today and remaining trial access',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.switched));
      await audit.shot('Monthly switch confirmed');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-cancelled',
    title: 'Trial cancellation confirmed',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'Annual renewal is canceled and trial access continues through the original end',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.cancelled));
      await audit.shot('Trial cancellation confirmed');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-failed',
    title: 'Action could not be confirmed',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'Action failure names the date and says the next charge may still be scheduled',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.failed));
      await audit.shot('Action failure with the next charge date');
    },
  ),
  AuditScenario(
    id: 'trial-reminder-load-failed',
    title: 'Current trial terms unavailable',
    page: 'lib/pages/settings/trial_ending_reminder_page.dart',
    state: 'Read-only preview failed or the trial is stale; retry is offered without a billing action',
    run: (audit) async {
      await audit.pump(_screen(TrialReminderScreenState.loadFailed));
      await audit.shot('Terms unavailable with retry');
    },
  ),
];
