import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:clock/clock.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/payment.dart' as payment_api;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/capture/widgets/widgets.dart';
import 'package:omi/pages/settings/widgets/plans/plan_display_name.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/yearly_switch_prompt_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Monthly to yearly on the same plan, at the plan's yearly price (backend `utils/yearly_switch.py`).
/// Offered in Plans & Billing and, behind [YearlySwitchPromptGate], in Settings and in Home's prompt
/// slot. The confirm sheet shows Stripe's preview: what is charged today, the plan and the renewal date.
///
/// The server's switch price test (`utils/yearly_switch_price_test.py`) may offer the first year at a
/// lower price (`first_year_amount`) or no offer at all (holdout); every read that names an arm records
/// the PostHog exposure, so all three arms are counted at the same moments.

enum YearlySwitchSurface { home, settings, plans }

typedef YearlySwitchLoader = Future<wire.GeneratedYearlySwitchResponse?> Function({bool preview});

/// The plan-change endpoint's result map (`error`/`status_code` on a refusal), or null.
typedef YearlySwitchApplier = Future<Map<String, dynamic>?> Function({
  required String priceId,
  required int prorationDate,
  required int expectedAmountDue,
  required bool firstYearOffer,
});

Future<Map<String, dynamic>?> _applyYearlySwitch({
  required String priceId,
  required int prorationDate,
  required int expectedAmountDue,
  required bool firstYearOffer,
}) =>
    payment_api.upgradeSubscription(
      priceId: priceId,
      switchNow: true,
      prorationDate: prorationDate,
      expectedAmountDue: expectedAmountDue,
      firstYearOffer: firstYearOffer,
    );

/// Server-assigned arms of the switch price test; registered in `config/feature-flags.yaml`.
const yearlySwitchPriceTestFlag = 'yearly-switch-price-test';

/// Records the PostHog exposure (once per arm per identity). Test seam.
@visibleForTesting
void Function(String key, String arm) yearlySwitchRecordExposure = AnalyticsManager().recordFeatureFlagExposure;

/// Every offer read that names an arm is an exposure, in all three arms alike.
void _exposed(wire.GeneratedYearlySwitchResponse? offer) {
  final arm = offer?.experimentArm;
  if (arm != null && arm.isNotEmpty) yearlySwitchRecordExposure(yearlySwitchPriceTestFlag, arm);
}

/// The first-year price per month, as the rows and the sheet show it (US\$199.00 / 12 = US\$16.58).
int yearlySwitchFirstYearMonthly(int firstYear) => (firstYear / 12).round();

/// What a row says about the offer. The first-year price leads with its per-month equivalent, then
/// one plain line with the yearly charge and the price it renews at; otherwise the yearly saving.
({String? headline, String line}) yearlySwitchOfferText(
    BuildContext context, wire.GeneratedYearlySwitchResponse offer) {
  final l10n = context.l10n;
  final firstYear = offer.firstYearAmount;
  if (firstYear != null && offer.yearlyAmount != null) {
    return (
      headline: l10n.yearlySwitchFirstYearHeadline(
        yearlySwitchMoney(yearlySwitchFirstYearMonthly(firstYear), offer.currency),
      ),
      line: l10n.yearlySwitchFirstYearBilled(
        yearlySwitchMoney(firstYear, offer.currency),
        yearlySwitchMoney(offer.yearlyAmount!, offer.currency),
      ),
    );
  }
  return (headline: null, line: l10n.yearlySwitchRowSavings(yearlySwitchMoney(offer.savingsAmount!, offer.currency)));
}

bool _usablePreview(wire.GeneratedYearlySwitchResponse? offer) =>
    offer != null &&
    offer.eligible &&
    offer.priceId != null &&
    offer.amountDueToday != null &&
    offer.yearlyAmount != null &&
    offer.renewsAt != null &&
    offer.prorationDate != null;

/// A paid, renewing Stripe subscription the offer could apply to; null hides every entry point
/// (also when no [UsageProvider] is in scope).
String? yearlySwitchCandidate(UsageProvider? provider) {
  final sub = provider?.subscription?.subscription;
  if (provider == null || !provider.showSubscriptionUI || sub == null || !sub.plan.isPaid) return null;
  if (sub.status != SubscriptionStatus.active || sub.cancelAtPeriodEnd) return null;
  final id = sub.stripeSubscriptionId;
  return id == null || id.isEmpty ? null : id;
}

/// [minor] units of [currency], exact and unambiguous like every purchase surface ("US$89.97").
String yearlySwitchMoney(int minor, String? currency) => formatBillingPrice(minor, currency ?? 'usd');

/// What the two prompts key their offer on: this account's subscription at its current price, on a
/// build that can start the switch (it charges Stripe, which a build selling through Google Play
/// never does). A switch made anywhere changes the price and another account changes the uid, so
/// neither keeps an answer that was read for something else. Null hides both prompts.
String? _promptKey(UsageProvider? usage) {
  if (usage?.subscription == null) return null;
  final id = yearlySwitchCandidate(usage);
  if (id == null || usage!.buysThroughPlay) return null;
  return '${SharedPreferencesUtil().uid}|$id|${usage.subscription!.subscription.currentPriceId ?? ''}';
}

/// The offer without a preview, read once per app session for a [_promptKey], so Home's row and the
/// Settings row agree and Settings draws its row at once. An unread answer is not kept; a switch
/// forgets them all.
abstract final class YearlySwitchOffers {
  static final Map<String, Future<wire.GeneratedYearlySwitchResponse?>> _reads = {};
  static final Map<String, wire.GeneratedYearlySwitchResponse> _answers = {};
  static int _generation = 0;

  /// The answer already read this session, or null.
  static wire.GeneratedYearlySwitchResponse? peek(String key) => _answers[key];

  static Future<wire.GeneratedYearlySwitchResponse?> of(String key, {YearlySwitchLoader? load}) {
    final known = _answers[key];
    if (known != null) return Future.value(known);
    final generation = _generation;
    return _reads.putIfAbsent(key, () async {
      final offer = await (load ?? payment_api.getYearlySwitch)(preview: false);
      _exposed(offer);
      // A read that began before a switch must not bring the old answer back.
      if (generation != _generation) return offer;
      if (offer != null) _answers[key] = offer;
      unawaited(_reads.remove(key));
      return offer;
    });
  }

  static void clear() {
    _generation++;
    _reads.clear();
    _answers.clear();
  }
}

/// The saving an eligible offer shows, or null when it cannot be offered.
int? _savings(wire.GeneratedYearlySwitchResponse? offer) =>
    offer != null && offer.eligible ? offer.savingsAmount : null;

void _emitShown(YearlySwitchSurface surface) => const TypedEvents()
    .emit(SubscriptionYearlySwitchShown(surface: SubscriptionYearlySwitchShownSurface.values.byName(surface.name)));

void _emitOpened(YearlySwitchSurface surface) => const TypedEvents()
    .emit(SubscriptionYearlySwitchOpened(surface: SubscriptionYearlySwitchOpenedSurface.values.byName(surface.name)));

void _emitFailed(YearlySwitchSurface surface, SubscriptionYearlySwitchFailedReason reason) =>
    const TypedEvents().emit(SubscriptionYearlySwitchFailed(
        surface: SubscriptionYearlySwitchFailedSurface.values.byName(surface.name), reason: reason));

/// Opens the confirm sheet; resolves true once the reader is on yearly.
Future<bool> showYearlySwitchSheet(
  BuildContext context, {
  required YearlySwitchSurface surface,
  YearlySwitchLoader? load,
  YearlySwitchApplier? apply,
}) async {
  _emitOpened(surface);
  var switched = false;
  await showOmiSheet<void>(
    context: context,
    title: context.l10n.yearlySwitchTitle,
    builder: (_) => YearlySwitchSheet(surface: surface, load: load, apply: apply, onSwitched: () => switched = true),
  );
  if (switched) YearlySwitchOffers.clear();
  return switched;
}

/// The confirm step. Loads Stripe's preview, then switches at the previewed proration date for the
/// previewed amount only, so the charge is the one on screen. A declined card changes nothing: the
/// reader stays on monthly. After any failure the next tap re-previews before it charges.
class YearlySwitchSheet extends StatefulWidget {
  const YearlySwitchSheet({super.key, required this.surface, this.load, this.apply, this.onSwitched});

  final YearlySwitchSurface surface;
  final YearlySwitchLoader? load;
  final YearlySwitchApplier? apply;
  final VoidCallback? onSwitched;

  @override
  State<YearlySwitchSheet> createState() => _YearlySwitchSheetState();
}

class _YearlySwitchSheetState extends State<YearlySwitchSheet> {
  wire.GeneratedYearlySwitchResponse? _offer;
  bool _loading = true;
  bool _unavailable = false;
  bool _switching = false;
  bool _done = false;
  // The last attempt failed: its preview (and the idempotency key bound to it) is spent.
  bool _stale = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    final offer = await (widget.load ?? payment_api.getYearlySwitch)(preview: true);
    if (!mounted) return;
    final usable = _usablePreview(offer);
    final refused = offer != null && !offer.eligible && offer.reason != 'unavailable';
    if (!usable) {
      _emitFailed(
        widget.surface,
        refused
            ? SubscriptionYearlySwitchFailedReason.refused
            : SubscriptionYearlySwitchFailedReason.previewUnavailable,
      );
    }
    setState(() {
      _loading = false;
      _offer = usable ? offer : null;
      _unavailable = refused;
    });
  }

  Future<void> _switch() async {
    var offer = _offer;
    if (offer == null || _switching) return;
    HapticFeedback.mediumImpact();
    const TypedEvents().emit(SubscriptionYearlySwitchConfirmed(
        surface: SubscriptionYearlySwitchConfirmedSurface.values.byName(widget.surface.name)));
    setState(() {
      _switching = true;
      _error = null;
    });
    final load = widget.load ?? payment_api.getYearlySwitch;
    if (_stale) {
      // A retry charges only a fresh preview. If the amount moved, show it and wait for another tap.
      final fresh = await load(preview: true);
      if (!mounted) return;
      if (!_usablePreview(fresh)) {
        _emitFailed(widget.surface, SubscriptionYearlySwitchFailedReason.previewUnavailable);
        setState(() {
          _switching = false;
          _error = context.l10n.yearlySwitchPreviewFailed;
        });
        return;
      }
      final moved = fresh!.amountDueToday != offer.amountDueToday || fresh.firstYearAmount != offer.firstYearAmount;
      setState(() {
        _offer = fresh;
        _stale = false;
        if (moved) _switching = false;
      });
      if (moved) return;
      offer = fresh;
    }
    Map<String, dynamic>? result;
    try {
      result = await (widget.apply ?? _applyYearlySwitch)(
        priceId: offer.priceId!,
        prorationDate: offer.prorationDate!,
        expectedAmountDue: offer.amountDueToday!,
        firstYearOffer: offer.firstYearAmount != null,
      );
    } catch (_) {
      result = null;
    }
    if (!mounted) return;
    var outcome = result == null
        ? _Outcome.unknown
        : result['error'] != true
            ? _Outcome.switched
            : result['status_code'] is int
                ? _Outcome.failed
                : _Outcome.unknown;
    if (outcome == _Outcome.unknown) {
      // No answer (timeout, server error): read Stripe again before saying anything about the plan.
      final after = await load(preview: false);
      if (!mounted) return;
      outcome = after?.eligible == true
          ? _Outcome.failed
          : after?.reason == 'not_monthly'
              ? _Outcome.switched
              : _Outcome.unknown;
    }
    final l10n = context.l10n;
    if (outcome == _Outcome.switched) {
      const TypedEvents().emit(SubscriptionYearlySwitchSucceeded(
          surface: SubscriptionYearlySwitchSucceededSurface.values.byName(widget.surface.name)));
      widget.onSwitched?.call();
      final usage = context.read<UsageProvider?>();
      if (usage != null) {
        unawaited(usage.fetchSubscription(fresh: true));
        unawaited(usage.loadAvailablePlans());
      }
      setState(() {
        _switching = false;
        _done = true;
      });
      return;
    }
    final status = result?['status_code'];
    final declined = status == 402;
    _emitFailed(
      widget.surface,
      declined
          ? SubscriptionYearlySwitchFailedReason.declined
          : (status == 400 || status == 403 || status == 409)
              ? SubscriptionYearlySwitchFailedReason.refused
              : SubscriptionYearlySwitchFailedReason.error,
    );
    setState(() {
      _switching = false;
      _stale = true;
      _error = declined
          ? l10n.yearlySwitchDeclined
          : payment_api.paymentRefusalMessage(result) ??
              (outcome == _Outcome.unknown ? l10n.somethingWentWrong : l10n.yearlySwitchFailed);
    });
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: !_switching,
      child: AnimatedSize(
        duration: OmiMotion.of(context).standard,
        alignment: Alignment.topCenter,
        child: Padding(
          padding: const EdgeInsets.only(bottom: OmiSpacing.md),
          child: _content(context),
        ),
      ),
    );
  }

  Widget _content(BuildContext context) {
    final l10n = context.l10n;
    if (_loading) {
      return const SizedBox(key: Key('yearly_switch_loading'), height: 240, child: Center(child: OmiSpinner()));
    }
    final offer = _offer;
    if (offer == null) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: OmiSpacing.lg),
        child: OmiErrorState(
          message: _unavailable ? l10n.yearlySwitchUnavailable : l10n.yearlySwitchPreviewFailed,
          onRetry: _unavailable ? null : _load,
        ),
      );
    }
    final currency = offer.currency;
    final dueToday = yearlySwitchMoney(offer.amountDueToday!, currency);
    final renews = OmiDateFormat.of(context).date(DateTime.fromMillisecondsSinceEpoch(offer.renewsAt! * 1000));
    if (_done) {
      return Column(
        key: const Key('yearly_switch_done'),
        mainAxisSize: MainAxisSize.min,
        children: [
          const SizedBox(height: OmiSpacing.lg),
          Icon(Icons.check_circle, size: 44, color: OmiColors.success),
          const SizedBox(height: OmiSpacing.sm),
          Text(l10n.yearlySwitchDoneTitle, style: OmiType.title3, textAlign: TextAlign.center),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.yearlySwitchDoneBody(dueToday, renews),
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(
            key: const Key('yearly_switch_done_button'),
            label: l10n.done,
            expand: true,
            onPressed: () => Navigator.of(context).maybePop(),
          ),
        ],
      );
    }
    final usage = context.read<UsageProvider?>()?.subscription;
    final plan = planDisplayName(PlanType.fromWire(offer.planId ?? ''), usage?.availablePlans ?? const [], l10n);
    return Column(
      key: const Key('yearly_switch_preview'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        PlanSwitchFactRow(
          label: l10n.yearlySwitchPlanLabel,
          value: l10n.yearlySwitchPlanValue(plan, yearlySwitchMoney(offer.yearlyAmount!, currency)),
        ),
        Divider(height: 1, thickness: 1, color: OmiColors.border),
        if (offer.firstYearAmount != null) ...[
          PlanSwitchFactRow(
            label: l10n.yearlySwitchFirstYearLabel,
            value: l10n.yearlySwitchFirstYearValue(
              yearlySwitchMoney(yearlySwitchFirstYearMonthly(offer.firstYearAmount!), currency),
              yearlySwitchMoney(offer.firstYearAmount!, currency),
            ),
            valueKey: const Key('yearly_switch_first_year'),
          ),
          Divider(height: 1, thickness: 1, color: OmiColors.border),
        ],
        PlanSwitchFactRow(
          label: l10n.yearlySwitchDueToday,
          value: dueToday,
          valueKey: const Key('yearly_switch_due_today'),
          emphasized: true,
        ),
        Divider(height: 1, thickness: 1, color: OmiColors.border),
        PlanSwitchFactRow(
          label: l10n.yearlySwitchRenews,
          // A discounted first year says the price it renews at next to the date.
          value: offer.firstYearAmount == null
              ? renews
              : l10n.yearlySwitchRenewsAt(renews, yearlySwitchMoney(offer.yearlyAmount!, currency)),
        ),
        if (offer.amountDueToday! < offer.yearlyAmount!)
          Padding(
            padding: const EdgeInsets.only(top: OmiSpacing.xxs),
            child: Text(l10n.yearlySwitchCreditNote, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
          ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: OmiSpacing.md),
            child: Text(
              _error!,
              key: const Key('yearly_switch_error'),
              textAlign: TextAlign.center,
              style: OmiType.subhead.copyWith(color: OmiColors.danger),
            ),
          ),
        const SizedBox(height: OmiSpacing.xl),
        OmiButton(
          key: const Key('yearly_switch_confirm'),
          label: l10n.yearlySwitchTitle,
          expand: true,
          isLoading: _switching,
          onPressed: _switching ? null : _switch,
        ),
        const SizedBox(height: OmiSpacing.xs),
        OmiButton.tertiary(
          key: const Key('yearly_switch_cancel'),
          label: l10n.cancel,
          expand: true,
          onPressed: _switching ? null : () => Navigator.of(context).maybePop(),
        ),
      ],
    );
  }
}

/// What a switch attempt did: [unknown] when neither the response nor a re-read of Stripe says.
enum _Outcome { switched, failed, unknown }

/// One line of a plan-switch preview: what it is on the left, its value on the right, aligned with
/// the title. Shared by the yearly and monthly switch sheets.
class PlanSwitchFactRow extends StatelessWidget {
  const PlanSwitchFactRow(
      {super.key, required this.label, required this.value, this.valueKey, this.emphasized = false});

  final String label;
  final String value;
  final Key? valueKey;

  /// The charge today: the line the reader is deciding on.
  final bool emphasized;

  @override
  Widget build(BuildContext context) {
    final bodySize = OmiType.body.fontSize!;
    // At large text sizes the value goes under its label so amounts never break mid-number.
    final stack = MediaQuery.textScalerOf(context).scale(bodySize) > bodySize * 1.3;
    final labelText = Text(label, style: OmiType.body.copyWith(color: OmiColors.textPrimary));
    final valueText = Text(
      value,
      key: valueKey,
      textAlign: stack ? TextAlign.start : TextAlign.end,
      style: emphasized
          ? OmiType.body.copyWith(color: OmiColors.textPrimary, fontWeight: FontWeight.w600)
          : OmiType.subhead.copyWith(color: OmiColors.textSecondary),
    );
    return MergeSemantics(
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 48),
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: OmiSpacing.sm),
          child: stack
              ? Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [labelText, valueText],
                )
              : Row(
                  children: [
                    labelText,
                    const SizedBox(width: OmiSpacing.md),
                    Expanded(child: valueText),
                  ],
                ),
        ),
      ),
    );
  }
}

/// The offer row: an icon tile, the saving and one quiet line, like a Home conversation row.
class YearlySwitchRow extends StatelessWidget {
  const YearlySwitchRow({
    super.key,
    required this.title,
    required this.subtitle,
    required this.onTap,
    required this.color,
    required this.tileColor,
    this.onDismiss,
  });

  final String title;
  final String subtitle;
  final VoidCallback onTap;
  final Color color;
  final Color tileColor;

  /// Draws a close X instead of the chevron.
  final VoidCallback? onDismiss;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: color,
      borderRadius: OmiRadius.xlAll,
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: EdgeInsetsDirectional.fromSTEB(14, 14, onDismiss == null ? 14 : 4, 14),
          child: Row(
            children: [
              ExcludeSemantics(
                child: Container(
                  width: 36,
                  height: 36,
                  decoration: BoxDecoration(color: tileColor, borderRadius: OmiRadius.mdAll),
                  child: Icon(Icons.event_repeat_outlined, size: 20, color: OmiColors.textPrimary),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Semantics(
                  button: true,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(title, style: Theme.of(context).textTheme.titleMedium),
                      const SizedBox(height: 3),
                      Text(subtitle, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
                    ],
                  ),
                ),
              ),
              if (onDismiss != null)
                OmiIconButton(
                  key: const Key('yearly_switch_dismiss'),
                  icon: const Icon(Icons.close, size: 20),
                  label: context.l10n.dismiss,
                  color: OmiColors.textTertiary,
                  onPressed: onDismiss,
                )
              else
                ExcludeSemantics(child: Icon(Icons.chevron_right, size: 20, color: OmiColors.textTertiary)),
            ],
          ),
        ),
      ),
    );
  }
}

/// Plans & Billing: "Switch to yearly · Save $89.97 a year" for an eligible monthly subscriber.
class YearlySwitchPlansRow extends StatefulWidget {
  const YearlySwitchPlansRow({super.key, this.load, this.apply});

  final YearlySwitchLoader? load;
  final YearlySwitchApplier? apply;

  @override
  State<YearlySwitchPlansRow> createState() => _YearlySwitchPlansRowState();
}

class _YearlySwitchPlansRowState extends State<YearlySwitchPlansRow> {
  wire.GeneratedYearlySwitchResponse? _offer;
  String? _loadedFor;
  bool _switched = false;

  Future<void> _load(String candidate) async {
    final offer = await (widget.load ?? payment_api.getYearlySwitch)(preview: false);
    _exposed(offer);
    if (!mounted || _loadedFor != candidate || offer == null || !offer.eligible || offer.savingsAmount == null) return;
    setState(() => _offer = offer);
    _emitShown(YearlySwitchSurface.plans);
  }

  Future<void> _open() async {
    final switched = await showYearlySwitchSheet(
      context,
      surface: YearlySwitchSurface.plans,
      load: widget.load,
      apply: widget.apply,
    );
    if (switched && mounted) setState(() => _switched = true);
  }

  @override
  Widget build(BuildContext context) {
    // The switch charges Stripe; a build that sells through Google Play never offers it.
    final candidate = context.select<UsageProvider?, String?>(
        (usage) => usage?.subscription == null || usage!.buysThroughPlay ? null : yearlySwitchCandidate(usage));
    if (candidate == null || _switched) return const SizedBox.shrink();
    if (_loadedFor != candidate) {
      _loadedFor = candidate;
      _offer = null;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(_load(candidate));
      });
    }
    final offer = _offer;
    if (offer == null) return const SizedBox.shrink();
    final text = yearlySwitchOfferText(context, offer);
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.lg),
      child: YearlySwitchRow(
        key: const Key('yearly_switch_plans_row'),
        title: text.headline ?? context.l10n.yearlySwitchTitle,
        subtitle: text.line,
        color: OmiColors.surface2,
        tileColor: OmiColors.surface3,
        onTap: _open,
      ),
    );
  }
}

/// When Home offers the switch: in the last [window] before a renewal, then not again for [quiet]
/// (so every other month at most), and [maxShows] times in all. After that the offer stays in
/// Settings and Plans & Billing.
abstract final class YearlySwitchHomeCadence {
  static const window = Duration(days: 7);
  static const quiet = Duration(days: 45);
  static const maxShows = 3;

  /// The reader used Omi lately: their newest conversation is at most this old.
  static const activeWithin = Duration(days: 7);
}

/// What Home remembers about its row (ms since epoch, or a count): when a showing last began, when
/// the reader last closed it or opened its offer, and how many showings have begun. Kept per
/// account, so another account on this phone starts its own count.
extension YearlySwitchHomeMemory on SharedPreferencesUtil {
  String _yearlySwitchHome(String name) => 'yearlySwitchHome$name:$uid';

  int get yearlySwitchHomeShownAt => getInt(_yearlySwitchHome('ShownAt'));
  set yearlySwitchHomeShownAt(int value) => saveInt(_yearlySwitchHome('ShownAt'), value);

  int get yearlySwitchHomeAnsweredAt => getInt(_yearlySwitchHome('AnsweredAt'));
  set yearlySwitchHomeAnsweredAt(int value) => saveInt(_yearlySwitchHome('AnsweredAt'), value);

  int get yearlySwitchHomeShows => getInt(_yearlySwitchHome('Shows'));
  set yearlySwitchHomeShows(int value) => saveInt(_yearlySwitchHome('Shows'), value);
}

/// [start] opens a new showing (it counts toward [YearlySwitchHomeCadence.maxShows]); [showing]
/// continues the one already open.
enum YearlySwitchHomePrompt { hidden, start, showing }

/// Pure, so the cadence is tested without widgets. Times are ms since epoch, 0 for never.
YearlySwitchHomePrompt yearlySwitchHomePrompt({
  required DateTime now,
  required DateTime? renewsAt,
  required int shownAt,
  required int answeredAt,
  required int shows,
}) {
  if (renewsAt == null) return YearlySwitchHomePrompt.hidden;
  final untilRenewal = renewsAt.difference(now);
  if (untilRenewal <= Duration.zero || untilRenewal > YearlySwitchHomeCadence.window) {
    return YearlySwitchHomePrompt.hidden;
  }
  if (shownAt > 0) {
    final since = now.difference(DateTime.fromMillisecondsSinceEpoch(shownAt));
    if (since < YearlySwitchHomeCadence.window) {
      return answeredAt >= shownAt ? YearlySwitchHomePrompt.hidden : YearlySwitchHomePrompt.showing;
    }
    if (since < YearlySwitchHomeCadence.quiet) return YearlySwitchHomePrompt.hidden;
  }
  return shows >= YearlySwitchHomeCadence.maxShows ? YearlySwitchHomePrompt.hidden : YearlySwitchHomePrompt.start;
}

/// Home's switch-to-yearly row, or [fallback]. It shows for a monthly payer past their first paid
/// month who used Omi this week, on the cadence of [yearlySwitchHomePrompt]. The X, or opening the
/// offer without switching, closes that showing.
class YearlySwitchHomeRow extends StatefulWidget {
  const YearlySwitchHomeRow({super.key, required this.fallback, this.load, this.apply, this.enabled});

  /// What the slot shows when this row does not.
  final Widget fallback;
  final YearlySwitchLoader? load;
  final YearlySwitchApplier? apply;

  /// Test seam; defaults to [YearlySwitchPromptGate.isEnabled].
  final Future<bool> Function()? enabled;

  /// The [_promptKey] whose Shown event went out this session.
  static String? _shownFor;

  @visibleForTesting
  static void resetSession() => _shownFor = null;

  @override
  State<YearlySwitchHomeRow> createState() => _YearlySwitchHomeRowState();
}

class _YearlySwitchHomeRowState extends State<YearlySwitchHomeRow> {
  wire.GeneratedYearlySwitchResponse? _offer;
  String? _loadedFor;

  Future<void> _load(String candidate) async {
    if (!await (widget.enabled ?? YearlySwitchPromptGate.isEnabled)()) return;
    final offer = await YearlySwitchOffers.of(candidate, load: widget.load);
    // The first paid month is still the reader's decision; the row waits for the second.
    if (!mounted || _loadedFor != candidate || _savings(offer) == null || offer!.firstBillingPeriod != false) return;
    setState(() => _offer = offer);
  }

  /// Home keeps its tabs alive, so the row also builds while another tab or page is in front.
  bool _onScreen({required bool homeTab}) => homeTab && (ModalRoute.of(context)?.isCurrent ?? true);

  /// Counts a new showing once the row is on screen.
  void _started() {
    final tabs = mounted ? Provider.of<HomeProvider?>(context, listen: false) : null;
    if (!mounted || !_onScreen(homeTab: tabs == null || tabs.selectedIndex == HomeProvider.homeTab)) return;
    final prefs = SharedPreferencesUtil();
    final now = clock.now().millisecondsSinceEpoch;
    if (now - prefs.yearlySwitchHomeShownAt < YearlySwitchHomeCadence.window.inMilliseconds) return;
    prefs.yearlySwitchHomeShownAt = now;
    prefs.yearlySwitchHomeShows = prefs.yearlySwitchHomeShows + 1;
  }

  void _answer() {
    final prefs = SharedPreferencesUtil();
    // Never before the showing it answers, even if the phone's clock was moved back since.
    final now = clock.now().millisecondsSinceEpoch;
    prefs.yearlySwitchHomeAnsweredAt = now > prefs.yearlySwitchHomeShownAt ? now : prefs.yearlySwitchHomeShownAt;
    if (mounted) setState(() {});
  }

  Future<void> _open() async {
    await showYearlySwitchSheet(context, surface: YearlySwitchSurface.home, load: widget.load, apply: widget.apply);
    _answer();
  }

  void _dismiss() {
    const TypedEvents().emit(
      const SubscriptionYearlySwitchDismissed(surface: SubscriptionYearlySwitchDismissedSurface.home),
    );
    _answer();
  }

  @override
  Widget build(BuildContext context) {
    final candidate = context.select<UsageProvider?, String?>(
      (usage) => usage?.subscription?.paymentIssue == null ? _promptKey(usage) : null,
    );
    final renewsAt = context.select<UsageProvider?, int?>(
      (usage) => usage?.subscription?.subscription.currentPeriodEnd,
    );
    final newest = context.select<ConversationProvider?, DateTime?>((list) {
      if (list == null || list.conversations.isEmpty) return null;
      final first = list.conversations.first;
      return first.startedAt ?? first.createdAt;
    });
    final onScreen = _onScreen(
      homeTab: context.select<HomeProvider?, bool>((h) => h == null || h.selectedIndex == HomeProvider.homeTab),
    );
    if (candidate == null) return widget.fallback;
    if (_loadedFor != candidate) {
      _loadedFor = candidate;
      _offer = null;
      // Read even outside the showing days: Settings draws its row from the same answer.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(_load(candidate));
      });
    }
    final offer = _offer;
    final now = clock.now();
    if (offer == null || newest == null || now.difference(newest) > YearlySwitchHomeCadence.activeWithin) {
      return widget.fallback;
    }
    final prefs = SharedPreferencesUtil();
    final prompt = yearlySwitchHomePrompt(
      now: now,
      renewsAt: renewsAt == null ? null : DateTime.fromMillisecondsSinceEpoch(renewsAt * 1000),
      shownAt: prefs.yearlySwitchHomeShownAt,
      answeredAt: prefs.yearlySwitchHomeAnsweredAt,
      shows: prefs.yearlySwitchHomeShows,
    );
    if (prompt == YearlySwitchHomePrompt.hidden) return widget.fallback;
    // A showing the reader could not see is not spent: it waits for Home to come back in front.
    if (onScreen && prompt == YearlySwitchHomePrompt.start) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _started());
    }
    if (onScreen && YearlySwitchHomeRow._shownFor != candidate) {
      YearlySwitchHomeRow._shownFor = candidate;
      _emitShown(YearlySwitchSurface.home);
    }
    final l10n = context.l10n;
    final text = yearlySwitchOfferText(context, offer);
    return HomePromptCardRow(
      key: const ValueKey('yearly_switch_home_row'),
      icon: Icons.event_repeat_outlined,
      label: text.headline ?? text.line,
      subtitle: text.headline == null ? l10n.yearlySwitchHomeSubtitle : text.line,
      onTap: _open,
      onDismiss: _dismiss,
    );
  }
}

/// Settings: "Switch to Yearly · Save US$89.97 a year" above Plan & Usage for an eligible monthly
/// subscriber. Null (no row) until the offer is known, when it does not apply, and after a switch.
class YearlySwitchSettingsOffer {
  YearlySwitchSettingsOffer({required this.onChanged, this.load, this.apply, this.enabled});

  /// Called when the row should appear or go.
  final VoidCallback onChanged;
  final YearlySwitchLoader? load;
  final YearlySwitchApplier? apply;

  /// Test seam; defaults to [YearlySwitchPromptGate.isEnabled].
  final Future<bool> Function()? enabled;

  /// The [_promptKey] whose Shown event went out this session.
  static String? _shownFor;

  @visibleForTesting
  static void resetSession() => _shownFor = null;

  wire.GeneratedYearlySwitchResponse? _offer;
  String? _loadedFor;
  bool _disposed = false;

  void dispose() => _disposed = true;

  Future<void> _load(String candidate) async {
    if (!await (enabled ?? YearlySwitchPromptGate.isEnabled)()) return;
    final offer = await YearlySwitchOffers.of(candidate, load: load);
    if (_disposed || _loadedFor != candidate || _savings(offer) == null) return;
    _offer = offer;
    onChanged();
  }

  /// The row for [usage]'s subscription, or null. Call from build.
  Widget? row(BuildContext context, UsageProvider? usage) {
    final candidate = _promptKey(usage);
    if (candidate != _loadedFor) {
      _loadedFor = candidate;
      // Home has usually read both already: then the row is there from the first frame.
      final known = candidate != null && enabled == null && YearlySwitchPromptGate.knownOn
          ? YearlySwitchOffers.peek(candidate)
          : null;
      _offer = _savings(known) == null ? null : known;
      if (candidate != null && _offer == null) unawaited(_load(candidate));
    }
    final offer = _offer;
    if (candidate == null || offer == null) return null;
    if (_shownFor != candidate) {
      _shownFor = candidate;
      _emitShown(YearlySwitchSurface.settings);
    }
    final l10n = context.l10n;
    final text = yearlySwitchOfferText(context, offer);
    return OmiSettingsRow(
      key: const ValueKey('settings_row_yearlySwitch'),
      leading: const FaIcon(FontAwesomeIcons.solidCalendarDays),
      title: text.headline ?? l10n.yearlySwitchTitle,
      subtitle: text.line,
      showChevron: true,
      onTap: () async {
        final switched = await showYearlySwitchSheet(
          context,
          surface: YearlySwitchSurface.settings,
          load: load,
          apply: apply,
        );
        if (!switched || _disposed) return;
        _offer = null;
        onChanged();
      },
    );
  }
}
