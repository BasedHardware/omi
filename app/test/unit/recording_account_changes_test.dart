import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';

const _start = 1720000000;
String _n(int s) => 'audio_omibatch_opus_fs320_16000_1_fs320_$s.bin';

void main() {
  late Directory dir;
  setUp(() async {
    dir = await custodyDirectory();
    LegacyRecordingOwners.forget();
    await WalFileManager.init();
    await SharedPreferencesUtil().saveStringList('pairedDeviceIds:owner', ['PENDANT']);
    await SharedPreferencesUtil().saveString('btDevice', '{"id":"PENDANT","name":"Omi","type":"omi","rssi":0}');
  });
  tearDown(() => dir.delete(recursive: true));

  Future<void> record(int s, {String? stamp}) async {
    await File('${dir.path}/${_n(s)}').writeAsBytes([1, 0, 0, 0, 5]);
    if (stamp != null) await File('${dir.path}/${_n(s)}.owner.json').writeAsString('{"uid":"$stamp"}');
  }

  /// The recovery switch is read as the app reads it: off, no server rule.
  Future<LocalWalSyncImpl> ledgerFor({Future<void> Function()? duringCensus}) async {
    late final LocalWalSyncImpl ledger;
    ledger = LocalWalSyncImpl(CustodyListener(),
        freeDiskBytes: () async => 4 << 30,
        orphanCensus: () async {
          final census = await captureRecordingCensus(
              documents: dir.path,
              memoryBuckets: ledger.recordingInventorySnapshot,
              phoneSeconds: _start + 900,
              currentOwner: SharedPreferencesUtil().uid);
          await duringCensus?.call();
          return census;
        },
        orphanTelemetry: (_) {},
        orphanForeground: () => true,
        persistWals: (rows) => WalFileManager.saveWals(rows));
    ledger.start();
    await ledger.walReady;
    addTearDown(() async {
      await ledger.stop();
      (await ledger.indexWorkerForTesting)?.close();
    });
    return ledger;
  }

  Future<void> pass(LocalWalSyncImpl l) async {
    await l.intakeNativeRecordings();
    await l.recoverOrphanAudio();
    await l.intakeNativeRecordings();
  }

  test('after session expiry the returning owner gets the recording made while signed out', () async {
    SharedPreferencesUtil().clearUserDisplayCache();
    expect(SharedPreferencesUtil().uid, '');
    await record(_start);
    SharedPreferencesUtil().uid = 'owner';
    LegacyRecordingOwners.forget();
    final l = await ledgerFor();
    await pass(l);
    expect(l.nativeWalForFileName(_n(_start))?.ownerUid, 'owner');
  });

  test('a recording made while signed out stays off the next account and out of Save All', () async {
    SharedPreferencesUtil().clearUserDisplayCache();
    await record(_start);
    SharedPreferencesUtil().uid = 'other';
    LegacyRecordingOwners.forget();
    final b = await ledgerFor();
    await pass(b);
    expect(b.nativeWalForFileName(_n(_start)), isNull);
    expect(await ownerUnknownAudioForExport(b), isEmpty);
    expect(await File('${dir.path}/${_n(_start)}').exists(), isTrue);
  });

  test('an account change during the census discards its answer', () async {
    await record(_start);
    late LocalWalSyncImpl l;
    l = await ledgerFor(duringCensus: () async {
      l.clearUserData(ownerUid: 'owner');
      SharedPreferencesUtil().uid = 'other';
    });
    await pass(l);
    expect(LegacyRecordingOwners.soleAccount, isNull);
    expect(l.nativeWalForFileName(_n(_start)), isNull);
  });

  test('a previous account’s census cannot grant access before cleanup', () async {
    LegacyRecordingOwners.soleAccount = 'owner';
    await record(_start);
    SharedPreferencesUtil().uid = 'other';
    final b = await ledgerFor();
    await b.intakeNativeRecordings();
    expect(b.nativeWalForFileName(_n(_start)), isNull);
  });

  test('a new recording after sign-out leaves the previous owner’s recording alone', () async {
    await record(_start, stamp: 'owner');
    await clearPreferencesForSignOut();
    SharedPreferencesUtil().uid = 'other';
    LegacyRecordingOwners.forget();
    await record(_start + 60, stamp: 'other');
    final b = await ledgerFor();
    await pass(b);
    expect([for (final w in await b.getAllWals()) w.filePath], [_n(_start + 60)]);
    expect([for (final f in await ownerUnknownAudioForExport(b)) f.path], isEmpty);
  });

  test('each account sees its own draft after switching back', () async {
    final prefs = SharedPreferencesUtil()..chatMessageDraft = 'secret of A';
    prefs.uid = 'other';
    expect(prefs.chatMessageDraft, '');
    prefs.chatMessageDraft = 'words of B';
    prefs.uid = 'owner';
    expect(prefs.chatMessageDraft, 'secret of A');
  });

  test('an unscoped draft stays hidden after another account paired here', () async {
    final prefs = SharedPreferencesUtil();
    await prefs.saveString('chatMessageDraft', 'older words');
    await clearPreferencesForDifferentAccount();
    await prefs.saveString('chatMessageDraft', 'older words');
    prefs.uid = 'other';
    expect(prefs.chatMessageDraft, '');
  });
}
