import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/android_recording_publication.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/native_recording_sign_in.dart';

import '../support/custody_test_helpers.dart';

class _RefuseStamp implements File {
  _RefuseStamp(this.path);

  @override
  final String path;
  bool attempted = false;

  @override
  Future<File> create({bool recursive = false, bool exclusive = false}) async {
    attempted = true;
    throw const FileSystemException('disk full');
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  late Directory dir;
  late File audio, receipt, hold;
  const name = 'audio_omibatchoverflow_opus_16000_1_fs320_1760000000.bin';
  const owner = 'owner';

  setUp(() async {
    dir = await custodyDirectory();
    audio = File('${dir.path}/$name');
    receipt = File('${audio.path}.owner.json');
    hold = File('${audio.path}.hold');
  });
  tearDown(() => dir.delete(recursive: true));

  for (final batch in [true, false]) {
    final kind = batch ? 'part' : 'receipt';
    late File source, target;
    final bytes = batch ? List<int>.generate(130001, (i) => i % 251) : utf8.encode('{"uid":"owner"}');
    group(kind, () {
      setUp(() async {
        target = batch ? audio : receipt;
        source = await File('${target.path}.${batch ? 'part' : 'tmp'}').writeAsBytes(bytes, flush: true);
      });

      for (final (label, error) in [('no symbol', null), ('ENOSYS', 38), ('EINVAL', 22)]) {
        test('$label creates a verified copy before removing the source', () async {
          expect(await publishAndroidRecording(source, target, verifiedOwner: owner, rename: (_, __) => error), isTrue);
          expect(await source.exists(), isFalse);
          expect(await target.readAsBytes(), bytes);
          expect(await hold.exists(), isFalse);
          expect(jsonDecode(await receipt.readAsString()), {'uid': owner});
          if (batch) {
            // A copied file has a different birth. Only the retained proof may admit it.
            final owners = await LegacyRecordingOwners.read(dir);
            expect(await owners.resolve(audio, name, 'other', timerStart: 1), isNull);
            expect(await owners.resolve(audio, name, owner, timerStart: 1), owner);
          }
        });
      }

      for (final error in [17, 13, 5]) {
        test('errno $error never starts a copy', () async {
          expect(
              await publishAndroidRecording(source, target,
                  verifiedOwner: owner,
                  rename: (_, __) => error,
                  transfer: (_, __) async => fail('unexpected transfer')),
              isFalse);
          expect(await source.readAsBytes(), bytes);
          expect(await target.exists(), isFalse);
          expect(await hold.exists(), isFalse);
        });
      }

      test('exclusive create refuses an existing target even on the fallback path', () async {
        await target.writeAsBytes([90]);
        expect(await publishAndroidRecording(source, target, verifiedOwner: owner, rename: (_, __) => null), isFalse);
        expect(await source.readAsBytes(), bytes);
        expect(await target.readAsBytes(), [90]);
        expect(await hold.exists(), isFalse);
      });

      test('an unrelated hold is never cleared by a copy', () async {
        await hold.writeAsBytes([91]);
        expect(await publishAndroidRecording(source, target, verifiedOwner: owner, rename: (_, __) => 38), isFalse);
        expect(await hold.readAsBytes(), [91]);
        expect(await source.readAsBytes(), bytes);
        expect(await target.exists(), isFalse);
      });

      for (final failWrite in [false, true]) {
        test(failWrite ? 'failed write preserves source' : 'same size, different checksum preserves source', () async {
          final result = await publishAndroidRecording(source, target,
              verifiedOwner: owner,
              rename: (_, __) => 22,
              transfer: (from, to) async {
                expect(await hold.exists(), isTrue);
                expect(await from.readAsBytes(), bytes);
                expect(await to.length(), 0);
                await to.writeAsBytes([...bytes]..[0] ^= 1, flush: true);
                if (failWrite) throw const FileSystemException('test write refused');
              });
          expect(result, isFalse);
          expect(await source.readAsBytes(), bytes);
          expect(await target.exists(), isFalse);
          expect(await receipt.exists(), isFalse);
          expect(await hold.exists(), isFalse);
        });
      }

      test('real libc refuses an occupied name, then publishes into a free one', () async {
        await target.writeAsBytes([77]);
        expect(await publishAndroidRecording(source, target, verifiedOwner: owner), isFalse);
        expect(await source.readAsBytes(), bytes);
        expect(await target.readAsBytes(), [77]);
        await target.delete();
        expect(await publishAndroidRecording(source, target, verifiedOwner: owner), isTrue);
        expect(await source.exists(), isFalse);
        expect(await target.readAsBytes(), bytes);
      }, skip: !Platform.isLinux && !Platform.isAndroid);
    });
  }

  test('the original owner is durable before attempting a rename that changes ctime', () async {
    final part = await File('${audio.path}.part').writeAsBytes([11]);
    var invoked = false;
    expect(
        await publishAndroidRecording(part, audio, verifiedOwner: owner, rename: (from, to) {
          invoked = true;
          // omi-perf-allow: sync-file-io -- inspect the exact pre-syscall boundary in a synthetic test.
          expect(hold.existsSync(), isTrue);
          expect(jsonDecode(receipt.readAsStringSync()), {'uid': owner});
          return 22;
        }),
        isTrue);
    expect(invoked, isTrue);
    expect(await audio.readAsBytes(), [11]);
    expect(await hold.exists(), isFalse);
  });

  for (final changed in ['shorter copy', 'same-size rewrite of original']) {
    test('a $changed never removes the source', () async {
      final part = await File('${audio.path}.part').writeAsBytes([11, 22]);
      final result = await publishAndroidRecording(part, audio,
          verifiedOwner: owner,
          rename: (_, __) => null,
          transfer: (source, target) async {
            if (changed == 'shorter copy') {
              await target.writeAsBytes([11], flush: true);
            } else {
              await target.writeAsBytes([11, 22], flush: true);
              await source.writeAsBytes([33, 44], flush: true);
            }
          });
      expect(result, isFalse);
      expect(await part.readAsBytes(), changed == 'shorter copy' ? [11, 22] : [33, 44]);
      expect(await audio.exists(), isFalse);
      expect(await receipt.exists(), isFalse);
      expect(await hold.exists(), isFalse);
    });
  }

  for (final (fileBirth, folderBirth) in [(null, null), (1760000000, null), (null, 1759999000)]) {
    test('Android holds loose audio with file birth $fileBirth and folder birth $folderBirth', () async {
      await configureNativeRecordingDirectory();
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final owners = LegacyRecordingOwners({}, null,
          signIn: NativeRecordingSignIn(
            ios: false,
            read: (_) async => (auth: 1759998000, issued: now, current: () => true),
            creation: (_) async => fileBirth,
            containerCreation: (_) async => folderBirth,
          ));
      for (final marker in ['omibatch', 'omibatchoverflow', 'omibatchlimitless']) {
        final key = name.replaceFirst('omibatchoverflow', marker);
        final original = await File('${dir.path}/$key').writeAsBytes([1, 0, 0, 0, 11]);
        expect(await owners.resolve(original, key, owner, timerStart: 1760000000), isNull);
        final part = await original.rename('${original.path}.part');
        expect(await recoverLegacyBatchPart(part, owners, owner), isNull);
        expect(await part.readAsBytes(), [1, 0, 0, 0, 11]);
        expect(await original.exists(), isFalse);
        expect(await File('${original.path}.owner.json').exists(), isFalse);
      }
    });
  }

  test('a torn part keeps its original times and bytes through a refused publish and retry', () async {
    await configureNativeRecordingDirectory();
    const start = 1760000000;
    const good = [1, 0, 0, 0, 11, 2, 0, 0, 0, 22, 33];
    const bytes = [...good, 3, 0, 0, 0, 44];
    final part = await File('${audio.path}.part').writeAsBytes(bytes, flush: true);
    await part.setLastModified(DateTime.fromMillisecondsSinceEpoch((start + 1) * 1000));
    final before = await part.stat();
    final denied = _RefuseStamp(receipt.path);
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Future<File?> recover() => recoverLegacyBatchPart(
        part,
        LegacyRecordingOwners({}, null,
            signIn: NativeRecordingSignIn(
              ios: false,
              read: (_) async => (auth: start - 3600, issued: now, current: () => true),
              creation: (_) async => start,
              containerCreation: (_) async => start - 7200,
            )),
        owner);

    final first = await IOOverrides.runZoned(recover,
        fseGetType: (path, followLinks) => Zone.root.run(() => FileSystemEntity.type(path, followLinks: followLinks)),
        createFile: (path) => path == receipt.path ? denied : Zone.root.run(() => File(path)));
    expect(denied.attempted, isTrue);
    expect(first, isNull);
    expect(await part.readAsBytes(), bytes);
    final after = await part.stat();
    expect(after.modified, before.modified);
    expect(after.changed, before.changed);
    for (final file in [hold, audio, receipt]) {
      expect(await file.exists(), isFalse);
    }
    expect((await recover())?.path, audio.path);
    expect(await part.exists(), isFalse);
    expect(await audio.readAsBytes(), good);
    expect(jsonDecode(await receipt.readAsString()), {'uid': owner});
  }, skip: !Platform.isLinux && !Platform.isAndroid);

  test('a failed prefix copy keeps the entire source for a fresh scan', () async {
    const bytes = [1, 0, 0, 0, 11, 2, 0, 0, 0, 22];
    final part = await File('${audio.path}.part').writeAsBytes(bytes, flush: true);
    final before = await part.stat();
    var copied = false;
    final published = await publishAndroidRecording(part, audio,
        verifiedOwner: owner,
        torn: (bytes: 5, stat: before),
        rename: (_, __) => fail('cannot rename an incomplete file'),
        transfer: (source, target) async {
          expect(await hold.exists(), isTrue);
          expect(jsonDecode(await receipt.readAsString()), {'uid': owner});
          await target.writeAsBytes([1, 0, 0, 0, 99], flush: true);
          copied = true;
        });
    expect(copied, isTrue);
    expect(published, isFalse);
    expect(await part.readAsBytes(), bytes);
    final after = await part.stat();
    expect(after.changed, before.changed);
    expect(after.modified, before.modified);
    for (final file in [hold, audio, receipt]) {
      expect(await file.exists(), isFalse);
    }
  });

  test('a competing receipt prevents committing a copied recording', () async {
    final part = await File('${audio.path}.part').writeAsBytes([11]);
    await receipt.writeAsString('{"uid":"other"}');
    expect(await publishAndroidRecording(part, audio, verifiedOwner: owner, rename: (_, __) => null), isFalse);
    expect(await part.readAsBytes(), [11]);
    expect(await audio.exists(), isFalse);
    expect(jsonDecode(await receipt.readAsString()), {'uid': 'other'});
    expect(await hold.exists(), isFalse);
  });

  test('competing receipt writers cannot overwrite one another', () async {
    final a = await File('${receipt.path}.a.tmp').writeAsBytes([11]);
    final b = await File('${receipt.path}.b.tmp').writeAsBytes([22]);
    final results = await Future.wait([
      for (final file in [a, b]) publishAndroidRecording(file, receipt, rename: (_, __) => null)
    ]);
    expect(results, unorderedEquals([false, true]));
    expect(await receipt.readAsBytes(), [results.first ? 11 : 22]);
    expect(await (results.first ? b : a).readAsBytes(), [results.first ? 22 : 11]);
    expect(await hold.exists(), isFalse);
  });
}
