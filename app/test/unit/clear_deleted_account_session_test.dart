import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/auth/clear_deleted_account_session.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('native Siri sign-out fence is durable before Firebase sign-out', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final order = <String>[];
    final pending = Completer<void>();
    final gateway = _DeletionGateway(Completer<RefreshedAuthToken?>(), onSignOut: () => order.add('firebase'));
    final service = AuthService.forTesting(
      tokenGateway: gateway,
      prepareSiriSignOut: () async {
        order.add('siri-pending');
        await pending.future;
      },
    );

    final signOut = service.signOut();
    await Future<void>.delayed(Duration.zero);
    expect(order, ['siri-pending']);
    pending.complete();
    await signOut;
    expect(order, ['siri-pending', 'firebase']);
  });

  test('account deletion and forced expiry fence Siri before Firebase sign-out', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    for (final reason in [AuthSessionExpirationReason.accountDeleted, AuthSessionExpirationReason.missingToken]) {
      final order = <String>[];
      final gateway = _DeletionGateway(Completer<RefreshedAuthToken?>(), onSignOut: () => order.add('firebase'));
      final service = AuthService.forTesting(
        tokenGateway: gateway,
        prepareSiriSignOut: () async => order.add('siri-pending'),
      );
      await service.expireSession(AuthSessionExpiredEvent(reason: reason));
      expect(order, ['siri-pending', 'firebase'], reason: '$reason');
    }
  });

  test('provider account switch fences Siri before Firebase sign-out', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final order = <String>[];
    final gateway = _DeletionGateway(Completer<RefreshedAuthToken?>(), onSignOut: () => order.add('firebase'));
    final service = AuthService.forTesting(
      tokenGateway: gateway,
      prepareSiriSignOut: () async => order.add('siri-pending'),
    );
    await service.signOutForAccountSwitch();
    expect(order, ['siri-pending', 'firebase']);
  });

  test('an Apple sign-in that does not finish leaves nobody saved as signed in', () async {
    SharedPreferences.setMockInitialValues({'uid': 'user-1', 'authToken': 'old-token', 'email': 'user-1@example.test'});
    await SharedPreferencesUtil.init();
    final service = AuthService.forTesting(tokenGateway: _DeletionGateway(Completer<RefreshedAuthToken?>()));
    // The test host has no Apple sheet, so the credential request throws, as a cancel does.
    await expectLater(service.signInWithAppleMobile(), throwsA(anything));
    expect(SharedPreferencesUtil().uid, isEmpty);
    expect(SharedPreferencesUtil().email, isEmpty);
    expect(SharedPreferencesUtil().authToken, isEmpty);
  });

  for (final preparation in ['throws', 'hangs']) {
    for (final path in ['manual', 'switch', 'expiry', 'delete-account']) {
      test('$path Firebase sign-out and cleanup finish when Siri preparation $preparation', () async {
        SharedPreferences.setMockInitialValues({});
        await SharedPreferencesUtil.init();
        final order = <String>[];
        final gateway = _DeletionGateway(Completer<RefreshedAuthToken?>(), onSignOut: () => order.add('firebase'));
        final service = AuthService.forTesting(
          tokenGateway: gateway,
          siriPreparationTimeout: const Duration(milliseconds: 20),
          prepareSiriSignOut: () async {
            order.add('siri');
            if (preparation == 'throws') throw StateError('native preparation failed');
            await Completer<void>().future;
          },
        );
        final Future<void> operation = switch (path) {
          'manual' => service.signOut(),
          'switch' => service.signOutForAccountSwitch(),
          'expiry' =>
            service.expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken)),
          _ => clearDeletedAccountSession(
              authService: service,
              clearUserState: () => order.add('providers'),
              clearWal: () async => order.add('wal'),
              clearPreferences: () async => order.add('preferences'),
            ),
        };
        await operation.timeout(const Duration(seconds: 1));
        expect(gateway.signOutCalls, 1);
        expect(order, containsAllInOrder(['siri', 'firebase']));
        if (path == 'delete-account') expect(order, containsAllInOrder(['firebase', 'wal', 'preferences']));
      });
    }
  }

  test('account deletion invalidates late refresh and clears provider state before storage', () async {
    SharedPreferences.setMockInitialValues({'uid': 'user-1', 'authToken': 'old-token'});
    await SharedPreferencesUtil.init();
    final pendingRefresh = Completer<RefreshedAuthToken?>();
    final gateway = _DeletionGateway(pendingRefresh);
    final service = AuthService.forTesting(tokenGateway: gateway, refreshDelay: (_) async {});
    final order = <String>[];

    final refresh = service.refreshIdToken();
    await clearDeletedAccountSession(
      authService: service,
      clearUserState: () => order.add('providers'),
      clearWal: () async => order.add('wal'),
      clearPreferences: () async {
        order.add('preferences');
        await SharedPreferencesUtil().clear();
      },
    );
    pendingRefresh.complete(RefreshedAuthToken(token: 'late-token', expirationTime: DateTime.now()));

    expect(await refresh, isA<AuthTokenMissingUser>());
    expect(order, ['providers', 'wal', 'preferences']);
    expect(gateway.signOutCalls, 1);
    expect(SharedPreferencesUtil().uid, isEmpty);
    expect(SharedPreferencesUtil().authToken, isEmpty);
    expect(await service.refreshIdToken(), isA<AuthTokenMissingUser>());
    expect(gateway.refreshCalls, 1, reason: 'the deleted Firebase user must not start another refresh');
  });

  test('account deletion clears WAL and preferences when Firebase sign-out fails', () async {
    SharedPreferences.setMockInitialValues({'uid': 'user-1', 'authToken': 'old-token'});
    await SharedPreferencesUtil.init();
    final gateway = _DeletionGateway(Completer<RefreshedAuthToken?>(), failSignOut: true);
    final service = AuthService.forTesting(tokenGateway: gateway, refreshDelay: (_) async {});
    final order = <String>[];

    await clearDeletedAccountSession(
      authService: service,
      clearUserState: () => order.add('providers'),
      clearWal: () async {
        order.add('wal');
        throw StateError('disk unavailable');
      },
      clearPreferences: () async {
        order.add('preferences');
        await SharedPreferencesUtil().clear();
      },
    );

    expect(order, ['providers', 'wal', 'preferences']);
    expect(gateway.signOutCalls, 1);
    expect(SharedPreferencesUtil().uid, isEmpty);
    expect(SharedPreferencesUtil().authToken, isEmpty);
    expect(await service.refreshIdToken(), isA<AuthTokenMissingUser>());
    expect(gateway.refreshCalls, 0, reason: 'failed platform sign-out must still leave the old user locally terminal');
  });

  test('account deletion purges that account audio before providers and remembers the uid after the wipe', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'user-1',
      deletedAccountUidsKey: ['older-account'],
    });
    await SharedPreferencesUtil.init();
    final gateway = _DeletionGateway(Completer<RefreshedAuthToken?>());
    final service = AuthService.forTesting(tokenGateway: gateway, refreshDelay: (_) async {});
    final order = <String>[];
    final previous = await readDeletedAccountUids();

    await clearDeletedAccountSession(
      authService: service,
      purgeAccountAudio: () async => order.add('purge'),
      clearUserState: () => order.add('providers'),
      clearWal: () async => order.add('wal'),
      clearPreferences: () async {
        order.add('preferences');
        await SharedPreferencesUtil().clear();
      },
      rememberDeletedAccount: () async {
        order.add('remember');
        await saveDeletedAccountUids(
          withDeletedAccountUid(previous, 'user-1'),
        );
      },
    );

    expect(order, ['purge', 'providers', 'wal', 'preferences', 'remember']);
    expect(SharedPreferencesUtil().uid, isEmpty);
    expect(await readDeletedAccountUids(), ['older-account', 'user-1']);
  });

  test('a failing audio purge does not block deletion cleanup or the remembered uid', () async {
    SharedPreferences.setMockInitialValues({'uid': 'user-1'});
    await SharedPreferencesUtil.init();
    final gateway = _DeletionGateway(Completer<RefreshedAuthToken?>());
    final service = AuthService.forTesting(tokenGateway: gateway, refreshDelay: (_) async {});
    final order = <String>[];

    await clearDeletedAccountSession(
      authService: service,
      purgeAccountAudio: () async => throw StateError('disk gone'),
      clearUserState: () => order.add('providers'),
      clearWal: () async => order.add('wal'),
      clearPreferences: () async => order.add('preferences'),
      rememberDeletedAccount: () async => order.add('remember'),
    );

    expect(order, ['providers', 'wal', 'preferences', 'remember']);
    expect(gateway.signOutCalls, 1);
  });

  // Every step in turn: another account signs in while it runs.
  const steps = ['purge', 'providers', 'wal', 'forget', 'preferences'];
  for (final (at, step) in steps.indexed) {
    test('an account that signs in during "$step" is not signed out and nothing of it is cleared', () async {
      SharedPreferences.setMockInitialValues({'uid': 'user-1'});
      await SharedPreferencesUtil.init();
      final gateway = _DeletionGateway(Completer<RefreshedAuthToken?>());
      final service = AuthService.forTesting(tokenGateway: gateway, refreshDelay: (_) async {});
      final order = <String>[];
      Future<void> run(String name) async {
        order.add(name);
        if (name == step) gateway.uid = SharedPreferencesUtil().uid = 'user-2';
      }

      await clearDeletedAccountSession(
        authService: service,
        uid: 'user-1',
        purgeAccountAudio: () => run('purge'),
        clearUserState: () => run('providers'),
        clearWal: () => run('wal'),
        forgetPairedDevices: (_) => run('forget'),
        clearPreferences: () => run('preferences'),
        rememberDeletedAccount: () => run('remember'),
      );

      expect(order, [...steps.take(at + 1), 'remember']);
      expect(gateway.signOutCalls, at < 2 ? 0 : 1);
      expect([gateway.uid, SharedPreferencesUtil().uid], ['user-2', 'user-2']);
    });
  }

  group('paired devices on account deletion', () {
    Future<List<String>> run(
      Future<void> Function(bool Function() isCancelled) forget, {
      Duration timeout = deletedAccountPairingCleanupTimeout,
    }) async {
      SharedPreferences.setMockInitialValues({'uid': 'user-1'});
      await SharedPreferencesUtil.init();
      final service = AuthService.forTesting(
        tokenGateway: _DeletionGateway(Completer<RefreshedAuthToken?>()),
        refreshDelay: (_) async {},
      );
      final order = <String>[];
      await clearDeletedAccountSession(
        authService: service,
        clearUserState: () => order.add('providers'),
        clearWal: () async => order.add('wal'),
        clearPreferences: () async => order.add('preferences'),
        rememberDeletedAccount: () async => order.add('remember'),
        forgetPairedDevices: (isCancelled) async {
          order.add('forget');
          await forget(isCancelled);
        },
        pairingCleanupTimeout: timeout,
      );
      return order;
    }

    test('are given up before the preferences that list them are wiped', () async {
      expect(await run((_) async {}), ['providers', 'wal', 'forget', 'preferences', 'remember']);
    });

    test('a failing cleanup never blocks or fails the deletion', () async {
      expect(await run((_) async => throw StateError('native gone')),
          ['providers', 'wal', 'forget', 'preferences', 'remember']);
    });

    test('a cleanup that never answers is abandoned after its bound and cancelled against late sweeps', () async {
      final hung = Completer<void>();
      bool Function()? capturedForgetCancelled;
      var removeAllCalls = 0;
      final order = await run(
        (isCancelled) => forgetPairedDevicesForDeletedAccount(
          savedDeviceIds: ['A'],
          forgetDevice: (_, {isCancelled}) {
            capturedForgetCancelled = isCancelled;
            return hung.future;
          },
          removeAllAccessories: () async => ++removeAllCalls,
          isCancelled: isCancelled,
          forgetTimeout: const Duration(seconds: 5),
        ),
        timeout: const Duration(milliseconds: 20),
      ).timeout(const Duration(seconds: 5));
      expect(order, ['providers', 'wal', 'forget', 'preferences', 'remember']);
      expect(deletedAccountPairingCleanupTimeout, const Duration(seconds: 5));
      expect(capturedForgetCancelled?.call(), isTrue);
      // Even if the hung forgetDevice resolves after another account signs in, removeAll must not run.
      hung.complete();
      await Future<void>.delayed(Duration.zero);
      expect(removeAllCalls, 0);
    });

    test('a hung forgetDevice flips its cancellation fence and still lets the native sweep run', () async {
      final hung = Completer<void>();
      bool Function()? capturedForgetCancelled;
      var removeAllCalls = 0;
      await forgetPairedDevicesForDeletedAccount(
        savedDeviceIds: ['HUNG', 'OK'],
        forgetDevice: (id, {isCancelled}) {
          if (id == 'HUNG') {
            capturedForgetCancelled = isCancelled;
            return hung.future;
          }
          return Future<void>.value();
        },
        removeAllAccessories: () async => ++removeAllCalls,
        forgetTimeout: const Duration(milliseconds: 20),
      ).timeout(const Duration(seconds: 5));
      expect(capturedForgetCancelled?.call(), isTrue);
      expect(removeAllCalls, 1);
    });

    test('forgets every saved Bluetooth device, then sweeps the rest of the native state', () async {
      final calls = <String>[];
      await forgetPairedDevicesForDeletedAccount(
        savedDeviceIds: ['A', 'B'],
        forgetDevice: (id, {isCancelled}) async {
          calls.add('forget:$id');
          if (id == 'A') throw StateError('not connected');
        },
        removeAllAccessories: () async {
          calls.add('removeAll');
          return 2;
        },
      );
      expect(calls, containsAll(['forget:A', 'forget:B']));
      expect(calls.last, 'removeAll');
    });

    test('the saved ids are the current and previous Bluetooth devices, not Watch or Ray-Ban', () async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      final prefs = SharedPreferencesUtil();
      await prefs.btDeviceAdd(BtDevice(id: 'OLD', name: 'Omi', type: DeviceType.omi, rssi: 0));
      await prefs.btDeviceAdd(BtDevice(id: 'WATCH', name: 'Watch', type: DeviceType.appleWatch, rssi: 0));
      await prefs.btDeviceAdd(BtDevice(id: 'CURRENT', name: 'Omi', type: DeviceType.omi, rssi: 0));
      expect(savedBluetoothDeviceIds(prefs), unorderedEquals(['CURRENT', 'OLD']));
    });
  });

  test('remembered deleted accounts are deduplicated, newest last and bounded', () {
    final many = List.generate(maxDeletedAccountUids, (i) => 'u$i');
    expect(withDeletedAccountUid(['a', 'b'], 'a'), ['b', 'a']);
    final bounded = withDeletedAccountUid(many, 'new');
    expect(bounded, hasLength(maxDeletedAccountUids));
    expect(bounded.first, 'u1');
    expect(bounded.last, 'new');
  });
}

final class _DeletionGateway implements AuthTokenGateway {
  _DeletionGateway(this.pendingRefresh, {this.failSignOut = false, this.onSignOut});

  final Completer<RefreshedAuthToken?> pendingRefresh;
  final bool failSignOut;
  final void Function()? onSignOut;
  String uid = 'user-1';
  int signOutCalls = 0;
  int refreshCalls = 0;

  @override
  AuthUserSnapshot? get currentUser => AuthUserSnapshot(uid: uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() {
    refreshCalls++;
    return pendingRefresh.future;
  }

  @override
  Future<void> signOut() async {
    onSignOut?.call();
    signOutCalls++;
    if (failSignOut) throw StateError('Firebase sign-out failed');
  }
}
