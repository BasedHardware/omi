import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Omi's flag store as the PostHog adapter reads it: one rule per key.
class _VariantAdapter
    implements AnalyticsAdapter, AnalyticsIdentityAdapter, AnalyticsFeatureFlagAdapter, AnalyticsResolvedFlagAdapter {
  bool _initialized = false;
  Map<String, OmiFlag> flags = {};
  bool unreadable = false;
  final settles = <Completer<String>>[];

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async {
    _initialized = true;
  }

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) {
    final completer = Completer<String>();
    settles.add(completer);
    return completer.future;
  }

  @override
  Future<bool> isFeatureEnabled(String key) async => flags[key]?.enabled ?? false;

  @override
  Future<Object?> getFeatureFlagPayload(String key) async => null;

  @override
  Future<bool> reloadFeatureFlags() async => true;

  @override
  Future<String?> getFeatureFlagVariant(String key) async {
    if (unreadable) throw StateError('unreadable');
    final flag = flags[key];
    if (flag == null || !flag.enabled) return null;
    return flag.variant;
  }

  @override
  Future<bool?> resolvedFeatureEnabled(String key) async => flags[key]?.enabled;

  @override
  void track({required String eventName, Map<String, Object>? properties}) {}

  @override
  void alias({required String newUserId}) {}

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}

  @override
  void setInteractionContext({String? screenName, required String target}) {}

  @override
  void registerSuperProperties(Map<String, Object> properties) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const key = CaptureStallNudgePolicy.variantFlag;
  late _VariantAdapter adapter;

  setUp(() async {
    AnalyticsManager.resetForTesting();
    CaptureStallNudgePolicy.lastResolved = null;
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '2.3.4',
      buildNumber: '567',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    adapter = _VariantAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity('user-a');
    adapter.settles.last.complete('user-a');
    await pumpEventQueue();
  });

  tearDown(AnalyticsManager.resetForTesting);

  OmiFlag rule({required bool enabled, String? variant}) => (enabled: enabled, variant: variant, payloadJson: null);

  test('an admitted variant is the treatment', () async {
    for (final variant in CaptureStallVariant.values) {
      adapter.flags = {key: rule(enabled: true, variant: variant.name)};
      final treatment = await CaptureStallNudgePolicy.treatment();
      expect(treatment.variant, variant);
      expect(treatment.resolved, isTrue);
      expect(treatment.wire, variant.name);
    }
  });

  test('a rule the account is not admitted to is the shadow remainder', () async {
    adapter.flags = {key: rule(enabled: false)};
    final treatment = await CaptureStallNudgePolicy.treatment();
    expect(treatment.variant, CaptureStallVariant.shadow);
    expect(treatment.resolved, isTrue);
  });

  test('no rule at all is the default-on case, recorded as unresolved', () async {
    adapter.flags = {};
    final treatment = await CaptureStallNudgePolicy.treatment();
    expect(treatment.variant, CaptureStallVariant.live);
    expect(treatment.resolved, isFalse);
    expect(treatment.wire, 'unresolved');
  });

  test('a boolean or unknown variant is not a resolved answer', () async {
    adapter.flags = {key: rule(enabled: true)};
    final treatment = await CaptureStallNudgePolicy.treatment();
    expect(treatment.variant, CaptureStallVariant.live);
    expect(treatment.resolved, isFalse);

    adapter.flags = {key: rule(enabled: true, variant: 'purple')};
    expect((await CaptureStallNudgePolicy.treatment()).resolved, isFalse);
  });

  test('a failed or vanished read keeps the last variant the store answered', () async {
    adapter.flags = {key: rule(enabled: true, variant: 'off')};
    expect((await CaptureStallNudgePolicy.treatment()).variant, CaptureStallVariant.off);

    adapter.unreadable = true;
    final kept = await CaptureStallNudgePolicy.treatment();
    expect(kept.variant, CaptureStallVariant.off);
    expect(kept.resolved, isTrue);

    adapter.unreadable = false;
    adapter.flags = {};
    expect((await CaptureStallNudgePolicy.treatment()).variant, CaptureStallVariant.off);
  });

  test('the last variant does not cross an identity change', () async {
    adapter.flags = {key: rule(enabled: true, variant: 'off')};
    await CaptureStallNudgePolicy.treatment();

    AnalyticsManager().bindIdentity('user-b');
    adapter.settles.last.complete('user-b');
    await pumpEventQueue();

    // The store holds nothing for the new account: the retired answer is not reused.
    adapter.flags = {};
    final treatment = await CaptureStallNudgePolicy.treatment();
    expect(treatment.variant, CaptureStallVariant.live);
    expect(treatment.resolved, isFalse);

    adapter.flags = {key: rule(enabled: true, variant: 'shadow')};
    expect((await CaptureStallNudgePolicy.treatment()).variant, CaptureStallVariant.shadow);
  });

  test('an unsettled identity answers the default without asking the store', () async {
    adapter.flags = {key: rule(enabled: true, variant: 'off')};
    AnalyticsManager().bindIdentity('user-c');

    final treatment = await CaptureStallNudgePolicy.treatment();
    expect(treatment.variant, CaptureStallVariant.live);
    expect(treatment.resolved, isFalse);
    adapter.settles.last.complete('user-c');
    await pumpEventQueue();
  });

  test('with analytics consent off the store is not read and the default applies', () async {
    adapter.flags = {key: rule(enabled: true, variant: 'off')};
    await CaptureStallNudgePolicy.treatment();
    await AnalyticsManager().optOutTracking();

    final treatment = await CaptureStallNudgePolicy.treatment();
    expect(treatment.variant, CaptureStallVariant.live);
    expect(treatment.resolved, isFalse);
    expect(treatment.wire, 'unresolved');
  });
}
