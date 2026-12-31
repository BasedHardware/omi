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

  test('first post-upgrade launch resets once to clear legacy super props; subsequent launches skip reset (SCA-5516)',
      () async {
    var distinctId = 'u';
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return call.method == 'distinctId' ? distinctId : null;
    });
    // First launch after upgrade (no ledger pref yet): resets once and activates the ledger.
    final upgradeLaunch = PostHogAnalyticsAdapter(apiKey: 'test');
    await upgradeLaunch.init();
    expect(await upgradeLaunch.settleIdentity('u', reset: true), 'u');
    expect(named('reset'), hasLength(1));
    expect(named('identify'), hasLength(1));

    // Subsequent launch with the ledger active and SDK already bound to 'u': skips reset & $identify.
    calls.clear();
    final steadyLaunch = PostHogAnalyticsAdapter(apiKey: 'test');
    await steadyLaunch.init();
    expect(await steadyLaunch.settleIdentity('u', reset: true), 'u');
    steadyLaunch.identify(userId: 'u');
    await settle();
    expect(named('reset'), isEmpty);
    expect(named('identify'), isEmpty);

    // Another account (or an anonymous SDK id) still resets and identifies.
    distinctId = 'anon';
    await steadyLaunch.settleIdentity('v', reset: true);
    expect(named('reset'), hasLength(1));
    expect(named('identify'), hasLength(1));
  });

  test('experiment arms registered this launch are cleared at the next launch', () async {
    final first = PostHogAnalyticsAdapter(apiKey: 'test');
    await first.init();
    first.registerSuperProperties({r'$feature/x': 'test', 'other': 1});
    await settle();
    await settle();
    calls.clear();
    await PostHogAnalyticsAdapter(apiKey: 'test').init();
    expect(named('unregister').map((c) => (c.arguments as Map)['key']), contains(r'$feature/x'));
    expect(named('unregister').map((c) => (c.arguments as Map)['key']), isNot(contains('other')));
    calls.clear();
    await PostHogAnalyticsAdapter(apiKey: 'test').init();
    expect(named('unregister').map((c) => (c.arguments as Map)['key']), isNot(contains(r'$feature/x')));
  });

  test('debug-named events stop at 20 per hour and 100 per UTC day; product events never do', () async {
    var now = DateTime.utc(2026, 12, 16, 0, 5);
    final adapter = PostHogAnalyticsAdapter(apiKey: 'test', clock: () => now);
    await adapter.init();
    for (var i = 0; i < 30; i++) {
      adapter.track(eventName: 'Recording Start Failed');
      await adapter.deliver(eventName: 'Capture Wedge Detected', properties: {'i': i});
      adapter.track(eventName: 'Memory Created');
      adapter.track(eventName: 'Device Session Ended');
    }
    await settle();
    int captured(String name) => named('capture').where((c) => (c.arguments as Map)['eventName'] == name).length;
    expect(captured('Recording Start Failed'), 20);
    expect(captured('Capture Wedge Detected'), 20);
    expect(captured('Memory Created'), 30);
    expect(captured('Device Session Ended'), 30);

    for (var hour = 1; hour < 10; hour++) {
      now = DateTime.utc(2026, 12, 16, hour, 5);
      for (var i = 0; i < 30; i++) {
        adapter.track(eventName: 'Recording Start Failed');
      }
    }
    await settle();
    expect(captured('Recording Start Failed'), PostHogAnalyticsAdapter.debugEventDailyCap);

    now = DateTime.utc(2026, 12, 17, 0, 1);
    adapter.track(eventName: 'Recording Start Failed');
    await settle();
    expect(captured('Recording Start Failed'), PostHogAnalyticsAdapter.debugEventDailyCap + 1);
  });

  test('upload retry budget is shared across delivery paths and isolated by cause, account and UTC day', () async {
    var now = DateTime.utc(2026, 12, 16, 18);
    final adapter = PostHogAnalyticsAdapter(apiKey: 'test', clock: () => now);
    await adapter.init();
    await adapter.settleIdentity('u', reset: false);
    const event = 'Recording Upload Failed';
    const refused = {'failure_class': 'refused'};
    for (var i = 0; i < 8; i++) {
      adapter.track(eventName: event, properties: {...refused, 'upload_attempt_id': 'try-$i'});
    }
    now = now.add(const Duration(hours: 1));
    await adapter.deliver(eventName: event, properties: refused);
    await adapter.deliver(eventName: event, properties: {...refused, 'server_code': 'audio_decode_failed'});
    await adapter.deliver(eventName: event, properties: {'failure_class': 'network'});
    expect(named('capture'), hasLength(7));
    now = DateTime.utc(2026, 12, 17);
    for (var i = 0; i < 6; i++) {
      await adapter.deliver(eventName: event, properties: refused);
    }
    expect(named('capture'), hasLength(12));
    adapter.disable();
    adapter.enable();
    await adapter.deliver(eventName: event, properties: refused);
    expect(named('capture'), hasLength(13));
    for (var i = 0; i < 5; i++) {
      await adapter.deliver(eventName: event, properties: refused);
    }
    await adapter.settleIdentity('v', reset: true);
    await adapter.deliver(eventName: event, properties: refused);
    expect(named('capture'), hasLength(18));
  });

  test('debug names match whole tokens only', () {
    expect(PostHogAnalyticsAdapter.isDebugEventName('Local WAL Stuck'), isTrue);
    expect(PostHogAnalyticsAdapter.isDebugEventName('Mobile Device Health Daily'), isTrue);
    expect(PostHogAnalyticsAdapter.isDebugEventName('authenticated_request_401'), isTrue);
    expect(PostHogAnalyticsAdapter.isDebugEventName('App Session Started'), isFalse);
    expect(PostHogAnalyticsAdapter.isDebugEventName('Errored Thing'), isFalse);
  });
}
