import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/remote_copy/remote_copy.dart';
import 'package:omi/services/remote_copy/remote_copy_store.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// The flag snapshot as the Omi flag store would answer it for whoever is signed in.
class _Flags implements AnalyticsAdapter, AnalyticsIdentityAdapter, AnalyticsFeatureFlagAdapter {
  Object? payload;
  bool reachable = true;
  int reloads = 0;
  final superProperties = <String, Object>{};

  @override
  bool isInitialized = false;

  @override
  Future<void> init() async => isInitialized = true;

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async => identity ?? 'anonymous';

  @override
  Future<bool> reloadFeatureFlags() async {
    reloads++;
    return reachable;
  }

  @override
  Future<Object?> getFeatureFlagPayload(String key) async => key == RemoteCopy.flag ? payload : null;

  @override
  Future<bool> isFeatureEnabled(String key) async => false;

  @override
  Future<String?> getFeatureFlagVariant(String key) async => null;

  @override
  void registerSuperProperties(Map<String, Object> properties) => superProperties.addAll(properties);

  @override
  void track({required String eventName, Map<String, Object>? properties}) {}

  @override
  void alias({required String newUserId}) {}

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}

  @override
  void setInteractionContext({String? screenName, required String target}) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}

const _title = {
  'noConversationsYet': {'en': 'Nothing recorded yet'},
};

void main() {
  setUpAll(() => Env.overrideApiBaseUrl('http://127.0.0.1/'));
  tearDownAll(Env.clearApiBaseUrlOverride);
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  late _Flags flags;
  late List<Map<String, String>> fallbacks;

  Future<void> boot({Map<String, Object> saved = const {}, bool foreground = true}) async {
    AnalyticsManager.resetForTesting();
    RemoteCopyStore.debugReset();
    SharedPreferences.setMockInitialValues(saved);
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '2.3.4', buildNumber: '567', buildSignature: '');
    await SharedPreferencesUtil.init();
    binding.handleAppLifecycleStateChanged(foreground ? AppLifecycleState.resumed : AppLifecycleState.hidden);
    flags = _Flags();
    fallbacks = [];
    AnalyticsManager.configure(flags);
    await AnalyticsManager.init();
    RemoteCopyStore.start();
    RemoteCopyStore.debugFallbackSink = (name, fields) => fallbacks.add(fields);
  }

  Future<void> signIn(String uid) async {
    await SharedPreferencesUtil().saveString('uid', uid);
    AnalyticsManager().bindIdentity(uid);
    await pumpEventQueue();
  }

  String? shown() => RemoteCopy.active?.text('noConversationsYet', 'en');

  tearDown(() {
    RemoteCopyStore.debugReset();
    AnalyticsManager.resetForTesting();
  });

  test('the account payload applies after one flag refresh and is kept for the next launch', () async {
    await boot();
    flags.payload = _title;
    expect(shown(), isNull);
    await signIn('user-a');
    expect(flags.reloads, 1);
    expect(shown(), 'Nothing recorded yet');
    expect(RemoteCopy.active!.owner, 'user-a');

    final saved = jsonDecode(SharedPreferencesUtil().getString(RemoteCopyStore.cacheKey)) as Map;
    expect(saved['uid'], 'user-a');

    // Next launch, flag store unreachable: the saved payload shows before any request answers.
    await boot(saved: {'uid': 'user-a', RemoteCopyStore.cacheKey: jsonEncode(saved)});
    expect(shown(), 'Nothing recorded yet');
    flags.reachable = false;
    await signIn('user-a');
    expect(shown(), 'Nothing recorded yet');
  });

  test('a background launch asks nothing until the app is opened', () async {
    await boot(foreground: false);
    flags.payload = _title;
    await signIn('user-a');
    expect(flags.reloads, 0);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpEventQueue();
    expect(flags.reloads, 1);
    expect(shown(), 'Nothing recorded yet');
  });

  test('another account clears the copy and the saved payload', () async {
    await boot();
    flags.payload = _title;
    await signIn('user-a');
    expect(shown(), 'Nothing recorded yet');

    flags.payload = null;
    await signIn('user-b');
    expect(shown(), isNull);
    expect(SharedPreferencesUtil().getString(RemoteCopyStore.cacheKey), isEmpty);
  });

  test('a saved payload of another account is never shown', () async {
    final saved = jsonEncode({'uid': 'user-a', 'payload': jsonEncode(_title)});
    await boot(saved: {'uid': 'user-b', RemoteCopyStore.cacheKey: saved});
    expect(shown(), isNull);
    flags.reachable = false;
    await signIn('user-b');
    expect(shown(), isNull);
    expect(SharedPreferencesUtil().getString(RemoteCopyStore.cacheKey), isEmpty);
  });

  test('a failed foreground read retries on resume', () async {
    await boot();
    flags.reachable = false;
    await signIn('user-a');
    expect(shown(), isNull);
    flags.reachable = true;
    flags.payload = _title;
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpEventQueue();
    expect(flags.reloads, 2);
    expect(shown(), 'Nothing recorded yet');
  });

  test('a removed rule and opting out clear copy before the private flags answer', () async {
    await boot();
    flags.payload = _title;
    await signIn('user-a');
    flags.payload = null;
    await AnalyticsManager().reloadFeatureFlags();
    await pumpEventQueue();
    expect(shown(), isNull);

    flags.payload = _title;
    await AnalyticsManager().reloadFeatureFlags();
    await pumpEventQueue();
    expect(shown(), 'Nothing recorded yet');
    AnalyticsFlagReader.setFlagsApiForTesting(
        OmiFlagsApi(send: (_) async => http.Response('{"version":null,"flags":[]}', 200)));
    await AnalyticsManager().optOutTracking();
    expect(shown(), isNull);
    expect(SharedPreferencesUtil().getString(RemoteCopyStore.cacheKey), isEmpty);
  });

  test('each refused part is reported once per payload, with the shared closed fields', () async {
    await boot();
    flags.payload = {
      ..._title,
      'noSuchKey': {'en': 'x'},
      'noConversationsOnDate': {'en': 'Nothing that day'},
    };
    await signIn('user-a');
    expect(shown(), 'Nothing recorded yet');
    expect(fallbacks, [
      for (final reason in ['unknown_key', 'placeholder_mismatch'])
        {
          'component': 'remote_copy',
          'area': 'remote_copy',
          'from': 'remote',
          'to': 'built_in',
          'reason': reason,
          'outcome': 'degraded',
        },
    ]);
    await AnalyticsManager().reloadFeatureFlags();
    await pumpEventQueue();
    expect(fallbacks, hasLength(2));

    flags.payload = 'not json';
    await AnalyticsManager().reloadFeatureFlags();
    await pumpEventQueue();
    expect(shown(), isNull);
    expect(fallbacks.last['reason'], 'parse_error');
  });

  test('an arm that is shown is recorded as a PostHog exposure of the test', () async {
    await boot();
    flags.payload = {
      'noConversationsYet': {
        'test': 'mobile-copy-home-empty-v1',
        'variants': {
          'short': {'en': 'Nothing yet'},
        },
      },
    };
    await signIn('user-a');
    Map<String, Object> exposures() => {
          for (final e in flags.superProperties.entries)
            if (e.key.startsWith(r'$feature/')) e.key: e.value
        };
    expect(exposures(), isEmpty, reason: 'nothing is recorded until the text is read');
    final text = shown();
    await pumpEventQueue();
    expect(exposures(), {r'$feature/mobile-copy-home-empty-v1': text == null ? 'control' : 'short'});
  });
}
