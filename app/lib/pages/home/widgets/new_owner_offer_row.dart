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
import 'package:omi/pages/conversations/widgets/conversation_state_tile.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/experimental_design.dart';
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

/// "300 of 300 free minutes used" or "Last day for your new-owner price", the offer and its date,
/// Upgrade and a close X. `HomePromptSlot` decides when it shows.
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
    if (upgrade) unawaited((widget.openOffer ?? NewOwnerOfferRow.open)(navigator, widget.offer));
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
    // Home's card (the conversation rows' surface, radius, padding and tile), laid out for a prompt:
    // the copy wraps instead of cutting off, Upgrade sits under it, and X closes it. The whole card
    // opens the offer too.
    return Padding(
      key: ValueKey('new_owner_offer_row_${widget.reminder.name}'),
      padding: HomeRowShell.homeMargin,
      child: Semantics(
        container: true,
        label: '$title. $meta',
        child: Material(
          color: OmiColors.surface1,
          shape: const RoundedRectangleBorder(borderRadius: OmiRadius.xlAll),
          clipBehavior: Clip.antiAlias,
          child: InkWell(
            onTap: () => _answer(upgrade: true),
            child: Padding(
              padding: const EdgeInsets.fromLTRB(14, 14, 4, 14),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  // The conversation rows' emoji tile, so the card reads as part of Home's list.
                  Container(
                    width: ConversationStateTile.extentOf(context),
                    height: ConversationStateTile.extentOf(context),
                    decoration: ConversationStateTile.decorationOf(context),
                    alignment: Alignment.center,
                    child: ExcludeSemantics(
                      child: Text(
                        _giftEmoji,
                        key: const Key('new_owner_offer_emoji'),
                        style: OmiType.title3.copyWith(
                          fontSize: ExperimentalDesign.of(context) ? 24 : null,
                          fontWeight: FontWeight.w500,
                          height: ExperimentalDesign.of(context) ? 1 : null,
                          leadingDistribution: ExperimentalDesign.of(context) ? TextLeadingDistribution.even : null,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(title, style: Theme.of(context).textTheme.titleMedium),
                        const SizedBox(height: 3),
                        Text(meta, style: HomeRowShell.subtitleStyle),
                        const SizedBox(height: OmiSpacing.sm),
                        OmiButton.secondary(
                          key: const ValueKey('new_owner_offer_upgrade'),
                          label: l10n.upgrade,
                          size: OmiButtonSize.compact,
                          pill: true,
                          onPressed: () => _answer(upgrade: true),
                        ),
                      ],
                    ),
                  ),
                  OmiIconButton(
                    key: const ValueKey('new_owner_offer_dismiss'),
                    icon: const Icon(Icons.close_rounded, size: 18),
                    label: l10n.dismiss,
                    color: OmiColors.textTertiary,
                    onPressed: () => _answer(upgrade: false),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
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
