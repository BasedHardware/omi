// With usage analytics off the phone still learns that Omi stopped a feature for everyone. The whole
// request is read off a local server here, so nothing about the person or the phone can slip in.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/experiments/emergency_switches.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_choice.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// The analytics SDK: every call it gets, so a profile or an event would show up here.
class _Sdk implements AnalyticsAdapter {
  final calls = <String>[];

  @override
  bool get isInitialized => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => calls.add('${invocation.memberName}');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const stopped = 'mobile-on-device-runner-disabled';
  late HttpServer server;
  late List<({String line, Map<String, String> headers, String body})> requests;
  var status = 200;
  var switches = <String, Object?>{};

  setUp(() async {
    HttpOverrides.global = null;
    requests = [];
    status = 200;
    switches = {stopped: true, 'mobile-phone-mic-disabled': false};
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      final headers = <String, String>{};
      request.headers.forEach((name, values) => headers[name] = values.join(','));
      requests.add((
        line: '${request.method} ${request.uri}',
        headers: headers,
        body: await utf8.decodeStream(request),
      ));
      request.response.statusCode = status;
      request.response.write(jsonEncode({'version': 3, 'switches': switches}));
      await request.response.close();
    });
    AnalyticsManager.resetForTesting();
    EmergencySwitches.resetForTesting();
    OnDeviceRunnerGate.debugReset();
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    SharedPreferences.setMockInitialValues({
      'uid': 'account-1',
      'email': 'someone@example.com',
      AnalyticsChoice.key: false,
    });
    await SharedPreferencesUtil.init();
  });

  tearDown(() async {
    AnalyticsManager.resetForTesting();
    EmergencySwitches.resetForTesting();
    OnDeviceRunnerGate.debugReset();
    await server.close(force: true);
  });

  /// As after a launch of an app whose person had turned analytics off.
  Future<void> off() async {
    await AnalyticsManager().optOutTracking();
    await AnalyticsManager().reloadFeatureFlags();
  }

  test('off: one request, and it says only which system the phone runs', () async {
    await off();
    expect(requests, hasLength(1));
    expect(requests.single.line, 'GET /v1/flags/emergency?platform=android');
    expect(requests.single.body, isEmpty);
    expect(requests.single.headers.keys.toSet(), {'host', 'user-agent', 'accept-encoding', 'content-length'});
    expect(requests.single.headers['user-agent'], startsWith('Dart/'));
    expect(requests.single.headers['content-length'], '0');
  });

  test('off: the request is the same for everyone, through sign-in, restart, sign-out and another account', () async {
    final sdk = _Sdk();

    Future<void> launch() async {
      AnalyticsManager.resetForTesting();
      EmergencySwitches.resetForTesting();
      AnalyticsManager.configure(sdk);
      await SharedPreferencesUtil.init();
      final uid = SharedPreferencesUtil().uid;
      AnalyticsManager().bindIdentity(uid.isEmpty ? null : uid);
      await AnalyticsManager.init();
      expect(AnalyticsManager.trackingEnabled, isFalse);
      await AnalyticsManager().reloadFeatureFlags();
    }

    Future<void> signIn(String uid) async {
      SharedPreferencesUtil().uid = uid;
      SharedPreferencesUtil().email = '$uid@example.com';
      SharedPreferencesUtil().givenName = 'Name of $uid';
      AnalyticsManager().bindIdentity(uid);
      EmergencySwitches.resetForTesting(); // The next read is due.
      await AnalyticsManager().reloadFeatureFlags();
    }

    Future<void> signOut() async {
      await clearPreferencesForSignOut();
      AnalyticsManager().bindIdentity(null);
      EmergencySwitches.resetForTesting();
      await AnalyticsManager().reloadFeatureFlags();
    }

    await launch();
    await signIn('account-1');
    await launch();
    await signOut();
    await launch();
    await signIn('account-2');
    await launch();

    expect(requests, hasLength(7), reason: 'one per launch, sign-in and sign-out');
    for (final request in requests) {
      expect(request.line, 'GET /v1/flags/emergency?platform=android');
      expect(request.body, isEmpty);
      expect(request.headers, requests.first.headers, reason: 'nothing tells two people or two launches apart');
    }
    expect(requests.first.headers, {
      'host': '127.0.0.1:${server.port}',
      'user-agent': startsWith('Dart/'),
      'accept-encoding': 'gzip',
      'content-length': '0',
    });
    expect(sdk.calls, isEmpty, reason: 'no profile, no event');
  });

  test('off: a feature stopped for everyone stops here too, and comes back when Omi lifts it', () async {
    await off();
    expect(AnalyticsManager().isBooleanFeatureEnabledCached(stopped), isTrue);
    expect(await AnalyticsManager().resolvedBooleanFeatureFlag('mobile-phone-mic-disabled', refresh: false), isFalse);
    expect(await OnDeviceRunnerGate.enabled(), isFalse);

    switches = {stopped: false};
    EmergencySwitches.resetForTesting();
    OnDeviceRunnerGate.debugReset();
    await AnalyticsManager().reloadFeatureFlags();
    expect(await OnDeviceRunnerGate.enabled(), isTrue);
  });

  test('off: a key that is no emergency switch has no answer', () async {
    await off();
    expect(await AnalyticsManager().resolvedBooleanFeatureFlag('an-experiment', refresh: false), isNull);
    expect(await AnalyticsManager().isFeatureEnabled('an-experiment'), isFalse);
  });

  test('off: a server without the route changes nothing', () async {
    status = 404;
    await AnalyticsManager().optOutTracking();
    expect(await AnalyticsManager().reloadFeatureFlags(), isFalse);
    expect(await OnDeviceRunnerGate.enabled(), isTrue);
  });

  test('off: nothing about the read is stored', () async {
    final prefs = await SharedPreferences.getInstance();
    await AnalyticsManager().optOutTracking();
    final before = {for (final key in prefs.getKeys()) key: prefs.get(key)};
    await AnalyticsManager().reloadFeatureFlags();
    expect({for (final key in prefs.getKeys()) key: prefs.get(key)}, before);
  });

  test('on: this request is never made', () async {
    AnalyticsManager().isBooleanFeatureEnabledCached(stopped);
    await AnalyticsManager().reloadFeatureFlags();
    expect(requests, isEmpty);
  });
}
