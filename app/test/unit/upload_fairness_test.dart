import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

/// A phone holding recordings the server keeps answering with 409 `record_capture_conflict`. Each
/// refused file may be asked about again after 24 hours. A pass that is cut short must reach audio
/// the server has never seen before it repeats those questions.
void main() {
  late Directory tempDir;
  late DateTime now;
  late List<String> requests;
  late Set<String> refused;
  late int requestsPerPass;
  late SyncUploadGate gate;
  late LocalWalSyncImpl sync;

  void start() {
    gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      clock: () => now,
      recordingWaits: RecordingWaitDeferrals(() => now, persist: true),
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        final names = files.map((file) => file.uri.pathSegments.last).toList();
        requests.add(names.join('+'));
        // The app is suspended or the pass is cancelled once this answer lands.
        if (requests.length % requestsPerPass == 0) sync.cancelSync();
        if (names.any(refused.contains)) {
          throw const SyncUploadHttpException(409, 'conflict', reasonCode: 'retain_local_audio', allowDailyRetry: true);
        }
        return UploadFilesResult.queued('job-${requests.length}');
      },
      fairUseStatusLoader: () async => {'stage': 'none'},
    );
    sync = LocalWalSyncImpl(_Listener(), uploadGate: gate, now: () => now);
  }

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({'uid': 'fairness-test'});
    await SharedPreferencesUtil.init();
    tempDir = await Directory.systemTemp.createTemp('upload_fairness_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
    );
    await WalFileManager.init();
    SyncRateLimiter.instance.clear();
    now = DateTime.now();
    requests = [];
    refused = {};
    requestsPerPass = 1000;
    start();
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    SyncRateLimiter.instance.clear();
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  Future<Wal> recording(String conversation,
      {int daysAgo = 0, int hoursAgo = 0, int minute = 0, int? timerStart}) async {
    final start = timerStart ??
        now.subtract(Duration(days: daysAgo, hours: hoursAgo)).millisecondsSinceEpoch ~/ 1000 + minute * 60;
    final name = 'audio_$start.bin';
    await File('${tempDir.path}/$name').writeAsBytes(List<int>.filled(64, 1));
    return Wal(
      timerStart: start,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: name,
      conversationId: conversation,
    );
  }

  test('short passes reach never-sent audio although older refused copies are due every day', () async {
    final old = [for (var i = 0; i < 3; i++) await recording('refused-$i', daysAgo: 30 - i)];
    final unseen = await recording('never-sent', daysAgo: 5);
    refused = {for (final wal in old) wal.filePath!};
    requestsPerPass = 3;
    sync.testWals = [...old, unseen];

    for (var day = 0; day < 7; day++) {
      await sync.syncAll();
      now = now.add(const Duration(hours: 25));
    }

    expect(requests, contains(unseen.filePath));
    expect(unseen.status, WalStatus.uploaded);
    // Refused copies stay on the phone, pending, and are still asked about.
    expect(old.every((wal) => wal.status == WalStatus.miss), isTrue);
    expect(old.every((wal) => File('${tempDir.path}/${wal.filePath}').existsSync()), isTrue);
    expect(requests.where((name) => name == old.first.filePath).length, greaterThan(1));
  });

  test('a refusal from before a restart still goes after never-sent audio', () async {
    final old = await recording('refused', daysAgo: 30);
    refused = {old.filePath!};
    sync.testWals = [old];
    await sync.syncAll();
    expect(requests, [old.filePath]);

    now = now.add(const Duration(hours: 25));
    start();
    final unseen = await recording('never-sent', daysAgo: 5);
    sync.testWals = [old, unseen];
    requests.clear();
    await sync.syncAll();

    expect(requests, [unseen.filePath, old.filePath]);
  });

  test('never-sent audio does not share a request with a refused file of the same recording', () async {
    final old = await recording('shared', daysAgo: 30);
    refused = {old.filePath!};
    sync.testWals = [old];
    await sync.syncAll();

    now = now.add(const Duration(hours: 25));
    final late = await recording('shared', daysAgo: 31, minute: 5);
    sync.testWals = [old, late];
    requests.clear();
    await sync.syncAll();

    expect(requests, [late.filePath, old.filePath]);
    expect(late.status, WalStatus.uploaded);
    expect(old.status, WalStatus.miss);
  });

  // Refuses `old` once, then returns a day later with a pass that only has time for one request.
  Future<void> nextDayShortPass(Wal old, Future<Wal> Function() other) async {
    refused = {old.filePath!};
    sync.testWals = [old];
    await sync.syncAll();

    now = now.add(const Duration(hours: 25));
    sync.testWals = [old, await other()];
    requests.clear();
    requestsPerPass = 1;
    await sync.syncAll();
  }

  test('a due refused file about to pass the server age limit goes first', () async {
    // 59 days 23 hours old at the second pass.
    final old = await recording('refused', daysAgo: 58, hoursAgo: 22);
    await nextDayShortPass(old, () => recording('never-sent', daysAgo: 5));
    expect(requests, [old.filePath]);
  });

  test('a due refused file with time left still goes after never-sent audio', () async {
    // 50 days old at the second pass.
    final old = await recording('refused', daysAgo: 48, hoursAgo: 23);
    late final Wal unseen;
    await nextDayShortPass(old, () async => unseen = await recording('never-sent', daysAgo: 5));
    expect(requests, [unseen.filePath]);
  });

  final noLastChance = <String, Future<Wal> Function()>{
    'with no capture time': () => recording('refused', timerStart: 0),
    'dated 2020': () => recording('refused', timerStart: DateTime.utc(2020).millisecondsSinceEpoch ~/ 1000),
    // 60 days 2 hours old at the second pass.
    'past the server age limit': () => recording('refused', daysAgo: 59, hoursAgo: 1),
  };
  for (final entry in noLastChance.entries) {
    test('a due refused file ${entry.key} goes after never-sent audio', () async {
      final old = await entry.value();
      late final Wal unseen;
      await nextDayShortPass(old, () async => unseen = await recording('never-sent', daysAgo: 5));
      expect(requests, [unseen.filePath]);
    });
  }

  test('a refused file near the age limit still does not share a request with never-sent audio', () async {
    final old = await recording('shared', daysAgo: 58, hoursAgo: 22);
    late final Wal unseen;
    await nextDayShortPass(old, () async => unseen = await recording('shared', daysAgo: 5));
    expect(requests, [old.filePath]);
    expect(unseen.status, WalStatus.miss);

    requestsPerPass = 1000;
    requests.clear();
    await sync.syncAll();
    expect(requests, [unseen.filePath]);
    expect(unseen.status, WalStatus.uploaded);
  });

  test('audio nobody refused still goes oldest first', () async {
    final newer = await recording('newer', daysAgo: 5);
    final older = await recording('older', daysAgo: 30);
    sync.testWals = [newer, older];
    await sync.syncAll();
    expect(requests, [older.filePath, newer.filePath]);
  });
}
