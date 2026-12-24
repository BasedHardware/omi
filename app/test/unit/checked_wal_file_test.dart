// Regression checks for replacement during a consent-bound multipart retry.
import 'dart:collection';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/wals/checked_wal_file.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../helpers/home_fixture_env.dart';

/// Sends one chunk no hash can read, then a good one.
class _BrokenChunk implements File {
  _BrokenChunk(this.file, this.size);
  final File file;
  final int size;
  @override
  String get path => file.path;
  @override
  Stream<List<int>> openRead([int? start, int? end]) => Stream.fromIterable([
        _Unreadable(size),
        [1]
      ]);
  @override
  dynamic noSuchMethod(Invocation invocation) => throw UnimplementedError(invocation.memberName.toString());
}

class _Unreadable extends ListBase<int> {
  _Unreadable(this.length);
  @override
  int length;
  @override
  int operator [](int index) => throw StateError('unreadable');
  @override
  void operator []=(int index, int value) => throw UnsupportedError('read only');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late File file;
  setUpAll(() => Env.init(HomeFixtureEnv()));
  setUp(() async {
    final dir = await Directory.systemTemp.createTemp('checked_wal');
    addTearDown(() => dir.delete(recursive: true));
    file = await File('${dir.path}/audio_test.bin').writeAsString('original');
  });

  test('readers cannot change the snapshot and a subsequent stream can outlive the original', () async {
    final bytes = Uint8List.fromList(List.generate(128 * 1024 + 1, (i) => i % 256));
    await file.writeAsBytes(bytes);
    final saved = (await CheckedWalFile.capture([file]))!.single;
    expect(saved.uri, file.uri);
    expect(saved.path, file.path);
    expect(await saved.length(), bytes.length);
    await file.delete();
    (await saved.readAsBytes())[0] = 1;
    (await saved.openRead().first)[0] = 2;
    expect(await saved.openRead().expand((part) => part).toList(), bytes);
    expect(await saved.openRead(65535, 65538).expand((part) => part).toList(), [255, 0, 1]);
  });

  test('each new stream invalidates a previous digest until the full body is consumed', () async {
    final sent = SentWalFile(file);
    expect(await sent.digest, isNull);
    await sent.readAsBytes();
    expect(await sent.digest, sha256.convert(utf8.encode('original')));
    await file.writeAsString('replaced');
    final next = sent.openRead();
    expect(await sent.digest, isNull);
    await next.drain<void>();
    expect(await sent.digest, sha256.convert(utf8.encode('replaced')));
    await sent.openRead(1, 4).drain<void>();
    expect(await sent.digest, isNull);
    await sent.openRead().first;
    expect(await sent.digest, isNull);
  });

  test('a sent body is hashed only when asked, on a worker, and a new request in between leaves no proof', () async {
    final bytes = Uint8List.fromList(List.generate(256 * 1024, (i) => i % 251));
    await file.writeAsBytes(bytes);
    final sent = SentWalFile(file);
    final before = offUiIsolateWorkerCompletions;
    await sent.openRead().drain<void>();
    expect(offUiIsolateWorkerCompletions, before, reason: 'most uploads never need a hash');
    expect(await sent.digest, sha256.convert(bytes));
    expect(offUiIsolateWorkerCompletions, before + 1);
    final late = sent.digest;
    sent.openRead();
    expect(await late, isNull);
  });

  test('a body too large to keep in memory is hashed by a worker as it is sent', () async {
    final handle = await file.open(mode: FileMode.append);
    await handle.truncate(CheckedWalFile.maxBatchBytes + 1);
    await handle.close();
    final sent = SentWalFile(file);
    final before = walStreamDigestsForTesting;
    await sent.openRead().drain<void>();
    expect(walStreamDigestsForTesting, before + 1);
    expect(await sent.digest, await sha256.bind(file.openRead()).first);
    var length = 0;
    await for (final chunk in sent.openRead()) {
      if ((length += chunk.length) > CheckedWalFile.maxBatchBytes) break;
    }
    expect(length, greaterThan(CheckedWalFile.maxBatchBytes));
    expect(await sent.digest, isNull, reason: 'the reader stopped before the end');
    expect(walStreamDigestsForTesting, before + 1);
  });

  test('a file that grows past the memory cap while it is sent keeps the digest of what was sent', () async {
    final handle = await file.open(mode: FileMode.append);
    await handle.truncate(CheckedWalFile.maxBatchBytes - 1);
    await handle.close();
    final sent = SentWalFile(file);
    expect(await sent.length(), lessThan(CheckedWalFile.maxBatchBytes));
    final before = walStreamDigestsForTesting;
    final body = BytesBuilder();
    await for (final chunk in sent.openRead()) {
      if (body.isEmpty) await file.writeAsBytes(List.filled(256 * 1024, 7), mode: FileMode.append, flush: true);
      body.add(chunk);
    }
    expect(body.length, CheckedWalFile.maxBatchBytes - 1 + 256 * 1024);
    expect(walStreamDigestsForTesting, before + 1);
    expect(await sent.digest, sha256.convert(body.takeBytes()));
  });

  test('a worker that cannot hash a large body costs the proof, not the upload', () async {
    final sent = SentWalFile(_BrokenChunk(file, CheckedWalFile.maxBatchBytes + 1));
    expect(await sent.openRead().length, 2);
    expect(await sent.digest, isNull);
  });

  test('one worker run hashes every body of an upload, and a body with no proof stays null', () async {
    final files = <File>[];
    for (var i = 0; i < 3; i++) {
      files.add(await File('${file.path}.$i').writeAsBytes(List.filled(8192, i)));
    }
    final sent = [for (final f in files) SentWalFile(f)];
    await sent[0].openRead().drain<void>();
    await sent[2].openRead().drain<void>();
    final before = offUiIsolateWorkerCompletions;
    expect(
        await sentWalDigests(sent), [sha256.convert(List.filled(8192, 0)), null, sha256.convert(List.filled(8192, 2))]);
    expect(offUiIsolateWorkerCompletions, before + 1);
  });

  for (final retry in [false, true]) {
    test('a whole-file receipt carries the digest of the bytes that were sent${retry ? ' on a retry' : ''}', () async {
      SharedPreferences.setMockInitialValues({'uid': 'first'});
      await SharedPreferencesUtil.init();
      SyncRateLimiter.instance.clear();
      final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
      var attempts = 0;
      final gate = SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => null,
        recordingWaits: waits,
        privacyCheck: (_, __, current) async => current(),
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          await files.single.openRead().drain<void>();
          if (retry && ++attempts == 1) {
            throw const SyncUploadHttpException(409, 'off',
                reasonCode: 'retain_local_audio', accountSyncDisabled: true);
          }
          if (!retry) await file.writeAsString('replaced');
          return UploadFilesResult.queued('bp_wh_1');
        },
      );
      Future<UploadFilesResult> send() => gate.upload([file], conversationId: 'target', recordingSessionId: 'session');
      if (retry) {
        await expectLater(send(), throwsA(isA<SyncUploadHttpException>()));
        waits.confirmAccountSync('first', true);
      }
      expect((await send()).sentDigests, {'audio_test.bin': sha256.convert(utf8.encode('original')).toString()});
    });
  }

  test('missing, empty and oversized batches do not yield a partial snapshot', () async {
    final other = File('${file.path}.other');
    expect(await CheckedWalFile.capture([file, other]), isNull);
    await other.create();
    expect(await CheckedWalFile.capture([file, other]), isNull);
    final handle = await other.open(mode: FileMode.write);
    await handle.truncate(CheckedWalFile.maxBatchBytes);
    await handle.close();
    expect(await CheckedWalFile.capture([file, other]), isNull);
  });

  test('a receipt miss and an auth retry cannot post replacement bytes or accept a receipt for them', () async {
    SharedPreferences.setMockInitialValues({'uid': 'first'});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
    final bodies = <String>[];
    var attempts = 0;
    final gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      recordingWaits: waits,
      privacyCheck: (_, __, current) async => current(),
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        if (++attempts == 1) {
          await files.single.openRead().drain<void>();
          throw const SyncUploadHttpException(409, 'off', reasonCode: 'retain_local_audio', accountSyncDisabled: true);
        }
        final checked = files.single;
        bodies.add(utf8.decode(await checked.readAsBytes()));
        await file.writeAsString('replaced');
        bodies.add(await utf8.decoder.bind(checked.openRead()).join());
        await file.writeAsString('switched');
        bodies.add(await utf8.decoder.bind(checked.openRead()).join());
        return UploadFilesResult.queued('accepted');
      },
    );
    Future<UploadFilesResult> send() => gate.upload([file], conversationId: 'target', recordingSessionId: 'session');
    await expectLater(send(), throwsA(isA<SyncUploadHttpException>()));
    waits.confirmAccountSync('first', true);
    await expectLater(send(), throwsA(isA<SyncRecordingWaitException>()));
    expect(bodies, ['original', 'original', 'original']);
    expect(await file.readAsString(), 'switched');
    expect(gate.blocksFileRecovery(file.path), isTrue);
  });
}
