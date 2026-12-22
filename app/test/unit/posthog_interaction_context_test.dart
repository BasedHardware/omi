import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('launch clears interaction context saved by an earlier build before any event', () async {
    SharedPreferences.setMockInitialValues({});
    final calls = <MethodCall>[];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('posthog_flutter'),
      (call) async {
        calls.add(call);
        return null;
      },
    );
    addTearDown(() => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('posthog_flutter'), null));

    final adapter = PostHogAnalyticsAdapter(apiKey: 'test');
    await adapter.init();
    await adapter.deliver(eventName: 'App Opened', properties: {'n': 1});

    final methods = calls.map((c) => c.method).toList();
    final cleared = calls.where((c) => c.method == 'unregister').map((c) => (c.arguments as Map)['key']).toList();
    expect(cleared, unorderedEquals([r'$screen_name', 'screen', 'target']));
    expect(methods.indexOf('setup'), lessThan(methods.indexOf('unregister')));
    expect(methods.lastIndexOf('unregister'), lessThan(methods.indexOf('capture')));
  });
}
