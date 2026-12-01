// The in-context notification ask: the reader's own latest daily recap, what a daily recap is, and
// one button that turns notifications on (or opens Settings when only Settings can). Home shows it
// once, on the first open after a recap exists while notifications are off.

import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/pages/conversations/widgets/daily_summaries_list.dart';
import 'package:omi/pages/home/widgets/daily_summary_card.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/notifications/recap_notification_ask.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// How the ask closed.
enum RecapNotificationOutcome {
  allowed('allowed'),
  denied('denied'),
  openedSettings('opened_settings'),
  viewRecap('view_recap'),
  notNow('not_now'),
  dismissed('dismissed');

  const RecapNotificationOutcome(this.wireName);

  final String wireName;
}

typedef RecapNotificationTrack = void Function(String event, Map<String, dynamic> properties);

void _platformTrack(String event, Map<String, dynamic> properties) =>
    PlatformManager.instance.analytics.track(event, properties: properties);

Future<bool> _platformRequest() async {
  final allowed = await NotificationService.instance.requestNotificationPermissions();
  if (allowed) {
    SharedPreferencesUtil().notificationsEnabled = true;
    NotificationService.instance.saveNotificationToken();
  }
  return allowed;
}

/// Shows the ask for [check]. An implicit dismissal leaves the ask eligible for a later open.
Future<RecapNotificationOutcome> showRecapNotificationSheet(
  BuildContext context, {
  required RecapNotificationCheck check,
  RecapNotificationTrack track = _platformTrack,
  Future<bool> Function() request = _platformRequest,
  Future<bool> Function() openSettings = openAppSettings,
}) async {
  track('Recap Notification Ask Shown', {'blocked': check.status == OmiPermissionStatus.blocked});
  final outcome = await showOmiSheet<RecapNotificationOutcome>(
        context: context,
        builder: (_) => RecapNotificationSheet(check: check, request: request, openSettings: openSettings),
      ) ??
      RecapNotificationOutcome.dismissed;
  track('Recap Notification Ask Closed', {'outcome': outcome.wireName});
  return outcome;
}

class RecapNotificationSheet extends StatefulWidget {
  const RecapNotificationSheet({super.key, required this.check, required this.request, required this.openSettings});

  final RecapNotificationCheck check;
  final Future<bool> Function() request;
  final Future<bool> Function() openSettings;

  @override
  State<RecapNotificationSheet> createState() => _RecapNotificationSheetState();
}

class _RecapNotificationSheetState extends State<RecapNotificationSheet> {
  bool _asking = false;
  bool _closed = false;

  bool get _blocked => widget.check.status == OmiPermissionStatus.blocked;

  /// The only way out: a second tap while the sheet is closing must not pop Home underneath it.
  void _close(RecapNotificationOutcome outcome) {
    if (_closed || !mounted) return;
    _closed = true;
    Navigator.of(context).pop(outcome);
  }

  Future<void> _turnOn() async {
    if (_asking || _closed) return;
    setState(() => _asking = true);
    RecapNotificationOutcome outcome;
    try {
      if (_blocked) {
        await widget.openSettings();
        outcome = RecapNotificationOutcome.openedSettings;
      } else {
        final allowed = await widget.request();
        outcome = allowed ? RecapNotificationOutcome.allowed : RecapNotificationOutcome.denied;
      }
    } catch (e) {
      // A failed ask never keeps the reader here: it closes like a refusal, and Settings still has
      // the switch (as the onboarding permission steps do).
      Logger.debug('Recap notification ask failed: $e');
      outcome = RecapNotificationOutcome.denied;
    }
    if (outcome == RecapNotificationOutcome.allowed) OmiHaptics.selection();
    _close(outcome);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final DailySummary recap = widget.check.recap;
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const SizedBox(height: OmiSpacing.sm),
          // The card as it sits on Home: on the page colour, so it reads as a card inside the sheet.
          Container(
            padding: const EdgeInsets.symmetric(vertical: OmiSpacing.lg),
            decoration: BoxDecoration(color: OmiColors.surface0, borderRadius: OmiRadius.xlAll),
            child: Center(
              child: DailySummaryCard(
                key: const ValueKey('recap_notification_preview'),
                summary: recap,
                dateLabel: recapDateLabel(context, recap.date),
                onTap: () => _close(RecapNotificationOutcome.viewRecap),
              ),
            ),
          ),
          const SizedBox(height: OmiSpacing.lg),
          Semantics(
            header: true,
            child: Text(l10n.recapNotifyTitle, style: OmiType.title2, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.recapNotifyBody,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(
            key: const ValueKey('recap_notification_turn_on'),
            label: _blocked ? l10n.openSettings : l10n.recapNotifyAllow,
            icon: Icons.notifications_active_outlined,
            expand: true,
            isLoading: _asking,
            onPressed: _asking ? null : _turnOn,
          ),
          const SizedBox(height: OmiSpacing.xs),
          OmiButton.tertiary(
            key: const ValueKey('recap_notification_not_now'),
            label: l10n.notNow,
            expand: true,
            onPressed: _asking ? null : () => _close(RecapNotificationOutcome.notNow),
          ),
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }
}
