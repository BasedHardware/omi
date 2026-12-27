import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/native_recording_sign_in.dart';

import '../support/custody_test_helpers.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const frames = [1, 0, 0, 0, 11, 2, 0, 0, 0, 22, 33];
  const torn = [...frames, 3, 0, 0, 0, 44];
  final start = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 65;
  late Directory root, documents;
  late int? auth;
  late int birth;
  late LegacyRecordingOwners owners;
  const paths = MethodChannel('plugins.flutter.io/path_provider');
  final messenger = TestDefaultBinaryMessengerBinding.instance;

  String name(String marker) =>
      'audio_${marker}_opus_fs320_16000_1_fs320_${marker == 'omibatchlimitless' ? start - 86400 : start}.bin';
  File audio(String marker) => File('${documents.path}/${name(marker)}');

  LegacyRecordingOwners scan() => LegacyRecordingOwners({}, null,
      signIn: NativeRecordingSignIn(
        ios: true,
        read: (_) async => auth == null ? null : (auth: auth!, issued: start + 65, current: () => true),
        creation: (_) async => birth,
        containerCreation: (_) async => start - 7200,
      ));

  setUp(() async {
    root = await custodyDirectory();
    final app = '${root.path}/Containers/Data/Application';
    documents = await Directory('$app/DA3D19D0-3131-4911-BFC4-199513219533/Documents').create(recursive: true);
    messenger.defaultBinaryMessenger.setMockMethodCallHandler(paths, (_) async => documents.path);
    await SharedPreferencesUtil().saveString('batchAudioDir', '$app/CCD581AC-3831-401D-A372-112233445566/Documents');
    await configureNativeRecordingDirectory();
    auth = start - 3600;
    birth = start;
    owners = scan();
  });

  tearDown(() async {
    messenger.defaultBinaryMessenger.setMockMethodCallHandler(paths, null);
    await root.delete(recursive: true);
  });

  for (final marker in ['omibatch', 'omibatchoverflow', 'omibatchlimitless']) {
    test('$marker upgrade recovers complete frames and admits one file only after sign-in proof', () async {
      final file = audio(marker);
      final part = await File('${file.path}.part').writeAsBytes(torn);
      final receipt = File('${file.path}.owner.json');
      final ledger = await custodyLedger();
      Future<void> intake() => marker == 'omibatchoverflow'
          ? intakeOnDeviceOverflow(ledger, force: true, readLegacyOwners: (_) async => owners)
          : NativeRecordingIntake(ledger, readLegacyOwners: (_) async => owners).scan();
      for (final login in [null, start + 1, start - 600]) {
        auth = login;
        owners = scan();
        await intake();
        expect(await part.readAsBytes(), torn);
        expect(await receipt.exists(), isFalse);
        expect(await file.exists(), isFalse);
        expect(await ledger.getAllWals(), isEmpty);
      }
      auth = start - 601;
      owners = scan();
      await intake();
      await ledger.intakeNativeRecordings();
      expect(await part.exists(), isFalse);
      expect(await file.readAsBytes(), frames);
      expect(jsonDecode(await receipt.readAsString()), {'uid': 'owner'});
      final wal = (await ledger.getAllWals()).single;
      expect(wal.ownerUid, 'owner');
      expect(wal.totalFrames, 2);
      expect(wal.filePath, name(marker));
    });

    test('$marker leaves a same-name final, a held part and a torn first frame untouched', () async {
      final file = await audio(marker).writeAsBytes([99]);
      final part = await File('${file.path}.part').writeAsBytes(torn);
      Future<File?> recover() => recoverLegacyBatchPart(part, owners, 'owner');
      expect(await recover(), isNull);
      expect(await publishNativeFile(part, file), isFalse);
      expect(await file.readAsBytes(), [99]);
      await file.delete();
      for (final suffix in ['.hold', '.part.hold', '.owner.json', '.part.owner.json']) {
        final marker = await File('${file.path}$suffix').writeAsString('{"uid":"other"}');
        expect(await recover(), isNull);
        await marker.delete();
      }
      expect(await part.readAsBytes(), torn);
      await part.writeAsBytes([3, 0, 0, 0, 99]);
      expect(await recover(), isNull);
      expect(await part.readAsBytes(), [3, 0, 0, 0, 99]);
      expect(await file.exists(), isFalse);
    });
  }

  test('Limitless uses the download birth, never the earlier pendant time, even for a sealed file', () async {
    const marker = 'omibatchlimitless';
    final file = await audio(marker).writeAsBytes(frames);
    final ledger = await custodyLedger();
    Future<void> intake() => NativeRecordingIntake(ledger, readLegacyOwners: (_) async => scan()).scan();
    birth = auth! + 600;
    await intake();
    expect(await ledger.getAllWals(), isEmpty);
    expect(await File('${file.path}.owner.json').exists(), isFalse);
    birth = start;
    await intake();
    final row = (await ledger.getAllWals()).single;
    expect(row.timerStart, start - 86400);
    expect(row.ownerUid, 'owner');
    expect(await file.readAsBytes(), frames);
  });

  test('unchanged Android Documents recovers intact normal and overflow parts before admission', () async {
    await SharedPreferencesUtil().saveString(originalBatchDirectoryKey, documents.path);
    final android = LegacyRecordingOwners({}, null,
        signIn: NativeRecordingSignIn(
          ios: false,
          read: (_) async => (auth: auth!, issued: start + 65, current: () => true),
          creation: (_) async => birth,
          containerCreation: (_) async => start - 7200,
        ));
    final ledger = await custodyLedger();
    for (final marker in ['omibatch', 'omibatchoverflow']) {
      await File('${audio(marker).path}.part').writeAsBytes(frames);
    }
    await intakeOnDeviceOverflow(ledger, force: true, readLegacyOwners: (_) async => android);
    await NativeRecordingIntake(ledger, readLegacyOwners: (_) async => android).scan();
    expect((await ledger.getAllWals()).map((row) => row.filePath),
        unorderedEquals([name('omibatch'), name('omibatchoverflow')]));
    for (final marker in ['omibatch', 'omibatchoverflow']) {
      expect(await audio(marker).readAsBytes(), frames);
    }
  }, skip: !Platform.isLinux && !Platform.isAndroid);

  test('a hold placed during verification preserves every byte, including the unfinished tail', () async {
    final file = audio('omibatch');
    final part = await File('${file.path}.part').writeAsBytes(torn);
    final paused = LegacyRecordingOwners({}, null,
        signIn: NativeRecordingSignIn(
          ios: true,
          read: (_) async {
            await File('${file.path}.hold').create();
            return (auth: auth!, issued: start + 65, current: () => true);
          },
          creation: (_) async => birth,
          containerCreation: (_) async => start - 7200,
        ));
    expect(await recoverLegacyBatchPart(part, paused, 'owner'), isNull);
    expect(await part.readAsBytes(), torn);
    expect(await file.exists(), isFalse);
  });

  test('an Android writer with an open descriptor keeps the part even across an idle gap', () async {
    final file = audio('omibatch');
    final part = await File('${file.path}.part').writeAsBytes(torn);
    final handle = await part.open(mode: FileMode.append);
    try {
      expect(await recoverLegacyBatchPart(part, owners, 'owner'), isNull);
      expect(await part.readAsBytes(), torn);
    } finally {
      await handle.close();
    }
    expect((await recoverLegacyBatchPart(part, owners, 'owner'))?.path, file.path);
  }, skip: !Platform.isLinux && !Platform.isAndroid);
}
