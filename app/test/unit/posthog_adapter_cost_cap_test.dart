import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('posthog_flutter');
  late List<MethodCall> calls;

  setUp(() {
    SharedPreferences.setMockInitialValues({});
    calls = [];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return call.method == 'distinctId' ? 'distinct' : null;
    });
  });
  tearDown(
      () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));

  Future<void> settle() => Future<void>.delayed(Duration.zero);
  List<MethodCall> named(String method) => calls.where((c) => c.method == method).toList();

  test('a bare identify for the already identified id sends no second \$identify', () async {
    final adapter = PostHogAnalyticsAdapter(apiKey: 'test');
    await adapter.init();
    await adapter.settleIdentity('u', reset: false);
    adapter.identify(userId: 'u');
    await adapter.settleIdentity('u', reset: false);
    await settle();
    expect(named('identify'), hasLength(1));

    // Person properties still go out ($set), and a new account identifies again.
    adapter.identify(userId: 'u', userProperties: {'name': 'n'});
    adapter.identify(userId: 'v');
    await settle();
    expect(named('identify'), hasLength(3));

    // After reset or disable the same id identifies again.
    adapter.reset();
    adapter.identify(userId: 'v');
    adapter.disable();
    adapter.enable();
    adapter.identify(userId: 'v');
    await settle();
    expect(named('identify'), hasLength(5));
    await adapter.settleIdentity('v', reset: true);
    expect(named('identify'), hasLength(6));
  });

  test('debug-named events stop at 20 per hour and 100 per UTC day; product events never do', () async {
    var now = DateTime.utc(2026, 12, 16, 0, 5);
    final adapter = PostHogAnalyticsAdapter(apiKey: 'test', clock: () => now);
    await adapter.init();
    for (var i = 0; i < 30; i++) {
      adapter.track(eventName: 'Recording Upload Failed');
      await adapter.deliver(eventName: 'Capture Wedge Detected', properties: {'i': i});
      adapter.track(eventName: 'Memory Created');
    }
    await settle();
    int captured(String name) => named('capture').where((c) => (c.arguments as Map)['eventName'] == name).length;
    expect(captured('Recording Upload Failed'), 20);
    expect(captured('Capture Wedge Detected'), 20);
    expect(captured('Memory Created'), 30);

    for (var hour = 1; hour < 10; hour++) {
      now = DateTime.utc(2026, 12, 16, hour, 5);
      for (var i = 0; i < 30; i++) {
        adapter.track(eventName: 'Recording Upload Failed');
      }
    }
    await settle();
    expect(captured('Recording Upload Failed'), PostHogAnalyticsAdapter.debugEventDailyCap);

    now = DateTime.utc(2026, 12, 17, 0, 1);
    adapter.track(eventName: 'Recording Upload Failed');
    await settle();
    expect(captured('Recording Upload Failed'), PostHogAnalyticsAdapter.debugEventDailyCap + 1);
  });

  test('debug names match whole tokens only', () {
    expect(PostHogAnalyticsAdapter.isDebugEventName('Local WAL Stuck'), isTrue);
    expect(PostHogAnalyticsAdapter.isDebugEventName('Mobile Device Health Daily'), isTrue);
    expect(PostHogAnalyticsAdapter.isDebugEventName('authenticated_request_401'), isTrue);
    expect(PostHogAnalyticsAdapter.isDebugEventName('App Session Started'), isFalse);
    expect(PostHogAnalyticsAdapter.isDebugEventName('Errored Thing'), isFalse);
  });
}
