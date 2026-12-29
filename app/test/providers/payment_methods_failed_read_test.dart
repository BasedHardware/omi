import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/payments/payment_method_provider.dart';

class _UnreachableApiEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// With no server, a read must say it failed. An empty answer is shown as "you have none".
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() => Env.init(_UnreachableApiEnv()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('payment methods', () async {
    final provider = PaymentMethodProvider();
    addTearDown(provider.dispose);
    await provider.getPaymentMethodsStatus();
    expect(provider.isLoading, isFalse);
    expect(provider.statusFailed, isTrue);
  });
}
