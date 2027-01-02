import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const play = MethodChannel('com.omi/install_referrer');
  const posthog = MethodChannel('posthog_flutter');
  const fields = {'install_source': 'box_qr', 'install_medium': 'packaging', 'install_campaign': 'batch_2'};
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late PostHogAnalyticsAdapter adapter;
  late List<String> requests;
  late List<Map> identifies;
  late List<Map> captures;

  setUp(() {
    SharedPreferences.setMockInitialValues({});
    requests = [];
    identifies = [];
    captures = [];
    adapter = PostHogAnalyticsAdapter(apiKey: 'test', installReferrerChannel: play);
    messenger.setMockMethodCallHandler(play, (call) async {
      requests.add(call.method);
      return call.method == 'take' ? fields : null;
    });
    messenger.setMockMethodCallHandler(posthog, (call) async {
      if (call.method == 'identify') identifies.add(call.arguments as Map);
      if (call.method == 'capture') captures.add(call.arguments as Map);
      return call.method == 'distinctId' ? 'u' : null;
    });
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(play, null);
    messenger.setMockMethodCallHandler(posthog, null);
  });

  test('one identify carries both email keys without mutating the input', () async {
    await adapter.init();
    const properties = {r'$email': 'a@example.org'};
    adapter.identify(userId: 'u', userProperties: properties);
    await adapter.deliver(eventName: 'Account Created', properties: {});
    expect(identifies.single['userProperties'], {...properties, 'email': 'a@example.org'});
  });

  test('identify preserves explicit email and ignores unusable legacy values', () async {
    await adapter.init();
    const cases = <Map<String, Object>>[
      {r'$email': 'old@example.org', 'email': 'new@example.org'},
      {r'$email': ''},
      {r'$email': '   '},
      {r'$email': 123},
    ];
    for (final properties in cases) {
      adapter.identify(userId: 'u', userProperties: properties);
    }
    await adapter.deliver(eventName: 'Account Created', properties: {});
    expect(identifies.map((call) => call['userProperties']), cases);
  });

  test('keeps anonymous attribution for first identify and Account Created only', () async {
    await adapter.init();
    await adapter.settleIdentity(null, reset: true);
    expect(requests, ['capture']);
    await adapter.settleIdentity('u', reset: false);
    adapter.identify(userId: 'u', userProperties: {'user_role': 'member'});
    await adapter.deliver(eventName: 'Account Created', properties: {'auth_provider': 'google'});
    await adapter.deliver(eventName: 'Device Paired', properties: {});
    expect(identifies.first['userPropertiesSetOnce'], fields);
    expect(identifies.last['userPropertiesSetOnce'], isNull);
    expect(identifies.last['userProperties'], {'user_role': 'member'});
    expect(captures.first['properties'], containsPair('auth_provider', 'google'));
    for (final entry in fields.entries) {
      expect(captures.first['properties'], containsPair(entry.key, entry.value));
      expect(captures.last['properties'], isNot(contains(entry.key)));
    }
    await adapter.settleIdentity('other', reset: true);
    await adapter.deliver(eventName: 'Account Created', properties: {});
    expect(captures.last['properties'], isNot(contains('install_source')));
    expect(identifies.last['userPropertiesSetOnce'], isNull);
    expect(requests, ['capture', 'take']);
  });

  test('a missing native channel still identifies and delivers the original event', () async {
    messenger.setMockMethodCallHandler(play, null);
    await adapter.init();
    adapter.identify(userId: 'u');
    await adapter.deliver(eventName: 'Account Created', properties: {'is_first_auth': true});
    expect(identifies.single['userPropertiesSetOnce'], isNull);
    expect(captures.single['properties'], containsPair('is_first_auth', true));
  });

  test('a delayed result cannot cross an identity change', () async {
    final started = Completer<void>();
    final pending = Completer<Map<String, String>>();
    messenger.setMockMethodCallHandler(play, (call) async {
      if (call.method != 'take') return null;
      started.complete();
      return pending.future;
    });
    await adapter.init();
    adapter.identify(userId: 'u');
    await started.future;
    adapter.identify(userId: 'other');
    pending.complete(fields);
    await adapter.deliver(eventName: 'Account Created', properties: {});
    expect(identifies.last['userId'], 'other');
    expect(identifies.last['userPropertiesSetOnce'], isNull);
    expect(captures.single['properties'], isNot(contains('install_source')));
  });

  test('an unresponsive Play service cannot strand sign-in analytics', () async {
    final pending = Completer<void>();
    messenger.setMockMethodCallHandler(play, (_) => pending.future);
    await adapter.init();
    adapter.identify(userId: 'u');
    await adapter.deliver(eventName: 'Account Created', properties: {});
    expect(identifies.single['userId'], 'u');
    expect(identifies.single['userPropertiesSetOnce'], isNull);
    expect(captures.single['properties'], isNot(contains('install_source')));
    pending.complete();
  });

  test('turning analytics off discards pending attribution', () async {
    await adapter.init();
    adapter.disable();
    adapter.enable();
    await adapter.settleIdentity('u', reset: true);
    expect(requests, ['capture', 'take']);
    expect(identifies.single['userPropertiesSetOnce'], isNull);
  });

  test('analytics off skips capture', () async {
    SharedPreferences.setMockInitialValues({'product_analytics_enabled': false});
    await adapter.init();
    expect(requests, isEmpty);
  });
}
