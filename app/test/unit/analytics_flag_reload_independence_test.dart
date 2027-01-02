import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_choice.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Each flag reload is a separate request the test answers; identities settle at once.
class _Flags
    implements AnalyticsAdapter, AnalyticsIdentityAdapter, AnalyticsFeatureFlagAdapter, AnalyticsBooleanFlagAdapter {
  final flags = <String, bool>{};
  final reloads = <Completer<bool>>[];
  bool _initialized = false;

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async => _initialized = true;

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async => identity ?? 'anonymous-device';

  @override
  bool isBooleanFeatureEnabledCached(String key) => flags[key] == true;

  @override
  Future<bool> isBooleanFeatureEnabled(String key) async => flags[key] == true;

  @override
  Future<bool> isFeatureEnabled(String key) async => flags[key] == true;

  @override
  Future<bool> reloadFeatureFlags() {
    final reply = Completer<bool>();
    reloads.add(reply);
    return reply.future;
  }

  @override
  Future<Object?> getFeatureFlagPayload(String key) async => null;

  @override
  Future<String?> getFeatureFlagVariant(String key) async => null;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Every flag gate asks for its own reload: none joins another caller's request, so none inherits
/// a request made for an earlier session or that request's failure.
void main() {
  setUpAll(() => Env.overrideApiBaseUrl('http://127.0.0.1/'));
  tearDownAll(Env.clearApiBaseUrlOverride);
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Flags store;

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1', buildNumber: '1', buildSignature: '');
    await SharedPreferencesUtil.init();
    store = _Flags();
    AnalyticsManager.configure(store);
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity('owner-a');
    await pumpEventQueue();
  });

  tearDown(AnalyticsManager.resetForTesting);

  test('signing out and back into the same account starts a new reload', () async {
    unawaited(AnalyticsManager().reloadFeatureFlags());
    AnalyticsManager().bindIdentity(null);
    await pumpEventQueue();
    AnalyticsManager().bindIdentity('owner-a');
    await pumpEventQueue();
    final fresh = AnalyticsManager().resolvedBooleanFeatureFlag('mobile-phone-mic-kill', refresh: true);
    expect(store.reloads, hasLength(2));
    store.flags['mobile-phone-mic-kill'] = true;
    store.reloads.last.complete(true);
    expect(await fresh, isTrue, reason: "the new session's own answer");
  });

  test("a gate needing a fresh answer does not inherit an earlier request's failure", () async {
    final earlier = AnalyticsManager().reloadFeatureFlags();
    final fresh =
        AnalyticsManager().refreshBooleanFeatureFlag('sync-backlog-fleet-snapshot', requireSuccessfulReload: true);
    expect(store.reloads, hasLength(2));
    store.reloads.first.complete(false);
    store.flags['sync-backlog-fleet-snapshot'] = true;
    store.reloads.last.complete(true);
    expect(await earlier, isFalse);
    expect(await fresh, isTrue);
  });

  test('opted-out launch keeps Omi answers on unavailable snapshots without starting tracking', () async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({AnalyticsChoice.key: false});
    await SharedPreferencesUtil.init();
    final sdk = _Flags();
    AnalyticsManager.configure(sdk);
    var body = '{"version":1,"flags":[{"key":"k","enabled":true}]}';
    AnalyticsFlagReader.setFlagsApiForTesting(OmiFlagsApi(send: (_) async => http.Response(body, 200)));
    await AnalyticsManager.init();
    final manager = AnalyticsManager()..bindIdentity('owner-a');
    expect(await manager.refreshBooleanFeatureFlag('k'), isTrue);
    body = '{"version":null,"flags":[]}';
    expect(await manager.reloadFeatureFlags(), isFalse);
    expect(manager.resolvedCachedBoolean('k'), isTrue);
    expect(await manager.isFeatureEnabled('k'), isTrue);
    expect(manager.recordFeatureFlagExposure('k', 'on'), isFalse);
    expect(AnalyticsManager.trackingEnabled, isFalse);
    expect(manager.settledDistinctId, isNull);
    expect(sdk.isInitialized, isFalse);
    expect(sdk.reloads, isEmpty);
    body = '{"version":2,"flags":[]}';
    expect(await manager.reloadFeatureFlags(), isTrue);
    expect(manager.resolvedCachedBoolean('k'), isNull);
  });

  test('opted-out answers and in-flight reads cannot cross accounts', () async {
    final manager = AnalyticsManager();
    await manager.optOutTracking();
    final pending = Completer<http.Response>();
    AnalyticsFlagReader.setFlagsApiForTesting(OmiFlagsApi(send: (_) => pending.future));
    final read = manager.reloadFeatureFlags();
    manager.bindIdentity('owner-b');
    pending.complete(http.Response('{"version":1,"flags":[{"key":"k","enabled":true}]}', 200));
    expect(await read, isFalse);
    expect(manager.resolvedCachedBoolean('k'), isNull);
  });

  test('experimental design retries a failed read on resume', () async {
    final binding = WidgetsBinding.instance;
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    ExperimentalDesign.start();
    store.reloads.single.complete(false);
    await pumpEventQueue();
    expect(ExperimentalDesign.byFlag, isFalse);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    store.flags[ExperimentalDesign.enabledFlag] = true;
    expect(store.reloads, hasLength(2));
    store.reloads.last.complete(true);
    await pumpEventQueue();
    expect(ExperimentalDesign.byFlag, isTrue);
  });
}
