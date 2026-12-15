// The server's answer for a reader back from the yearly checkout without buying
// (POST /v2/payments/paywall-decline-offer, backend/utils/paywall_decline_offer.py).
import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;

import 'package:omi/models/new_owner_offer.dart';

/// The decline-moment arms. The server assigns them; the app never picks one.
enum PaywallDeclineArm {
  /// The shipped monthly 7-day trial sheet.
  control('control'),

  /// The yearly plan with a 30-day free trial.
  longTrial('long_trial'),

  /// The first year of Omi Pro at the new-owner price.
  firstYear('first_year_199');

  const PaywallDeclineArm(this.wireName);

  final String wireName;

  static PaywallDeclineArm? fromWire(Object? value) {
    for (final arm in values) {
      if (arm.wireName == value) return arm;
    }
    return null;
  }
}

/// No [arm]: not in the test, and the shipped monthly sheet runs with no exposure.
@immutable
class PaywallDeclineOffer {
  const PaywallDeclineOffer({this.arm, this.trialDays, this.newOwnerOffer});

  final PaywallDeclineArm? arm;

  /// With [PaywallDeclineArm.longTrial]: the trial the server allows.
  final int? trialDays;

  /// With [PaywallDeclineArm.firstYear]: the reader's preview or existing new-owner window.
  final NewOwnerOffer? newOwnerOffer;

  /// From the generated wire model of the server's answer.
  factory PaywallDeclineOffer.fromWire(wire.GeneratedPaywallDeclineOfferResponse response) =>
      PaywallDeclineOffer.fromJson(response.toJson());

  /// Anything this build does not understand reads as not in the test.
  factory PaywallDeclineOffer.fromJson(Map<String, dynamic> json) {
    final offer = json['new_owner_offer'];
    final days = json['trial_days'];
    return PaywallDeclineOffer(
      arm: PaywallDeclineArm.fromWire(json['arm']),
      trialDays: days is int ? days : null,
      newOwnerOffer: offer is Map<String, dynamic> ? NewOwnerOffer.fromJson(offer) : null,
    );
  }
}
