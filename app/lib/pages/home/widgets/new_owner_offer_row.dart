// Home's card for a reader whose one-time new-owner price is still open (backend/utils/new_owner_offer.py).
// It comes back at the two moments that matter, never as a standing banner: when the month's free
// minutes run out, and on the offer's last day. Each moment shows once per offer window, and the date
// is always the server's. It sits in Home's one prompt slot, in the conversation rows' card shell.
// Upgrade (or the card) opens the offer sheet, whose button opens checkout.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The tile's gift glyph: an emoji, not copy, so it has no translation.
const _giftEmoji = '\u{1F381}';

/// Which moment brings the offer back.
enum NewOwnerReminder { minutesUsed, lastDay }

/// When the row shows. Pure apart from the answered state, so the moments are tested without widgets.
abstract final class NewOwnerReminders {
  /// Answers of this app session, so a tap applies at once whatever the disk does.
  static final Set<String> _session = {};

  /// The moment due now for [usage], or null. The last day wins over used-up minutes. Used-up minutes
  /// yield to the held-audio card, which already owns that moment when recordings are waiting.
  static NewOwnerReminder? due(UsageProvider? usage, DateTime now) {
    final offer = usage?.newOwnerOffer;
    if (usage == null || offer == null || !offer.isOpenAt(now) || !usage.mayOfferNewOwnerPrice) return null;
    final NewOwnerReminder? kind;
    if (offer.isLastDayAt(now)) {
      kind = NewOwnerReminder.lastDay;
    } else if (usage.isOutOfCredits && usage.cloudHeldAudio == null) {
      kind = NewOwnerReminder.minutesUsed;
    } else {
      kind = null;
    }
    if (kind == null || answered(offer, kind)) return null;
    return kind;
  }

  static String _key(NewOwnerOffer offer, NewOwnerReminder kind) =>
      'newOwnerReminder:${SharedPreferencesUtil().uid}:${offer.expiresAt!.millisecondsSinceEpoch ~/ 1000}:${kind.name}';

  static bool answered(NewOwnerOffer offer, NewOwnerReminder kind) {
    final key = _key(offer, kind);
    return _session.contains(key) || SharedPreferencesUtil().getString(key) == 'answered';
  }

  /// Upgrade or the X: this moment stays away for the rest of the window; the other can still show.
  static Future<void> answer(NewOwnerOffer offer, NewOwnerReminder kind) async {
    final key = _key(offer, kind);
    _session.add(key);
    await SharedPreferencesUtil().saveString(key, 'answered');
  }

  @visibleForTesting
  static void resetSession() => _session.clear();
}

/// "300 of 300 free minutes used" or "Last day for your new-owner price" and the offer with its
/// date, as an inverted Home row: tap opens the offer, swipe answers it. `HomePromptSlot` decides
/// when it shows.
class NewOwnerOfferRow extends StatefulWidget {
  const NewOwnerOfferRow({
    super.key,
    required this.reminder,
    required this.offer,
    required this.freeMinutes,
    required this.onAnswered,
    this.openOffer,
  });

  final NewOwnerReminder reminder;
  final NewOwnerOffer offer;

  /// The month's free allowance in minutes, as the server enforces it.
  final int freeMinutes;
  final VoidCallback onAnswered;

  /// Opens the offer; tests swap in a fake. Defaults to the offer sheet, then its checkout.
  final Future<void> Function(BuildContext context, NewOwnerOffer offer)? openOffer;

  /// The paywall `source` analytics see.
  static const source = 'new_owner_home';

  static Future<void> open(BuildContext context, NewOwnerOffer offer) =>
      NewOwnerCloseOffer.present(context, offer, source: source);

  @override
  State<NewOwnerOfferRow> createState() => _NewOwnerOfferRowState();
}

class _NewOwnerOfferRowState extends State<NewOwnerOfferRow> {
  bool _answered = false;

  void _answer({required bool upgrade}) {
    if (_answered) return;
    _answered = true;
    // The row leaves with the answer, so the offer opens from the navigator, which stays.
    final navigator = Navigator.of(context).context;
    unawaited(NewOwnerReminders.answer(widget.offer, widget.reminder));
    widget.onAnswered();
    if (upgrade) {
      unawaited((widget.openOffer ?? NewOwnerOfferRow.open)(navigator, widget.offer));
    } else {
      PaywallPacing.markOfferDeclined();
    }
  }

  /// "US$199.00" reads as "US$199" when it has no cents.
  static String _whole(int amountMinor, String currency) {
    final formatted = formatBillingPrice(amountMinor, currency);
    return amountMinor % 100 == 0 ? formatted.replaceFirst(RegExp(r'[.,]00(?!\d)'), '') : formatted;
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final offer = widget.offer;
    final price = _whole(offer.offerAmountMinor!, offer.currency!);
    final date = OmiDateFormat.of(context).monthDay(offer.expiresAt!.toLocal()).replaceAll(' ', '\u00A0');
    final (title, meta) = switch (widget.reminder) {
      NewOwnerReminder.minutesUsed => (
          l10n.freeMinutesUsedTitle(widget.freeMinutes, widget.freeMinutes),
          l10n.newOwnerOfferRowMinutesMeta(price, date),
        ),
      NewOwnerReminder.lastDay => (l10n.newOwnerOfferLastDayTitle, l10n.newOwnerOfferLastDayMeta(price, date)),
    };
    // Home's row with its colors turned over: the one prompt that is an offer stands out at the same
    // height as every other row. The whole row opens the offer; swiping it away answers it.
    return HomeRowShell(
      key: ValueKey('new_owner_offer_row_${widget.reminder.name}'),
      inverted: true,
      tile: HomeRowTile(
        inverted: true,
        child: ExcludeSemantics(
          child: Text(
            _giftEmoji,
            key: const Key('new_owner_offer_emoji'),
            style: OmiType.title3.copyWith(fontWeight: FontWeight.w500),
          ),
        ),
      ),
      title: title,
      titleMaxLines: 2,
      subtitle: meta,
      subtitleMaxLines: 2,
      semanticsLabel: '$title. $meta',
      semanticsHint: l10n.upgrade,
      trailing: HomeRowShell.chevron(inverted: true),
      onTap: () => _answer(upgrade: true),
      onDismiss: () => _answer(upgrade: false),
      dismissLabel: l10n.dismiss,
    );
  }
}

/// The moment due on Home now, read from the provider; rebuilds with it.
NewOwnerReminder? newOwnerReminderOf(UsageProvider? usage) => NewOwnerReminders.due(usage, clock.now());

/// The month's free allowance in minutes, or 300 when the server has not said.
int freeMinutesOf(BuildContext context) {
  final limit = context.read<UsageProvider?>()?.subscription?.transcriptionSecondsLimit ?? 0;
  return limit > 0 ? limit ~/ 60 : 300;
}
