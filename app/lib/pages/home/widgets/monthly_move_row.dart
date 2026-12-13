// Home's confirmation after the server moved a declined yearly plan to monthly by itself
// (backend `utils/auto_monthly.py`, the `yearly-decline-step-down` test).

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart' show planSettingsPath, shortLocalDate;
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart' show SettingsDestination;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Where refunds are asked for; the copy names it because the app has no refund screen.
const monthlyMoveRefundEmail = 'help@omi.me';

String _seenKey(String uid) => 'monthlyMoveSeen:$uid';

/// The move still has to be confirmed to this owner on this phone.
bool monthlyMoveDue(MonthlyMove? move, String uid) =>
    move != null && uid.isNotEmpty && SharedPreferencesUtil().getInt(_seenKey(uid)) != move.movedAt;

/// The owner closed the confirmation: it does not come back for this move.
void acknowledgeMonthlyMove(MonthlyMove move, String uid) {
  if (uid.isNotEmpty) unawaited(SharedPreferencesUtil().saveInt(_seenKey(uid), move.movedAt));
}

/// One row: the plan is monthly now, what was charged and when, where to cancel, and where to ask
/// for a refund. It stays until closed (the button or a swipe); a tap opens Plan & Usage.
class MonthlyMoveRow extends StatelessWidget {
  const MonthlyMoveRow({super.key, required this.move, required this.onAnswered});

  final MonthlyMove move;

  /// Called after the owner closed the row, so the slot can show its next prompt.
  final VoidCallback onAnswered;

  void _close() {
    acknowledgeMonthlyMove(move, SharedPreferencesUtil().uid);
    onAnswered();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final message = l10n.monthlyMoveMessage(
      shortLocalDate(move.movedAt, l10n.localeName),
      formatBillingPrice(move.amount, move.currency),
      planSettingsPath(l10n),
      monthlyMoveRefundEmail,
    );
    return HomeRowShell(
      key: const ValueKey('monthly_move_row'),
      tile: HomeRowTile(child: Icon(Icons.check_circle_outline, size: 20, color: OmiColors.success)),
      title: l10n.monthlyMoveTitle,
      // Every word here is the message: title and line wrap in full at any text size.
      titleMaxLines: null,
      subtitleWidget: Text(message, style: HomeRowShell.subtitleStyle),
      semanticsLabel: '${l10n.monthlyMoveTitle}, $message',
      actionTrailing: true,
      onDismiss: _close,
      trailing: OmiIconButton(
        key: const ValueKey('monthly_move_close'),
        label: MaterialLocalizations.of(context).closeButtonTooltip,
        icon: const Icon(Icons.close_rounded, size: 18),
        color: OmiColors.textTertiary,
        onPressed: _close,
      ),
      onTap: () => openSettingsDestination(context, SettingsDestination.planAndUsage),
    );
  }
}
