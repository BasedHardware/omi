import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

const _day = 86400;
const _mb = 1024 * 1024;
final _now = DateTime.now().millisecondsSinceEpoch ~/ 1000;

/// A recording that ended [daysAgo] days ago, confirmed [confirmedDaysAgo] days ago.
Wal _wal(
  double daysAgo, {
  double? confirmedDaysAgo,
  WalStatus status = WalStatus.synced,
  int syncedAt = -1,
  bool onDevice = false,
  bool hold = false,
  WalStorage storage = WalStorage.disk,
  int offset = 0,
}) {
  final end = _now - (daysAgo * _day).round() + offset;
  final wal = Wal(
    timerStart: end - 60,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: status,
    storage: storage,
    holdForUser: hold,
    filePath: 'retention_${end}_$offset.bin',
    syncedAt: syncedAt >= 0 ? syncedAt : _now - ((confirmedDaysAgo ?? daysAgo) * _day).round(),
  );
  if (onDevice) wal.onDeviceConversation = {'id': 'c'};
  return wal;
}

void main() {
  group('selection', () {
    const policy = LocalAudioRetention(capBytes: 100 * _mb);
    int size(Wal _) => 10 * _mb;

    test('recordings older than 7 days go once confirmed for a day', () {
      final old = _wal(8);
      final fresh = _wal(6);
      final justUploaded = _wal(20, confirmedDaysAgo: 0.1);
      final chosen = policy.select([old, fresh, justUploaded], nowSeconds: _now, sizeOf: size);
      expect(chosen, [old]);
    });

    test('custody, holds, on-device pending, sole copies and unknown sync times are never chosen', () {
      final rows = [
        _wal(40, status: WalStatus.miss, syncedAt: 0),
        _wal(40, status: WalStatus.uploaded, syncedAt: 0),
        _wal(40, status: WalStatus.uploadRejected, syncedAt: 0),
        _wal(40, status: WalStatus.synced, syncedAt: 0),
        _wal(40, hold: true),
        _wal(40, onDevice: true),
        _wal(40, storage: WalStorage.sdcard),
      ];
      expect(policy.select(rows, nowSeconds: _now, sizeOf: size, freeBytes: 0), isEmpty);
    });

    test('over the cap, the oldest go first until it fits', () {
      final rows = [for (var i = 0; i < 12; i++) _wal(6 - i * 0.4, offset: i)];
      final chosen = policy.select(rows, nowSeconds: _now, sizeOf: size);
      expect(chosen, rows.take(2), reason: '12 × 10 MB against a 100 MB cap');
    });

    test('low disk frees the oldest until the target is free', () {
      final rows = [for (var i = 0; i < 5; i++) _wal(5 - i * 0.5, offset: i)];
      const lowDisk = LocalAudioRetention(lowDiskFloorBytes: 500 * _mb, lowDiskTargetBytes: 520 * _mb);
      final chosen = lowDisk.select(rows, nowSeconds: _now, sizeOf: size, freeBytes: 495 * _mb);
      expect(chosen, rows.take(3));
      expect(lowDisk.select(rows, nowSeconds: _now, sizeOf: size, freeBytes: 600 * _mb), isEmpty);
    });

    test('a file being played is never chosen', () {
      final old = _wal(9);
      expect(policy.select([old], nowSeconds: _now, sizeOf: size, protectedIds: {old.id}), isEmpty);
    });
  });

  test('remote tuning is clamped; anything unreadable keeps the defaults', () {
    final tuned = LocalAudioRetention.fromPayload('{"days": 3, "cap_mb": 1024}');
    expect(tuned.days, 3);
    expect(tuned.capBytes, 1024 * _mb);
    for (final payload in [null, 'nope', '{"days": 0, "cap_mb": 99999}', 42]) {
      final value = LocalAudioRetention.fromPayload(payload);
      expect(value.days, LocalAudioRetention.defaultDays);
      expect(value.capBytes, LocalAudioRetention.defaultCapBytes);
    }
  });

  group('ledger sweep', () {
    late LocalWalSyncImpl sync;

    setUp(() async {
      TestWidgetsFlutterBinding.ensureInitialized();
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? Directory.systemTemp.path : null,
      );
      await WalFileManager.init();
      sync = LocalWalSyncImpl(
        _Listener(),
        freeDiskBytes: () async => 50 * 1024 * _mb,
        walFileLength: (_) async => 10 * _mb,
        retentionPayload: () async => null,
      );
    });

    test('new installs: the 7-day policy deletes expired confirmed audio and keeps everything else', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final old = _wal(8);
      final fresh = _wal(2);
      final waiting = _wal(30, status: WalStatus.miss, syncedAt: 0);
      final sole = _wal(30, onDevice: true);
      sync.testWals = [old, fresh, waiting, sole];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1);
      expect(sync.testWals, [fresh, waiting, sole]);
    });

    test('Always keeps everything, under either policy', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
      SharedPreferencesUtil().autoRemoveSyncedCopies = true;
      sync.testWals = [_wal(400)];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 0);
    });

    test('a leased file survives until the player releases it', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final old = _wal(9);
      sync.testWals = [old];
      sync.leasePlayback([old.id]);
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 0);
      sync.releasePlayback([old.id]);
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1);
    });

    test('upgraded installs keep the legacy sweep, which now never deletes a sole copy', () async {
      SharedPreferencesUtil().autoRemoveSyncedCopies = true;
      final old = _wal(40);
      final sole = _wal(40, onDevice: true);
      final recent = _wal(8);
      sync.testWals = [old, sole, recent];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1, reason: 'legacy 30 days, not the new 7');
      expect(sync.testWals, [sole, recent]);
    });
  });

  group('new installs only', () {
    test('an install not yet onboarded gets the 7-day policy', () async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      expect(SharedPreferencesUtil().localAudioRetention, SharedPreferencesUtil.localAudioRecent);
      expect(SharedPreferencesUtil().localAudioRecentPolicy, isTrue);
    });

    test('an upgraded install keeps its behaviour, and a later launch never changes it', () async {
      SharedPreferences.setMockInitialValues({'onboardingCompleted': true});
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      expect(SharedPreferencesUtil().localAudioRetention, '');
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      expect(SharedPreferencesUtil().localAudioRetention, '');
    });

    test('a new install that onboards later keeps the policy it was given', () async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      SharedPreferencesUtil().onboardingCompleted = true;
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      expect(SharedPreferencesUtil().localAudioRetention, SharedPreferencesUtil.localAudioRecent);
    });
  });
}
