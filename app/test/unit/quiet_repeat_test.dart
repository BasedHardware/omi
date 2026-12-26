import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/quiet_repeat.dart';

void main() {
  testWidgets('phones that lost the server together do not all ask again in the same second', (tester) async {
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    var now = 0;
    final askedAt = <int>[];
    for (var phone = 0; phone < 200; phone++) {
      QuietRepeat().next(() => askedAt.add(now));
    }
    while (now < 36) {
      now++;
      await tester.pump(const Duration(seconds: 1));
    }
    expect(askedAt, hasLength(200));
    expect(askedAt.every((second) => second >= 24), isTrue);
    expect(askedAt.toSet().length, greaterThan(6));
  });
}
