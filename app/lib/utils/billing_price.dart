import 'dart:math' as math;

import 'package:intl/intl.dart';
import 'package:omi/utils/checkout_currency_format.dart';

/// Purchase amounts use the catalog's currency and Stripe minor units. The string is
/// exactly what Stripe Checkout shows at the server-pinned locale for that currency
/// (checkoutCurrencyFormat: ICU symbol prefix, display decimals, Stripe exponent), so the
/// offer page and the cart match. The number is stable across device/app locales;
/// language around the amount is localized.
String formatBillingPrice(int amountMinor, String currency) {
  final code = currency.trim().toLowerCase();
  final (prefix, digits, exponent) = checkoutCurrencyFormat[code] ?? ('${code.toUpperCase()} ', 2, 2);
  return NumberFormat.currency(locale: 'en_US', name: code.toUpperCase(), symbol: prefix, decimalDigits: digits)
      .format(amountMinor / math.pow(10, exponent));
}

/// Play micros (1/1,000,000 of the currency unit) in the minor units [formatBillingPrice] uses.
int playMinorUnits(int micros, String currency) {
  final code = currency.trim().toUpperCase();
  final digits = _zeroDecimal.contains(code) ? 0 : (_threeDecimal.contains(code) ? 3 : 2);
  return (micros / math.pow(10, 6 - digits)).round();
}

// Stripe's charge units, rather than CLDR's cash/payout units (notably ISK/UGX).
const _zeroDecimal = {
  'BIF',
  'CLP',
  'DJF',
  'GNF',
  'JPY',
  'KMF',
  'KRW',
  'MGA',
  'PYG',
  'RWF',
  'VND',
  'VUV',
  'XAF',
  'XOF',
  'XPF'
};
const _threeDecimal = {'BHD', 'JOD', 'KWD', 'OMR', 'TND'};
