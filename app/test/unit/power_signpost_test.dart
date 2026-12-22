import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/capture/power_signpost.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel('com.omi/power_signpost');
  final calls = <MethodCall>[];

  setUp(() {
    calls.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return null;
    });
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
    PowerSignpost.debugReset(ios: false);
  });

  test('tracing is on only in profile builds or with OMI_POWER_SIGNPOSTS', () {
    // Tests run in debug mode, so only the explicit define can turn it on here.
    expect(PowerSignpost.tracing, const bool.fromEnvironment('OMI_POWER_SIGNPOSTS'));
  });

  test('on iOS without the tracing opt-in, park transitions never call the platform channel (F7)', () async {
    PowerSignpost.debugReset(ios: true, tracing: false);

    PowerSignpost.event('locked_uplink_park.entered', 'screen_locked');
    PowerSignpost.event('locked_uplink_park.blocked', 'no_proof');
    await Future<void>.delayed(Duration.zero);
    expect(calls, isEmpty);
  });

  test('on iOS in a tracing build, each event is one os_signpost call', () async {
    PowerSignpost.debugReset(ios: true, tracing: true);

    PowerSignpost.event('locked_uplink_park.entered', 'screen_locked');
    await Future<void>.delayed(Duration.zero);
    expect(calls, hasLength(1));
    expect(calls.single.method, 'event');
    expect(calls.single.arguments, {'name': 'locked_uplink_park.entered', 'detail': 'screen_locked'});
  });

  test('off iOS nothing calls the channel, even when tracing', () async {
    PowerSignpost.debugReset(ios: false, tracing: true);
    PowerSignpost.event('locked_uplink_park.entered');
    await Future<void>.delayed(Duration.zero);
    expect(calls, isEmpty);
  });
}
