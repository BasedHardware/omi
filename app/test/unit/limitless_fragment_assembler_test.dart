/// Limitless BLE fragment reassembly: whole messages only, out-of-range fragments dropped, lost
/// fragments bounded (Dart side of the iOS `LimitlessFragmentAssembler` test in
/// `ios/test/omi_ble_connection_policy_test.rb`).
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/devices/connectors/limitless_fragment_assembler.dart';

void main() {
  group('LimitlessFragmentAssembler', () {
    test('emits a message once every fragment arrived, in sequence order', () {
      final assembler = LimitlessFragmentAssembler();
      expect(assembler.add(index: 7, seq: 2, numFrags: 3, payload: [5, 6]), isNull);
      expect(assembler.add(index: 7, seq: 0, numFrags: 3, payload: [1, 2]), isNull);
      expect(assembler.add(index: 7, seq: 1, numFrags: 3, payload: [3, 4]), [1, 2, 3, 4, 5, 6]);
      expect(assembler.length, 0);
    });

    test('a single-fragment message passes straight through', () {
      final assembler = LimitlessFragmentAssembler();
      expect(assembler.add(index: 0, seq: 0, numFrags: 1, payload: [9]), [9]);
      expect(assembler.length, 0);
    });

    test('an out-of-range sequence is dropped and never fills a hole', () {
      final assembler = LimitlessFragmentAssembler();
      expect(assembler.add(index: 1, seq: 0, numFrags: 3, payload: [1]), isNull);
      expect(assembler.add(index: 1, seq: 2, numFrags: 3, payload: [3]), isNull);
      // Before the fix, seq 5 made three entries and the message was spliced without seq 1.
      expect(assembler.add(index: 1, seq: 5, numFrags: 3, payload: [0xEE]), isNull);
      expect(assembler.add(index: 1, seq: -1, numFrags: 3, payload: [0xEE]), isNull);
      expect(assembler.add(index: 1, seq: 1, numFrags: 3, payload: [2]), [1, 2, 3]);
    });

    test('no fragments or a negative count is dropped', () {
      final assembler = LimitlessFragmentAssembler();
      expect(assembler.add(index: 1, seq: 0, numFrags: 0, payload: [1]), isNull);
      expect(assembler.add(index: 1, seq: 0, numFrags: -2, payload: [1]), isNull);
      expect(assembler.length, 0);
    });

    test('a message whose count shrinks needs every fragment of the new count', () {
      final assembler = LimitlessFragmentAssembler();
      // A stale fragment from a larger count, then fragments of a two-fragment message: three entries,
      // but the message is complete only with seq 0 and 1.
      expect(assembler.add(index: 4, seq: 3, numFrags: 4, payload: [0xEE]), isNull);
      expect(assembler.add(index: 4, seq: 1, numFrags: 2, payload: [2]), isNull);
      expect(assembler.add(index: 4, seq: 0, numFrags: 2, payload: [1]), [1, 2]);
    });

    test('lost fragments never grow the buffer without bound', () {
      final assembler = LimitlessFragmentAssembler();
      for (var index = 0; index < 10000; index++) {
        // Every message loses its last fragment.
        expect(assembler.add(index: index, seq: 0, numFrags: 2, payload: [index & 0xFF]), isNull);
        expect(assembler.length, lessThanOrEqualTo(2 * LimitlessFragmentAssembler.window + 1));
      }
      // A message in flight next to the newest packet still completes.
      expect(assembler.add(index: 9999, seq: 1, numFrags: 2, payload: [1]), [9999 & 0xFF, 1]);
    });

    test('an index that restarts evicts the old messages', () {
      final assembler = LimitlessFragmentAssembler();
      for (var index = 5000; index < 5100; index++) {
        assembler.add(index: index, seq: 0, numFrags: 2, payload: [1]);
      }
      for (var index = 0; index < 100; index++) {
        assembler.add(index: index, seq: 0, numFrags: 2, payload: [1]);
      }
      expect(assembler.length, lessThanOrEqualTo(2 * LimitlessFragmentAssembler.window + 1));
      expect(assembler.add(index: 99, seq: 1, numFrags: 2, payload: [2]), [1, 2]);
    });

    test('clear drops every pending message', () {
      final assembler = LimitlessFragmentAssembler();
      assembler.add(index: 1, seq: 0, numFrags: 2, payload: [1]);
      assembler.clear();
      expect(assembler.length, 0);
      expect(assembler.add(index: 1, seq: 1, numFrags: 2, payload: [2]), isNull);
    });
  });
}
