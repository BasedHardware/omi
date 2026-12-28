// Exercise a real multipart retry when custody evidence goes stale between servers.
// The peer records the framed file each route receives.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.omi.me/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() => Env.init(_Env()));
  for (final code in [404, 409, 503]) {
    test('ordinary admission receives the intact WAL after receipt HTTP $code', () async {
      SharedPreferences.setMockInitialValues({'uid': 'owner'});
      await SharedPreferencesUtil.init();
      PlatformManager.initializeForLocalHarness();
      ReliabilityExperiments.overrideForTesting({'shared_capture_receipts'});
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
      final previous = HttpOverrides.current;
      HttpOverrides.global = null;
      addTearDown(() => HttpOverrides.global = previous);
      final dir = await Directory.systemTemp.createTemp('shared-receipt');
      addTearDown(() => dir.delete(recursive: true));
      const name = 'audio_omi_opus_16000_1_fs160_1790000000.bin';
      final original = [4, 0, 0, 0, ...ascii.encode('AAAA'), 4, 0, 0, 0, ...ascii.encode('BBBB')];
      final file = await File('${dir.path}/$name').writeAsBytes(original);
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
      addTearDown(Env.clearApiBaseUrlOverrideForTesting);
      final paths = <String>[];
      final uploads = <Uri>[];
      final parts = <String>[];
      final payloads = <List<int>>[];
      server.listen((request) async {
        paths.add(request.uri.path);
        final body = await request.fold<List<int>>([], (a, b) => a..addAll(b));
        if (request.uri.path == '/v2/capture-receipts') {
          request.response.statusCode = code == 503 ? 503 : 200;
          request.response.write('{"version":1,"ranges":[[0,1]]}');
        } else {
          uploads.add(request.uri);
          // Transport generates a fresh delimiter on every POST.
          final boundary = request.headers.contentType!.parameters['boundary']!;
          payloads.add(latin1.encode(latin1.decode(body).replaceAll(boundary, '<boundary>')));
        }
        if (request.uri.path.endsWith('/upload')) {
          parts.add(latin1.decode(body));
          request.response.statusCode = code;
          if (code == 409) request.response.headers.set('X-Omi-Shared-Receipt', 'miss');
        } else if (request.uri.path.endsWith('/sync-local-files')) {
          parts.add(latin1.decode(body));
          request.response.statusCode = 202;
          request.response.write(
              '{"job_id":"bp_original","total_files":1,"total_segments":0,"poll_after_ms":2000,"status":"queued"}');
        }
        await request.response.close();
      });
      final evidence = jsonEncode({
        'version': 1,
        'files': [
          {
            'name': name,
            'capture_root': 'a510fb4e-c653-4be0-87b6-a70aca0bd699',
            'clock_epoch': 0,
            'source_frame_start': 0,
            'frame_count': 2
          }
        ]
      });
      final session = code == 409 ? 'session-2' : 'session-1';
      final saved = Wal.fromJson({
        'timer_start': 1790000000,
        'codec': 'BleAudioCodec.opus',
        'recording_session_id': session,
        'conversation_id': 'conv',
        if (code == 409) 'source_recording_session_id': 'session-1',
      });
      final result = await uploadLocalFilesV2([file],
          conversationId: saved.conversationId, recordingSessionId: saved.uploadSessionId, captureEvidence: evidence);
      expect(uploads.map((u) => u.path), [if (code != 503) '/v2/capture-receipts/upload', '/v2/sync-local-files']);
      for (final uri in uploads) {
        expect(utf8.encode(uri.query), utf8.encode('conversation_id=conv&recording_session_id=$session'));
      }
      expect(result.jobId, 'bp_original');
      expect(paths.first, '/v2/capture-receipts');
      expect(parts, hasLength(code == 503 ? 1 : 2));
      if (code != 503) {
        expect(parts.first, contains(latin1.decode([0, 0, 0, 0, ...original.skip(8)])));
        expect(parts.first, isNot(contains(latin1.decode(original))));
      }
      expect(parts.last, contains(latin1.decode(original)));
      if (code == 404) {
        final before = payloads.toList();
        final queries = uploads.map((u) => utf8.encode(u.query)).toList();
        // Replay with the field used by the unpatched caller.
        reloadWalUploadAttemptsForTesting();
        await uploadLocalFilesV2([file],
            conversationId: saved.conversationId,
            recordingSessionId: saved.recordingSessionId,
            captureEvidence: evidence);
        expect(payloads.skip(before.length), before);
        expect(uploads.skip(queries.length).map((u) => utf8.encode(u.query)), queries);
      }
      expect(await file.readAsBytes(), original);
    });
  }
}
