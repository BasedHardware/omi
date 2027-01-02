// Exercise a real multipart retry when custody evidence goes stale between servers.
// The peer records the framed file each route receives.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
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
      final parts = <String>[];
      server.listen((request) async {
        paths.add(request.uri.path);
        final body = await request.fold<List<int>>([], (a, b) => a..addAll(b));
        if (paths.length == 1) {
          request.response.statusCode = code == 503 ? 503 : 200;
          request.response.write('{"version":1,"ranges":[[0,1]]}');
        } else if (request.uri.path.endsWith('/upload')) {
          parts.add(latin1.decode(body));
          request.response.statusCode = code;
          if (code == 409) request.response.headers.set('X-Omi-Shared-Receipt', 'miss');
        } else {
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
      final result = await uploadLocalFilesV2([file], conversationId: 'conv', captureEvidence: evidence);
      expect(result.jobId, 'bp_original');
      expect(paths.first, '/v2/capture-receipts');
      expect(parts, hasLength(code == 503 ? 1 : 2));
      if (code != 503) {
        expect(parts.first, contains(latin1.decode([0, 0, 0, 0, ...original.skip(8)])));
        expect(parts.first, isNot(contains(latin1.decode(original))));
      }
      expect(parts.last, contains(latin1.decode(original)));
      expect(await file.readAsBytes(), original);
    });
  }
}
