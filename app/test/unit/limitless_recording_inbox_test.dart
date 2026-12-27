// Pendant files arrive later than capture. Exercise admission and account
// cleanup through the same directory and ledger as a native download.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/native_recording_sign_in.dart';
import 'package:omi/services/wals/native_withheld_counts.dart';

import '../support/custody_test_helpers.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const frames = [1, 0, 0, 0, 11, 1, 0, 0, 0, 22];
  final download = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 60;
  final auth = download - 3600;
  late Directory docs, inbox;

  setUp(() async {
    docs = await custodyDirectory();
    inbox = await configureNativeRecordingDirectory();
  });
  tearDown(() => docs.delete(recursive: true));

  Future<File> write(Object time, {String suffix = ''}) =>
      File('${inbox.path}/audio_omibatchlimitless_opus_fs320_16000_1_fs320_$time.bin$suffix').writeAsBytes(frames);

  LegacyRecordingOwners scan({bool online = true, int skew = 0}) => LegacyRecordingOwners({}, null,
      signIn: NativeRecordingSignIn(
        read: (_) async => online ? (auth: auth, issued: download + 60 + skew, current: () => true) : null,
        creation: (_) async => download,
        containerCreation: (_) async => download - 120,
      ));

  for (final time in [auth - 1, auth + 600, download + 301, 0, 'unknown']) {
    test('leave pendant time $time unassigned across intake and account deletion', () async {
      final ledger = await custodyLedger();
      final file = await write(time);
      final part = await write(time, suffix: '.part');
      for (var i = 0; i < 2; i++) {
        await NativeRecordingIntake(ledger, readLegacyOwners: (_) async => scan()).scan();
        expect(await ledger.getAllWals(), isEmpty);
        expect(NativeWithheldCounts.unlinked.value, 1);
        expect(await docs.list().where((entry) => entry.path.endsWith('.owner.json')).isEmpty, isTrue);
        expect(await File('${file.path}.owner.json').exists(), isFalse);
      }
      await ledger.purgeAccountWals('owner');
      expect(await file.readAsBytes(), frames);
      expect(await part.readAsBytes(), frames);
    });
  }

  test('account cleanup before the first scan preserves a pending download', () async {
    final ledger = await custodyLedger();
    final file = await write(auth - 3600);
    await ledger.purgeAccountWals('owner');
    expect(await file.readAsBytes(), frames);
  });

  test('a later recording waits for a fresh clock and is admitted once on reconnect', () async {
    final ledger = await custodyLedger();
    final file = await write(auth + 601);
    for (final attempt in [scan(online: false), scan(skew: -3600)]) {
      await NativeRecordingIntake(ledger, readLegacyOwners: (_) async => attempt).scan();
      expect(await file.readAsBytes(), frames);
      expect(await ledger.getAllWals(), isEmpty);
      expect(await docs.list().where((entry) => entry.path.endsWith('.owner.json')).isEmpty, isTrue);
    }
    await NativeRecordingIntake(ledger, readLegacyOwners: (_) async => scan()).scan();
    await ledger.intakeNativeRecordings();
    final row = (await ledger.getAllWals()).single;
    expect(NativeWithheldCounts.unlinked.value, 0);
    expect(row.ownerUid, 'owner');
    expect(row.totalFrames, 2);
    expect(await file.exists(), isFalse);
    final saved = File('${docs.path}/${row.filePath}');
    expect(await saved.readAsBytes(), frames);
    expect(jsonDecode(await File('${saved.path}.owner.json').readAsString())['uid'], 'owner');
  });
}
