// Analytics turned off with the switch of an earlier version is off: nothing starts, nothing is
// sent, and it stays that way after an update, a restart, and signing out and in.
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_android/shared_preferences_android.dart';
import 'package:shared_preferences_platform_interface/in_memory_shared_preferences_async.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_async_platform_interface.dart';
import 'package:shared_preferences_platform_interface/types.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_choice.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

class _Sdk implements AnalyticsAdapter {
  final calls = <String>[];

  @override
  bool isInitialized = false;

  @override
  Future<void> init() async {
    calls.add('init');
    isInitialized = true;
  }

  @override
  void track({required String eventName, Map<String, Object>? properties}) => calls.add('track $eventName');

  @override
  dynamic noSuchMethod(Invocation invocation) => calls.add('${invocation.memberName}');
}

/// The phone's other preferences files.
base class _Files extends InMemorySharedPreferencesAsync {
  _Files(this.files) : super.empty();

  final Map<String, Map<String, Object>> files;

  @override
  Future<Map<String, Object>> getPreferences(
          GetPreferencesParameters parameters, SharedPreferencesOptions options) async =>
      files[(options as SharedPreferencesAsyncAndroidOptions).originalSharedPreferencesOptions!.fileName] ?? {};
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late _Sdk sdk;

  /// A launch: the events recorded before the choice is read, then everything the SDK was asked.
  Future<void> launch({String uid = ''}) async {
    AnalyticsManager.resetForTesting();
    AnalyticsManager.configure(sdk = _Sdk());
    AnalyticsManager().track('before the choice is read');
    await AnalyticsManager.init();
    await SharedPreferencesUtil.init();
    if (uid.isNotEmpty) SharedPreferencesUtil().uid = uid;
    AnalyticsManager().bindIdentity(uid.isEmpty ? null : uid);
    AnalyticsManager().identify();
    AnalyticsManager().track('after it');
    await AnalyticsManager.flushPending(force: true);
  }

  void phone(TargetPlatform platform, {Map<String, Object> earlierSdk = const {}}) {
    debugDefaultTargetPlatformOverride = platform;
    SharedPreferencesAsyncPlatform.instance = _Files({'com.mixpanel.android.mpmetrics.Mixpanel': earlierSdk});
  }

  setUp(() {
    phone(TargetPlatform.iOS);
    PackageInfo.setMockInitialValues(
        appName: 'Omi', packageName: 'test', version: '1.0.0', buildNumber: '1', buildSignature: '');
  });

  tearDown(() {
    debugDefaultTargetPlatformOverride = null;
    SharedPreferencesAsyncPlatform.instance = null;
    AnalyticsManager.resetForTesting();
  });

  for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
    for (final (name, leave) in [
      ('sign out', clearPreferencesForSignOut),
      ('use a different account', () => SharedPreferencesUtil().clear()),
    ]) {
      test('${platform.name}: an earlier off holds after an update, a restart and $name', () async {
        phone(platform);
        SharedPreferences.setMockInitialValues({'optInAnalytics': false, 'uid': 'first'});

        await launch(uid: 'first');
        expect(sdk.calls, isEmpty);
        expect(AnalyticsManager.trackingConsent.value, isFalse);

        await launch(uid: 'first');
        expect(sdk.calls, isEmpty);

        await leave();
        for (final uid in ['', 'first', 'second']) {
          await launch(uid: uid);
          expect(sdk.calls, isEmpty, reason: 'signed in as "$uid"');
        }
      });
    }
  }

  test('nobody chose, or the switch was left on: analytics works and no choice is written', () async {
    for (final stored in [
      <String, Object>{},
      <String, Object>{'optInAnalytics': true},
    ]) {
      SharedPreferences.setMockInitialValues(stored);
      await launch(uid: 'first');
      expect(sdk.calls, containsAll(['init', 'track after it']), reason: '$stored');
      expect(SharedPreferencesUtil.rawPreferences!.containsKey(AnalyticsChoice.key), isFalse);
    }
  });

  test('a later choice wins over the earlier switch', () async {
    SharedPreferences.setMockInitialValues({'optInAnalytics': false, AnalyticsChoice.key: true});
    await launch(uid: 'first');
    expect(sdk.calls, contains('track after it'));
  });

  test('Android: an off that only the earlier SDK still holds counts, an on does not', () async {
    for (final (saved, on) in [
      ({'opt_out_token': true}, false),
      ({'opt_out_token': false}, true),
      ({'opt_out_token': false, 'another_key': true}, true),
    ]) {
      phone(TargetPlatform.android, earlierSdk: saved);
      SharedPreferences.setMockInitialValues({});
      await launch(uid: 'first');
      expect(sdk.calls.contains('init'), on, reason: '$saved');
      expect(AnalyticsManager.trackingEnabled, on, reason: '$saved');
    }
  });

  test('preferences alone settle it for the parts of the app that run without analytics', () async {
    SharedPreferences.setMockInitialValues({'optInAnalytics': false});
    await SharedPreferencesUtil.init();
    expect(SharedPreferencesUtil().getBool(AnalyticsChoice.key, defaultValue: true), isFalse);
  });

  test('turning it on again starts the SDK', () async {
    SharedPreferences.setMockInitialValues({'optInAnalytics': false});
    await launch(uid: 'first');
    AnalyticsManager().optInTracking();
    await pumpEventQueue();
    AnalyticsManager().track('on again');
    await AnalyticsManager.flushPending(force: true);
    expect(sdk.calls, containsAll(['init', 'track on again']));

    await launch(uid: 'first');
    expect(sdk.calls, contains('track after it'));
  });
}
