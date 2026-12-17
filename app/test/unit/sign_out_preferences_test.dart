import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/utils/wal_file_manager.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({
      'btDevice': '{"id":"AA:BB"}',
      'deviceName': 'Omi',
      'doubleTapAction': 2,
      'showShortConversations': true,
      'uid': 'user-123',
      'givenName': 'Ada',
      'onboardingCompleted': true,
    });
    await SharedPreferencesUtil.init();
  });

  test('sign out keeps the paired device and display preferences', () async {
    await clearPreferencesForSignOut();
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('btDevice'), '{"id":"AA:BB"}');
    expect(prefs.getString('deviceName'), 'Omi');
    expect(prefs.getInt('doubleTapAction'), 2);
    expect(prefs.getBool('showShortConversations'), isTrue);
  });

  test('sign out clears account-scoped values', () async {
    await clearPreferencesForSignOut();
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('uid'), isNull);
    expect(prefs.getString('givenName'), isNull);
    expect(prefs.getBool('onboardingCompleted'), isNull);
  });

  for (final mode in ['light', 'dark', 'system']) {
    test('sign out preserves explicit $mode appearance across restart', () async {
      await SharedPreferencesUtil().setAppearanceMode(mode);
      await clearPreferencesForSignOut();
      final prefs = await SharedPreferences.getInstance();
      await prefs.reload();
      expect(prefs.getString(SharedPreferencesUtil.appearanceModeKey), mode);
      await SharedPreferencesUtil.init();

      expect(SharedPreferencesUtil().appearanceMode, mode);
    });
  }

  test('deleted-account uids loaded untyped from disk survive sign out and still read back', () async {
    // After a cold start the store hands lists back as List<Object?>, not List<String>.
    SharedPreferences.setMockInitialValues({
      'uid': 'user-123',
      deletedAccountUidsKey: <Object?>['dead-a', 'dead-b']
    });
    await SharedPreferencesUtil.init();

    await clearPreferencesForSignOut();

    expect(await readDeletedAccountUids(), ['dead-a', 'dead-b']);
    expect((await SharedPreferences.getInstance()).getString('uid'), isNull);
  });

  test('sign out keeps every saved device and its AccessorySetupKit authorization (phone-bound)', () async {
    final calls = <String>[];
    final previous = AccessorySetup.instance;
    AccessorySetup.instance = AccessorySetup(
      isIOS: true,
      debugLog: (_) {},
      invoke: (method, [args]) async {
        calls.add(method);
        return method == 'isSupported' ? true : null;
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
    SharedPreferences.setMockInitialValues({
      'btDevice': '{"id":"AA:BB"}',
      'btDevices': ['{"id":"AA:BB"}', '{"id":"CC:DD"}'],
      'uid': 'user-123',
    });
    await SharedPreferencesUtil.init();

    await clearPreferencesForSignOut();

    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getStringList('btDevices'), hasLength(2));
    expect(calls, isEmpty, reason: 'sign out never removes accessories or native reconnect state');
    // Only account deletion gives the phone's devices up.
    final source = File('lib/pages/settings/sign_out.dart').readAsStringSync();
    expect(source, isNot(contains('removeAll')));
    expect(source, isNot(contains('forgetPairedDevicesForDeletedAccount')));
    expect(source, isNot(contains('forgetDevice')));
  });

  test('the keep-list holds no credentials', () {
    for (final key in kPreferencesKeptOnSignOut) {
      expect(key.toLowerCase(), isNot(contains('token')));
      expect(key.toLowerCase(), isNot(contains('password')));
      expect(key, isNot('uid'));
    }
  });

  for (final pending in [false, true]) {
    test('onboarding resets device and account settings, keeping only a pending WAL owner (pending=$pending)',
        () async {
      final prefs = await SharedPreferences.getInstance();
      if (pending) await prefs.setString(WalFileManager.ownerStampPendingKey, 'user-123');
      await SharedPreferencesUtil().clear();
      await prefs.reload();
      expect(prefs.getKeys(), pending ? {WalFileManager.ownerStampPendingKey} : isEmpty);
      expect(WalFileManager.pendingOwnerStamp, pending ? 'user-123' : '');
    });
  }

  // #28819 residual: the sign-out wipe must never leave a moment with the kept keys gone from disk.
  for (var survives = 1; survives <= 3; survives++) {
    test('onboarding keeps the pending owner if interrupted after $survives removals', () async {
      final store = _DyingStore({
        'flutter.uid': 'user-123',
        'flutter.${WalFileManager.ownerStampPendingKey}': 'user-123',
        'flutter.givenName': 'Ada',
        'flutter.deviceName': 'Omi',
        'flutter.onboardingCompleted': true,
      });
      SharedPreferences.resetStatic();
      SharedPreferencesStorePlatform.instance = store;
      await SharedPreferencesUtil.init();
      store.writesBeforeDeath = survives;

      await expectLater(SharedPreferencesUtil().clear(), throwsA(isA<StateError>()));
      expect(store.data['flutter.${WalFileManager.ownerStampPendingKey}'], 'user-123');
    });

    test('a process death after $survives disk write(s) of the sign-out wipe keeps the kept keys', () async {
      final store = _DyingStore({
        'flutter.uid': 'user-123',
        'flutter.givenName': 'Ada',
        'flutter.onboardingCompleted': true,
        'flutter.${WalFileManager.ownerStampPendingKey}': 'user-123',
        'flutter.$deletedAccountUidsKey': <String>['dead-a'],
      });
      SharedPreferences.resetStatic();
      SharedPreferencesStorePlatform.instance = store;
      await SharedPreferencesUtil.init();
      store.writesBeforeDeath = survives;

      await expectLater(clearPreferencesForSignOut(), throwsA(isA<StateError>()));

      // Next launch: what reached the disk.
      expect(store.data['flutter.${WalFileManager.ownerStampPendingKey}'], 'user-123');
      expect(store.data['flutter.$deletedAccountUidsKey'], ['dead-a']);
    });
  }
}

/// A store whose process dies (throws) after [writesBeforeDeath] writes reached the disk.
class _DyingStore extends SharedPreferencesStorePlatform {
  _DyingStore(Map<String, Object> initial) : data = Map.of(initial);

  final Map<String, Object> data;
  int writesBeforeDeath = 1 << 30;

  void _write() {
    if (writesBeforeDeath-- <= 0) throw StateError('process died');
  }

  @override
  Future<Map<String, Object>> getAll() async => Map<String, Object>.from(data);

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    _write();
    data[key] = value;
    return true;
  }

  @override
  Future<bool> remove(String key) async {
    _write();
    data.remove(key);
    return true;
  }

  @override
  Future<bool> clear() async {
    _write();
    data.clear();
    return true;
  }
}
