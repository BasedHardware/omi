import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}

  @override
  void onWalUpdated() {}
}

class _LocalSyncs {
  _LocalSyncs(
    this.phone, {
    this.failSyncedDelete = false,
    this.failPendingDelete = false,
    this.failDeviceDelete = false,
    this.deviceRefreshConfirmed = true,
    this.deviceWal,
    this.deviceWalOnPendant,
  });

  final LocalWalSyncImpl phone;
  final bool failSyncedDelete;
  final bool failPendingDelete;
  final bool failDeviceDelete;
  final bool deviceRefreshConfirmed;
  Wal? deviceWal;
  final Wal? deviceWalOnPendant;
  int deviceRefreshCalls = 0;
  final List<String> deleteCalls = [];
  final List<String> individualDeleteCalls = [];

  Future<List<Wal>> getAllWals() async => [
        ...await phone.getAllWals(),
        if (deviceWal != null) deviceWal!,
      ];

  Future<void> deleteWal(Wal wal) async {
    individualDeleteCalls.add(wal.id);
    if (deviceWal?.id == wal.id) {
      deviceWal = null;
      if (failDeviceDelete) throw StateError('simulated unconfirmed device delete');
    }
  }

  Future<void> deleteAllSyncedWals() {
    deleteCalls.add('synced');
    if (failSyncedDelete) throw StateError('simulated flash ACK refusal');
    return phone.deleteAllSyncedWals();
  }

  Future<void> deleteAllPendingWals() {
    deleteCalls.add('pending');
    if (failPendingDelete) {
      deviceWal = null;
      throw StateError('simulated unconfirmed pending delete');
    }
    return phone.deleteAllPendingWals();
  }

  Future<bool> refreshWalsFromDevice({String? firmwareVersion}) async {
    deviceRefreshCalls++;
    deviceWal = deviceWalOnPendant;
    return deviceRefreshConfirmed;
  }

  Future<void> deleteAllCorruptedWals() {
    deleteCalls.add('corrupted');
    return phone.deleteAllCorruptedWals();
  }
}

class _MixedDeviceDeleteSyncs extends _LocalSyncs {
  _MixedDeviceDeleteSyncs(
    super.phone, {
    required Iterable<Wal> initialInventory,
    required Iterable<Wal> refreshedInventory,
    required this.failedWalId,
    this.refreshConfirmed = true,
  })  : _deviceWals = List.of(initialInventory),
        _refreshedInventory = List.of(refreshedInventory);

  final String failedWalId;
  final bool refreshConfirmed;
  final List<Wal> _deviceWals;
  final List<Wal> _refreshedInventory;

  @override
  Future<List<Wal>> getAllWals() async => [...await phone.getAllWals(), ..._deviceWals];

  @override
  Future<void> deleteWal(Wal wal) async {
    individualDeleteCalls.add(wal.id);
    if (wal.id == failedWalId) throw StateError('simulated unconfirmed device delete');
    _deviceWals.removeWhere((item) => item.id == wal.id);
  }

  @override
  Future<bool> refreshWalsFromDevice({String? firmwareVersion}) async {
    deviceRefreshCalls++;
    if (!refreshConfirmed) return false;
    _deviceWals
      ..clear()
      ..addAll(_refreshedInventory);
    return true;
  }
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

Wal _wal({required int timerStart, required String? filePath}) {
  return Wal(
    timerStart: timerStart,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: WalStatus.miss,
    storage: WalStorage.disk,
    device: 'omi',
    filePath: filePath,
  );
}

SyncUploadGate _offlineGate() {
  return SyncUploadGate(
    limiter: SyncRateLimiter.instance,
    uploader: (files,
        {onUploadProgress,
        conversationId,
        captureEvidence,
        recordingSessionId,
        audioStartSeconds,
        audioEndSeconds,
        claimLiveCapture = false,
        geolocation}) async {
      throw StateError('unexpected upload in terminal WAL-state test');
    },
    fairUseStatusLoader: () async => {'stage': 'none'},
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;
  late LocalWalSyncImpl localSync;
  SyncProvider? provider;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();

    tempDir = await Directory.systemTemp.createTemp('terminal_wal_state_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async {
        if (call.method == 'getApplicationDocumentsDirectory') return tempDir.path;
        return null;
      },
    );
    await WalFileManager.init();

    localSync = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate());
  });

  tearDown(() async {
    provider?.dispose();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    SyncRateLimiter.instance.clear();
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  test('terminal corruption leaves Pending but remains visible and individually manageable', () async {
    final missingFile = _wal(timerStart: 1000, filePath: 'missing_audio.bin');
    missingFile
      ..isSyncing = true
      ..syncStartedAt = DateTime.now()
      ..syncEtaSeconds = 10
      ..syncSpeedKBps = 12;
    localSync.testWals = [missingFile];

    final syncProvider = SyncProvider(
      walService: _WalService(_LocalSyncs(localSync)),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;
    expect(syncProvider.pendingWals, [missingFile]);

    await localSync.syncAll();
    expect(missingFile.status, WalStatus.corrupted);
    expect(missingFile.isSyncing, isFalse);
    expect(missingFile.syncStartedAt, isNull);
    expect(missingFile.syncEtaSeconds, isNull);
    expect(missingFile.syncSpeedKBps, isNull);

    // A persisted stale flag must not reclassify or lock a terminal row.
    missingFile.isSyncing = true;

    final retryable = _wal(timerStart: 2000, filePath: null);
    localSync.testWals = [missingFile, retryable];
    await syncProvider.refreshWals();

    expect(syncProvider.pendingWals, [retryable]);
    expect(syncProvider.pendingStatusCount, 1);
    expect(syncProvider.filteredByStatusWals, [retryable]);
    expect(syncProvider.pendingDeletableWals, [retryable]);
    expect(syncProvider.corruptedWals, [missingFile]);
    expect(syncProvider.corruptedStatusCount, 1);
    expect(syncProvider.needsAttentionWalsCount, 1);
    expect(syncProvider.walsForDisplayFilter(WalDisplayFilter.pending), [retryable]);
    expect(syncProvider.walsForDisplayFilter(WalDisplayFilter.all), containsAll([missingFile, retryable]));

    syncProvider.setStatusFilter(WalStatusFilter.corrupted);
    expect(syncProvider.filteredByStatusWals, [missingFile]);

    await syncProvider.clearStorage(StorageClearScope.notUploadedPhone);

    expect(syncProvider.allWals, [missingFile]);
    expect(syncProvider.pendingWals, isEmpty);
    expect(syncProvider.needsAttentionWalsCount, 1);

    await syncProvider.clearStorage(StorageClearScope.all);

    expect(syncProvider.allWals, isEmpty);
  });

  test('a recording refused for being older than the recovery window is terminal, not pending', () async {
    // #10975: the server answers 422 `backfill_lookback_exceeded` for a capture
    // past SYNC_BACKFILL_MAX_AGE_SECONDS. Retrying can never succeed, so the
    // recording must leave the pending pool instead of being offered as work
    // sync can still complete.
    final tooOld = _wal(timerStart: 1000, filePath: 'too_old_audio.bin')..markOutsideRecoveryWindow();
    final retryable = _wal(timerStart: 2000, filePath: 'retryable_audio.bin');
    localSync.testWals = [tooOld, retryable];

    final syncProvider = SyncProvider(
      walService: _WalService(_LocalSyncs(localSync)),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    // A persisted stale flag must not reclassify or lock a terminal row.
    tooOld.isSyncing = true;

    expect(syncProvider.pendingWals, [retryable]);
    expect(syncProvider.pendingDeletableWals, [retryable]);
    expect(syncProvider.walsForDisplayFilter(WalDisplayFilter.pending), [retryable]);
    expect(syncProvider.corruptedWals, [tooOld], reason: 'it belongs with the terminal, non-retryable recordings');
    expect(syncProvider.needsAttentionWalsCount, 1);
    expect(syncProvider.walsForDisplayFilter(WalDisplayFilter.all), containsAll([tooOld, retryable]));

    await syncProvider.clearStorage(StorageClearScope.all);

    expect(syncProvider.allWals, isEmpty, reason: 'Clear All must still be able to remove it');
  });

  test('Clear All continues pending and corrupted deletes after synced deletion fails', () async {
    final syncs = _LocalSyncs(localSync, failSyncedDelete: true);
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await expectLater(syncProvider.deleteAllClearableWals(), throwsStateError);

    expect(syncs.deleteCalls, ['synced', 'pending', 'corrupted']);
  });

  test('Clear All individually attempts a terminal device recording', () async {
    final deviceWal = Wal(
      timerStart: 3000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.outsideRecoveryWindow,
      storage: WalStorage.sdcard,
      device: 'ring-device',
      fileNum: 4,
    );
    final syncs = _LocalSyncs(localSync, deviceWal: deviceWal);
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await syncProvider.deleteAllClearableWals();

    expect(syncs.individualDeleteCalls, [deviceWal.id]);
    expect(syncProvider.allWals, isEmpty);
  });

  test('failed row deletion rediscovers and keeps a device WAL visible', () async {
    final deviceWal = Wal(
      timerStart: 4000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'device-1',
      fileNum: 2,
    );
    final syncs = _LocalSyncs(
      localSync,
      failDeviceDelete: true,
      deviceWal: deviceWal,
      deviceWalOnPendant: deviceWal,
    );
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await expectLater(syncProvider.deleteWal(deviceWal), throwsStateError);

    expect(syncs.deviceRefreshCalls, 1);
    expect(syncProvider.allWals.map((wal) => wal.id), contains(deviceWal.id));
  });

  test('failed row deletion keeps a device WAL visible when refresh is skipped', () async {
    final deviceWal = Wal(
      timerStart: 4500,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'device-1',
      fileNum: 2,
    );
    final syncs = _LocalSyncs(localSync, failDeviceDelete: true, deviceWal: deviceWal);
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await expectLater(syncProvider.deleteWal(deviceWal, refreshDevice: false), throwsStateError);

    expect(syncs.deviceRefreshCalls, 0);
    expect(syncProvider.allWals.map((wal) => wal.id), contains(deviceWal.id));
  });

  test('failed row deletion keeps a device WAL visible when inventory refresh is unconfirmed', () async {
    final deviceWal = Wal(
      timerStart: 4750,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'device-1',
      fileNum: 5,
    );
    final syncs = _LocalSyncs(
      localSync,
      failDeviceDelete: true,
      deviceRefreshConfirmed: false,
      deviceWal: deviceWal,
    );
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await expectLater(syncProvider.deleteWal(deviceWal), throwsStateError);

    expect(syncs.deviceRefreshCalls, 1);
    expect(syncProvider.allWals.map((wal) => wal.id), contains(deviceWal.id));
  });

  test('row deletion is not reported complete when the follow-up inventory is unconfirmed', () async {
    final deviceWal = Wal(
      timerStart: 4900,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'device-1',
      fileNum: 6,
    );
    final syncs = _LocalSyncs(
      localSync,
      deviceRefreshConfirmed: false,
      deviceWal: deviceWal,
    );
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await expectLater(syncProvider.deleteWal(deviceWal), throwsStateError);

    expect(syncProvider.allWals.map((wal) => wal.id), contains(deviceWal.id));
  });

  test('failed Clear Pending rediscovers and keeps device WALs visible', () async {
    final deviceWal = Wal(
      timerStart: 5000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'device-1',
      fileNum: 3,
    );
    final syncs = _LocalSyncs(
      localSync,
      failPendingDelete: true,
      deviceWal: deviceWal,
      deviceWalOnPendant: deviceWal,
    );
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await expectLater(syncProvider.deleteAllPendingWals(), throwsStateError);

    expect(syncs.deviceRefreshCalls, 1);
    expect(syncProvider.allWals.map((wal) => wal.id), contains(deviceWal.id));
  });

  test('Clear All trusts a successful refreshed inventory after a partial device failure', () async {
    Wal deviceWal(int timerStart) => Wal(
          timerStart: timerStart,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.outsideRecoveryWindow,
          storage: WalStorage.sdcard,
          device: 'device-1',
          fileNum: timerStart,
        );

    final failedWal = deviceWal(6000);
    final deletedWal = deviceWal(7000);
    final syncs = _MixedDeviceDeleteSyncs(
      localSync,
      initialInventory: [failedWal, deletedWal],
      refreshedInventory: [failedWal],
      failedWalId: failedWal.id,
    );
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await expectLater(syncProvider.deleteAllClearableWals(), throwsStateError);

    expect(syncs.deviceRefreshCalls, 1);
    expect(syncs.individualDeleteCalls, containsAll([failedWal.id, deletedWal.id]));
    expect(syncProvider.allWals.map((wal) => wal.id), [failedWal.id]);
  });

  test('Clear All keeps all original targets when the device refresh is unconfirmed', () async {
    Wal deviceWal(int timerStart) => Wal(
          timerStart: timerStart,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.outsideRecoveryWindow,
          storage: WalStorage.sdcard,
          device: 'device-1',
          fileNum: timerStart,
        );

    final failedWal = deviceWal(8000);
    final deletedWal = deviceWal(9000);
    final syncs = _MixedDeviceDeleteSyncs(
      localSync,
      initialInventory: [failedWal, deletedWal],
      refreshedInventory: [failedWal],
      failedWalId: failedWal.id,
      refreshConfirmed: false,
    );
    final syncProvider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;

    await expectLater(syncProvider.deleteAllClearableWals(), throwsStateError);

    expect(syncProvider.allWals.map((wal) => wal.id), containsAll([failedWal.id, deletedWal.id]));
  });
}
