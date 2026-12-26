// An account that was deleted on this phone, restored, and now starts while the server gives no answer.
// Its recordings are erased only when the server says that the deletion stands.
import 'dart:convert';
import 'dart:io';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../helpers/known_account_auth.dart';

class _Online extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.wifi];
  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('no answer touches no recording, and "the deletion stands" still erases it', () async {
    PlatformManager.initializeForLocalHarness();
    SharedPreferences.setMockInitialValues({
      'uid': 'known',
      'onboardingCompleted': true,
      deletedAccountUidsKey: ['known'],
    });
    await SharedPreferencesUtil.init();
    FlutterSecureStorage.setMockInitialValues({});
    AuthService.installLocalHarnessTokenGateway(const KnownAccountGateway('known'));
    ConnectivityPlatform.instance = _Online();
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    final dir = await Directory.systemTemp.createTemp('restored-without-answer-');
    addTearDown(() async {
      LiveWalReceipt.syncDirectoryForTesting = null;
      WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
      WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(seconds: 30);
      await dir.delete(recursive: true);
    });
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );

    final recordedAt = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 600;
    final name = 'audio_pendant_opus_fs320_16000_1_fs320_$recordedAt.bin';
    final recording = await File('${dir.path}/$name')
        .writeAsBytes(List.generate(50, (_) => [1, 0, 0, 0, 7]).expand((bytes) => bytes).toList());
    await File('${dir.path}/wals.json').writeAsString(jsonEncode({
      'wals': [
        {
          'file_path': name,
          'timer_start': recordedAt,
          'codec': 'opus_fs320',
          'storage': 'disk',
          'status': 'miss',
          'owner_uid': 'known',
          'seconds': 1,
          'total_frames': 50,
        }
      ]
    }));
    await WalFileManager.init();
    try {
      await ServiceManager.init();
    } catch (_) {}
    final phone = ServiceManager.instance().wal.getSyncs().phone as LocalWalSyncImpl;
    addTearDown(() async {
      await phone.stop();
      (await phone.indexWorkerForTesting)?.close();
    });
    phone.start();
    await phone.walReady;

    final auth = KnownAccountAuth('known', answer: serverSaysNothing);
    addTearDown(auth.dispose);
    for (final (name, answer) in <(String, Future<http.Response> Function())>[
      ('offline', () async => throw http.ClientException('offline')),
      ('busy', () async => http.Response('', 503)),
      ('a page that is not ours', () async => http.Response('<html>', 200)),
      ('an older server', () async => http.Response('', 404)),
    ]) {
      auth.answer = answer;
      expect(await auth.checkAccountDeletion(refresh: true), isA<ApiSuccess<AccountDeletionStatus>>(), reason: name);
      expect(await readDeletedAccountUids(), ['known'], reason: name);
      expect(phone.testWals, hasLength(1), reason: name);
      expect(await recording.exists(), isTrue, reason: name);
    }

    auth.answer = () async => http.Response('{"pending_deletion": false, "status": "running"}', 200);
    await auth.checkAccountDeletion(refresh: true);
    expect(phone.testWals, isEmpty);
    expect(await recording.exists(), isFalse);
  });
}
