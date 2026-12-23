// Regression checks for replacement during a consent-bound multipart retry.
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
    expect(offUiIsolateWorkerCompletions, before, reason: 'an accepted upload never needs a hash');
    expect(await sent.digest, sha256.convert(bytes));
    expect(offUiIsolateWorkerCompletions, before + 1);
    final late = sent.digest;
    sent.openRead();
    expect(await late, isNull);
  });

  test('a body too large to retry leaves no proof', () async {
    final handle = await file.open(mode: FileMode.write);
    await handle.truncate(CheckedWalFile.maxBatchBytes + 1);
    await handle.close();
    final sent = SentWalFile(file);
    await sent.openRead().drain<void>();
    expect(await sent.digest, isNull);
  });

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
