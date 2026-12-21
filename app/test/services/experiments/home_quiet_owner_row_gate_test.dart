import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/experiments/home_quiet_owner_row_gate.dart';

void main() {
  // The split moved here from the Home discovery gate. Enrolled accounts must keep their half.
  test('an account keeps the half the shared split gave it', () {
    expect(HomeQuietOwnerRowGate.enabledFlag, 'mobile-home-quiet-owner-row-v2');
    expect({for (final uid in _halves.keys) uid: HomeQuietOwnerRowGate.split(uid)}, _halves);
  });
}

// First byte of SHA-256 over `mobile-home-quiet-owner-row-v2.arm.v1.<uid>`, below 128 is control.
const _halves = {
  'owner': 'control',
  'sample-uid-1': 'control',
  'sample-uid-2': 'test',
  'sample-uid-3': 'test',
  'sample-uid-4': 'test',
  'sample-uid-5': 'control',
};
