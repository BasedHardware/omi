import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/home_empty_listening_hint.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Flag store stand-in: [flags] is the cached snapshot; each reload waits for the test to answer it.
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

const _key = HomeEmptyListeningHint.enabledFlag;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Flags store;

  Future<void> signIn(String uid) async {
    SharedPreferencesUtil().uid = uid;
    AnalyticsManager().bindIdentity(uid);
    await pumpEventQueue();
  }

  setUp(() async {
    AnalyticsManager.resetForTesting();
    HomeEmptyListeningHint.debugReset();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1', buildNumber: '1', buildSignature: '');
    await SharedPreferencesUtil.init();
    store = _Flags();
    AnalyticsManager.configure(store);
    await AnalyticsManager.init();
  });

  tearDown(() {
    HomeEmptyListeningHint.debugReset();
    AnalyticsManager.resetForTesting();
  });

  Future<void> answer(bool ok) async {
    store.reloads.last.complete(ok);
    await pumpEventQueue();
  }

  test('on only after a successful reload says on', () async {
    await signIn('owner-a');
    store.flags[_key] = true;
    HomeEmptyListeningHint.start();
    expect(HomeEmptyListeningHint.enabled, isFalse, reason: 'a cached answer alone is not a reload');
    HomeEmptyListeningHint.refreshIfDue();
    await answer(true);
    expect(HomeEmptyListeningHint.enabled, isTrue);
  });

  test('a failed reload is off even with on cached for the account', () async {
    await signIn('owner-a');
    store.flags[_key] = true;
    HomeEmptyListeningHint.start();
    HomeEmptyListeningHint.refreshIfDue();
    await answer(true);
    expect(HomeEmptyListeningHint.enabled, isTrue);
    unawaited(AnalyticsManager().reloadFeatureFlags());
    await answer(false);
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test("another gate's reload toggles an open Home both ways", () async {
    await signIn('owner-a');
    HomeEmptyListeningHint.start();
    store.flags[_key] = true;
    unawaited(AnalyticsManager().refreshBooleanFeatureFlag('mobile-experimental-design'));
    await answer(true);
    expect(HomeEmptyListeningHint.enabled, isTrue);
    store.flags[_key] = false;
    unawaited(AnalyticsManager().reloadFeatureFlags());
    await answer(true);
    expect(HomeEmptyListeningHint.enabled, isFalse, reason: 'rollback reaches the open Home');
  });

  test('signed out with an anonymous analytics identity: no request and off', () async {
    store.flags[_key] = true;
    AnalyticsManager().bindIdentity('');
    await pumpEventQueue();
    HomeEmptyListeningHint.start();
    HomeEmptyListeningHint.refreshIfDue();
    await pumpEventQueue();
    expect(store.reloads, isEmpty);
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test('an account handoff clears the old answer and ignores its late reply', () async {
    await signIn('owner-a');
    store.flags[_key] = true;
    HomeEmptyListeningHint.start();
    HomeEmptyListeningHint.refreshIfDue();
    await answer(true);
    expect(HomeEmptyListeningHint.enabled, isTrue);
    unawaited(AnalyticsManager().reloadFeatureFlags());
    final lateForA = store.reloads.last;
    await signIn('owner-b');
    expect(HomeEmptyListeningHint.enabled, isFalse);
    lateForA.complete(true);
    await pumpEventQueue();
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test('Home joins a reload in flight and skips one that just succeeded', () async {
    await signIn('owner-a');
    HomeEmptyListeningHint.start();
    unawaited(AnalyticsManager().reloadFeatureFlags());
    HomeEmptyListeningHint.refreshIfDue();
    await pumpEventQueue();
    expect(store.reloads, hasLength(1), reason: 'one request for both');
    await answer(true);
    HomeEmptyListeningHint.refreshIfDue();
    await pumpEventQueue();
    expect(store.reloads, hasLength(1), reason: 'a fresh success needs no second request');
  });

  test('after a failed reload Home does not ask again inside the window', () async {
    await signIn('owner-a');
    HomeEmptyListeningHint.start();
    HomeEmptyListeningHint.refreshIfDue();
    await answer(false);
    HomeEmptyListeningHint.refreshIfDue();
    HomeEmptyListeningHint.refreshIfDue();
    await pumpEventQueue();
    expect(store.reloads, hasLength(1), reason: 'bounded: one ask per ${HomeEmptyListeningHint.refreshEvery}');
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });
}
