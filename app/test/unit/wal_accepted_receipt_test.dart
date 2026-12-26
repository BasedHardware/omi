import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../spine/c7_registry_test.dart' show RecordingAdapter;

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.omi.me/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final bytes = List.generate(65536, (i) => i % 256);
  final requests = <String>[], digests = <String>[];
  final multipartSizes = <int>[];
  late List<int> probeReplies;
  var pacedProbe = false;
  late File file, attempts;
  late RecordingAdapter analytics;
  late Future<void> Function() beforeProbeReply;

  setUpAll(() => Env.init(_Env()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    addTearDown(AnalyticsManager.resetForTesting);
    PlatformManager.initializeForLocalHarness();
    final previous = HttpOverrides.current;
    HttpOverrides.global = null;
    addTearDown(() => HttpOverrides.global = previous);
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    addTearDown(() => server.close(force: true));
    final dir = await Directory.systemTemp.createTemp('wal-receipt');
    addTearDown(() => dir.delete(recursive: true));
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    attempts = File('${dir.path}/wal_upload_attempts_v1.json');
    reloadWalUploadAttemptsForTesting();
    file = File('${dir.path}/audio_fixture_1790000000.bin');
    await file.writeAsBytes(bytes);
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    addTearDown(Env.clearApiBaseUrlOverrideForTesting);
    requests.clear();
    digests.clear();
    multipartSizes.clear();
    probeReplies = [];
    pacedProbe = false;
    beforeProbeReply = () async {};
    server.listen((request) async {
      final body = await request.fold<List<int>>([], (bytes, chunk) => bytes..addAll(chunk));
      requests.add(request.method);
      final response = request.response;
      if (request.method == 'POST') {
        multipartSizes.add(body.length);
        if (multipartSizes.length == 1) {
          (await response.detachSocket(writeHeaders: false)).destroy();
          return;
        }
        response.statusCode = 202;
      } else {
        final claim = jsonDecode(utf8.decode(body))['files'].single;
        digests.add(claim['sha256'] as String);
        await beforeProbeReply();
        final code = probeReplies.removeAt(0);
        if (code == 0) {
          (await response.detachSocket(writeHeaders: false)).destroy();
          return;
        }
        response.statusCode = code;
        if (code == 429 || pacedProbe) response.headers.set('Retry-After', '71');
        if (pacedProbe) response.headers.set('x-omi-rate-limit-reason', 'backfill_capacity');
        if (code == 202 || code == 200) response.headers.set('X-Omi-Wal-Receipt', 'found');
        if (code == 200) response.write('[]'); // Malformed receipt envelope.
      }
      if (response.statusCode == 202) {
        response.write(jsonEncode({
          'job_id': 'bp_original',
          'status': 'completed',
          'total_files': 1,
          'total_segments': 1,
          'poll_after_ms': 0
        }));
      }
      await response.close();
    });
    await expectLater(uploadLocalFilesV2([file]), throwsA(anything));
    expect(requests, ['POST']);
    expect(multipartSizes.single, greaterThan(bytes.length));
  });

  Future<List<(Object?, Object?)>> outcomes() async {
    await AnalyticsManager.flushPending(force: true);
    return [
      for (final (name, props) in analytics.events)
        if (name == 'WAL Receipt Recovery') (props['outcome'], props['bytes_avoided'])
    ];
  }

  test('temporary lookup failure recovers the admitted job without another multipart', () async {
    probeReplies = [503, 202];
    expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
    expect(requests, ['POST', 'PUT', 'PUT']);
    expect(digests, List.filled(2, sha256.convert(bytes).toString()));
    expect(await file.readAsBytes(), bytes);
    expect(await outcomes(), [('exact_retry', 0), ('lookup', 0), ('error', 0), ('lookup', 0), ('hit', bytes.length)]);
  });

  for (final code in [204, 404, 405, 400, 422, 200, 503]) {
    test('lookup HTTP $code gives the retained file back to admission', () async {
      probeReplies = [code, if (code == 503) code];
      expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
      expect(requests, ['POST', 'PUT', if (code == 503) 'PUT', 'POST']);
      expect(multipartSizes.last, greaterThan(bytes.length));
      expect((await outcomes()).last, ('fallback', 0));
    });
  }

  test('a broken lookup connection waits one pass then permits an ordinary upload', () async {
    probeReplies = [0, 0];
    await expectLater(uploadLocalFilesV2([file]), throwsA(isA<SocketException>()));
    expect(requests, ['POST', 'PUT']);
    expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
    expect(requests, ['POST', 'PUT', 'PUT', 'POST']);
  });

  test('reconnect after an interrupted lookup recovers the original receipt', () async {
    probeReplies = [0, 202];
    await expectLater(uploadLocalFilesV2([file]), throwsA(isA<SocketException>()));
    expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
    expect(requests, ['POST', 'PUT', 'PUT']);
  });

  List<String> stored() => [...jsonDecode(attempts.readAsStringSync()) as List];

  test('attempts live in their own file, never in preferences, and survive a restart', () async {
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.containsKey('recentWalUploadAttemptsV1'), isFalse);
    expect(stored(), hasLength(1), reason: 'on disk before the multipart that just failed was sent');
    reloadWalUploadAttemptsForTesting();
    probeReplies = [202];
    expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
    expect(requests, ['POST', 'PUT']);
  });

  test('an unchanged attempt is not written again', () async {
    final written = attempts.lastModifiedSync();
    attempts.setLastModifiedSync(written.subtract(const Duration(hours: 1)));
    final before = attempts.lastModifiedSync();
    probeReplies = [204];
    await uploadLocalFilesV2([file]);
    expect(requests, ['POST', 'PUT', 'POST'], reason: 'remembered twice');
    expect(attempts.lastModifiedSync(), before);
  });

  test('the name-only V1 preference still recovers a receipt after an app update, and moves once', () async {
    const key = 'recentWalUploadAttemptsV1';
    final originalKey = stored().single.split(':').first;
    await attempts.delete();
    final prefs = await SharedPreferences.getInstance();
    await prefs.setStringList(key, [originalKey]);
    reloadWalUploadAttemptsForTesting();
    probeReplies = [202];
    expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
    expect(requests, ['POST', 'PUT']);
    expect(stored(), [originalKey]);
    expect(prefs.containsKey(key), isFalse);
  });

  test('an unreadable file or directory never stops an upload', () async {
    await attempts.writeAsString('{not json');
    reloadWalUploadAttemptsForTesting();
    expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
    expect(stored(), hasLength(1), reason: 'replaced by the next attempt');

    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => null);
    reloadWalUploadAttemptsForTesting();
    expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
  });

  test('a paced lookup 503 preserves the cooldown without resending audio', () async {
    probeReplies = [503];
    pacedProbe = true;
    await expectLater(uploadLocalFilesV2([file]),
        throwsA(isA<SyncRateLimitedException>().having((e) => e.retryAfterSeconds, 'retry after', 71)));
    expect(requests, ['POST', 'PUT']);
  });

  for (final code in [401, 403, 409, 429]) {
    test('lookup HTTP $code retains the file and prevents fallback', () async {
      probeReplies = [code];
      final error = code == 429
          ? isA<SyncRateLimitedException>().having((e) => e.retryAfterSeconds, 'retry after', 71)
          : isA<SyncUploadHttpException>().having((e) => e.statusCode, 'status', code);
      await expectLater(uploadLocalFilesV2([file]), throwsA(error));
      expect(requests, ['POST', 'PUT']);
      expect(await file.readAsBytes(), bytes);
    });
  }

  test('switching account during lookup prevents receipt reuse and fallback', () async {
    beforeProbeReply = () async => SharedPreferencesUtil().uid = 'other';
    probeReplies = [202];
    await expectLater(uploadLocalFilesV2([file]), throwsA(isA<SyncUploadHttpException>()));
    expect(requests, ['POST', 'PUT']);
    expect(await file.readAsBytes(), bytes);
  });

  test('regrouped bundle reports overlap and goes directly to admission', () async {
    final next = File('${file.parent.path}/audio_fixture_1790000060.bin');
    await next.writeAsBytes(bytes);
    await uploadLocalFilesV2([file, next]);
    expect(requests, ['POST', 'POST']);
    expect(await outcomes(), [('overlap_only', 0)]);
  });
}
