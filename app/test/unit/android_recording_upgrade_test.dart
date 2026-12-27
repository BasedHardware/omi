import 'dart:convert';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/recording_park_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/wals/android_recording_history.dart';
import 'package:omi/services/wals/android_recording_publication.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/native_recording_clock.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/native_recording_sign_in.dart';
import 'package:omi/services/wals/native_withheld_counts.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:sqlite3/sqlite3.dart';

import '../support/custody_test_helpers.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const start = 1760000000, now = start + 90000;
  const frame = [1, 0, 0, 0, 42];
  const second = 1000000000;
  late Directory dir;
  late File file;
  late int auth, issued;
  late int? install;
  late bool current, exclusive;
  late AndroidRecordingTimes? times;

  String name([String marker = 'omibatch']) => 'audio_${marker}_opus_16000_1_fs320_$start.bin';
  File path(String name) => File('${dir.path}/$name');
  Future<bool> history(Directory _, String uid) async => true;
  NativeRecordingSignIn verification({bool android = true, bool disk = false}) => NativeRecordingSignIn(
        android: android,
        now: () => DateTime.fromMillisecondsSinceEpoch(now * 1000),
        read: (_) async => (auth: auth, issued: issued, current: () => current),
        creation: (_) async => null,
        containerCreation: (_) async => null,
        firstInstall: () async => install,
        history: disk ? androidRecordingHistory : history,
        metadata: (_) => times,
      )..queueMatches = (_) => exclusive;
  Future<NativeWithheldReason?> check() => verification().check(file, 'owner', start);
  Wal entry(String? owner, [int offset = 0]) => Wal(
        timerStart: start - 10000 - offset,
        codec: BleAudioCodec.opus,
        seconds: 1,
        totalFrames: 50,
        device: 'device',
        ownerUid: owner,
        storage: WalStorage.disk,
        filePath: 'audio_device_opus_16000_1_fs320_$offset.bin',
        status: WalStatus.synced,
        capturedOnDeviceOnly: false,
      );
  Future<void> boot(bool sqlite, List<Wal> rows) async {
    walSqliteStoreOverride = sqlite;
    await path('wals.json')
        .writeAsString(jsonEncode({'version': 1, 'timestamp': 0, 'wals': rows.map((r) => r.toJson()).toList()}));
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    expect(WalFileManager.sqliteIndexActive, sqlite);
  }

  setUp(() async {
    dir = await custodyDirectory();
    file = await path(name()).writeAsBytes(frame);
    auth = start - 1200;
    issued = now;
    install = (start - 3600) * 1000;
    current = exclusive = true;
    times = (inode: 1, size: frame.length, changedNs: start * second, modifiedNs: start * second);
    NativeWithheldCounts().flush();
    NativeWithheldCounts().flush(overflowOnly: true);
  });
  tearDown(() async {
    walSqliteStoreOverride = false;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await WalFileManager.resetIndexStoreForTesting();
    await dir.delete(recursive: true);
  });

  test('statx must positively report a regular file, ctime and mtime, without btime', () {
    final data = ByteData(256)
      ..setUint16(28, 0x8000, Endian.host)
      ..setUint64(32, 11, Endian.host)
      ..setUint64(40, 5, Endian.host)
      ..setInt64(96, start + 1, Endian.host)
      ..setInt64(112, start, Endian.host);
    AndroidRecordingTimes? read(int mask) => androidTimesWithoutBirth(data..setUint32(0, mask, Endian.host));
    expect(read(0x17ff), (inode: 11, size: 5, changedNs: (start + 1) * second, modifiedNs: start * second));
    for (final bit in [1, 0x40, 0x80, 0x100, 0x200, 0x800]) {
      expect(read(0x17ff ^ bit), isNull, reason: 'bit $bit');
    }
    data.setUint16(28, 0xa000, Endian.host);
    expect(read(0x17ff), isNull);
    data.setUint16(28, 0x8000, Endian.host);
    data.setUint32(104, 1000000000, Endian.host);
    expect(read(0x17ff), isNull);
  });

  test('a missing symbol, failed stat or wrong platform cannot stand in for absent BTIME', () async {
    expect(await verification(android: false).check(file, 'owner', start), isNotNull);
    times = null;
    expect(await check(), isNotNull);
  });
  test('entire time window, sign-in and install boundaries', () async {
    for (final value in [null, 0, -10, start * 1000, start * 1000 + 1, now * 1000 + 1]) {
      install = value;
      expect(await check(), isNotNull, reason: 'install $value');
    }
    install = start * 1000 - 1;
    auth = start - 600;
    expect(await check(), NativeWithheldReason.withinTenMinutes);
    auth = start - 601;
    for (final skew in [-301, -300, 0, 300, 301]) {
      issued = now + skew;
      expect(await check(), skew.abs() > 300 ? isNotNull : isNull);
    }
    issued = now;
    exclusive = false;
    expect(await check(), isNotNull);
    exclusive = true;
    current = false;
    expect(await check(), isNotNull);
    current = true;
    await SharedPreferencesUtil().saveString('batchAudioDir', '${dir.path}/unrelated');
    expect(await check(), isNotNull);
  });
  test('duration comes from complete frames before truncation, including nanosecond boundaries', () async {
    for (final delta in [-1, 0, 300 * second + 20000000, 300 * second + 20000001, 90001 * second]) {
      final ns = start * second + delta;
      times = (inode: 1, size: 5, modifiedNs: ns, changedNs: ns);
      expect(await check(), delta < 0 || delta > 300 * second + 20000000 ? isNotNull : isNull, reason: 'delta $delta');
    }
    for (final delta in [-301, -300, 300, 301]) {
      times = (inode: 1, size: 5, modifiedNs: start * second, changedNs: (start + delta) * second);
      expect(await check(), delta.abs() > 300 ? isNotNull : isNull, reason: 'ctime delta $delta');
    }
  });
  for (final suffix in ['', '.part']) {
    test('Limitless without BTIME stays on disk before admission $suffix', () async {
      final candidate = await path(name('omibatchlimitless') + suffix).writeAsBytes(frame);
      expect(await verification().check(candidate, 'owner', start), isNotNull);
      expect(await candidate.readAsBytes(), frame);
    });
  }
  test('a previous release recovered a day late, count it once without admitting or deleting it', () async {
    times = (inode: 1, size: 5, modifiedNs: start * second, changedNs: (start + 86400) * second);
    final ledger = await custodyLedger();
    final scan = NativeRecordingIntake(ledger,
        readLegacyOwners: (_) async => LegacyRecordingOwners({}, null, signIn: verification()));
    for (var i = 0; i < 2; i++) {
      await scan.scan();
      expect(NativeWithheldCounts.unlinked.value, 1);
      expect(await ledger.getAllWals(), isEmpty);
      expect(await file.readAsBytes(), frame);
      expect(await path('${name()}.owner.json').exists(), isFalse);
    }
  });
  test('offline is diagnostic only, then the next online pass admits the same file once', () async {
    await boot(false, [entry('owner')]);
    final ledger = await custodyLedger();
    final offline = NativeRecordingSignIn(android: true, read: (_) async => null);
    await NativeRecordingIntake(ledger, readLegacyOwners: (_) async => LegacyRecordingOwners({}, null, signIn: offline))
        .scan();
    expect(NativeWithheldCounts.snapshot['omibatch.missingAuthTime'], 1);
    expect(NativeWithheldCounts.unlinked.value, 0);
    expect((await ledger.getAllWals()).where((row) => row.filePath == name()), isEmpty);
    expect(await file.readAsBytes(), frame);
    final intake = NativeRecordingIntake(ledger,
        readLegacyOwners: (_) async => LegacyRecordingOwners({}, null, signIn: verification(disk: true)));
    await intake.scan();
    await intake.scan();
    expect((await ledger.getAllWals()).where((row) => row.filePath == name()).single.ownerUid, 'owner');
    expect(NativeWithheldCounts.unlinked.value, 0);
    expect(NativeWithheldCounts.snapshot['omibatch.missingAuthTime'], isNull);
  });

  test('active copy in a separate isolate is diagnostic only, abandoned hold is counted', () async {
    final source = await file.rename('${file.path}.part');
    final target = file.path;
    final receipt = path('${name()}.owner.json');
    final hold = path('${name()}.hold');
    final ledger = await custodyLedger();
    expect(
        await publishAndroidRecording(source, file,
            verifiedOwner: 'owner',
            rename: (_, __) => null,
            transfer: (from, to) async {
              expect(await hold.exists(), isTrue);
              expect(await receipt.exists(), isTrue);
              expect(await publishAndroidRecording(from, to, verifiedOwner: 'owner'), isFalse);
              expect(await Isolate.run(() => recordingPublicationActive(target)), isTrue);
              await NativeRecordingIntake(ledger).scan();
              expect(NativeWithheldCounts.snapshot['omibatch.unknownOwner'], 1);
              expect(NativeWithheldCounts.unlinked.value, 0);
              throw const FileSystemException('interrupted');
            }),
        isFalse);
    expect(recordingPublicationActive(target), isFalse);
    expect(await source.readAsBytes(), frame);
    // A process killed before or after exclusive creation leaves the hold on disk.
    await hold.create();
    await receipt.writeAsString('{"uid":"owner"}');
    for (final copyExists in [false, true]) {
      if (copyExists) await file.writeAsBytes(frame.take(2).toList());
      await NativeRecordingIntake(ledger).scan();
      expect(NativeWithheldCounts.unlinked.value, 1);
      expect(await source.readAsBytes(), frame);
      expect(await ledger.getAllWals(), isEmpty);
    }
  });

  test('a crash after rename admits each complete file once on restart', () async {
    final overflow = await path(name('omibatchoverflow')).writeAsBytes(frame);
    for (final audio in [file, overflow]) {
      await File('${audio.path}.owner.json').writeAsString('{"uid":"owner"}');
      await File('${audio.path}.hold').create();
    }
    final ledger = await custodyLedger();
    for (var i = 0; i < 2; i++) {
      await NativeRecordingIntake(ledger).scan();
      await intakeOnDeviceOverflow(ledger, force: true);
      expect(NativeWithheldCounts.unlinked.value, 0);
      final rows = await ledger.getAllWals();
      expect(rows.map((row) => row.filePath), unorderedEquals([name(), name('omibatchoverflow')]));
      expect(rows.map((row) => row.ownerUid), everyElement('owner'));
      expect(await path('${name()}.hold').exists(), isFalse);
      expect(await file.readAsBytes(), frame);
      expect(await overflow.readAsBytes(), frame);
    }
  });

  test('a torn final, a retained part and an unrelated hold cannot complete publication', () async {
    final ledger = await custodyLedger();
    final hold = await path('${name()}.hold').create();
    await nativeReceipt(file);
    Future<void> held() async {
      await NativeRecordingIntake(ledger).scan();
      expect(await ledger.getAllWals(), isEmpty);
      expect(await hold.exists(), isTrue);
      expect(NativeWithheldCounts.unlinked.value, 1);
    }

    await file.writeAsBytes([...frame, 1]);
    await held();
    await file.writeAsBytes(frame);
    final part = await path('${name()}.part').writeAsBytes(frame);
    await held();
    await part.delete();
    await hold.writeAsBytes([1]);
    await held();
  });

  test('on restart a verified receipt still owns the moved file after ctime changes', () async {
    final owners = LegacyRecordingOwners({}, null, signIn: verification());
    expect(await owners.resolve(file, name(), 'owner', timerStart: start), 'owner');
    times = (inode: 1, size: 5, modifiedNs: start * second, changedNs: (start + 86400) * second);
    final reopened = await LegacyRecordingOwners.read(dir);
    expect(await reopened.resolve(file, name(), 'owner', timerStart: start), 'owner');
    expect(await reopened.resolve(file, name(), 'other', timerStart: start), isNull);
    expect(await file.readAsBytes(), frame);
  });

  for (final sqlite in [false, true]) {
    test('one actual transfer and one row across an index restart with new ctime, sqlite=$sqlite', () async {
      await boot(sqlite, [entry('owner')]);
      await configureNativeRecordingDirectory();
      final part = await file.rename('${file.path}.part');
      final ledger = await custodyLedger();
      await NativeRecordingIntake(ledger,
          readLegacyOwners: (_) async => LegacyRecordingOwners({}, null, signIn: verification(disk: true))).scan();
      expect(await part.exists(), isFalse);
      expect(await file.readAsBytes(), frame);
      expect(jsonDecode(await path('${name()}.owner.json').readAsString()), {'uid': 'owner'});
      times = (inode: 1, size: frame.length, modifiedNs: start * second, changedNs: (start + 86400) * second);
      await WalFileManager.resetIndexStoreForTesting();
      await WalFileManager.init();
      final reopened = await custodyLedger();
      final scan = NativeRecordingIntake(reopened,
          readLegacyOwners: (_) async => LegacyRecordingOwners({}, null, signIn: verification(disk: true)));
      await scan.scan();
      await scan.scan();
      final audio = (await reopened.getAllWals()).where((row) => row.filePath == name()).single;
      expect(audio.ownerUid, 'owner');
      expect(audio.totalFrames, 1);
      expect(NativeWithheldCounts.unlinked.value, 0);
      expect(await file.readAsBytes(), frame);
    }, skip: !Platform.isLinux && !Platform.isAndroid);
    test('empty index closes the first recording and shows the count, sqlite=$sqlite', () async {
      await boot(sqlite, []);
      final ledger = await custodyLedger();
      await NativeRecordingIntake(ledger,
          readLegacyOwners: (_) async => LegacyRecordingOwners({}, null, signIn: verification(disk: true))).scan();
      expect(NativeWithheldCounts.unlinked.value, 1);
      expect(await file.readAsBytes(), frame);
      expect(await ledger.getAllWals(), isEmpty);
    });
    test('one account, full history and .part ownership, sqlite=$sqlite', () async {
      await boot(sqlite, [entry('owner')]);
      expect(await androidRecordingHistory(dir, 'owner'), isTrue);
      expect(await verification(disk: true).check(file, 'owner', start), isNull);
      final part = await file.rename('${file.path}.part');
      expect(await verification(disk: true).check(part, 'owner', start), isNull);
    });
    for (final foreign in ['A', 'legacy', null, '']) {
      test('a single other or unknown historical owner vetoes the file, sqlite=$sqlite, owner=$foreign', () async {
        await boot(sqlite, [entry('owner'), entry(foreign, 1)]);
        expect(await verification(disk: true).check(file, 'owner', start), isNotNull);
      });
    }
  }
  for (final marker in ['omibatch', 'omibatchoverflow']) {
    test('holds and other receipts always veto the old $marker part', () async {
      final part = await file.rename('${dir.path}/${name(marker)}.part');
      final owners = LegacyRecordingOwners({}, null, signIn: verification());
      await configureNativeRecordingDirectory();
      for (final suffix in ['.hold', '.part.hold', '.owner.json', '.part.owner.json']) {
        final markerFile = await path('${name(marker)}$suffix').writeAsString('{"uid":"other"}');
        expect(await recoverLegacyBatchPart(part, owners, 'owner'), isNull);
        expect(await part.readAsBytes(), frame);
        expect(await markerFile.readAsString(), '{"uid":"other"}');
        owners.withheld.flush();
        expect(NativeWithheldCounts.unlinked.value, suffix.endsWith('.hold') ? 1 : 0);
        await markerFile.delete();
      }
    });
  }
  test('a missing BTIME never permits an unverified Limitless .part to be recovered', () async {
    final part = await file.rename('${dir.path}/${name("omibatchlimitless")}.part');
    await configureNativeRecordingDirectory();
    final owners = LegacyRecordingOwners({}, null, signIn: verification());
    expect(await recoverLegacyBatchPart(part, owners, 'owner'), isNull);
    expect(await part.readAsBytes(), frame);
    owners.withheld.flush();
    expect(NativeWithheldCounts.unlinked.value, 1);
  });

  test('changing the login during history verification cannot issue a receipt', () async {
    final signIn = NativeRecordingSignIn(
      android: true,
      now: () => DateTime.fromMillisecondsSinceEpoch(now * 1000),
      read: (_) async => (auth: auth, issued: issued, current: () => current),
      creation: (_) async => null,
      containerCreation: (_) async => null,
      firstInstall: () async => install,
      metadata: (_) => times,
      history: (_, __) async {
        current = false;
        return true;
      },
    )..queueMatches = (_) => true;
    final owners = LegacyRecordingOwners({}, null, signIn: signIn);
    expect(await owners.resolve(file, name(), 'owner', timerStart: start), isNull);
    expect(await path('${name()}.owner.json').exists(), isFalse);
  });

  test('corrupt or conflicting SQLite payloads cannot be hidden by an owner column', () async {
    await boot(true, [entry('owner')]);
    final db = sqlite3.open(WalFileManager.sqliteIndexPathForTesting!);
    try {
      for (final payload in [jsonEncode(entry('A').toJson()), '{']) {
        db.execute('UPDATE wals SET payload_json = ?', [payload]);
        expect(await verification(disk: true).check(file, 'owner', start), isNotNull);
        expect(db.select('SELECT payload_json FROM wals').single['payload_json'], payload);
        expect(await file.readAsBytes(), frame);
      }
    } finally {
      db.dispose();
    }
  });

  test('a retained park or prompt for A vetoes an otherwise single-owner B index', () async {
    await boot(true, [entry('owner')]);
    final prefs = SharedPreferencesUtil();
    String digest(String id) => sha256.convert(utf8.encode(id)).toString();
    final own = digest('owner'), other = digest('A');
    final waits = {
      digest('file'): [-1, 0]
    };
    for (final (key, value, allowed) in [
      ('$recordingWaitsKey.$other', {'ownerHash': other, 'waits': waits}, false),
      ('$recordingWaitsKey.$other', {'ownerHash': own, 'waits': waits}, false),
      ('$recordingWaitsKey.$own', {'ownerHash': other, 'waits': waits}, false),
      (recordingWaitsKey, {'owner': 'A', 'waits': waits}, false),
      (recordingWaitsKey, {'owner': 'owner', 'ownerHash': other, 'waits': waits}, false),
      (recordingWaitsKey, {'waits': waits}, false),
      ('$recordingWaitsKey.$own', {'ownerHash': own, 'waits': waits}, true),
      (recordingWaitsKey, {'owner': 'owner', 'waits': waits}, true),
    ]) {
      await prefs.saveString(key, jsonEncode(value));
      expect(await verification(disk: true).check(file, 'owner', start), allowed ? isNull : isNotNull);
      await prefs.remove(key);
    }
    await prefs.saveStringList('pendant_stop_question_receipts', [digest('pendant-absence:A')]);
    expect(await verification(disk: true).check(file, 'owner', start), isNotNull);
    await prefs.saveStringList('pendant_stop_question_receipts', [digest('pendant-absence:owner')]);
    expect(await verification(disk: true).check(file, 'owner', start), isNull);
  });

  test('paired receipts restrict a returning login without repairing invalid saved devices', () async {
    await boot(false, [entry('owner')]);
    final prefs = SharedPreferencesUtil();
    await prefs.saveStringList('pairedDeviceIds:owner', ['device']);
    await prefs.keepPairedDeviceReceipts();
    await prefs.remove('pairedDeviceIds:owner');
    await prefs.saveStringList('btDevices', ['{"id":"device"}']);
    expect(await verification(disk: true).check(file, 'owner', start), isNull);
    await prefs.saveStringList('btDevices', ['{']);
    expect(await verification(disk: true).check(file, 'owner', start), isNotNull);
    expect(prefs.getStringList('btDevices'), ['{']);
    await prefs.saveStringList('btDevices', ['{"id":"device"}']);
    await prefs.saveStringList('pairedDeviceIds:other', ['device']);
    await prefs.keepPairedDeviceReceipts();
    await prefs.remove('pairedDeviceIds:other');
    expect(await verification(disk: true).check(file, 'owner', start), isNotNull);
  });

  test('unreadable primary cannot use the good backup or repair it', () async {
    await boot(false, [entry('owner')]);
    await path('wals.json').copy(path('wals_backup.json').path);
    await path('wals.json').writeAsString('{');
    expect(await verification(disk: true).check(file, 'owner', start), isNotNull);
    expect(await path('wals.json').readAsString(), '{');
  });
  test('foreign or corrupt traces veto the entire pass', () async {
    await boot(false, [entry('owner')]);
    for (final stamp in ['omibatch_owners.json', 'old.bin.owner.json', 'old.bin.park.json']) {
      for (final contents in ['{"uid":"A"}', '{}', '{"uid":""}', '{']) {
        final f = await path(stamp).writeAsString(contents);
        expect(await verification(disk: true).check(file, 'owner', start), isNotNull, reason: stamp);
        await f.delete();
      }
    }
    final inbox = await Directory('${dir.path}/.capture-other').create();
    expect(await verification(disk: true).check(file, 'owner', start), isNotNull);
    await inbox.delete();
    final prefs = SharedPreferencesUtil();
    for (final key in [
      'pairedDeviceIds:A',
      'pendingMemories:A',
      'pendingConversationCacheEvictions:A',
      'readChatRepliesAloud:A',
      'pendant_reconnect_nudge_last_enrolled_at:A',
      'cachedConversationsOwner',
      SharedPreferencesUtil.ownerStampPendingKey
    ]) {
      await prefs.saveString(key, 'A');
      expect(await verification(disk: true).check(file, 'owner', start), isNotNull);
      await prefs.remove(key);
    }
    expect(await verification(disk: true).check(file, 'owner', start), isNull);
  });
}
