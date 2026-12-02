// Home's quiet row for a free Omi owner who has used half, then 70%, of this month's free cloud
// minutes. It says the two numbers the usage screen shows and offers the plans, before the limit
// holds a recording.

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/on_device/on_device_settings_page.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

/// What the row says: this month's used and included cloud minutes, and the step the reader crossed.
@immutable
class FreeMinutesWarning {
  const FreeMinutesWarning({required this.usedMinutes, required this.limitMinutes, required this.threshold});

  /// The percentages of the month's minutes at which the row appears, lowest first.
  static const thresholds = [50, 70];

  final int usedMinutes;
  final int limitMinutes;

  /// The highest of [thresholds] the reader has reached.
  final int threshold;

  /// The warning the last subscription read calls for, or null. Only a free plan that still spends
  /// cloud minutes: not paid or trialing (those are paid plans), not prepaid, no declined renewal (it
  /// shows as Free and has its own row), not unlimited through the reader's own key, and not at the
  /// limit, where the held-recording row and the cap offer take over. The numbers are the ones the
  /// usage screen shows, from the same two fields.
  static FreeMinutesWarning? of(UsageProvider? usage) {
    final response = usage?.subscription;
    if (usage == null || response == null || !usage.showSubscriptionUI) return null;
    final subscription = response.subscription;
    if (subscription.plan != PlanType.basic || subscription.prepaid || response.paymentIssue != null) return null;
    final allowance = response.transcriptionAllowance;
    if (allowance != null && (!allowance.isManaged || allowance.remainingSeconds == null)) return null;
    final used = response.transcriptionSecondsUsed;
    final limit = response.transcriptionSecondsLimit;
    if (limit <= 0 || used >= limit) return null;
    final reached = thresholds.where((percent) => used * 100 >= limit * percent);
    if (reached.isEmpty) return null;
    final limitMinutes = (limit / 60).round();
    return FreeMinutesWarning(
      // Rounded like the usage screen, but never the full allowance before it is spent.
      usedMinutes: math.min((used / 60).round(), limitMinutes - 1),
      limitMinutes: limitMinutes,
      threshold: reached.last,
    );
  }

  static String get _answeredKey => 'freeMinutesWarningAnswered:${SharedPreferencesUtil().uid}';

  /// The usage month the server counts in (UTC), as the free-cap sheet keys it.
  static String _month() {
    final now = clock.now().toUtc();
    return '${now.year}-${now.month}';
  }

  /// Whether the row may show now: an Omi is paired, Omi still transcribes in the cloud (no Custom STT
  /// or phone choice), no paywall appeared within [PaywallPacing.window], and the reader has not
  /// answered this step this month.
  bool get due {
    final prefs = SharedPreferencesUtil();
    if (PaywallPacing.shownRecently() || prefs.customSttConfig.isEnabled) return false;
    final device = prefs.btDevice;
    if (device.id.isEmpty || device.type.analyticsVendor != 'omi') return false;
    final answered = prefs.getString(_answeredKey).split(':');
    return !(answered.length == 2 && answered[0] == _month() && (int.tryParse(answered[1]) ?? 0) >= threshold);
  }

  /// Upgrade or Dismiss: this step stays away for the rest of the month; a higher one still shows.
  Future<void> answer() => SharedPreferencesUtil().saveString(_answeredKey, '${_month()}:$threshold');

  @override
  bool operator ==(Object other) =>
      other is FreeMinutesWarning &&
      other.usedMinutes == usedMinutes &&
      other.limitMinutes == limitMinutes &&
      other.threshold == threshold;

  @override
  int get hashCode => Object.hash(usedMinutes, limitMinutes, threshold);
}

/// "You've used 150 of 300 free minutes", when they start again, Upgrade and a close X.
///
/// `HomePromptSlot` decides when it shows ([FreeMinutesWarning.of] and [FreeMinutesWarning.due]), so it
/// never shares Home with another prompt. Upgrade opens the paywall the live arm picks through
/// [PaywallRouter] (the trial page only for a reader who can still start a trial), else the plans
/// sheet: existing prices only. Both answers put this step away for the month.
class FreeMinutesRow extends StatefulWidget {
  const FreeMinutesRow({super.key, required this.warning, required this.onAnswered, this.openPlans});

  final FreeMinutesWarning warning;

  /// The reader tapped Upgrade or the X and the answer is stored: the slot looks again.
  final VoidCallback onAnswered;

  /// Opens the plans; tests swap in a fake. Defaults to [open].
  final Future<void> Function(BuildContext context)? openPlans;

  /// The paywall `source` analytics see.
  static const source = 'free_minutes_warning';

  static final Set<int> _shownThisSession = {};

  @visibleForTesting
  static void resetSession() => _shownThisSession.clear();

  static Future<void> open(BuildContext context) async {
    if (await PaywallRouter.openVariant(context, source: source)) return;
    if (!context.mounted) return;
    await showPlansSheetPrompt(context, source: source);
  }

  @override
  State<FreeMinutesRow> createState() => _FreeMinutesRowState();
}

class _FreeMinutesRowState extends State<FreeMinutesRow> {
  /// One answer per row: a second tap before the row leaves does nothing.
  bool _answered = false;

  @override
  void initState() {
    super.initState();
    _countShown();
  }

  @override
  void didUpdateWidget(FreeMinutesRow oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.warning.threshold == widget.warning.threshold) return;
    // A new step is a new question, even if it arrives before the answered row has left.
    _answered = false;
    _countShown();
  }

  /// Once per app session per step, not per rebuild or remount.
  void _countShown() {
    final threshold = widget.warning.threshold;
    if (FreeMinutesRow._shownThisSession.add(threshold)) {
      const TypedEvents().emit(PlanMinutesWarningShown(threshold: threshold));
    }
  }

  void _answer({required bool upgrade}) {
    if (_answered) return;
    _answered = true;
    final threshold = widget.warning.threshold;
    const events = TypedEvents();
    upgrade
        ? events.emit(PlanMinutesWarningTapped(threshold: threshold))
        : events.emit(PlanMinutesWarningDismissed(threshold: threshold));
    // The row leaves with the answer, so the paywall opens from the navigator, which stays.
    final navigator = Navigator.of(context).context;
    unawaited(widget.warning.answer());
    widget.onAnswered();
    if (upgrade) unawaited((widget.openPlans ?? FreeMinutesRow.open)(navigator));
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final warning = widget.warning;
    final headlineSize = OmiType.headline.fontSize!;
    final largeText = MediaQuery.textScalerOf(context).scale(headlineSize) > headlineSize * 1.3;
    final message = Row(
      children: [
        ExcludeSemantics(
          child: SizedBox.square(
            dimension: 10,
            child: DecoratedBox(decoration: BoxDecoration(color: OmiColors.textTertiary, shape: BoxShape.circle)),
          ),
        ),
        const SizedBox(width: OmiSpacing.sm),
        Expanded(
          child: MergeSemantics(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(l10n.freeMinutesUsedTitle(warning.usedMinutes, warning.limitMinutes), style: OmiType.headline),
                Text(
                  l10n.freeMinutesResets(OmiDateFormat.of(context).date(onDeviceUsageResetsOn(clock.now()))),
                  style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                ),
              ],
            ),
          ),
        ),
      ],
    );
    final upgrade = OmiButton(
      key: const ValueKey('free_minutes_upgrade'),
      label: l10n.upgrade,
      size: OmiButtonSize.compact,
      pill: true,
      onPressed: () => _answer(upgrade: true),
    );
    final dismiss = OmiIconButton(
      key: const ValueKey('free_minutes_dismiss'),
      icon: const Icon(Icons.close_rounded, size: 18),
      label: l10n.dismiss,
      color: OmiColors.textTertiary,
      onPressed: () => _answer(upgrade: false),
    );
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 0),
      child: DecoratedBox(
        key: const ValueKey('free_minutes_row'),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.xlAll),
        child: Padding(
          // The X keeps its 44 pt target; its glyph sits as far from the edge as the text does.
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, 0, OmiSpacing.sm),
          child: largeText
              ? Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [Expanded(child: message), dismiss],
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                    Padding(padding: const EdgeInsets.only(right: OmiSpacing.md), child: upgrade),
                  ],
                )
              : Row(children: [Expanded(child: message), const SizedBox(width: OmiSpacing.sm), upgrade, dismiss]),
        ),
      ),
    );
  }
}
