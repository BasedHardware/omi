import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';

const _start = 1720000000;
const _bytes = [1, 0, 0, 0, 5];
String _name([String marker = 'omibatch']) => 'audio_${marker}_opus_fs320_16000_1_fs320_$_start.bin';

/// Native code keeps the owner beside the file; Dart gives the recording to that account alone.
void main() {
  late Directory dir;
  setUp(() async => dir = await custodyDirectory());
  tearDown(() => dir.delete(recursive: true));

  Future<void> stamp(String name, String contents) => File('${dir.path}/$name.owner.json').writeAsString(contents);

  /// Sign-out, then [uid] signs in: nothing is known about this phone yet.
  void signIn(String uid) {
    SharedPreferencesUtil().uid = uid;
    LegacyRecordingOwners.forget();
  }

  Future<List<String>> home(LocalWalSyncImpl ledger) async {
    final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
    await view.refresh();
    final names = [for (final recording in view.recordings) recording.fileName];
    view.dispose();
    return names;
  }

  for (final marker in ['omibatch', 'omibatchlimitless', 'omibatchoverflow']) {
    test('$marker: A is cut off, B signs in first, and A still has the recording afterwards', () async {
      final name = _name(marker);
      final part = await File('${dir.path}/$name.part').writeAsBytes(_bytes);
      await stamp(name, '{"uid":"owner"}');
      final a = await custodyLedger();
      await a.intakeNativeRecordings();
      expect(await a.getAllWals(), isEmpty, reason: 'still a part file');

      signIn('other');
      await part.rename('${dir.path}/$name'); // published by the native writer of B's session
      final b = await custodyLedger();
      await b.intakeNativeRecordings();
      expect(await b.getAllWals(), isEmpty);
      expect(await home(b), isEmpty);
      expect(await ownerUnknownAudioForExport(b), isEmpty);

      signIn('owner');
      final again = await custodyLedger();
      await again.intakeNativeRecordings();
      final wal = (await again.getAllWals()).single;
      expect((wal.filePath, wal.ownerUid), (name, 'owner'));
      expect(await File('${dir.path}/$name').readAsBytes(), _bytes);
      expect(LegacyRecordingOwners.unowned, isEmpty);
    });
  }

  test('A signs out and back in before the recording is published', () async {
    await File('${dir.path}/${_name()}').writeAsBytes(_bytes);
    await stamp(_name(), '{"uid":"owner"}');
    signIn('owner');
    expect(await home(await custodyLedger()), [_name()]);
  });

  test('Use a Different Account keeps a restored account off the erase list until the server answers', () async {
    signIn('owner');
    await SharedPreferencesUtil().saveStringList(deletedAccountUidsKey, ['gone', 'owner']);
    await keepReturnedAccount('owner');
    await clearPreferencesForDifferentAccount();
    signIn('other');
    expect(await readErasableAccountUids(), {'gone'});
  });

  group('a recording that names no owner', () {
    /// A phone whose index names [owners]. Runs the recording census as the app does in the foreground.
    Future<LocalWalSyncImpl> phone({
      List<String> owners = const [],
      String marker = 'omibatch',
      Future<void> Function()? before,
      String corruptJobs = '',
      bool? recoveryOff = false,
    }) async {
      await File('${dir.path}/${_name(marker)}').writeAsBytes(_bytes);
      signIn('owner');
      await before?.call();
      await WalFileManager.init();
      if (owners.isNotEmpty) {
        await File('${dir.path}/wals.json').writeAsString(jsonEncode({
          'wals': [
            for (final uid in owners)
              {
                'file_path': 'audio_phone_opus_fs320_16000_1_fs320_$_start$uid.bin',
                'timer_start': _start + 600,
                'codec': 'opus_fs320',
                'storage': 'disk',
                'status': 'miss',
                'owner_uid': uid,
                'seconds': 1,
                'total_frames': 50,
              }
          ],
        }));
      }
      late final LocalWalSyncImpl ledger;
      ledger = LocalWalSyncImpl(CustodyListener(),
          freeDiskBytes: () async => 4 << 30,
          orphanCensus: () => captureRecordingCensus(
              documents: dir.path,
              memoryBuckets: ledger.recordingInventorySnapshot,
              phoneSeconds: _start + 900,
              corruptLegacyJobs: corruptJobs,
              currentOwner: 'owner'),
          orphanRecoveryOff: recoveryOff == null ? null : () async => recoveryOff,
          orphanReclaimOff: () async => true,
          orphanTelemetry: (_) {},
          orphanForeground: () => true,
          persistWals: (rows) => WalFileManager.saveWals(rows));
      ledger.start();
      await ledger.walReady;
      addTearDown(() async {
        await ledger.stop();
        (await ledger.indexWorkerForTesting)?.close();
      });
      ledger.testLastOrphanRecoveryWake = DateTime.now();
      await ledger.intakeNativeRecordings();
      expect(ledger.nativeWalForFileName(_name(marker)), isNull, reason: 'the records have not been read yet');
      expect(LegacyRecordingOwners.unowned, contains(_name(marker)));
      expect(ledger.orphanRecoveryDueNow, isTrue, reason: 'read them now, not at the next interval');
      await ledger.recoverOrphanAudio();
      await ledger.intakeNativeRecordings();
      return ledger;
    }

    Future<void> goesToOwner(LocalWalSyncImpl ledger, [String marker = 'omibatch']) async =>
        expect(ledger.nativeWalForFileName(_name(marker))?.ownerUid, 'owner');

    /// Hidden everywhere, counted once, and still on the phone.
    Future<void> stays(LocalWalSyncImpl ledger) async {
      expect(ledger.nativeWalForFileName(_name()), isNull);
      expect(await home(ledger), isEmpty);
      expect(
          [for (final file in await ownerUnknownAudioForExport(ledger)) file.info.marker], isNot(contains('omibatch')));
      expect(LegacyRecordingOwners.unowned, {_name()});
      expect(await File('${dir.path}/${_name()}').readAsBytes(), _bytes);
    }

    for (final marker in ['omibatch', 'omibatchlimitless', 'omibatchoverflow']) {
      test('$marker: the first one ever goes to the only account', () async {
        await goesToOwner(await phone(marker: marker), marker);
      });
    }
    test('goes to the only account when all its other recordings are newer', () async {
      await goesToOwner(await phone(owners: ['owner']));
    });
    test('goes to the only account after it signed out and in, whatever it paired', () async {
      await goesToOwner(await phone(before: () async {
        await SharedPreferencesUtil().saveStringList('pairedDeviceIds:owner', ['OLD', 'PENDANT']);
        await SharedPreferencesUtil().saveString('btDevice', '{"id":"PENDANT","name":"Omi","type":"omi","rssi":0}');
        await clearPreferencesForSignOut();
        signIn('owner');
      }));
    });
    test('goes to the only account while recovery is off, read as the app reads it', () async {
      final ledger = await phone(recoveryOff: null);
      await goesToOwner(ledger);
      expect(File('${dir.path}/orphan_audio_recovery_budget.json').existsSync(), isFalse);
      expect(ledger.testWals.where((wal) => wal.recoveredOrphan), isEmpty);
    });
    test('goes to the only account although damaged records were set aside', () async {
      await goesToOwner(await phone(
          corruptJobs: '{',
          before: () async {
            await File('${dir.path}/wals.json.corrupt-1700000000000000').writeAsString('{"wa');
            await Directory('${dir.path}/pendant_ring_custody.quarantine').create();
            await File('${dir.path}/pendant_ring_custody.quarantine/1.json').writeAsString('{');
          }));
    });
    test('goes to the only account although its stamp was cut short', () async {
      await goesToOwner(await phone(before: () => stamp(_name(), '{"uid":')));
    });
    test('Save All finds it without waiting for the census', () async {
      await File('${dir.path}/${_name()}').writeAsBytes(_bytes);
      signIn('owner');
      expect((await ownerUnknownAudioForExport(await custodyLedger())).single.info.timerStart, _start);
    });

    final traces = <String, Future<void> Function()>{
      'was deleted here': () => saveDeletedAccountUids(['other']),
      'is still paired here': () => SharedPreferencesUtil().saveStringList('pairedDeviceIds:other', ['PENDANT']),
      'paired a forgotten device before a sign-out': () async {
        await SharedPreferencesUtil().saveStringList('pairedDeviceIds:other', ['PENDANT']);
        await clearPreferencesForSignOut();
        signIn('owner');
      },
      'paired here before "Use a Different Account"': () async {
        signIn('other');
        await SharedPreferencesUtil().saveStringList('pairedDeviceIds:other', ['PENDANT']);
        await clearPreferencesForDifferentAccount();
        signIn('owner');
      },
      'was deleted here before "Use a Different Account"': () async {
        await saveDeletedAccountUids(['other']);
        await clearPreferencesForDifferentAccount();
        signIn('owner');
      },
      'shares the pendant, by a receipt of the last version': () async {
        await SharedPreferencesUtil().saveStringList('pairedDeviceIds:other', ['PENDANT']);
        await SharedPreferencesUtil().keepPairedDeviceReceipts();
        const key = SharedPreferencesUtil.pairedDeviceReceiptsKey;
        final receipts = SharedPreferencesUtil().getStringList(key);
        await SharedPreferencesUtil().saveStringList(key, [
          for (final r in receipts)
            if (r.contains(':')) r
        ]);
        await SharedPreferencesUtil().remove('pairedDeviceIds:other');
        await SharedPreferencesUtil().saveStringList('pairedDeviceIds:owner', ['PENDANT']);
      },
      'left an unfinished recording here': () async {
        await File('${dir.path}/${_name()}2.part').writeAsBytes(_bytes);
        await stamp('${_name()}2', '{"uid":"other"}');
      },
    };
    for (final MapEntry(key: trace, value: leave) in traces.entries) {
      test('stays when another account $trace', () async => stays(await phone(before: leave)));
    }
    test('stays when another account has a recording here', () async => stays(await phone(owners: ['owner', 'other'])));
    test('stays while a record in use cannot be read', () async {
      await stays(await phone(before: () async {
        await Directory('${dir.path}/pendant_ring_custody').create();
        await File('${dir.path}/pendant_ring_custody/1.json').writeAsString('{');
      }));
    });
    test('the answer is forgotten when the account changes', () async {
      final ledger = await phone();
      expect(LegacyRecordingOwners.soleAccount, 'owner');
      ledger.clearUserData();
      expect(LegacyRecordingOwners.soleAccount, isNull);
      expect(LegacyRecordingOwners.unowned, isEmpty);
    });
  });

  test('Save All exports a Watch copy only to the account its receipt names', () async {
    final session = 'a' * 32;
    final name = 'audio_omibatchwatch${session}s0_pcm16_16000_1_fs160_$_start.bin';
    await File('${dir.path}/$name').writeAsBytes(_bytes);
    final receipt = File('${dir.path}/.watch-receipts/$name');
    final ledger = await custodyLedger();
    expect(await ownerUnknownAudioForExport(ledger), isEmpty, reason: 'no receipt yet, though the only account');
    for (final (uid, exported) in [('other', false), ('owner', true)]) {
      await receipt.create(recursive: true);
      await receipt.writeAsString(jsonEncode({
        'digest': 'b' * 64,
        'metadata': {'version': 1, 'sessionID': session, 'segment': 0, 'startedAt': _start, 'ownerUID': uid},
      }));
      expect((await ownerUnknownAudioForExport(ledger)).length, exported ? 1 : 0, reason: uid);
    }
  });

  test('the owner stamp of a deleted recording is removed a day later, never one in use', () async {
    final names = [
      for (final n in [1, 2, 3, 4]) 'audio_omibatch_opus_fs320_16000_1_fs320_$n.bin'
    ];
    for (final name in names) {
      await stamp(name, '{"uid":"other"}');
    }
    await File('${dir.path}/${names[0]}').writeAsBytes(_bytes);
    await File('${dir.path}/${names[1]}.part').writeAsBytes(_bytes);
    for (final name in names.take(3)) {
      await File('${dir.path}/$name.owner.json').setLastModified(DateTime.now().subtract(const Duration(days: 2)));
    }
    await (await custodyLedger()).intakeNativeRecordings();
    expect([for (final name in names) await File('${dir.path}/$name.owner.json').exists()], [true, true, false, true]);
  });
}
