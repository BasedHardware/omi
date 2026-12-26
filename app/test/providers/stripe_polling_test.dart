import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/payments/payment_method_provider.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('a connected account ends the wait at once, not at the next check', () {
    fakeAsync((async) {
      final answer = Completer<bool>();
      final provider = PaymentMethodProvider(stripeOnboardingComplete: () => answer.future)..startStripePolling();
      expect(provider.isStripePolling, isTrue);
      answer.complete(true);
      async.flushMicrotasks();
      expect(provider.isStripeConnected, isTrue);
      expect(provider.isStripePolling, isFalse);
      provider.dispose();
    });
  });

  test('Try Again replaces the first round of checks', () {
    fakeAsync((async) {
      var checks = 0;
      final provider = PaymentMethodProvider(stripeOnboardingComplete: () async {
        checks++;
        return false;
      })
        ..startStripePolling()
        ..startStripePolling();
      expect(checks, 2);
      async.elapse(const Duration(seconds: 10));
      expect(checks, 4, reason: 'one check every 5 seconds');
      provider.stopStripePolling();
      async.elapse(const Duration(seconds: 10));
      expect(checks, 4);
      provider.dispose();
    });
  });
}
