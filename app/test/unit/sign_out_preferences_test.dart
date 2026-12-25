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

  group('a sign-in that ends without Sign Out', () {
    const typedIn = {
      'chatMessageDraft': 'half a question',
      'voice_recorder_pending_wav_path': '/no/such/note.wav',
      'globalSearchRecentQueries': ['dentist'],
      'otaWifiSsid': 'home',
      'otaWifiPassword': 'secret',
      'webhookOnConversationCreated': 'https://hook.example/a',
      'webhookOnTranscriptReceived': 'https://hook.example/b',
      'webhookAudioBytes': 'https://hook.example/c',
      'webhookAudioBytesDelay': '5',
      'webhookDaySummary': 'https://hook.example/d',
      'conversationEventsToggled': true,
      'transcriptsToggled': true,
      'audioBytesToggled': true,
      'daySummaryToggled': true,
    };
    late SharedPreferences prefs;

    setUp(() async {
      SharedPreferences.setMockInitialValues({'uid': 'user-123', 'btDevice': '{"id":"AA:BB"}', ...typedIn});
      await SharedPreferencesUtil.init();
      prefs = await SharedPreferences.getInstance();
    });

    Future<Set<String>> kept() async {
      await prefs.reload();
      return prefs.getKeys().intersection(typedIn.keys.toSet());
    }

    test('keeps what the account typed in until the same person is back', () async {
      SharedPreferencesUtil().clearUserDisplayCache();
      SharedPreferencesUtil().clearUserDisplayCache(); // a session can end twice
      expect(await kept(), typedIn.keys);
      SharedPreferencesUtil().uid = 'user-123';
      expect(await kept(), typedIn.keys);
      expect(prefs.getString('btDevice'), '{"id":"AA:BB"}');
    });

    for (final (name, end) in <(String, void Function())>[
      ('after the session expired', () => SharedPreferencesUtil().clearUserDisplayCache()),
      ('while the previous uid was still saved', () {}),
    ]) {
      test('drops it when another account signs in $name', () async {
        SharedPreferencesUtil().cachedTranscriptionVocabulary = ['first'];
        end();
        SharedPreferencesUtil().uid = 'another-user';
        expect(await kept(), isEmpty);
        expect(SharedPreferencesUtil().cachedTranscriptionVocabulary, isEmpty);
        expect(prefs.getString('uid'), 'another-user');
        expect(prefs.getString('btDevice'), '{"id":"AA:BB"}');
      });
    }

    test('drops what no account is known for, and keeps the language chosen before signing in', () async {
      await prefs.remove('uid');
      SharedPreferencesUtil().userPrimaryLanguage = 'fr';
      SharedPreferencesUtil().uid = 'another-user';
      expect(await kept(), isEmpty);
      expect(SharedPreferencesUtil().userPrimaryLanguage, 'fr');
    });

    test('drops the recording of an unfinished voice note with it', () async {
      Future<void> deleted(File file) async {
        for (var i = 0; i < 1000 && file.existsSync(); i++) {
          await Future<void>.delayed(const Duration(milliseconds: 10));
        }
        expect(file.existsSync(), isFalse);
      }

      final folder = Directory.systemTemp.createTempSync('omi-voice-note');
      addTearDown(() => folder.deleteSync(recursive: true));
      final note = File('${folder.path}/note.wav')..writeAsBytesSync([1]);
      await prefs.setString('voice_recorder_pending_wav_path', note.path);
      SharedPreferencesUtil().uid = 'user-123';
      await pumpEventQueue();
      expect(note.existsSync(), isTrue);
      SharedPreferencesUtil().uid = 'another-user';
      await deleted(note);

      note.writeAsBytesSync([1]);
      await prefs.setString('voice_recorder_pending_wav_path', note.path);
      await clearPreferencesForSignOut();
      await deleted(note);
    });

    test('is not mistaken for the first person by a later sign-in', () async {
      SharedPreferencesUtil().clearUserDisplayCache();
      SharedPreferencesUtil().uid = 'another-user';
      SharedPreferencesUtil().chatMessageDraft = 'theirs';
      await prefs.remove('uid'); // a wipe cut short right after this
      SharedPreferencesUtil().uid = 'user-123';
      expect(await kept(), isEmpty);
    });

    test('keeps it when the same account signs in again', () async {
      SharedPreferencesUtil().uid = 'user-123';
      expect(await kept(), typedIn.keys);
    });
  });

  test('a different account during onboarding resets the phone but keeps whose audio is on it', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'user-123',
      'btDevice': '{"id":"AA:BB"}',
      'deviceName': 'Omi',
      'chatMessageDraft': 'half a question',
      'pairedDeviceIds:user-123': ['AA:BB'],
      deletedAccountUidsKey: ['dead-a'],
      WalFileManager.ownerStampPendingKey: 'user-123',
      'localRecordingJobs': '[]',
      'localRecordingJobsCorrupt': '[]',
    });
    await SharedPreferencesUtil.init();
    await clearPreferencesForDifferentAccount();
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    expect(prefs.getKeys(), {
      'localRecordingJobs',
      'localRecordingJobsCorrupt',
      'deletedAccountUids',
      'wal_owner_stamp_pending_uid',
      'paired_device_receipts',
    });
    expect(await readDeletedAccountUids(), ['dead-a']);
    final onboarding = File('lib/pages/onboarding/wrapper.dart').readAsStringSync();
    expect(onboarding, contains('await clearPreferencesForDifferentAccount();'));
    expect(onboarding, isNot(contains('SharedPreferencesUtil().clear(')));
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
