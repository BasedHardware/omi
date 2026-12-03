import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _PendingJournal extends PendantJournal {
  final replayed = Completer<String>();
  @override
  Future<bool> hasReplayWork(String owner) async => !replayed.isCompleted;

  @override
  Future<void> recover(String owner, bool Function() allowed) async {
    if (allowed()) replayed.complete(owner);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('re-enabling cloud audio replays this account without starting a capture', () async {
    SharedPreferences.setMockInitialValues({'uid': 'journal-owner'});
    await SharedPreferencesUtil.init();
    final journal = _PendingJournal();
    final provider = UserProvider(
        pendantJournal: journal, privateCloudSyncFetcher: () async => false, privateCloudSyncSetter: (_) async => true);
    addTearDown(provider.dispose);
    await provider.loadPrivateCloudSyncStatus();
    expect(journal.replayed.isCompleted, isFalse);
    await provider.setPrivateCloudSync(true);
    expect(await journal.replayed.future.timeout(const Duration(seconds: 2)), 'journal-owner');
    await SharedPreferencesUtil().saveString('uid', '');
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
      await pending;

      expect(provider.privateCloudSyncKnown, isFalse);
      expect(provider.privateCloudSyncEnabled, isFalse);
    });

    test('rethrows when the write throws', () async {
      final provider = UserProvider(
        privateCloudSyncSetter: (_) async => throw Exception('network down'),
      );
      addTearDown(provider.dispose);

      await expectLater(provider.setPrivateCloudSync(true), throwsException);
      expect(provider.privateCloudSyncEnabled, isFalse);
    });
  });
}
