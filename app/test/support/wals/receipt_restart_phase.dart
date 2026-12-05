// Run both phases with tool/test_wal_receipt_restart.sh. Each gets a fresh Flutter VM.
// The second process must recover the admission using only persisted phone state.
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:path_provider_linux/path_provider_linux.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_linux/shared_preferences_linux.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'http://127.0.0.1/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Listener implements IWalSyncListener {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _PreferenceDirectory extends PathProviderLinux {
  _PreferenceDirectory(this.path);
  final String path;
  @override
  Future<String?> getApplicationSupportPath() async => path;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('normal drain retains and recovers a disk WAL across process restart', () async {
    final directory = Directory(Platform.environment['WAL_RECEIPT_TEST_DIRECTORY']!);
    final admitted = File('${directory.path}/admitted.json');
    final restart = admitted.existsSync();
    SharedPreferencesStorePlatform.instance = SharedPreferencesLinux()
      ..pathProvider = _PreferenceDirectory(directory.path);
    if (!restart) await (await SharedPreferences.getInstance()).setString('uid', 'fixture-owner');
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => directory.path,
    );
    HttpOverrides.global = null;
    final port = restart ? jsonDecode(admitted.readAsStringSync())['port'] as int : 0;
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, port);
    addTearDown(() => server.close(force: true));
    Env.init(_Env());
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    final bytes = List.generate(8192, (i) => i % 256);
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    await WalFileManager.init();
    if (!restart) {
      final name = 'audio_fixture_${now - 60}.bin';
      final wal = Wal(
          timerStart: now - 60,
          seconds: 4,
          codec: BleAudioCodec.opus,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          ownerUid: 'fixture-owner',
          device: 'omi',
          filePath: name);
      await File((await Wal.getFilePath(name))!).writeAsBytes(bytes, flush: true);
      expect(await WalFileManager.saveWals([wal]), isTrue);
    }
    final wal = (await WalFileManager.loadWals()).single;
    expect(wal.status, WalStatus.miss);
    final requests = <String>[];
    final digest = sha256.convert(bytes).toString();
    server.listen((request) async {
      final body = await request.fold<List<int>>([], (buffer, chunk) => buffer..addAll(chunk));
      requests.add(request.method);
      if (!restart && request.method == 'POST') {
        expect(body.length, greaterThan(bytes.length));
        await admitted.writeAsString(jsonEncode({'port': server.port, 'job': 'bp_original', 'digest': digest}),
            flush: true);
        (await request.response.detachSocket(writeHeaders: false)).destroy();
        return;
      }
      if (restart && request.method == 'PUT') {
        final admission = jsonDecode(admitted.readAsStringSync());
        expect(jsonDecode(utf8.decode(body))['files'], [
          {'name': wal.filePath, 'sha256': admission['digest']}
        ]);
        request.response.statusCode = 202;
        request.response.headers.set('X-Omi-Wal-Receipt', 'found');
        request.response.write(jsonEncode({
          'job_id': admission['job'],
          'status': 'queued',
          'total_files': 1,
          'total_segments': 0,
          'poll_after_ms': 20000
        }));
      } else {
        request.response.statusCode = 400;
      }
      await request.response.close();
    });
    final queue = LocalWalSyncImpl(_Listener(),
        uploadGate: SyncUploadGate(
            limiter: SyncRateLimiter.instance, uploader: uploadLocalFilesV2, fairUseStatusLoader: () async => null));
    queue.start();
    addTearDown(queue.stop);
    await queue.walReady;
    await queue.syncAll();
    expect(requests, [restart ? 'PUT' : 'POST']);
    final persisted = (await WalFileManager.loadWals()).single;
    expect(persisted.status, restart ? WalStatus.uploaded : WalStatus.miss);
    expect(persisted.jobId, restart ? 'bp_original' : isNull);
    expect(await File((await Wal.getFilePath(wal.filePath))!).readAsBytes(), bytes);
  });
}
