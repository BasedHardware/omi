import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/on_device/held_replay_queue.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/pendant_journal/store.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/auth/settle_deleted_account.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _User implements User {
  @override
  String get uid => _owner;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Auth implements FirebaseAuth {
  @override
  User? get currentUser => _User();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Session implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: _owner);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async {}
}

/// The app's own account check, with a server that answers [status].
class _SignIn extends AuthenticationProvider {
  _SignIn() : super(initializeListeners: false);
  String status = 'cancelled';

  @override
  FirebaseAuth get firebaseAuth => _Auth();

  @override
  Future<ApiResult<AccountDeletionStatus>> requestDeletionStatus({required bool allowCachedOfflineAccount}) =>
      AccountDeletionApi(
        baseUrl: 'https://api.example',
        send: (_) async => http.Response(jsonEncode({'pending_deletion': false, 'status': status}), 200),
      ).status();
}

class _Phone implements LocalWalSync {
  @override
  void accountRestored(String uid) {}
  @override
  Future<int> purgeAccountWals(String uid) async => 0;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _BrokenPhone extends _Phone {
  @override
  Future<int> purgeAccountWals(String uid) async => throw const FileSystemException('locked');
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  final restored = <String>[];
  @override
  void accountRestored(String uid) => restored.add(uid);
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _LeftScreen implements BuildContext {
  @override
  bool get mounted => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

const _owner = 'owner-a';
const _start = 1794873600;

/// An account deleted on this phone and restored since keeps what it records afterwards.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': _owner});
    FlutterSecureStorage.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    dir = await Directory.systemTemp.createTemp('restored-account-');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );
    await WalFileManager.init();
  });
  tearDown(() async {
    LiveWalReceipt.syncDirectoryForTesting = null;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(seconds: 30);
    await dir.delete(recursive: true);
  });

  List<int> frames() => List.generate(50, (_) => [1, 0, 0, 0, 7]).expand((bytes) => bytes).toList();
  Future<File> audio(String name) => File('${dir.path}/$name').writeAsBytes(frames());
  Map<String, Object?> row(String file, String owner) => {
        'file_path': file,
        'timer_start': _start,
        'codec': 'opus_fs320',
        'storage': 'disk',
        'status': 'miss',
        'owner_uid': owner,
        'seconds': 1,
        'total_frames': 50,
      };

  /// Waiting in the list, written by the live capture but not listed yet, and saved by a recording made for later.
  Future<Map<String, File>> record(String owner) async {
    const listed = 'audio_pendant_opus_fs320_16000_1_fs320_$_start.bin';
    final files = {'waiting in the list': await audio(listed)};
    await File('${dir.path}/wals.json').writeAsString(jsonEncode({
      'wals': [row(listed, owner)]
    }));

    final id = LiveWalReceipt.newId();
    final live = File(
        '${dir.path}/${LiveWalReceipt.uniqueName('audio_pendant_opus_fs320_16000_1_fs320_${_start + 60}.bin', id)}');
    final wal = Wal(
      codec: BleAudioCodec.opusFS320,
      timerStart: _start + 60,
      seconds: 1,
      totalFrames: 50,
      storage: WalStorage.mem,
      status: WalStatus.miss,
      ownerUid: owner,
      device: 'pendant',
    );
    await LiveWalReceipt.prepare(live, wal, id, frames());
    files['written, not listed yet'] = await live.writeAsBytes(frames(), flush: true);

    const device = 'omimobilebatchphonemic1234567890abcdef1234567890abcdef';
    const later = 'audio_${device}_opus_fs320_16000_1_fs320_${_start + 120}.bin';
    files['recorded for later'] = await audio(later);
    await File('${dir.path}/$later.batch-journal').writeAsString(jsonEncode({
      ...row(later, owner),
      'timer_start': _start + 120,
      'device': device,
    }));
    return files;
  }

  Future<LocalWalSyncImpl> restart() async {
    final sync = LocalWalSyncImpl(_Listener(), now: () => DateTime.fromMillisecondsSinceEpoch((_start + 600) * 1000));
    addTearDown(() async {
      await sync.stop();
      (await sync.indexWorkerForTesting)?.close();
    });
    sync.start();
    await sync.walReady;
    await sync.deletedAccountReceiptPurgeForTesting;
    return sync;
  }

  Future<Map<String, bool>> kept(Map<String, File> files) async =>
      {for (final entry in files.entries) entry.key: await entry.value.exists()};

  /// What a finished deletion leaves, then the same person signed in again.
  Future<void> deletedThenSignedInAgain() async {
    await SharedPreferencesUtil().clear();
    await saveDeletedAccountUids([_owner]);
    SharedPreferencesUtil().uid = _owner;
  }

  Matcher allKept(Map<String, File> files) => equals({for (final kind in files.keys) kind: true});

  /// At launch. With the receipt purge switched off, a file that only its receipt names stays on disk, unlisted.
  Matcher noneKept(Map<String, File> files) => equals({
        for (final kind in files.keys) kind: kind == 'written, not listed yet' && !LiveWalReceipt.purgeEnabled,
      });

  test('deleted, restored, recorded, restarted: every kind of recording is still there', () async {
    await deletedThenSignedInAgain();
    final files = await record(_owner);

    final sync = await restart();

    expect(await kept(files), allKept(files));
    expect(sync.testForeignWals, isEmpty);
    expect(sync.testWals.map((wal) => wal.ownerUid), everyElement(_owner));
    expect(sync.testWals, hasLength(3));
  });

  test('an active account is off the list, so a later launch of another account keeps its recordings too', () async {
    await deletedThenSignedInAgain();
    final files = await record(_owner);
    final sync = await restart();

    await settleDeletedAccount(_owner, AccountStanding.active, phone: sync);
    expect(await readDeletedAccountUids(), isEmpty);
    await sync.stop();
    SharedPreferencesUtil().uid = 'owner-b';
    await restart();

    expect(await kept(files), allKept(files));
  });

  test('no answer from the server changes nothing: the recordings stay and the question stays open', () async {
    await deletedThenSignedInAgain();
    final files = await record(_owner);
    final sync = await restart();

    await settleDeletedAccount(_owner, AccountStanding.unknown, phone: sync);

    expect(await readDeletedAccountUids(), [_owner]);
    expect(await kept(files), allKept(files));
  });

  group('came back, and signed out before the server answered:', () {
    /// Restored and used on a version that never took the account off the list, then updated without a connection.
    Future<Map<String, File>> recordedThenSignedOut() async {
      await deletedThenSignedInAgain();
      final files = await record(_owner);
      final sync = await restart();
      await settleDeletedAccount(_owner, AccountStanding.unknown, phone: sync);
      await sync.stop();
      await clearPreferencesForSignOut();
      expect(SharedPreferencesUtil().uid, isEmpty);
      return files;
    }

    test('the next launch keeps its recordings, signed out and for another account', () async {
      final files = await recordedThenSignedOut();

      final sync = await restart();
      expect(await kept(files), allKept(files));
      await sync.stop();
      SharedPreferencesUtil().uid = 'owner-b';
      await restart();

      expect(await kept(files), allKept(files));
    });

    test('its own recordings are back when it signs in again', () async {
      final files = await recordedThenSignedOut();
      await (await restart()).stop();
      SharedPreferencesUtil().uid = _owner;

      final sync = await restart();

      expect(await kept(files), allKept(files));
      expect(sync.testWals, hasLength(3));
    });

    test('the deletion of another account on this phone does not change that', () async {
      final files = await recordedThenSignedOut();
      SharedPreferencesUtil().uid = 'owner-b';
      final owners = withDeletedAccountUid(await readDeletedAccountUids(), 'owner-b');
      await saveDeletedAccountUids(owners);
      await clearPreferencesForDeletion();
      await saveDeletedAccountUids(owners);
      expect(await readErasableAccountUids(), {'owner-b'});

      await restart();

      expect(await kept(files), allKept(files));
    });

    test('its recordings go when the server says that the deletion stands', () async {
      final files = await recordedThenSignedOut();
      SharedPreferencesUtil().uid = _owner;
      final sync = await restart();

      await settleDeletedAccount(_owner, AccountStanding.deleting, phone: sync);

      expect((await kept(files)).values, everyElement(isFalse));
    });

    test('a purge that failed after that answer is finished by the next launch', () async {
      await recordedThenSignedOut();
      SharedPreferencesUtil().uid = _owner;
      await keepReturnedAccount(_owner);

      await settleDeletedAccount(_owner, AccountStanding.deleting, phone: _BrokenPhone());
      await clearPreferencesForSignOut();

      expect(await readErasableAccountUids(), {_owner});
    });

    test('and by the next launch too when the app was opened again without an answer before the sign-out', () async {
      final files = await recordedThenSignedOut();
      SharedPreferencesUtil().uid = _owner;
      await settleDeletedAccount(_owner, AccountStanding.deleting, phone: _BrokenPhone());

      await (await restart()).stop();
      await clearPreferencesForSignOut();
      await restart();

      expect(await kept(files), noneKept(files));
    });

    test('a sign-out that stops the purge after that answer does not keep them', () async {
      final files = await recordedThenSignedOut();
      SharedPreferencesUtil().uid = _owner;
      final loading = Completer<void>();
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => DateTime.fromMillisecondsSinceEpoch((_start + 600) * 1000),
          loadWals: () => loading.future.then((_) => WalFileManager.loadWals()));
      addTearDown(sync.stop);
      sync.start();
      final settled = settleDeletedAccount(_owner, AccountStanding.deleting, phone: sync);
      await pumpEventQueue();

      // The purge waits for the index. Its load reads the list once more, as every other reader does.
      await readErasableAccountUids();
      sync.clearUserData(ownerUid: _owner);
      await clearPreferencesForSignOut();
      loading.complete();
      await settled;
      expect(await kept(files), allKept(files), reason: 'the purge has stopped');
      await restart();

      expect(await kept(files), noneKept(files));
    });

    test('after a purge that failed, an account that works again keeps what it records', () async {
      AuthService.installLocalHarnessTokenGateway(_Session());
      final provider = _SignIn()..status = 'billing_failed';
      addTearDown(provider.dispose);
      await recordedThenSignedOut();
      SharedPreferencesUtil().uid = _owner;
      await settleDeletedAccount(_owner, AccountStanding.deleting, phone: _BrokenPhone());
      expect(await readErasableAccountUids(), {_owner});

      await provider.checkAccountDeletion();
      final files = await record(_owner);
      await (await restart()).stop();
      expect(await kept(files), allKept(files));
      await clearPreferencesForSignOut();
      await restart();

      expect(await kept(files), allKept(files));
      expect(await readDeletedAccountUids(), [_owner]);
    });

    test('its recordings go when it is deleted on this phone again', () async {
      await recordedThenSignedOut();
      SharedPreferencesUtil().uid = _owner;
      await keepReturnedAccount(_owner);

      await saveDeletedAccountUids([_owner]);
      expect(await readErasableAccountUids(), {_owner});
      SharedPreferencesUtil().uid = '';

      expect(await readErasableAccountUids(), {_owner});
    });

    test('a sign-in without a restart counts too', () async {
      AuthService.installLocalHarnessTokenGateway(_Session());
      final provider = _SignIn()..status = 'billing_failed';
      addTearDown(provider.dispose);
      await deletedThenSignedInAgain();

      await provider.checkAccountDeletion();
      await clearPreferencesForSignOut();

      expect(await readErasableAccountUids(), isEmpty);
    });

    test('an active account leaves nothing behind', () async {
      await recordedThenSignedOut();
      SharedPreferencesUtil().uid = _owner;

      await settleDeletedAccount(_owner, AccountStanding.active, phone: _Phone(), journal: PendantJournal());

      expect(await readDeletedAccountUids(), isEmpty);
      expect(SharedPreferencesUtil().getStringList(returnedAccountUidsKey), isEmpty);
    });
  });

  test('a deletion that still stands is finished', () async {
    await deletedThenSignedInAgain();
    final files = await record(_owner);
    final sync = await restart();

    await settleDeletedAccount(_owner, AccountStanding.deleting, phone: sync);

    expect(await readDeletedAccountUids(), [_owner]);
    expect((await kept(files)).values, everyElement(isFalse));
    expect(sync.testWals, isEmpty);
  });

  test('a deletion that was cut off and finished later leaves nothing to erase at the next launch', () async {
    await saveDeletedAccountUids([_owner]);
    final sync = await restart();
    expect(await readErasableAccountUids(), {_owner});

    await settleDeletedAccount(_owner, AccountStanding.deleting, phone: sync);

    expect(await readDeletedAccountUids(), [_owner]);
    expect(await readErasableAccountUids(), isEmpty);
  });

  test('an answer from before the deletion does not stop a deletion under way', () async {
    final sync = await restart();
    await sync.purgeAccountWals(_owner);
    await saveDeletedAccountUids([_owner]);

    await whileFinishingDeletion(_owner, () => settleDeletedAccount(_owner, AccountStanding.active, phone: sync));

    expect(await readErasableAccountUids(), {_owner});
  });

  test('the status the app reads at sign-in is what settles the account', () async {
    AuthService.installLocalHarnessTokenGateway(_Session());
    final provider = _SignIn();
    addTearDown(provider.dispose);
    await deletedThenSignedInAgain();

    provider.status = 'billing_failed';
    await provider.checkAccountDeletion();
    expect(await readDeletedAccountUids(), [_owner]);

    provider.status = 'cancelled';
    await provider.checkAccountDeletion(refresh: true);
    expect(await readDeletedAccountUids(), isEmpty);
  });

  test('speech waiting for transcription on the phone is refused only while the account is being erased', () async {
    await saveDeletedAccountUids([_owner]);
    await expectLater(HeldReplayQueue.open(_owner), throwsStateError, reason: 'the deletion is not finished');

    await deletedThenSignedInAgain();
    await HeldReplayQueue.open(_owner);
  });

  group('the pendant journal', () {
    final key = (owner: _owner, device: 'ab' * 32, epoch: 'cd' * 16, generation: 1);
    final later = (owner: _owner, device: key.device, epoch: 'ef' * 16, generation: 2);
    String path() => '${dir.path}/omi-pendant-v1.sqlite';

    /// Erased with the deletion, then one packet recorded under the next generation.
    Future<void> recordedAfterTheDeletion() async {
      final store = PendantJournalStore.open(path())..start(key);
      store.erase(_owner, pendingOnly: false);
      expect(() => store.start(key), throwsStateError);
      expect(store.append(store.start(later), 1, 0, const [0x98, 1, 2]), isTrue);
      store.dispose();
      await deletedThenSignedInAgain();
    }

    PendantJournalStore stored() {
      final store = PendantJournalStore.open(path());
      addTearDown(store.dispose);
      return store;
    }

    test('takes a restored account again and keeps what it recorded since', () async {
      await recordedAfterTheDeletion();

      await settleDeletedAccount(_owner, AccountStanding.active, phone: _Phone(), journal: PendantJournal());

      expect(await readDeletedAccountUids(), isEmpty);
      final store = stored();
      expect(store.pendingFrames(_owner), 1);
      store.start(key);
    });

    test('is erased when the deletion stands', () async {
      await recordedAfterTheDeletion();

      await settleDeletedAccount(_owner, AccountStanding.deleting, phone: _Phone(), journal: PendantJournal());

      final store = stored();
      expect(store.pendingFrames(_owner), 0);
      expect(() => store.start(later), throwsStateError);
    });

    test('that cannot be opened does not keep a restored account listed', () async {
      await deletedThenSignedInAgain();
      await File(path()).writeAsString('not a database' * 100);

      await settleDeletedAccount(_owner, AccountStanding.active, phone: _Phone(), journal: PendantJournal());

      expect(await readDeletedAccountUids(), isEmpty);
    });
  });

  testWidgets('an active account ends the fences of the live capture too', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(ChangeNotifierProvider<CaptureProvider>.value(
      value: capture,
      child: MaterialApp(navigatorKey: globalNavigatorKey, home: const SizedBox()),
    ));

    await settleDeletedAccount(_owner, AccountStanding.unknown, phone: _Phone());
    expect(capture.restored, isEmpty);
    await settleDeletedAccount(_owner, AccountStanding.active, phone: _Phone());
    expect(capture.restored, [_owner]);
  });

  test('the deletion screen holds back an older answer until it is finished', () async {
    final finished = clearFinishedDeletion(_LeftScreen(), _owner);
    expect(finishingDeletionUid, _owner);
    await finished;
    expect(finishingDeletionUid, isNull);
    expect(await readErasableAccountUids(), {_owner});
  });

  test('a launch erases what a deleted account left when it is not signed in', () async {
    await SharedPreferencesUtil().clear();
    await saveDeletedAccountUids([_owner]);
    final files = await record(_owner);

    await restart();

    expect(await kept(files), noneKept(files));
  });

  test('a launch finishes a deletion that was cut off while the account was still signed in', () async {
    final files = await record(_owner);
    await saveDeletedAccountUids([_owner]);

    await restart();

    expect(await kept(files), noneKept(files));
  });

  test('restored without a restart: new recordings are listed again', () async {
    final sync = await restart();
    await sync.purgeAccountWals(_owner);
    await deletedThenSignedInAgain();
    final file = await audio('audio_pendant_opus_fs320_16000_1_fs320_${_start + 300}.bin');
    final wal = Wal.fromJson({...row(file.uri.pathSegments.last, _owner), 'timer_start': _start + 300});
    sync.testForeignWals.add(wal);

    await settleDeletedAccount(_owner, AccountStanding.active, phone: sync);
    await sync.rehydrateForCurrentUser();

    expect(sync.testWals, [wal]);
    expect(sync.testForeignWals, isEmpty);
  });

  test('recordings for later are accepted again after the restore, and only then', () {
    final buffer = MobileBatchBuffer(directory: dir, publish: (_) async {});
    bool record() => buffer.append(const [0x55, 1],
        uid: _owner, codec: BleAudioCodec.opusFS320, now: DateTime.fromMillisecondsSinceEpoch(_start * 1000));

    buffer.blockDeletedOwner(_owner);
    expect(record(), isFalse);
    buffer.allowRestoredOwner(_owner);
    expect(record(), isTrue);
  });
}
