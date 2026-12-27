import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';

import 'package:omi/providers/user_provider.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/private_cloud_sync_auth_fixture.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('a late 401 cannot replay a cloud opt-in under the replacement account', () async {
    Env.init(HomeFixtureEnv());
    final fixture = PrivateCloudSyncAuthFixture();
    final firstSend = Completer<void>();
    final response = Completer<http.Response>();
    final sentTo = <String?>[];
    final write = setPrivateCloudSyncEnabled(
      true,
      execution: ApiExecutionSeams(
        auth: fixture.service,
        headers: (_) async => {'Authorization': 'Bearer ${fixture.owner}'},
        transport: (request) {
          sentTo.add(request.headers['Authorization']);
          if (sentTo.length == 1) {
            firstSend.complete();
            return response.future;
          }
          return Future.value(http.Response('{"status":"ok"}', 200));
        },
      ),
    );

    await firstSend.future;
    fixture.switchTo('account-b');
    response.complete(http.Response('', 401));

    expect(await write, isFalse);
    expect(sentTo, ['Bearer account-a']);
    expect(fixture.refreshCalls, 0);
    expect(fixture.service.captureSessionSnapshot()?.ownerUid, 'account-b');
  });

  group('UserProvider private cloud sync loading', () {
    test('applies the fetched value on success', () async {
      final provider = UserProvider(privateCloudSyncFetcher: () async => true);
      addTearDown(provider.dispose);

      await provider.loadPrivateCloudSyncStatus();

      expect(provider.privateCloudSyncEnabled, isTrue);
    });

    test('preserves the enabled state when a fetch fails (returns null)', () async {
      // Regression for #9466: a transient GET failure returned false, silently
      // flipping the cloud-sync toggle off even though it was still enabled.
      bool? result = true;
      final provider = UserProvider(privateCloudSyncFetcher: () async => result);
      addTearDown(provider.dispose);

      await provider.loadPrivateCloudSyncStatus();
      expect(provider.privateCloudSyncEnabled, isTrue);

      // Next load fails (no response / non-200) — must not turn the toggle off.
      result = null;
      await provider.loadPrivateCloudSyncStatus();

      expect(provider.privateCloudSyncEnabled, isTrue);
    });

    test('preserves the enabled state when the fetch throws', () async {
      var shouldThrow = false;
      final provider = UserProvider(
        privateCloudSyncFetcher: () async {
          if (shouldThrow) throw Exception('network down');
          return true;
        },
      );
      addTearDown(provider.dispose);

      await provider.loadPrivateCloudSyncStatus();
      expect(provider.privateCloudSyncEnabled, isTrue);

      shouldThrow = true;
      await provider.loadPrivateCloudSyncStatus();

      expect(provider.privateCloudSyncEnabled, isTrue);
    });

    test('a read started before disabling cloud audio cannot turn the switch back on', () async {
      final staleRead = Completer<bool?>();
      var readCount = 0;
      final provider = UserProvider(
        privateCloudSyncFetcher: () => ++readCount == 1 ? Future<bool?>.value(true) : staleRead.future,
        privateCloudSyncSetter: (_) async => true,
      );
      addTearDown(provider.dispose);

      await provider.loadPrivateCloudSyncStatus();
      expect(provider.privateCloudSyncEnabled, isTrue);

      final pendingRead = provider.loadPrivateCloudSyncStatus();
      await provider.setPrivateCloudSync(false);
      staleRead.complete(true);
      await pendingRead;

      expect(provider.privateCloudSyncKnown, isTrue);
      expect(provider.privateCloudSyncEnabled, isFalse);
    });

    test('a slower refresh cannot replace the most recent refresh', () async {
      final oldRead = Completer<bool?>();
      var readCount = 0;
      final provider = UserProvider(
        privateCloudSyncFetcher: () => ++readCount == 1 ? oldRead.future : Future<bool?>.value(false),
      );
      addTearDown(provider.dispose);

      final pendingRead = provider.loadPrivateCloudSyncStatus();
      await provider.loadPrivateCloudSyncStatus();
      oldRead.complete(true);
      await pendingRead;

      expect(provider.privateCloudSyncKnown, isTrue);
      expect(provider.privateCloudSyncEnabled, isFalse);
    });
  });

  group('UserProvider private cloud sync writing', () {
    test('applies the value on a successful write', () async {
      final provider = UserProvider(privateCloudSyncSetter: (_) async => true);
      addTearDown(provider.dispose);

      await provider.setPrivateCloudSync(true);

      expect(provider.privateCloudSyncEnabled, isTrue);
    });

    test('throws and keeps the old state when the write is rejected', () async {
      // Regression for #9466 (write path): setPrivateCloudSyncEnabled returns
      // false on a rejected write (no response / non-200 / status != ok). The
      // provider used to swallow it, so the UI showed a success snackbar while
      // the toggle snapped back off — the user believed cloud storage was on
      // and lost recordings. A rejected write must surface as an error.
      final provider = UserProvider(privateCloudSyncSetter: (_) async => false);
      addTearDown(provider.dispose);

      await expectLater(provider.setPrivateCloudSync(true), throwsException);
      expect(provider.privateCloudSyncEnabled, isFalse);
    });

    test('a write that lands after sign-out leaves the next account unknown', () async {
      final write = Completer<bool>();
      final provider = UserProvider(privateCloudSyncSetter: (_) => write.future);
      addTearDown(provider.dispose);

      final pending = provider.setPrivateCloudSync(true);
      provider.clearUserData();
      write.complete(true);
      expect(await pending, isFalse);

      expect(provider.privateCloudSyncKnown, isFalse);
      expect(provider.privateCloudSyncEnabled, isFalse);
    });

    test('serializes edits across cloud setting screens in the same account', () async {
      final firstWrite = Completer<bool>();
      final writes = <bool>[];
      final provider = UserProvider(
        privateCloudSyncSetter: (value) {
          writes.add(value);
          return writes.length == 1 ? firstWrite.future : Future.value(true);
        },
      );
      addTearDown(provider.dispose);

      final pending = provider.setPrivateCloudSync(true);
      expect(provider.privateCloudSyncSaving, isTrue);
      expect(await provider.setPrivateCloudSync(true), isFalse);
      expect(writes, [true]);

      firstWrite.complete(true);
      expect(await pending, isTrue);
      expect(provider.privateCloudSyncSaving, isFalse);
      expect(await provider.setPrivateCloudSync(false), isTrue);
      expect(provider.privateCloudSyncEnabled, isFalse);
      expect(writes, [true, false]);
    });

    for (final value in [true, false]) {
      for (final answer in ['an error', 'no answer']) {
        test('a change to $value that the server saved but met with $answer is a success', () async {
          var saved = !value;
          final provider = UserProvider(
            privateCloudSyncFetcher: () async => saved,
            privateCloudSyncSetter: (requested) async {
              saved = requested;
              if (answer == 'no answer') throw Exception('connection lost');
              return false;
            },
          );
          addTearDown(provider.dispose);
          await provider.loadPrivateCloudSyncStatus();
          expect(provider.privateCloudSyncEnabled, !value);

          expect(await provider.setPrivateCloudSync(value), isTrue);
          expect(provider.privateCloudSyncEnabled, value);
          expect(provider.privateCloudSyncSaving, isFalse);
        });
      }
    }

    test('an unsaved change is an error and shows what the server has', () async {
      var saved = true;
      final provider = UserProvider(
        privateCloudSyncFetcher: () async => saved,
        privateCloudSyncSetter: (_) async => false,
      );
      addTearDown(provider.dispose);
      await provider.loadPrivateCloudSyncStatus();

      await expectLater(provider.setPrivateCloudSync(false), throwsException);
      expect(provider.privateCloudSyncEnabled, isTrue);
      // Another device has turned it off since this one last asked.
      saved = false;
      await expectLater(provider.setPrivateCloudSync(true), throwsException);
      expect(provider.privateCloudSyncEnabled, isFalse);
      expect(provider.privateCloudSyncSaving, isFalse);
    });

    for (final read in ['fails', 'hangs']) {
      test('an unsaved change keeps the old value when the read after it $read', () {
        fakeAsync((async) {
          var reads = 0;
          final provider = UserProvider(
            privateCloudSyncFetcher: () {
              if (++reads == 1) return Future.value(true);
              return read == 'fails' ? Future.error(Exception('offline')) : Completer<bool?>().future;
            },
            privateCloudSyncSetter: (_) async => throw Exception('network down'),
          );
          unawaited(provider.loadPrivateCloudSyncStatus());
          async.flushMicrotasks();
          Object? error;
          unawaited(provider.setPrivateCloudSync(false).then((_) {}, onError: (Object e) => error = e));
          async.elapse(const Duration(seconds: 11));
          expect('$error', contains('network down'));
          expect(reads, 2);
          expect(provider.privateCloudSyncEnabled, isTrue);
          expect(provider.privateCloudSyncSaving, isFalse);
          provider.dispose();
        });
      });
    }

    group('reads around a failed change', () {
      late List<Completer<bool?>> reads;
      late UserProvider provider;
      setUp(() async {
        reads = [Completer()..complete(true)];
        var next = 0;
        provider = UserProvider(
          privateCloudSyncFetcher: () {
            if (next == reads.length) reads.add(Completer());
            return reads[next++].future;
          },
          privateCloudSyncSetter: (_) async => false,
        );
        addTearDown(provider.dispose);
        await provider.loadPrivateCloudSyncStatus();
      });

      for (final answer in [true, null]) {
        test('${answer == null ? 'no' : 'an older'} answer does not replace what a later page load shows', () async {
          final change = provider.setPrivateCloudSync(false);
          await pumpEventQueue();
          final page = provider.loadPrivateCloudSyncStatus();
          reads[2].complete(false);
          await page;
          reads[1].complete(answer);
          expect(await change, isTrue);
          expect(provider.privateCloudSyncEnabled, isFalse);
        });
      }

      test('a later page load still replaces the answer when it ends last', () async {
        final change = expectLater(provider.setPrivateCloudSync(false), throwsException);
        await pumpEventQueue();
        final page = provider.loadPrivateCloudSyncStatus();
        reads[1].complete(true);
        await change;
        expect(provider.privateCloudSyncEnabled, isTrue);
        reads[2].complete(false);
        await page;
        expect(provider.privateCloudSyncEnabled, isFalse);
      });

      test('a page load that started before the change does not replace the answer', () async {
        final page = provider.loadPrivateCloudSyncStatus();
        final change = provider.setPrivateCloudSync(false);
        await pumpEventQueue();
        reads[2].complete(false);
        expect(await change, isTrue);
        reads[1].complete(true);
        await page;
        expect(provider.privateCloudSyncEnabled, isFalse);
      });
    });

    test('a sign-out during the read after a failed change leaves the next account unknown', () async {
      final read = Completer<bool?>();
      final provider = UserProvider(
        privateCloudSyncFetcher: () => read.future,
        privateCloudSyncSetter: (_) async => false,
      );
      addTearDown(provider.dispose);
      final pending = provider.setPrivateCloudSync(true);
      await pumpEventQueue();
      provider.clearUserData();
      read.complete(true);
      expect(await pending, isFalse);
      expect(provider.privateCloudSyncKnown, isFalse);
      expect(provider.privateCloudSyncEnabled, isFalse);
    });

    test('rethrows when the write throws', () async {
      final provider = UserProvider(privateCloudSyncSetter: (_) async => throw Exception('network down'));
      addTearDown(provider.dispose);

      await expectLater(provider.setPrivateCloudSync(true), throwsException);
      expect(provider.privateCloudSyncEnabled, isFalse);
    });
  });

  group('UserProvider native background private cloud sync persistence', () {
    setUp(() async {
      SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    });

    tearDown(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    });

    test('setPrivateCloudSync immediately persists native background prefs for true and false', () async {
      final provider = UserProvider(
        privateCloudSyncFetcher: () async => true,
        privateCloudSyncSetter: (_) async => true,
      );
      addTearDown(provider.dispose);

      await provider.loadPrivateCloudSyncStatus();
      expect(SharedPreferencesUtil().getString('nativeBackgroundPrivateCloudSyncUid'), 'owner-a');
      expect(SharedPreferencesUtil().getBool('nativeBackgroundPrivateCloudSyncEnabled'), isTrue);

      expect(await provider.setPrivateCloudSync(false), isTrue);
      expect(SharedPreferencesUtil().getString('nativeBackgroundPrivateCloudSyncUid'), 'owner-a');
      expect(SharedPreferencesUtil().getBool('nativeBackgroundPrivateCloudSyncEnabled'), isFalse);

      expect(await provider.setPrivateCloudSync(true), isTrue);
      expect(SharedPreferencesUtil().getString('nativeBackgroundPrivateCloudSyncUid'), 'owner-a');
      expect(SharedPreferencesUtil().getBool('nativeBackgroundPrivateCloudSyncEnabled'), isTrue);
    });

    test('reconciliation after write error persists server-confirmed opt-out to native prefs', () async {
      var saved = true;
      final provider = UserProvider(
        privateCloudSyncFetcher: () async => saved,
        privateCloudSyncSetter: (requested) async {
          saved = requested;
          throw Exception('connection lost');
        },
      );
      addTearDown(provider.dispose);

      await provider.loadPrivateCloudSyncStatus();
      expect(SharedPreferencesUtil().getBool('nativeBackgroundPrivateCloudSyncEnabled'), isTrue);

      expect(await provider.setPrivateCloudSync(false), isTrue);
      expect(SharedPreferencesUtil().getString('nativeBackgroundPrivateCloudSyncUid'), 'owner-a');
      expect(SharedPreferencesUtil().getBool('nativeBackgroundPrivateCloudSyncEnabled'), isFalse);
    });

    test('rejected write reconciliation persists server false before throwing', () async {
      var saved = true;
      final provider = UserProvider(
        privateCloudSyncFetcher: () async => saved,
        privateCloudSyncSetter: (_) async => false,
      );
      addTearDown(provider.dispose);

      await provider.loadPrivateCloudSyncStatus();
      expect(SharedPreferencesUtil().getBool('nativeBackgroundPrivateCloudSyncEnabled'), isTrue);

      // Another device turned private cloud sync off before this rejected write.
      saved = false;
      await expectLater(provider.setPrivateCloudSync(true), throwsException);
      expect(SharedPreferencesUtil().getString('nativeBackgroundPrivateCloudSyncUid'), 'owner-a');
      expect(SharedPreferencesUtil().getBool('nativeBackgroundPrivateCloudSyncEnabled'), isFalse);
    });
  });
}
