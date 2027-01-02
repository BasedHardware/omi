import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/main.dart' show awaitStartupOnboardingRestore;

void main() {
  test('a stalled restore stops holding startup and can still finish', () async {
    final pending = Completer<bool>();
    await awaitStartupOnboardingRestore(() => pending.future, timeout: const Duration(milliseconds: 50))
        .timeout(const Duration(seconds: 1));
    expect(pending.isCompleted, isFalse);
    pending.complete(true);
    expect(await pending.future, isTrue);
  });

  test('startup waits for a fast restore', () async {
    var restored = false;
    await awaitStartupOnboardingRestore(() async {
      await Future<void>.delayed(Duration.zero);
      restored = true;
      return true;
    }, timeout: const Duration(seconds: 1));
    expect(restored, isTrue);
  });

  for (final budget in [Duration.zero, const Duration(milliseconds: -1)]) {
    test('startup does not wait with a budget of $budget', () async {
      final pending = Completer<bool>();
      await awaitStartupOnboardingRestore(() => pending.future, timeout: budget)
          .timeout(const Duration(milliseconds: 100));
      pending.complete(true);
    });
  }
}
