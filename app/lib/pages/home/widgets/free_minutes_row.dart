// Home's quiet row for a free Omi owner who has used half, then 70%, of this month's free cloud
// minutes. It says the numbers the limit is enforced with and offers the plans, before the limit
// holds a recording.

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversations/home/home_row_render_observer.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

/// What the row says: this month's used and included cloud minutes, the step the reader crossed,
/// and when the month ends. All of it is the server's answer; the phone only times how long that
/// answer has been on hand.
@immutable
class FreeMinutesWarning {
  const FreeMinutesWarning({
    required this.usedMinutes,
    required this.limitMinutes,
    required this.threshold,
    required this.resetsAt,
    required this.expiresAt,
  });

  /// The percentages of the month's minutes at which the row appears, lowest first.
  static const thresholds = [50, 70];

  final int usedMinutes;
  final int limitMinutes;

  /// The highest of [thresholds] the reader has reached.
  final int threshold;

  /// The end of the usage month these numbers belong to (UTC), as the server gave it.
  final DateTime resetsAt;

  /// That month end on this phone's clock: when the answer was read, plus the time the server said
  /// was left. A phone whose date is wrong still retires the row on time.
  final DateTime expiresAt;

  /// Names the usage month: its end in Unix seconds.
  int get period => resetsAt.millisecondsSinceEpoch ~/ 1000;

  /// The warning the plan on hand calls for, or null.
  ///
  /// The server decides: `free_minutes_warning` is present only for a free owner with no billing
  /// relationship of any kind, with the seconds admission counts and the month they belong to
  /// (`backend/utils/free_minutes_warning.py`). No object, an older server or a failed last read
  /// means no row. Three facts only this phone has still apply: Google Play may have told it this
  /// Google account already used its trial, recordings may be waiting in the cloud, and the build
  /// may sell through Google Play.
  static FreeMinutesWarning? of(UsageProvider? usage) {
    final response = usage?.subscription;
    final readAt = usage?.subscriptionReadAt;
    final age = usage?.subscriptionAge;
    if (usage == null || response == null || readAt == null || age == null || usage.subscriptionStale) return null;
    final offer = response.freeMinutesWarning;
    if (offer == null || !response.trialEligible || response.cloudHeldAudio != null) return null;
    // A build that sells through Google Play shows Play's plans, where a code is entered below
    // Subscribe. No row there: its Upgrade must never put a paid button ahead of a code already bought.
    if (usage.buysThroughPlay) return null;
    final used = offer.usedSeconds;
    final limit = offer.limitSeconds;
    if (limit <= 0 || used <= 0 || used >= limit) return null;
    final resetsAt = _monthEnd(offer.periodEnd);
    // The time the server said was left in the month, counted from when the read was sent on two
    // clocks: the phone's (it keeps running while the app sleeps) and one nobody can set. The
    // server's clock is in whole seconds, so one second comes off: the row never outlives the month.
    final left = Duration(seconds: offer.periodEnd - offer.asOf - 1);
    if (resetsAt == null || left <= Duration.zero || left > const Duration(days: 32)) return null;
    final expiresAt = readAt.add(left);
    final now = clock.now();
    if (age >= left || !now.isBefore(expiresAt) || now.isBefore(readAt.subtract(const Duration(minutes: 1)))) {
      return null;
    }
    final reached = thresholds.where((percent) => used * 100 >= limit * percent);
    final limitMinutes = (limit / 60).round();
    // "1 of 1" says nothing: a limit under two minutes has no warning.
    if (reached.isEmpty || limitMinutes < 2) return null;
    return FreeMinutesWarning(
      // Rounded like the usage screen, but never nothing, and never the full allowance before it is spent.
      usedMinutes: (used / 60).round().clamp(1, limitMinutes - 1),
      limitMinutes: limitMinutes,
      threshold: reached.last,
      resetsAt: resetsAt,
      expiresAt: expiresAt,
    );
  }

  /// The server's month end when it is one: the first instant of a UTC month.
  static DateTime? _monthEnd(int periodEnd) {
    if (periodEnd <= 0) return null;
    final end = DateTime.fromMillisecondsSinceEpoch(periodEnd * 1000, isUtc: true);
    return end.day == 1 && end.hour == 0 && end.minute == 0 && end.second == 0 ? end : null;
  }

  /// An Omi is among the wearables saved on this phone, whichever one is selected now, or one of
  /// [conversations] came from an Omi (the same account on another phone). An account with
  /// neither is not a known owner.
  static bool ownsOmi(Iterable<ServerConversation>? conversations) =>
      SharedPreferencesUtil().btDevices.any((device) => device.type.analyticsVendor == 'omi') ||
      (conversations?.any(ValueMomentPaywall.capturedByOmi) ?? false);

  static String _answeredKey(String uid) => 'freeMinutesWarningAnswered:$uid';

  /// Answers of this app session by account: (month, step). They apply at once, whatever the disk does.
  static final Map<String, (int, int)> _sessionAnswers = {};

  /// What this session knows to be on disk by account: read once, then only what a write confirmed.
  /// The preferences cache is not that: it takes a value before the disk does.
  static final Map<String, (int, int)?> _onDisk = {};

  /// One write at a time per account, so an older answer can never land after a newer one.
  static final Map<String, Future<bool>> _writes = {};

  /// The later month wins; within a month, the higher step.
  static (int, int)? _newest((int, int)? a, (int, int)? b) {
    if (a == null || b == null) return a ?? b;
    if (a.$1 != b.$1) return a.$1 > b.$1 ? a : b;
    return a.$2 >= b.$2 ? a : b;
  }

  /// The stored answer: (month, step), or null.
  static (int, int)? _stored(String uid) {
    final parts = SharedPreferencesUtil().getString(_answeredKey(uid)).split(':');
    final month = parts.length == 2 ? int.tryParse(parts[0]) : null;
    final step = parts.length == 2 ? int.tryParse(parts[1]) : null;
    return month == null || step == null ? null : (month, step);
  }

  /// The highest step this account answered in this warning's month, on this phone.
  int get answeredThreshold {
    final uid = SharedPreferencesUtil().uid;
    final answers = [_sessionAnswers[uid], _stored(uid)].whereType<(int, int)>().where((a) => a.$1 == period);
    return answers.fold(0, (highest, answer) => math.max(highest, answer.$2));
  }

  /// Whether the row may show now: the account owns an Omi ([ownsOmi]), Omi still transcribes in
  /// the cloud (no Custom STT or phone choice), no automatic Home trial offer is waiting its turn,
  /// no paywall appeared within [PaywallPacing.window], and this step was not answered this month.
  bool due({required bool ownsOmi}) {
    final prefs = SharedPreferencesUtil();
    if (!ownsOmi || prefs.customSttConfig.isEnabled) return false;
    if (prefs.homeTrialSheetPending || PaywallPacing.shownRecently()) return false;
    return answeredThreshold < threshold;
  }

  /// Upgrade or Dismiss: this step stays away for the rest of its month; a higher one still shows.
  /// The answer holds for this session at once and is then stored by account and month. Writes
  /// for an account run one after another and each stores the newest answer known by then, so a
  /// slow or failed write of 50% can never replace a stored 70% or a later month. False when the
  /// phone could not store it.
  Future<bool> answer() {
    final uid = SharedPreferencesUtil().uid;
    _onDisk.putIfAbsent(uid, () => _stored(uid));
    _sessionAnswers[uid] = _newest(_sessionAnswers[uid], (period, threshold))!;
    return _writes[uid] = (_writes[uid] ?? Future.value(true)).then((_) => _store(uid));
  }

  static Future<bool> _store(String uid) async {
    for (var attempt = 0; attempt < 2; attempt++) {
      // Looked up again before every attempt: a later answer may have arrived while this one waited.
      final newest = _newest(_sessionAnswers[uid], _onDisk[uid]);
      if (newest == null || newest == _onDisk[uid]) return true;
      if (await SharedPreferencesUtil().saveString(_answeredKey(uid), '${newest.$1}:${newest.$2}')) {
        _onDisk[uid] = newest;
        // A later answer taken during the write is stored by the write queued behind this one.
        return true;
      }
    }
    Logger.debug('Free minutes warning: the answer was not stored and holds for this session only');
    return false;
  }

  @visibleForTesting
  static void resetSession() {
    _sessionAnswers.clear();
    _onDisk.clear();
    _writes.clear();
  }

  @override
  bool operator ==(Object other) =>
      other is FreeMinutesWarning &&
      other.usedMinutes == usedMinutes &&
      other.limitMinutes == limitMinutes &&
      other.threshold == threshold &&
      other.resetsAt == resetsAt &&
      other.expiresAt == expiresAt;

  @override
  int get hashCode => Object.hash(usedMinutes, limitMinutes, threshold, resetsAt, expiresAt);
}

/// "150 of 300 free minutes used", the day they start again, Upgrade and a close X.
///
/// `HomePromptSlot` decides when it shows ([FreeMinutesWarning.of] and [FreeMinutesWarning.due]), so it
/// never shares Home with another prompt. Upgrade opens the plans sheet: existing prices only. Both
/// answers put this step away for the month.
class FreeMinutesRow extends StatefulWidget {
  const FreeMinutesRow({
    super.key,
    required this.warning,
    required this.onAnswered,
    this.homeActive = true,
    this.openPlans,
  });

  final FreeMinutesWarning warning;

  /// The reader tapped Upgrade or the X: the slot looks again.
  final VoidCallback onAnswered;

  /// Home is the selected tab. The row is only counted as shown there.
  final bool homeActive;

  /// Opens the plans; tests swap in a fake. Defaults to [open].
  final Future<void> Function(BuildContext context)? openPlans;

  /// The paywall `source` analytics see.
  static const source = 'free_minutes_warning';

  /// Account, month and step already counted as shown in this app session.
  static final Set<String> _shownThisSession = {};

  @visibleForTesting
  static void resetSession() {
    _shownThisSession.clear();
    FreeMinutesWarning.resetSession();
  }

  /// Always the native plans sheet, never an experiment's paywall page: the sheet has a code entry
  /// right above its paid button ("Have a code?" with no card where the server offers it, the
  /// promo code field otherwise), for a reader whose Omi came with a year they have not applied.
  static Future<void> open(BuildContext context) => showPlansSheetPrompt(context, source: source);

  @override
  State<FreeMinutesRow> createState() => _FreeMinutesRowState();
}

class _FreeMinutesRowState extends State<FreeMinutesRow> {
  /// One answer per row: a second tap before the row leaves does nothing.
  bool _answered = false;

  /// The step the reader closed with the X. Counted as dismissed once the row has left.
  int? _dismissed;
  ModalRoute<dynamic>? _route;

  String get _shownKey => '${SharedPreferencesUtil().uid}:${widget.warning.period}:${widget.warning.threshold}';

  /// On the screen in front of the reader: Home's tab, the app in the foreground, no page over Home.
  bool get _inFront =>
      mounted &&
      widget.homeActive &&
      WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
      _route?.isCurrent != false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _route = ModalRoute.of(context);
  }

  @override
  void didUpdateWidget(FreeMinutesRow oldWidget) {
    super.didUpdateWidget(oldWidget);
    final old = oldWidget.warning;
    if (old.threshold == widget.warning.threshold && old.period == widget.warning.period) return;
    // A new step or month is a new question, even if it arrives before the answered row has left.
    _countDismissed();
    _answered = false;
  }

  @override
  void dispose() {
    _countDismissed();
    super.dispose();
  }

  /// Once per app session per account, month and step, and only for a row the reader could see.
  void _countShown() {
    if (!_inFront || _answered || !FreeMinutesRow._shownThisSession.add(_shownKey)) return;
    // The session's offer: an automatic paywall waits for a later session.
    PaywallPacing.markHomeOfferSeen();
    const TypedEvents().emit(PlanMinutesWarningShown(threshold: widget.warning.threshold));
  }

  void _countDismissed() {
    final threshold = _dismissed;
    if (threshold == null) return;
    _dismissed = null;
    const TypedEvents().emit(PlanMinutesWarningDismissed(threshold: threshold));
  }

  void _answer({required bool upgrade}) {
    if (_answered) return;
    _answered = true;
    final warning = widget.warning;
    if (upgrade) {
      const TypedEvents().emit(PlanMinutesWarningTapped(threshold: warning.threshold));
    } else {
      _dismissed = warning.threshold;
    }
    // Looked at again at the tap: the plan, the month or the pacing may have changed since the row
    // was built. A row that no longer applies leaves without opening a paywall.
    final current = FreeMinutesWarning.of(context.read<UsageProvider?>());
    final stillOffered = current != null && current.period == warning.period && !PaywallPacing.shownRecently();
    // The row leaves with the answer, so the paywall opens from the navigator, which stays.
    final navigator = Navigator.of(context).context;
    unawaited(warning.answer());
    widget.onAnswered();
    // The row's paywall holds the screen from the tap until it appears: an automatic offer whose
    // turn comes in between does not open over it.
    if (upgrade && stillOffered) {
      unawaited(PaywallPacing.present(() => (widget.openPlans ?? FreeMinutesRow.open)(navigator)));
    }
  }

  static final TextStyle _upgradeStyle = OmiType.subhead.copyWith(fontWeight: FontWeight.w600);

  /// How [text] lays out in [width], as the row will draw it.
  static ({double width, int lines}) _lines(BuildContext context, String text, TextStyle style, double width) {
    final painter = TextPainter(
      text: TextSpan(text: text, style: DefaultTextStyle.of(context).style.merge(style)),
      textDirection: Directionality.of(context),
      textScaler: MediaQuery.textScalerOf(context),
      locale: Localizations.maybeLocaleOf(context),
    )..layout(maxWidth: width);
    final result = (width: painter.width, lines: painter.computeLineMetrics().length);
    painter.dispose();
    return result;
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final warning = widget.warning;
    final bodySize = OmiType.body.fontSize!;
    final largeText = MediaQuery.textScalerOf(context).scale(bodySize) > bodySize * 1.3;
    final title = l10n.freeMinutesUsedTitle(warning.usedMinutes, warning.limitMinutes);
    // The month ends at a UTC midnight: the reader sees the day that is on their phone.
    final resets = l10n.freeMinutesResets(OmiDateFormat.of(context).monthDay(warning.resetsAt.toLocal()));
    final metaStyle = OmiType.footnote.copyWith(color: OmiColors.textSecondary);
    final message = Row(
      children: [
        ExcludeSemantics(
          child: SizedBox.square(
            dimension: HomeRowShell.tileExtent,
            child: Icon(Icons.timelapse_rounded, size: 20, color: OmiColors.textTertiary),
          ),
        ),
        const SizedBox(width: OmiSpacing.sm),
        Expanded(
          child: MergeSemantics(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(title, style: OmiType.body),
                Text(resets, style: metaStyle),
              ],
            ),
          ),
        ),
      ],
    );
    final upgrade = OmiButton.secondary(
      key: const ValueKey('free_minutes_upgrade'),
      label: l10n.upgrade,
      size: OmiButtonSize.compact,
      pill: true,
      // A long label wraps inside its share of the row instead of squeezing the numbers out.
      maxLines: 2,
      onPressed: () => _answer(upgrade: true),
    );
    final dismiss = OmiIconButton(
      key: const ValueKey('free_minutes_dismiss'),
      icon: const Icon(Icons.close_rounded, size: 18),
      label: l10n.dismiss,
      color: OmiColors.textTertiary,
      onPressed: () => _answer(upgrade: false),
    );
    // No card of its own: the row sits on the page, on the lines the cards below keep their content
    // on. The X keeps its 44 pt target; its glyph ends where the cards' content ends.
    const gutter = OmiSpacing.md + 14;
    return HomeRowRenderObserver(
      shouldObserve: () => _inFront && !_answered && !FreeMinutesRow._shownThisSession.contains(_shownKey),
      onComposited: () => WidgetsBinding.instance.addPostFrameCallback((_) => _countShown()),
      child: Padding(
        key: const ValueKey('free_minutes_row'),
        padding: const EdgeInsetsDirectional.fromSTEB(gutter, OmiSpacing.xs, gutter - 13, 0),
        child: LayoutBuilder(
          builder: (context, constraints) {
            // Beside the copy while the sentence stays within two lines and the date on one; a
            // longer language or larger text puts Upgrade under the copy instead of breaking words.
            final labelWidth = _lines(context, l10n.upgrade, _upgradeStyle, double.infinity).width;
            final buttonWidth = labelWidth + OmiSpacing.md * 2 + 2;
            final copyWidth =
                constraints.maxWidth - HomeRowShell.tileExtent - OmiSpacing.sm - OmiSpacing.xs - buttonWidth - 44;
            final beside = !largeText &&
                buttonWidth <= constraints.maxWidth * 0.4 &&
                copyWidth > 0 &&
                _lines(context, title, OmiType.body, copyWidth).lines <= 2 &&
                _lines(context, resets, metaStyle, copyWidth).lines <= 1;
            if (beside) {
              return Row(
                children: [
                  Expanded(child: message),
                  const SizedBox(width: OmiSpacing.xs),
                  upgrade,
                  dismiss,
                ],
              );
            }
            return Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [Expanded(child: message), dismiss],
                ),
                Padding(padding: const EdgeInsetsDirectional.only(end: 13), child: upgrade),
              ],
            );
          },
        ),
      ),
    );
  }
}
