import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/native_recording_directory.dart' show purgeNativeRecordings;
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/native_recording_sign_in.dart';
import 'package:omi/services/wals/native_withheld_counts.dart';
import 'package:omi/utils/batch_recording.dart';

import '../support/custody_test_helpers.dart';

void main() {
  const start = 1760000000, now = start + 120;
  const name = 'audio_omibatchphoneauto_pcm16_16000_1_fs160_1760000000.bin';
  late Directory dir;
  late File file;
  late File receipt;
  late int reads;

  DateTime at(int seconds) => DateTime.fromMillisecondsSinceEpoch(seconds * 1000, isUtc: true);
  setUp(() async {
    dir = await custodyDirectory();
    reads = 0;
    file = await File('${dir.path}/$name').writeAsBytes([1, 0, 0, 0, 11]);
    receipt = File('${file.path}.owner.json');
    await file.setLastModified(at(start + 2));
  });
  tearDown(() => dir.delete(recursive: true));

  LegacyRecordingOwners beforeScan({
    int? auth = start - 1200,
    int phone = now,
    int issued = now,
    int? birth = start,
    int? installed = start - 3000,
    bool connected = true,
    bool ios = false,
    bool Function()? current,
  }) {
    final verification = NativeRecordingSignIn(
      ios: ios,
      now: () => at(phone),
      creation: (_) async => birth,
      containerCreation: (_) async => installed,
      read: (uid) async {
        reads++;
        if (!connected || auth == null) return null;
        return (auth: auth, issued: issued, current: current ?? () => true);
      },
    );
    return LegacyRecordingOwners({}, null, signIn: verification);
  }

  Future<String?> decide(LegacyRecordingOwners owners, {String uid = 'owner', bool indexed = false}) =>
      owners.resolve(file, name, uid, timerStart: start, indexed: indexed);

  test('a refreshed token of the original login admits the old recording exactly once', () async {
    expect(await decide(beforeScan(auth: start - 601, issued: now - 300)), 'owner');
    expect(jsonDecode(await receipt.readAsString()), {'uid': 'owner'});
    await SharedPreferencesUtil().saveString('uid', 'other');
    expect(await decide(beforeScan(), uid: 'other'), isNull);
    await SharedPreferencesUtil().saveString('uid', 'owner');
    expect(await decide(beforeScan(connected: false)), 'owner');
    expect(reads, 1);
  });

  test('simultaneous owner decisions publish one complete receipt without temporary files', () async {
    final winners = await Future.wait([for (var i = 0; i < 4; i++) decide(beforeScan())]);
    expect(winners, contains('owner'));
    expect(jsonDecode(await receipt.readAsString()), {'uid': 'owner'});
    expect(await dir.list().where((entry) => entry.path.endsWith('.tmp')).isEmpty, isTrue);
  });

  test('a receipt published while checking sign-in cannot be replaced', () async {
    final gate = Completer<void>();
    final login = Completer<RecordingSignIn?>();
    final owners = LegacyRecordingOwners({}, null,
        signIn: NativeRecordingSignIn(
          read: (_) {
            gate.complete();
            return login.future;
          },
          now: () => at(now),
          creation: (_) async => start,
          containerCreation: (_) async => start - 100,
        ));
    final pending = decide(owners);
    await gate.future;
    await nativeReceipt(file, owner: 'other');
    login.complete((auth: start - 900, issued: now, current: () => true));
    expect(await pending, isNull);
    expect(jsonDecode(await receipt.readAsString()), {'uid': 'other'});
    expect(await dir.list().where((entry) => entry.path.endsWith('.tmp')).isEmpty, isTrue);
  });

  test('offline upgrade can resume after reconnect and a restart, with the original folder recorded', () async {
    await configureNativeRecordingDirectory();
    expect(await decide(beforeScan(connected: false)), isNull);
    expect(await receipt.exists(), isFalse);
    expect(await decide(beforeScan(auth: null)), isNull);
    expect(await receipt.exists(), isFalse);
    expect(await decide(beforeScan()), 'owner');
    final ledger = await custodyLedger();
    await ledger.intakeNativeRecordings();
    expect((await ledger.getAllWals()).single.ownerUid, 'owner');
  });

  for (final account in ['owner', 'other']) {
    test('a later login by $account does not adopt older or partially written audio', () async {
      SharedPreferencesUtil().uid = account;
      await SharedPreferencesUtil().saveString('batchAudioDir', dir.path);
      expect(await decide(beforeScan(auth: start + 1, birth: start + 2), uid: account), isNull);
      expect(await receipt.exists(), isFalse);
      expect(await file.readAsBytes(), [1, 0, 0, 0, 11]);
    });
  }

  test('both times must be strictly outside the ten minute margin', () async {
    expect(await decide(beforeScan(auth: start - 600)), isNull);
    expect(await decide(beforeScan(auth: start - 601, birth: start - 1)), isNull);
    expect(await receipt.exists(), isFalse);
    expect(await decide(beforeScan(auth: start - 601)), 'owner');
  });

  for (final ios in [false, true]) {
    test('a previous account receipt overrides a birth time an hour ahead (ios: $ios)', () async {
      final older = File('${dir.path}/earlier.bin');
      await nativeReceipt(older, owner: 'other');
      // Recorded at start - 3600 on an advanced clock, sign-in after the correction.
      expect(await decide(beforeScan(ios: ios, auth: start - 1200)), isNull);
      expect(await receipt.exists(), isFalse);
      expect(await file.readAsBytes(), [1, 0, 0, 0, 11]);
      await nativeReceipt(older);
      expect(await decide(beforeScan(ios: ios, auth: start - 1200)), 'owner');
    });
  }

  test('clock moves, unknown birth and an unrelated directory cannot establish ownership', () async {
    expect(await decide(beforeScan(phone: now + 301)), isNull);
    expect(await decide(beforeScan(issued: now + 301)), isNull);
    expect(await decide(beforeScan(issued: start - 1, phone: start - 1)), isNull);
    expect(await decide(beforeScan(phone: start + 1, issued: start + 1)), isNull);
    expect(await decide(beforeScan(birth: null)), isNull);
    expect(await decide(beforeScan(installed: null)), isNull);
    expect(await decide(beforeScan(installed: start + 1, birth: start + 1)), isNull);
    await SharedPreferencesUtil().saveString('batchAudioDir', '/another/installation/Documents');
    await configureNativeRecordingDirectory();
    expect(await decide(beforeScan()), isNull);
    expect(await receipt.exists(), isFalse);
  });

  Future<void> moveContainer() async {
    final root = '${dir.path}/Containers/Data/Application';
    const old = '76C39E01-1554-4229-B054-DC284D111111';
    const next = 'CCD581AC-20F2-41C3-A397-42EB5F222222';
    await SharedPreferencesUtil().saveString(originalBatchDirectoryKey, '$root/$old/Documents');
    final documents = await Directory('$root/$next/Documents').create(recursive: true);
    file = await file.rename('${documents.path}/$name');
    receipt = File('${file.path}.owner.json');
  }

  test('iOS update keeps an existing login across a change of data-container UUID only', () async {
    await moveContainer();
    expect(await decide(beforeScan()), isNull); // No UUID exception on Android.
    expect(await decide(beforeScan(ios: true, connected: false)), isNull);
    expect(await receipt.exists(), isFalse);
    expect(await decide(beforeScan(ios: true)), 'owner');
    expect(jsonDecode(await receipt.readAsString()), {'uid': 'owner'});
  });

  test('restore on another phone cannot use the old login or a newly created Documents directory', () async {
    await moveContainer();
    expect(await decide(beforeScan(ios: true, auth: null)), isNull);
    expect(await decide(beforeScan(ios: true, auth: start + 30)), isNull);
    expect(await decide(beforeScan(ios: true, installed: start + 1)), isNull);
    final prefs = SharedPreferencesUtil();
    final old = prefs.getString(originalBatchDirectoryKey);
    for (final other in ['${old}Backup', old.replaceFirst('76C39E01', 'unknown'), '/elsewhere$old']) {
      await prefs.saveString(originalBatchDirectoryKey, other);
      expect(await decide(beforeScan(ios: true)), isNull);
    }
    expect(await receipt.exists(), isFalse);
    expect(await file.readAsBytes(), [1, 0, 0, 0, 11]);
  });

  test('only unindexed phone-clock files qualify, absent a conflicting receipt', () async {
    expect(await decide(beforeScan(), indexed: true), isNull);
    for (final device in ['omibatchwatch', 'omibatchpark']) {
      final other = name.replaceFirst('omibatchphoneauto', device);
      expect(await beforeScan().resolve(file, other, 'owner', timerStart: start), isNull);
    }
    await receipt.writeAsString('{');
    expect(await decide(beforeScan()), isNull);
    expect(reads, 0);
    expect(await receipt.readAsString(), '{');
  });

  test('A to B to A leaves B’s unindexed recording for B', () async {
    SharedPreferencesUtil().uid = 'other';
    final inbox = await configureNativeRecordingDirectory();
    final other = await File('${inbox.path}/$name').writeAsBytes([1, 0, 0, 0, 22]);
    SharedPreferencesUtil().uid = 'owner';
    await configureNativeRecordingDirectory();
    await nativeRecordingDirectory();
    expect(await other.readAsBytes(), [1, 0, 0, 0, 22]);
    expect(await file.readAsBytes(), [1, 0, 0, 0, 11]);
    SharedPreferencesUtil().uid = 'other';
    await configureNativeRecordingDirectory();
    await nativeRecordingDirectory();
    expect(await other.exists(), isFalse);
    final claimed =
        (await dir.list().where((entry) => entry.path.contains('_cut') && entry.path.endsWith('.bin')).single) as File;
    expect(await claimed.readAsBytes(), [1, 0, 0, 0, 22]);
    expect(await file.readAsBytes(), [1, 0, 0, 0, 11]);
    expect(BatchRecordingInfo.fromFileName(claimed.uri.pathSegments.last)?.marker, 'omibatchphoneauto');
  });

  test('a login changes during verification or an old answer arrives after A returns', () async {
    final gate = Completer<RecordingSignIn?>();
    final owners = LegacyRecordingOwners({}, null,
        signIn: NativeRecordingSignIn(
          read: (_) => gate.future,
          now: () => at(now),
          creation: (_) async => start,
          containerCreation: (_) async => start - 20,
        ));
    final pending = decide(owners);
    SharedPreferencesUtil().uid = 'other';
    SharedPreferencesUtil().uid = 'owner';
    gate.complete((auth: start - 1200, issued: now, current: () => true));
    expect(await pending, isNull);
    expect(await decide(beforeScan(current: () => false)), isNull);
    expect(await receipt.exists(), isFalse);
  });

  test('a missing sign-in contributes one reason and no identifiers', () async {
    final owners = beforeScan(auth: null);
    expect(await decide(owners), isNull);
    owners.withheld.flush();
    expect(NativeWithheldCounts.snapshot['phone.missingAuthTime'], 1);
  });

  test('a pending file across a switch stays on disk after it closes', () async {
    final inbox = await configureNativeRecordingDirectory();
    expect(inbox.path, isNot(contains('/owner')));
    expect(jsonDecode(await File('${inbox.path}/.owner.json').readAsString()), {'uid': 'owner'});
    final pending = await File('${inbox.path}/$name.part').writeAsBytes([1, 0, 0, 0, 44]);
    SharedPreferencesUtil().uid = 'other';
    await configureNativeRecordingDirectory();
    SharedPreferencesUtil().uid = 'owner';
    await configureNativeRecordingDirectory();
    await file.delete();
    final ledger = await custodyLedger();
    await ledger.intakeNativeRecordings();
    expect(NativeWithheldCounts.unlinked.value, 1);
    final closed = await pending.rename('${inbox.path}/$name');
    for (var i = 0; i < 2; i++) {
      await ledger.intakeNativeRecordings();
      expect(NativeWithheldCounts.unlinked.value, 1);
      expect(await ledger.getAllWals(), isEmpty);
    }
    expect(await closed.readAsBytes(), [1, 0, 0, 0, 44]);
  });

  test('conflicting, invalid or linked receipts cannot authorize intake', () async {
    await receipt.writeAsString(jsonEncode({'uid': 'owner'}));
    expect(await decide(LegacyRecordingOwners({name: 'other'}, null)), isNull);
    expect(await decide(LegacyRecordingOwners({name: ''}, null)), isNull);
    await receipt.writeAsString(' ' * 4097);
    expect(await decide(beforeScan()), isNull);
    final target = await receipt.rename('${dir.path}/elsewhere');
    await target.writeAsString(jsonEncode({'uid': 'owner'}));
    await Link(receipt.path).create(target.path);
    expect(await decide(beforeScan()), isNull);
    expect(reads, 0);
  });

  test('two simultaneous intake passes publish one recording with its receipt', () async {
    final inbox = await configureNativeRecordingDirectory();
    await File('${inbox.path}/$name').writeAsBytes([1, 0, 0, 0, 44]);
    await Future.wait([nativeRecordingDirectory(), nativeRecordingDirectory()]);
    final items = await dir.list().where((item) => item.path.contains('_cut')).toList();
    final audio = items.singleWhere((item) => item.path.endsWith('.bin')) as File;
    expect(await audio.readAsBytes(), [1, 0, 0, 0, 44]);
    expect(items.length, 2);
    expect(jsonDecode(await File('${audio.path}.owner.json').readAsString()), {'uid': 'owner'});
  });

  test('a receipt is required before activating a pre-existing directory', () async {
    final inbox = await configureNativeRecordingDirectory();
    final marker = File('${inbox.path}/.owner.json');
    await marker.writeAsString(jsonEncode({'uid': 'other'}));
    final sealed = await File('${inbox.path}/$name').writeAsBytes([44]);
    await SharedPreferencesUtil().remove('batchAudioDir');
    await expectLater(configureNativeRecordingDirectory(), throwsA(isA<FileSystemException>()));
    expect(SharedPreferencesUtil().getString('batchAudioDir'), isEmpty);
    await nativeRecordingDirectory();
    expect(await sealed.readAsBytes(), [44]);
  });

  test('confirmed erasure before intake takes only the named owner’s files', () async {
    final ledger = await custodyLedger();
    final inbox = await configureNativeRecordingDirectory();
    final owned = await File('${inbox.path}/$name').writeAsBytes([11]);
    final held = await File('${inbox.path}/${name.replaceFirst('0000.bin', '0001.bin')}').writeAsBytes([22]);
    await File('${held.path}.hold').create();
    final part = await File('${owned.path}.part').writeAsBytes([33]);
    final loose = await File('${dir.path}/${name.replaceFirst('0000.bin', '0002.bin')}').writeAsBytes([55]);
    await nativeReceipt(loose);
    final foreign = await File('${dir.path}/${name.replaceFirst('0000.bin', '0003.bin')}').writeAsBytes([66]);
    await nativeReceipt(foreign, owner: 'other');
    await ledger.purgeAccountWals('owner');
    expect(await owned.exists(), isFalse);
    expect(await loose.exists(), isFalse);
    expect(await File('${loose.path}.owner.json').exists(), isFalse);
    expect(await held.readAsBytes(), [22]);
    expect(await part.exists(), isFalse);
    expect(await foreign.readAsBytes(), [66]);
    expect(await file.readAsBytes(), [1, 0, 0, 0, 11]);
  });

  Future<int> erase({String? indexed, bool Function()? current}) =>
      purgeNativeRecordings({'owner'}, current: current ?? () => true, unindexed: (key) async => key != indexed);

  for (final inside in [true, false]) {
    test('watch receipts govern erasure in ${inside ? "inbox" : "documents"}', () async {
      final base = inside ? await configureNativeRecordingDirectory() : dir;
      final receipts = await Directory('${base.path}/.watch-receipts').create();
      const session = '0123456789abcdef0123456789abcdef';
      Future<File> watch(int segment, String? uid) async {
        final key = 'audio_omibatchwatch${session}s${segment}_pcm16_16000_1_fs160_$start.bin';
        if (uid != null) {
          await File('${receipts.path}/$key').writeAsString(
            jsonEncode({
              'metadata': {'version': 1, 'sessionID': session, 'segment': segment, 'startedAt': start, 'ownerUID': uid},
              'digest': List.filled(64, 'a').join(),
            }),
          );
        }
        return File('${base.path}/$key').writeAsBytes([segment]);
      }

      final mine = await watch(0, 'owner');
      final theirs = await watch(1, 'other');
      final absent = await watch(2, null);
      final protected = await watch(3, 'owner');
      if (inside) await File('${protected.path}.hold').create();
      expect(await erase(indexed: protected.uri.pathSegments.last), 1);
      expect(await mine.exists(), isFalse);
      expect(await File('${receipts.path}/${mine.uri.pathSegments.last}').exists(), isFalse);
      expect(await theirs.readAsBytes(), [1]);
      expect(await File('${receipts.path}/${theirs.uri.pathSegments.last}').exists(), isTrue);
      expect(await absent.readAsBytes(), [2]);
      expect(await protected.readAsBytes(), [3]);
      expect(await File('${receipts.path}/${protected.uri.pathSegments.last}').exists(), isTrue);
    });
  }

  test('remove interrupted inbox files and their locations, preserving holds and loose parts', () async {
    final inbox = await configureNativeRecordingDirectory();
    final finalPath = '${inbox.path}/$name';
    final otherPath = finalPath.replaceFirst('0000.bin', '0001.bin');
    await File('$otherPath.hold').create();
    final kept = [File('$otherPath.part'), File('$otherPath.geolocation.json.part'), File('${file.path}.part')];
    final mine = [
      File('$finalPath.part'),
      File('$finalPath.geolocation.json'),
      File('$finalPath.geolocation.json.part'),
      File('$finalPath.part.geolocation.json'),
    ];
    for (final item in [...mine, ...kept]) {
      await item.writeAsBytes([22]);
    }
    expect(await erase(), 1);
    for (final item in mine) {
      expect(await item.exists(), isFalse, reason: item.path);
    }
    for (final item in kept) {
      expect(await item.readAsBytes(), [22]);
    }
  });

  test('only unindexed exact legacy ownership allows erasure', () async {
    final map = File('${dir.path}/omibatch_owners.json');
    for (final contents in [
      '{',
      '{}',
      jsonEncode({name: ''}),
      jsonEncode({name: 'other'}),
    ]) {
      await map.writeAsString(contents);
      expect(await erase(), 0);
    }
    await map.writeAsString(jsonEncode({name: 'owner'}));
    expect(await erase(indexed: name), 0);
    expect(await erase(current: () => false), 0);
    await receipt.writeAsString('{');
    expect(await erase(), 0);
    await nativeReceipt(file, owner: 'other');
    expect(await erase(), 0);
    await receipt.delete();
    expect(await file.readAsBytes(), [1, 0, 0, 0, 11]);
    expect(await erase(), 1);
    expect(await file.exists(), isFalse);
  });

  test('a change to the ledger or a new hold while checking ownership stops removal', () async {
    await nativeReceipt(file);
    var current = true;
    Future<int> purge() => purgeNativeRecordings({'owner'},
        current: () => current,
        unindexed: (_) async {
          current = false;
          return true;
        });
    expect(await purge(), 0);
    expect(await file.exists(), isTrue);
    expect(await receipt.exists(), isTrue);
    final held = await purgeNativeRecordings({'owner'},
        current: () => true,
        unindexed: (_) async {
          await File('${file.path}.hold').create();
          return true;
        });
    expect(held, 0);
    expect(await file.exists(), isTrue);
    expect(await receipt.exists(), isTrue);
  });

  for (final remove in [true, false]) {
    test('detach both directory pointers when the uid is ${remove ? "removed" : "replaced"}', () async {
      final prefs = SharedPreferencesUtil();
      final inbox = await configureNativeRecordingDirectory();
      expect(prefs.getString('originalBatchAudioDir'), dir.path);
      expect(prefs.getString('batchAudioDir'), inbox.path);
      await prefs.saveString('uid', 'owner');
      expect(prefs.getString('originalBatchAudioDir'), dir.path);
      if (remove) {
        await prefs.remove('uid');
      } else {
        await prefs.saveString('uid', 'other');
      }
      expect(prefs.getString('batchAudioDir'), isEmpty);
      expect(prefs.getString('originalBatchAudioDir'), isEmpty);
      expect(await inbox.exists(), isTrue);
    });
  }
}
