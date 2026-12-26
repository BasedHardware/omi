import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/payments/payment_method_provider.dart';
import 'package:omi/pages/payments/payments_page.dart';

import 'ui/ui_test_app.dart';

class _UnreachableApiEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// A page whose read failed says so and offers Try Again; it does not claim there is nothing.
void main() {
  const failed = 'Check your connection and try again.';

  setUpAll(() => Env.init(_UnreachableApiEnv()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  Future<void> settleRead(WidgetTester tester) async {
    for (var i = 0; i < 40 && find.text('Try Again').evaluate().isEmpty; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  testWidgets('payment methods', (tester) async {
    final provider = PaymentMethodProvider()..statusFailed = true;
    addTearDown(provider.dispose);
    await pumpUi(
      tester,
      ChangeNotifierProvider<PaymentMethodProvider>.value(value: provider, child: const PaymentsPage()),
    );
    await settleRead(tester);
    expect(find.text(failed), findsOneWidget);
    expect(find.text('Not Connected'), findsNothing);
  });
}
