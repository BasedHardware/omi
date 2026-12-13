// Home's row for a free account whose cloud minutes are used up and that has not said how to
// continue: Omi Pro, or transcribing on this phone. It covers a trial that could not be charged,
// a cancelled plan and the free plan's month, because all three end on the free plan. The row
// stays until the reader chooses. Once the phone has taken over on its own, the same row says so
// until the reader acknowledges it (Nik, 2026-12-12).

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/free_tier_on_device_stt_flag.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/experiments/free_tier_on_device_stt_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

/// What the row asks or says.
enum PlanChoiceKind {
  /// Nothing chosen yet: tap to pick Omi Pro or this phone.
  choose,

  /// The phone transcribes now, without the reader having picked it.
  onPhone,
}

/// The open question of a free account that is out of cloud minutes, or null when there is none.
@immutable
class PlanChoice {
  const PlanChoice({required this.kind, required this.limitMinutes, this.trialChargeDeclined = false});

  final PlanChoiceKind kind;

  /// The plan's monthly cloud minutes, for the title.
  final int limitMinutes;

  /// The first charge after a trial was declined: the plan never started, so this question comes
  /// before the declined-card row, and Upgrade leads to the card.
  final bool trialChargeDeclined;

  /// The allowance reason while a credit pays for the cloud after the plan's minutes are used up.
  static const creditReason = 'support_credit';

  static String _madeKey(String uid) => 'planChoiceMade:$uid';

  /// The reader chose (or acknowledged the phone): the row does not come back for this account.
  static Future<void> markMade() async {
    final prefs = SharedPreferencesUtil();
    if (prefs.uid.isNotEmpty) await prefs.saveBool(_madeKey(prefs.uid), true);
  }

  static PlanChoice? of(UsageProvider? usage) {
    final response = usage?.subscription;
    if (usage == null || response == null || !usage.showSubscriptionUI || usage.subscriptionStale) return null;
    final plan = response.subscription.plan;
    if (plan.isPaid || plan.isUnknown) return null;
    final allowance = response.transcriptionAllowance;
    // Used up: the server asks the phone to transcribe, or a credit still pays for the cloud.
    final spent = SttModeResolver.wantsOnDevice(allowance) ||
        (allowance != null && allowance.isManaged && allowance.reason == creditReason);
    if (!spent) return null;
    final prefs = SharedPreferencesUtil();
    if (prefs.uid.isEmpty || prefs.getBool(_madeKey(prefs.uid))) return null;
    // Without the phone option there is nothing to choose between: the ordinary offers stay in charge.
    if (!FreeTierOnDeviceSttFlag.isEnabled() || FreeTierOnDeviceSttGate.lastKnownKilled) return null;
    final pinned = PhoneTranscriptionChoice.isPinned(prefs);
    // A Custom STT the reader set up themselves already answers the question.
    if (prefs.customSttConfig.isEnabled && !pinned) return null;
    final limitMinutes = (response.transcriptionSecondsLimit / 60).round();
    if (!pinned && limitMinutes <= 0) return null;
    return PlanChoice(
      kind: pinned ? PlanChoiceKind.onPhone : PlanChoiceKind.choose,
      limitMinutes: limitMinutes,
      trialChargeDeclined: response.paymentIssue?.isTrialChargeDeclined ?? false,
    );
  }

  @override
  bool operator ==(Object other) =>
      other is PlanChoice &&
      other.kind == kind &&
      other.limitMinutes == limitMinutes &&
      other.trialChargeDeclined == trialChargeDeclined;

  @override
  int get hashCode => Object.hash(kind, limitMinutes, trialChargeDeclined);
}

class PlanChoiceRow extends StatefulWidget {
  const PlanChoiceRow({super.key, required this.choice, required this.onAnswered, this.openChoice});

  final PlanChoice choice;

  /// The reader chose or acknowledged: the slot looks again.
  final VoidCallback onAnswered;

  /// Opens the choice; tests swap in a fake. Defaults to the free-cap sheet.
  final Future<void> Function(BuildContext context)? openChoice;

  /// The paywall `source` analytics see.
  static const source = 'plan_choice';

  static Future<void> open(BuildContext context) => FreemiumSwitchHandler.openPlanChoice(context, source: source);

  @override
  State<PlanChoiceRow> createState() => _PlanChoiceRowState();
}

class _PlanChoiceRowState extends State<PlanChoiceRow> {
  /// Set while the sheet is open, so a second tap does not open it twice.
  bool _opening = false;

  Future<void> _open() async {
    if (_opening) return;
    _opening = true;
    final acknowledges = widget.choice.kind == PlanChoiceKind.onPhone;
    try {
      await (widget.openChoice ?? PlanChoiceRow.open)(context);
      // Looking at the choice with the phone already transcribing is the acknowledgement.
      if (acknowledges) await PlanChoice.markMade();
    } finally {
      _opening = false;
    }
    if (mounted) widget.onAnswered();
  }

  Future<void> _acknowledge() async {
    await PlanChoice.markMade();
    if (mounted) widget.onAnswered();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final onPhone = widget.choice.kind == PlanChoiceKind.onPhone;
    final title = onPhone ? l10n.transcribingOnThisPhone : l10n.freeCapTitle(widget.choice.limitMinutes);
    final subtitle = onPhone ? l10n.freeCapPhoneSubtitle : l10n.planChoiceRowSubtitle;
    return HomeRowShell(
      key: const ValueKey('plan_choice_row'),
      tile: HomeRowTile(
        child: Icon(
          onPhone ? Icons.phone_iphone_rounded : Icons.timelapse_rounded,
          size: 20,
          color: OmiColors.textPrimary,
        ),
      ),
      title: title,
      titleMaxLines: 2,
      subtitle: subtitle,
      subtitleMaxLines: 2,
      semanticsLabel: '$title, $subtitle',
      trailing: HomeRowShell.chevron(),
      onTap: () => unawaited(_open()),
      // Only the notice can be put away; the open question stays until it is answered.
      onDismiss: onPhone ? () => unawaited(_acknowledge()) : null,
      dismissLabel: l10n.dismiss,
    );
  }
}
