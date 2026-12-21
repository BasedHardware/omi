import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// A typed 409 (record_capture_conflict) parks one phone file for good: the gate never sends it
/// again, across relaunches. The error card's Retry must not re-offer that file. Synthetic server
/// answers; the gate, deferrals, ledger and provider are the real ones.

class _Listener implements IWalSyncListener {
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}

  @override
  void onWalUpdated() {}
}

class _LocalSyncs {
  _LocalSyncs(this.phone);

  final LocalWalSyncImpl phone;
  bool get isStorageSyncing => false;
  bool get isSdCardSyncing => false;

  Future<void> refreshWalsFromDevice({String? firmwareVersion}) async {}

  Future<List<Wal>> getAllWals() => phone.getAllWals();

  Future<dynamic> syncAll({IWalSyncProgressListener? progress}) => phone.syncAll(progress: progress);

  Future<dynamic> syncWal({required Wal wal, IWalSyncProgressListener? progress}) =>
      phone.syncWal(wal: wal, progress: progress);

  FlashSyncStallReason get flashStallReason => FlashSyncStallReason.none;
}

class _WalService implements IWalService {
  _WalService(this.syncs);

  final _LocalSyncs syncs;

  @override
  dynamic getSyncs() => syncs;

  @override
  void start() {}

  @override
  Future<void> stop() async {}

  @override
  void subscribe(IWalServiceListener subscription, Object context) {}

  @override
  void unsubscribe(Object context) {}
}

/// The refusal exactly as `uploadLocalFilesV2` maps a non-5xx answer it has no special case for.
SyncUploadHttpException _refusal(int status, Map<String, Object?> body) {
  final response = http.Response(jsonEncode(body), status);
  return SyncUploadHttpException(
    response.statusCode,
    'Upload failed unexpectedly',
    reasonCode: syncUploadRetainsLocalAudio(response) ? 'retain_local_audio' : null,
    serverCode: syncUploadRefusalServerCode(response),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;
  late List<List<String>> uploads;
  Object? uploadFailure;
  final providers = <SyncProvider>[];

  SyncUploadGate newGate() => SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        // Persisted, as in production: a relaunch reads the park back from preferences.
        recordingWaits: RecordingWaitDeferrals(DateTime.now, persist: true),
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          uploads.add([for (final file in files) file.uri.pathSegments.last]);
          if (uploadFailure != null) throw uploadFailure!;
          return UploadFilesResult.queued('job-${uploads.length}');
        },
        fairUseStatusLoader: () async => {'stage': 'none'},
      );

  Future<SyncProvider> launch(SyncUploadGate gate, List<Wal> wals) async {
    final local = LocalWalSyncImpl(_Listener(), uploadGate: gate)..testWals = wals;
    final provider = SyncProvider(
      walService: _WalService(_LocalSyncs(local)),
      uploadGate: gate,
      startBackgroundSync: false,
    );
    providers.add(provider);
    await provider.initialized;
    return provider;
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'owner-parked';
    SyncRateLimiter.instance.clear();
    tempDir = await Directory.systemTemp.createTemp('parked_recording_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
    );
    await WalFileManager.init();
    uploads = [];
    uploadFailure = null;
  });

  tearDown(() async {
    for (final provider in providers) {
      provider.dispose();
    }
    providers.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    SyncRateLimiter.instance.clear();
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  Future<Wal> diskWal(String name, {int retries = 0}) async {
    await File('${tempDir.path}/$name').writeAsBytes(List<int>.filled(64, 1));
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    return Wal(
      timerStart: now - 600,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: name,
      retryCount: retries,
    );
  }

  test('a record_capture_conflict 409 parks the file: Try Again and relaunch send nothing', () async {
    final wal = await diskWal('audio_parked.bin', retries: 1);
    final gate = newGate();
    final provider = await launch(gate, [wal]);
    expect(gate.isFileParked(wal.filePath), isFalse);

    uploadFailure = _refusal(409, {'code': 'record_capture_conflict', 'detail': 'conflict'});
    await provider.syncWal(wal);
    expect(uploads, [
      ['audio_parked.bin']
    ]);
    expect(wal.status, WalStatus.miss, reason: 'a park keeps the file pending on the phone');
    expect(gate.isFileParked(wal.filePath), isTrue);

    // The user taps Try Again, then the error card's Retry: the gate holds the file each time.
    uploadFailure = null;
    await provider.syncWal(wal);
    await provider.retrySync();
    expect(uploads.length, 1, reason: 'the gate never dispatches a parked file');

    // Relaunch: a fresh gate and ledger read the park back.
    final relaunchedGate = newGate();
    final relaunched = await launch(relaunchedGate, [wal]);
    expect(relaunchedGate.isFileParked(wal.filePath), isTrue);
    await relaunched.syncWal(wal);
    await relaunched.syncWals();
    expect(uploads.length, 1);
    expect(File('${tempDir.path}/audio_parked.bin').existsSync(), isTrue, reason: 'the audio stays on the phone');
  });

  test('the error card Retry skips a parked file and still moves a retryable one', () async {
    final parked = await diskWal('audio_parked.bin');
    final spent = await diskWal('audio_spent.bin', retries: 3);
    final gate = newGate();
    final provider = await launch(gate, [parked, spent]);

    uploadFailure = _refusal(409, {'code': 'record_capture_conflict'});
    await provider.syncWal(parked);
    expect(gate.isFileParked(parked.filePath), isTrue);
    // A held file leaves a failed card naming it.
    await provider.syncWal(parked);
    expect(provider.syncState.failedWal, parked);

    uploadFailure = null;
    await provider.retrySync();
    expect(uploads.last, ['audio_spent.bin']);
    expect(uploads.where((u) => u.contains('audio_parked.bin')).length, 1);
    expect(spent.status, WalStatus.uploaded);
  });

  test('the first 409 alone: Retry starts nothing and the parked failure stays on the card', () async {
    final parked = await diskWal('audio_parked.bin');
    final gate = newGate();
    final provider = await launch(gate, [parked]);

    uploadFailure = _refusal(409, {'code': 'record_capture_conflict'});
    await provider.syncWal(parked);
    expect(gate.isFileParked(parked.filePath), isTrue);
    expect(provider.syncState.hasError, isTrue);
    expect(provider.syncState.failedWal, parked, reason: 'the immediate state, before any relaunch');

    uploadFailure = null;
    await provider.retrySync();
    expect(uploads.length, 1);
    expect(provider.syncState.failedWal, parked, reason: 'no general sync ran over the parked file');
  });

  test('the error card Retry still drains a waiting sibling next to a parked failure', () async {
    final parked = await diskWal('audio_parked.bin');
    final waiting = await diskWal('audio_waiting.bin');
    final gate = newGate();
    final provider = await launch(gate, [parked, waiting]);

    uploadFailure = _refusal(409, {'code': 'record_capture_conflict'});
    await provider.syncWal(parked);
    expect(provider.syncState.failedWal, parked);

    uploadFailure = null;
    await provider.retrySync();
    expect(uploads.last, ['audio_waiting.bin']);
    expect(uploads.where((u) => u.contains('audio_parked.bin')).length, 1);
  });

  for (final tries in [0, 1, 3]) {
    test('bulk retry skips a parked file at $tries tries and keeps its budget', () async {
      final parked = await diskWal('audio_parked.bin');
      final spent = await diskWal('audio_spent.bin', retries: 3);
      final gate = newGate();
      final provider = await launch(gate, [parked, spent]);
      uploadFailure = _refusal(409, {'code': 'record_capture_conflict'});
      await provider.syncWal(parked);
      expect(gate.isFileParked(parked.filePath), isTrue);
      parked.retryCount = tries;

      uploadFailure = null;
      await provider.retryNeedsAttentionWals();
      expect(parked.retryCount, tries, reason: 'a parked file never gets a fresh budget');
      expect(uploads.where((u) => u.contains('audio_parked.bin')).length, 1);
      expect(uploads.last, ['audio_spent.bin']);
      expect(spent.status, WalStatus.uploaded);
    });
  }

  test('a direct Try Again on a parked file with a spent budget keeps the budget', () async {
    final parked = await diskWal('audio_parked.bin');
    final gate = newGate();
    final provider = await launch(gate, [parked]);
    uploadFailure = _refusal(409, {'code': 'record_capture_conflict'});
    await provider.syncWal(parked);
    parked.retryCount = 3;

    uploadFailure = null;
    await provider.syncWal(parked);
    expect(parked.retryCount, 3);
    expect(uploads.length, 1);
  });

  test('negative controls: generic 409, 503 and 400 never park the file', () async {
    final generic = await diskWal('audio_generic.bin');
    final transient = await diskWal('audio_transient.bin');
    final refused = await diskWal('audio_refused.bin');
    final gate = newGate();
    final provider = await launch(gate, [generic, transient, refused]);

    uploadFailure = _refusal(400, {'detail': 'bad request'});
    await provider.syncWal(refused);
    expect(uploads.last, ['audio_refused.bin']);
    expect(gate.isFileParked(refused.filePath), isFalse);

    uploadFailure = _refusal(409, {'detail': 'conflict'});
    await provider.syncWal(generic);
    expect(gate.isFileParked(generic.filePath), isFalse);

    uploadFailure = SyncUploadHttpException.server(http.Response(jsonEncode({'detail': 'busy'}), 503));
    await provider.syncWal(transient);
    expect(gate.isFileParked(transient.filePath), isFalse);

    // The generic 409 file is not parked, so a Try Again still reaches the server.
    uploadFailure = null;
    SyncRateLimiter.instance.clear();
    await provider.syncWal(generic);
    expect(uploads.last, ['audio_generic.bin']);
    expect(generic.status, WalStatus.uploaded);
  });
}
