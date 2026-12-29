Map<String, dynamic> paidQuote({bool yearly = false}) {
  final start = DateTime.now().year + 1;
  return {
    'quoteId': 'sandbox_quote',
    'plan': yearly ? 'year' : 'month',
    'amount': yearly ? 13495 : 100,
    'regular': yearly ? 26991 : 2999,
    'today': 0,
    'currency': 'usd',
    'due': DateTime.utc(start, 1, 15).millisecondsSinceEpoch ~/ 1000,
    'renews': DateTime.utc(yearly ? start + 1 : start, yearly ? 1 : 2, 15).millisecondsSinceEpoch ~/ 1000,
  };
}
