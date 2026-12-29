import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/utils/firmware_update_hold.dart';
import 'package:omi/utils/wal_file_manager.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({
      'btDevice': '{"id":"AA:BB"}',
      'deviceName': 'Omi',
      'singleTapAction': 1,
      'doubleTapAction': 2,
      'tripleTapAction': 3,
      'showShortConversations': true,
      'uid': 'user-123',
      'givenName': 'Ada',
      'onboardingCompleted': true,
    });
    await SharedPreferencesUtil.init();
  });

  const phoneKeys = {
    'unlimitedLocalStorageEnabled',
    'localAudioRetention',
    'autoRemoveSyncedCopies',
    'autoRemoveSyncedCopiesDays',
    'autoRemoveSyncedCopiesDefaultMigrated',
    'localAudioRetentionDefaultMigrated',
  };
  test('both keep lists explicitly preserve all six phone preferences', () {
    expect(SharedPreferencesUtil.phoneAudioRetentionKeys, phoneKeys);
    expect(kPreferencesKeptOnSignOut, containsAll(phoneKeys));
  });

  for (final (route, reset) in [
    ('sign out', clearPreferencesForSignOut),
    ('use a different account', () => SharedPreferencesUtil().clear()),
  ]) {
    test('$route does not turn a legacy opt-out into Recent on startup', () async {
      SharedPreferences.setMockInitialValues({'autoRemoveSyncedCopies': false});
      await SharedPreferencesUtil.init();
      await reset();
      final prefs = SharedPreferencesUtil();
      await prefs.migrateAutoRemoveSyncedCopiesDefault();
      await prefs.migrateLocalAudioRetentionDefault();
      expect(prefs.localAudioRetention, isEmpty);
      expect(prefs.autoRemoveSyncedCopies, isFalse);
    });
    for (final (label, choice) in <(String, Map<String, Object>)>[
      ('Always', {'unlimitedLocalStorageEnabled': true, 'localAudioRetention': 'recent'}),
      ('Until you delete it', {'autoRemoveSyncedCopies': false}),
      ('recent', {'localAudioRetention': 'recent', 'unlimitedLocalStorageEnabled': false}),
      ('custom', {'autoRemoveSyncedCopies': true, 'autoRemoveSyncedCopiesDays': 21}),
      ('unset', {}),
    ]) {
      test('$route keeps $label across return and startup', () async {
        final saved = {
          ...choice,
          if (label != 'unset') ...{
            'autoRemoveSyncedCopiesDefaultMigrated': true,
            'localAudioRetentionDefaultMigrated': true,
          },
        };
        SharedPreferences.setMockInitialValues(
            {...saved, 'uid': 'returning', 'accountOnly': true, 'chatMessageDraft': 'draft'});
        await SharedPreferencesUtil.init();
        final store = await SharedPreferences.getInstance();
        void verify() {
          for (final key in phoneKeys) {
            expect(store.get(key), saved[key], reason: key);
          }
        }

        await reset();
        await store.reload();
        expect(store.containsKey('accountOnly'), isFalse);
        expect(store.containsKey('chatMessageDraft'), isFalse);
        expect(store.containsKey('uid'), isFalse);
        verify();
        await store.setString('uid', 'returning');
        await SharedPreferencesUtil.init();
        verify();
        await SharedPreferencesUtil().migrateAutoRemoveSyncedCopiesDefault();
        await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
        await store.reload();
        verify();
      });
    }
  }

  test('sign out keeps the paired device and display preferences', () async {
    await clearPreferencesForSignOut();
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('btDevice'), '{"id":"AA:BB"}');
    expect(prefs.getString('deviceName'), 'Omi');
    expect(prefs.getInt('singleTapAction'), 1);
    expect(prefs.getInt('doubleTapAction'), 2);
    expect(prefs.getInt('tripleTapAction'), 3);
    expect(prefs.getBool('showShortConversations'), isTrue);
  });

  test('a pendant that refused an update is still not offered it after sign out', () async {
    await (await FirmwareUpdateHold.load()).hold(deviceId: 'AA:BB', version: '3.0.26');
    await clearPreferencesForSignOut();
    await SharedPreferencesUtil.init();
    final pendant = BtDevice(id: 'AA:BB', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.21');
    expect(await FirmwareUpdateHold.heldFor(pendant, '3.0.26'), isTrue);
    expect(FirmwareUpdateHold.mayOffer(pendant, '3.0.27'), isFalse);
  });

  test('sign out clears account-scoped values', () async {
    await clearPreferencesForSignOut();
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('uid'), isNull);
    expect(prefs.getString('givenName'), isNull);
    expect(prefs.getBool('onboardingCompleted'), isNull);
  });

  for (final (name, wipe) in [
    ('sign out', clearPreferencesForSignOut),
    ('a full clear', () => SharedPreferencesUtil().clear()),
  ]) {
    test('$name deletes memories not sent yet and keeps the server cancels still owed', () async {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setStringList('pendingMemories:user-123', ['{"id":"draft"}']);
      await prefs.setStringList('pendingMemories:another-user', ['{"id":"other"}']);
      await prefs.setStringList(SharedPreferencesUtil.walServerCancelTombstonesKey, ['{"job_id":"job-1"}']);

      await wipe();
      await prefs.reload();
      expect(prefs.getKeys().where((key) => key.startsWith('pendingMemories')), isEmpty);
      expect(prefs.getStringList(SharedPreferencesUtil.walServerCancelTombstonesKey), ['{"job_id":"job-1"}']);
    });
  }

  test('sign out keeps the migrated installation reconnect cap and clears account enrollment', () async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setInt('pendant_reconnect_nudge_last_shown_at:user-123', 100);
    await prefs.setInt('pendant_reconnect_nudge_last_shown_at:another-user', 200);
    await SharedPreferencesUtil.init();
    final preferences = SharedPreferencesUtil();
    preferences.pendantReconnectNudgeLastEnrolledAt = 123;
    expect(preferences.pendantReconnectNudgeLastShownAt, 200);

    await clearPreferencesForSignOut();
    preferences.uid = 'another-user';
    expect(preferences.pendantReconnectNudgeLastShownAt, 200);
    expect(preferences.pendantReconnectNudgeLastEnrolledAt, 0);
    expect(prefs.getInt('pendant_reconnect_nudge_last_enrolled_at:user-123'), isNull);
    expect(prefs.getInt('pendant_reconnect_nudge_last_shown_at:another-user'), isNull);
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
      deletedAccountUidsKey: <Object?>['dead-a', 'dead-b'],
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

  group('accountBtDevice', () {
    // As an older build saved it: the type by index, the locator as DeviceLocator writes it.
    String record(String id, {Object? type = 0, String name = 'Omi', Object? locator}) => jsonEncode({
          'id': id,
          'name': name,
          'type': type,
          'locator': locator ?? {'kind': 0, 'bluetoothId': id, 'extras': {}},
        });

    Future<SharedPreferencesUtil> stored(Map<String, Object> values) async {
      SharedPreferences.setMockInitialValues({'btDevice': record('aa:bb'), 'btDevices': <String>[], ...values});
      await SharedPreferencesUtil.init();
      return SharedPreferencesUtil();
    }

    test('is the saved device only for the account that connected it', () async {
      final prefs = await stored({
        'uid': 'user-123',
        'pairedDeviceIds:user-123': ['AA:BB'],
      });
      expect(prefs.accountBtDevice?.device.id, 'aa:bb');
      prefs.uid = 'user-456';
      expect(prefs.accountBtDevice, isNull);
      prefs.uid = '';
      expect(prefs.accountBtDevice, isNull);
    });

    test('is null for a record Connect cannot reach, or that is not an Omi', () async {
      final owned = {
        'uid': 'user-123',
        'pairedDeviceIds:user-123': ['aa:bb', ' '],
      };
      expect((await stored({...owned, 'btDevice': record('aa:bb', type: 'omi')})).accountBtDevice, isNotNull);
      for (final unusable in [
        record('aa:bb', locator: const {'kind': 0, 'bluetoothId': null}),
        record('aa:bb', locator: const {'kind': 0, 'bluetoothId': ' '}),
        record('aa:bb', locator: const {'kind': 0, 'bluetoothId': 'cc:dd'}),
        record('aa:bb', locator: const {'kind': 1}),
        record('aa:bb', locator: const {'kind': 2}),
        record('aa:bb', locator: 'aa:bb'),
        record(' ', locator: const {'kind': 0, 'bluetoothId': ' '}),
        record('aa:bb', name: 'OMI Glass'),
        for (final type in DeviceType.values.where((type) => type != DeviceType.omi)) record('aa:bb', type: type.name),
        record('aa:bb', type: 'a later device'),
        record('aa:bb', type: null),
      ]) {
        expect((await stored({...owned, 'btDevice': unusable})).accountBtDevice, isNull, reason: unusable);
      }
    });

    test('after Sign Out is null for the next account, and the owner\'s again when they return', () async {
      final prefs = await stored({
        'uid': 'user-123',
        'pairedDeviceIds:user-123': ['AA:BB'],
      });
      await clearPreferencesForSignOut();
      expect(prefs.accountBtDevice, isNull, reason: 'signed out');
      for (final (uid, id) in [('user-456', null), ('user-123', 'aa:bb'), ('user-456', null)]) {
        prefs.uid = uid;
        expect(prefs.btDevice.id, 'aa:bb');
        expect(prefs.accountBtDevice?.device.id, id, reason: uid);
      }
    });

    test('after Sign Out is null for an owner who never had a pairing history', () async {
      final prefs = await stored({'uid': 'user-123'});
      await clearPreferencesForSignOut();
      prefs.uid = 'user-123';
      expect(prefs.accountBtDevice, isNull);
    });

    test('a returning owner still needs an Omi that Connect can reach', () async {
      for (final unusable in [
        record('aa:bb', type: 'limitless'),
        record('aa:bb', locator: const {'kind': 1}),
        record('aa:bb', locator: const {'kind': 0, 'bluetoothId': 'cc:dd'}),
      ]) {
        final prefs = await stored({
          'uid': 'user-123',
          'pairedDeviceIds:user-123': ['AA:BB'],
          'btDevice': unusable,
        });
        await clearPreferencesForSignOut();
        prefs.uid = 'user-123';
        expect(prefs.accountBtDevice, isNull, reason: unusable);
      }
    });

    test('is decoded once until something it depends on changes', () async {
      final owned = {
        'uid': 'user-123',
        'pairedDeviceIds:user-123': ['AA:BB'],
      };
      final prefs = await stored(owned);
      final first = prefs.accountBtDevice!.device;
      await prefs.saveString('givenName', 'Ada');
      expect(prefs.accountBtDevice!.device, same(first));
      prefs.uid = 'user-456';
      expect(prefs.accountBtDevice, isNull);
      await prefs.saveStringList('pairedDeviceIds:user-456', ['aa:bb']);
      expect(prefs.accountBtDevice?.owner, 'user-456');
      await prefs.saveString('btDevice', record('aa:bb', name: 'Omi Two'));
      expect(prefs.accountBtDevice?.device.name, 'Omi Two');
      // Another engine's write arrives through a reload, with nothing announced here.
      SharedPreferences.setMockInitialValues({...owned, 'btDevice': record('aa:bb', name: 'Omi Three')});
      await SharedPreferencesUtil.rawPreferences!.reload();
      expect(prefs.accountBtDevice?.device.name, 'Omi Three');
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.rawPreferences!.reload();
      expect(prefs.accountBtDevice, isNull);
    });

    test('is null once forgotten, when nothing was saved, and for a different saved device', () async {
      final owned = {
        'uid': 'user-123',
        'pairedDeviceIds:user-123': ['AA:BB'],
      };
      final prefs = await stored(owned);
      await prefs.btDeviceForget('AA:BB');
      expect(prefs.accountBtDevice, isNull);
      expect((await stored({...owned, 'btDevice': ''})).accountBtDevice, isNull);
      expect((await stored({...owned, 'btDevice': record('CC:DD')})).accountBtDevice, isNull);
    });
  });

  test('the keep-list holds no credentials', () {
    for (final key in kPreferencesKeptOnSignOut) {
      expect(key.toLowerCase(), isNot(contains('token')));
      expect(key.toLowerCase(), isNot(contains('password')));
      expect(key, isNot('uid'));
    }
  });

  for (final pending in [false, true]) {
    test(
        'onboarding resets device and account settings, keeping the recording boundary and any pending WAL owner (pending=$pending)',
        () async {
      final prefs = await SharedPreferences.getInstance();
      if (pending) await prefs.setString(WalFileManager.ownerStampPendingKey, 'user-123');
      await SharedPreferencesUtil().clear();
      await prefs.reload();
      expect(prefs.getKeys(),
          {'recordingsAtSignOut', 'pendingRecordingBoundary', if (pending) WalFileManager.ownerStampPendingKey});
      expect(WalFileManager.pendingOwnerStamp, pending ? 'user-123' : '');
    });
  }

  // The receipts only help a returning owner; nothing about them may hold up leaving the account.
  for (final fails in [_WriteFailure.throws, _WriteFailure.returnsFalse]) {
    test('sign out finishes when the pairing receipt write ${fails.name}', () async {
      const receipts = 'flutter.${SharedPreferencesUtil.pairedDeviceReceiptsKey}';
      final store = _DyingStore({
        'flutter.uid': 'user-123',
        'flutter.givenName': 'Ada',
        'flutter.btDevice': '{"id":"AA:BB"}',
        'flutter.btDevices': <String>['{"id":"AA:BB"}'],
        'flutter.pairedDeviceIds:user-123': <String>['AA:BB'],
      })
        ..failing = {receipts: fails};
      SharedPreferences.resetStatic();
      SharedPreferencesStorePlatform.instance = store;
      await SharedPreferencesUtil.init();

      await clearPreferencesForSignOut();

      expect(store.refused, [receipts]);
      expect(store.data.keys.where((key) => key.contains('user-123') || key.contains('pairedDeviceIds')), isEmpty);
      expect(store.data, isNot(contains('flutter.uid')));
      expect(store.data, isNot(contains('flutter.givenName')));
      expect(store.data['flutter.btDevice'], '{"id":"AA:BB"}');
      expect(store.data['flutter.btDevices'], ['{"id":"AA:BB"}']);
      // Nothing that did not reach the disk is left answering in memory.
      expect(SharedPreferencesUtil.rawPreferences!.get(SharedPreferencesUtil.pairedDeviceReceiptsKey), isNull);
    });
  }

  test('a wipe that fails after the receipt was kept is still reported', () async {
    final store = _DyingStore({
      'flutter.uid': 'user-123',
      'flutter.givenName': 'Ada',
      'flutter.pairedDeviceIds:user-123': <String>['AA:BB'],
    });
    SharedPreferences.resetStatic();
    SharedPreferencesStorePlatform.instance = store;
    await SharedPreferencesUtil.init();
    store.writesBeforeDeath = 1;
    await expectLater(clearPreferencesForSignOut(), throwsA(isA<StateError>()));
    expect(store.data, contains('flutter.${SharedPreferencesUtil.pairedDeviceReceiptsKey}'));
  });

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

enum _WriteFailure { throws, returnsFalse }

/// A store whose process dies (throws) after [writesBeforeDeath] writes reached the disk.
class _DyingStore extends SharedPreferencesStorePlatform {
  _DyingStore(Map<String, Object> initial) : data = Map.of(initial);

  final Map<String, Object> data;
  int writesBeforeDeath = 1 << 30;
  Map<String, _WriteFailure> failing = {};
  final refused = <String>[];

  void _write() {
    if (writesBeforeDeath-- <= 0) throw StateError('process died');
  }

  @override
  Future<Map<String, Object>> getAll() async => Map<String, Object>.from(data);

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    if (failing[key] case final failure?) {
      refused.add(key);
      if (failure == _WriteFailure.throws) throw StateError('refused');
      return false;
    }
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
