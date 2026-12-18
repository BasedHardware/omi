import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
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
}
