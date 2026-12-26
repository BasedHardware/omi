import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/experiments/home_quiet_owner_row_gate.dart';

void main() {
  // The live rule in the Omi flag store switches the row off by this key.
  test('the row keeps the rule that can switch it off', () {
    expect(HomeQuietOwnerRowGate.enabledFlag, 'mobile-home-quiet-owner-row-v2');
  });
}
