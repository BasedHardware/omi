import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.omi.me/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('lost admission and lookup replies recover the original job without another multipart', () async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    Env.init(_Env());
    final previous = HttpOverrides.current;
    HttpOverrides.global = null;
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    final dir = await Directory.systemTemp.createTemp('wal-receipt');
    final file = File('${dir.path}/audio_fixture_1790000000.bin');
    final bytes = List.generate(65536, (i) => i % 256);
    await file.writeAsBytes(bytes);
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    var uploads = 0, lookups = 0, multipartBytes = 0;
    final seenDigests = <String>[];
    server.listen((request) async {
      final body = await request.fold<List<int>>([], (bytes, chunk) => bytes..addAll(chunk));
      if (request.method == 'POST') {
        uploads++;
        multipartBytes += body.length;
        // Admission succeeded, then the connection disappeared before headers.
        (await request.response.detachSocket(writeHeaders: false)).destroy();
        return;
      }
      lookups++;
      final claim = jsonDecode(utf8.decode(body))['files'].single;
      seenDigests.add(claim['sha256'] as String);
      if (lookups == 1) {
        request.response.statusCode = 503;
      } else {
        request.response.statusCode = 202;
        request.response.headers.set('X-Omi-Wal-Receipt', 'found');
        request.response.write(jsonEncode({
          'job_id': 'bp_original',
          'status': 'completed',
          'total_files': 1,
          'total_segments': 1,
          'poll_after_ms': 0,
        }));
      }
      await request.response.close();
    });
    try {
      await expectLater(uploadLocalFilesV2([file]), throwsA(anything));
      final initialBytes = multipartBytes;
      expect(initialBytes, greaterThan(bytes.length));
      await SharedPreferencesUtil.init();
      await expectLater(uploadLocalFilesV2([file]), throwsA(isA<SyncUploadHttpException>()));
      expect((await uploadLocalFilesV2([file])).jobId, 'bp_original');
      expect([uploads, lookups, multipartBytes - initialBytes], [1, 2, 0]);
      expect(seenDigests, List.filled(2, sha256.convert(bytes).toString()));
      expect(await file.readAsBytes(), bytes);
    } finally {
      Env.clearApiBaseUrlOverrideForTesting();
      HttpOverrides.global = previous;
      await server.close(force: true);
      await dir.delete(recursive: true);
    }
  });
}
