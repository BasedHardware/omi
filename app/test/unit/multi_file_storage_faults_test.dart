import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';

import '../support/wals/multi_file_index.dart';
import '../support/wals/multi_file_walk.dart';

void main() {
  setUpStorageIndex();
  testEveryPoint(storageFaults);

  // Keep the original ordering: each seed indexes into this list.
  final faults = {...linkFaults, ...storageFaults};
  test('no recording is lost when several things go wrong in one sync', () async {
    await quickly(() async {
      for (var seed = 0; seed < 40; seed++) {
        final random = math.Random(seed);
        final all = faults.values.toList();
        try {
          await walk({for (var i = 0; i < 3; i++) random.nextInt(35): all[random.nextInt(all.length)]},
              chunk: [440, 240, 178][seed % 3]);
        } catch (e) {
          fail('with seed $seed: $e\n$errors');
        }
      }
    });
  }, timeout: walkTimeout);
}
