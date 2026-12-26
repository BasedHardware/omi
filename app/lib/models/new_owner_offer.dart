// The one-time new-owner price for the first year of Omi Pro, as the server reports it
// (GET /v1/payments/new-owner-offer). The server owns the window and the prices; the app only shows them.
import 'package:flutter/foundation.dart';

/// Where the reader's new-owner price stands (`backend/utils/new_owner_offer.py`).
enum NewOwnerOfferState { unavailable, available, open, expired }

/// The one-time new-owner price for the first year of Omi Pro: offered once, when a free reader
/// closes the trial paywall, and good until [expiresAt]. The server decides everything here,
/// including the prices; the app only shows what it is given and never computes a discount.
@immutable
class NewOwnerOffer {
  const NewOwnerOffer({
    required this.state,
    this.expiresAt,
    this.regularAmountMinor,
    this.offerAmountMinor,
    this.currency,
    this.promotionCode,
    this.priceId,
  });

  /// Shown within this long of [expiresAt], the offer is on its last day.
  static const lastDay = Duration(hours: 24);

  final NewOwnerOfferState state;
  final DateTime? expiresAt;
  final int? regularAmountMinor;
  final int? offerAmountMinor;
  final String? currency;

  /// What checkout sends as `promotion_code` to ask for this price. The server applies the discount,
  /// so it is not a code anyone can type in.
  final String? promotionCode;

  /// The yearly price the offer applies to.
  final String? priceId;

  bool get _sellable =>
      regularAmountMinor != null &&
      offerAmountMinor != null &&
      offerAmountMinor! < regularAmountMinor! &&
      currency != null &&
      promotionCode != null &&
      priceId != null;

  /// May be opened now: the paywall shows it when the reader closes it.
  bool get canStart => state == NewOwnerOfferState.available && _sellable;

  /// The window is running at [now].
  bool isOpenAt(DateTime now) =>
      state == NewOwnerOfferState.open && _sellable && expiresAt != null && now.isBefore(expiresAt!);

  /// The window is running and closes within [lastDay].
  bool isLastDayAt(DateTime now) => isOpenAt(now) && expiresAt!.difference(now) <= lastDay;

  static NewOwnerOfferState _state(Object? value) => switch (value) {
        'available' => NewOwnerOfferState.available,
        'open' => NewOwnerOfferState.open,
        'expired' => NewOwnerOfferState.expired,
        _ => NewOwnerOfferState.unavailable,
      };

  /// Anything this build does not understand reads as unavailable: no offer is better than a wrong one.
  factory NewOwnerOffer.fromJson(Map<String, dynamic> json) {
    final expires = json['expires_at'];
    int? minor(Object? value) => value is int ? value : null;
    String? text(Object? value) => value is String && value.isNotEmpty ? value : null;
    return NewOwnerOffer(
      state: _state(json['state']),
      expiresAt: expires is int ? DateTime.fromMillisecondsSinceEpoch(expires * 1000, isUtc: true) : null,
      regularAmountMinor: minor(json['regular_amount']),
      offerAmountMinor: minor(json['offer_amount']),
      currency: text(json['currency']),
      promotionCode: text(json['promotion_code']),
      priceId: text(json['price_id']),
    );
  }

  @override
  bool operator ==(Object other) =>
      other is NewOwnerOffer &&
      other.state == state &&
      other.expiresAt == expiresAt &&
      other.regularAmountMinor == regularAmountMinor &&
      other.offerAmountMinor == offerAmountMinor &&
      other.currency == currency &&
      other.promotionCode == promotionCode &&
      other.priceId == priceId;

  @override
  int get hashCode =>
      Object.hash(state, expiresAt, regularAmountMinor, offerAmountMinor, currency, promotionCode, priceId);
}
