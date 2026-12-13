import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/services/experiments/pendant_ring_drain_gate.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/ring_drain_policy.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/flash_page_wal_sync.dart';
import 'package:omi/services/wals/wal_syncs.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/sdcard_wal_sync.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/storage_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _PhoneSync extends LocalWalSyncImpl {
  _PhoneSync({this.events}) : super(_Listener());

  final List<String>? events;

  @override
  void start() {}

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    events?.add('phone-history');
    return null;
  }

  @override
  Future<SyncLocalFilesResponse?> syncLiveCaptureOnly({
    IWalSyncProgressListener? progress,
    Duration? maxCaptureAge,
  }) async {
    events?.add('phone-live');
    return null;
  }
}

class _RingSync extends RingStorageSyncImpl {
  _RingSync(this.events) : super(_Listener());

  final List<String> events;
  final pending = Wal(
    timerStart: 1704067200,
    codec: BleAudioCodec.opus,
    seconds: 60,
    storage: WalStorage.sdcard,
    status: WalStatus.miss,
    fileNum: -1,
  );

  @override
  Future<bool> refreshWalsFromDevice() async => true;

  @override
  Future<List<Wal>> getMissingWals() async => pending.status == WalStatus.miss ? [pending] : [];

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
    bool manual = false,
  }) async {
    events.add(independentDiscovery ? 'independent-ring' : 'legacy-ring');
    pending.status = WalStatus.synced;
    return null;
  }
}

final _pendant = BtDevice(
  id: 'pendant',
  name: 'Omi',
  type: DeviceType.omi,
  rssi: -40,
);

class _SpyStorage extends StorageSyncImpl {
  _SpyStorage() : super(_Listener());

  BtDevice? attached;
  int refreshes = 0;
  int reads = 0;
  bool refreshConfirmed = false;
  final pending = Wal(
    timerStart: 1704067200,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: WalStatus.miss,
    storage: WalStorage.sdcard,
    device: 'pendant',
    fileNum: 1,
  );

  @override
  void setDevice(BtDevice? device) => attached = device;

  @override
  Future<bool> refreshWalsFromDevice() async {
    refreshes++;
    return refreshConfirmed;
  }

  @override
  Future<List<Wal>> getMissingWals() async =>
      RingProtocol.storageProtocolForFirmware(attached?.firmwareRevision) == DeviceStorageProtocol.legacySdcard
          ? []
          : [pending];

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    reads++;
    return null;
  }
}

class _SettlingStorage extends StorageSyncImpl {
  _SettlingStorage(this.events, this.settled) : super(_Listener());

  final List<String> events;
  final Future<void> settled;
  final started = Completer<void>();
  bool fail = true;
  final pending = Wal(
    timerStart: 1704067200,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: WalStatus.miss,
  );

  @override
  Future<bool> refreshWalsFromDevice() async => true;

  @override
  Future<List<Wal>> getMissingWals() async => [pending];

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    events.add('device-start');
    started.complete();
    await settled;
    events.add('device-settled');
    if (fail) throw TimeoutException('No data from device');
    return null;
  }
}

class _FailingSdcard extends _SpySdcard {
  _FailingSdcard(this.events);
  final List<String> events;

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    events.add('sd-failed');
    throw StateError('device read incomplete');
  }
}

class _DeleteSpyPhone extends _PhoneSync {
  _DeleteSpyPhone(this._deleteEvents) : super(events: _deleteEvents);
  final List<String> _deleteEvents;

  @override
  Future<void> deleteAllSyncedWals({WalDeleteProgress? onProgress}) async => _deleteEvents.add('phone-delete');

  @override
  Future<void> deleteAllPendingWals({
    WalDeleteProgress? onProgress,
    bool includeAccepted = true,
  }) async =>
      _deleteEvents.add('phone-pending-delete');
}

class _DeleteSpySdcard extends SDCardWalSyncImpl {
  _DeleteSpySdcard(this.events) : super(_Listener());
  final List<String> events;

  @override
  Future<void> deleteAllSyncedWals() async => events.add('sdcard-delete');

  @override
  Future<void> deleteAllPendingWals() async => events.add('sdcard-pending-delete');
}

class _DeleteSpyFlashPage extends FlashPageWalSyncImpl {
  _DeleteSpyFlashPage(this.events, {this.fail = false}) : super(_Listener());
  final List<String> events;
  final bool fail;

  @override
  Future<void> deleteAllSyncedWals() async {
    events.add('flash-delete');
    if (fail) throw StateError('device ACK was capped');
  }

  @override
  Future<void> deleteAllPendingWals() async {
    events.add('flash-pending-delete');
    if (fail) throw StateError('device ACK was capped');
  }
}

class _DeleteSpyStorage extends StorageSyncImpl {
  _DeleteSpyStorage(this.events) : super(_Listener());
  final List<String> events;

  @override
  Future<void> deleteAllSyncedWals() async => events.add('storage-delete');

  @override
  Future<void> deleteAllPendingWals() async => events.add('storage-pending-delete');
}

class _DeleteSpyRing extends RingStorageSyncImpl {
  _DeleteSpyRing(this.events) : super(_Listener());
  final List<String> events;

  @override
  Future<void> deleteAllSyncedWals() async => events.add('ring-delete');

  @override
  Future<void> deleteAllPendingWals() async => events.add('ring-pending-delete');
}

class _SpySdcard extends SDCardWalSyncImpl {
  _SpySdcard() : super(_Listener());

  BtDevice? attached;
  int refreshCalls = 0;
  bool refreshConfirmed = true;
  int listings = 0;
  int reads = 0;
  int starts = 0;
  int syncAllCalls = 0;
  final phantom = Wal(
    timerStart: 1704067200,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: WalStatus.miss,
    storage: WalStorage.sdcard,
    device: 'pendant',
    fileNum: 1,
  );

  @override
  void setDevice(BtDevice? device) => attached = device;

  @override
  Future<bool> refreshWalsFromDevice() async {
    refreshCalls++;
    return refreshConfirmed;
  }

  @override
  Future<List<Wal>> getMissingWals() async {
    listings++;
    return [phantom];
  }

  @override
  Future<void> start() async => starts++;

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    syncAllCalls++;
    return null;
  }

  @override
  Future<SyncLocalFilesResponse?> syncWal({
    required Wal wal,
    IWalSyncProgressListener? progress,
  }) async {
    reads++;
    return null;
  }
}

class _InventoryStorage extends StorageSyncImpl {
  _InventoryStorage({required this.confirmed}) : super(_Listener());

  final bool confirmed;
  int refreshCalls = 0;

  @override
  Future<bool> refreshWalsFromDevice() async {
    refreshCalls++;
    return confirmed;
  }
}

class _UnconfirmedMultiFileStorage extends StorageSyncImpl {
  _UnconfirmedMultiFileStorage() : super(_Listener());

  int syncAllCalls = 0;
  final pendingFromPreviousDevice = Wal(
    timerStart: 1704067200,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: WalStatus.miss,
    storage: WalStorage.sdcard,
    device: 'previous-pendant',
    fileNum: 0,
  );

  @override
  Future<bool> refreshWalsFromDevice() async => false;

  @override
  Future<List<Wal>> getMissingWals() async => [pendingFromPreviousDevice];

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    syncAllCalls++;
    return null;
  }
}

class _PendingInventoryStorage extends StorageSyncImpl {
  _PendingInventoryStorage() : super(_Listener());

  final started = Completer<void>();
  final result = Completer<bool>();

  @override
  Future<bool> refreshWalsFromDevice() {
    started.complete();
    return result.future;
  }
}

class _ReadyFlashPage extends FlashPageWalSyncImpl {
  _ReadyFlashPage() : super(_Listener());

  int refreshCalls = 0;

  @override
  Future<bool> refreshWalsFromDevice() async {
    refreshCalls++;
    return true;
  }
}

class _RejectingSdcard extends _SpySdcard {
  bool rejected = false;
  int commands = 0;

  @override
  bool get hasReadRejection => rejected;

  @override
  void prepareManualRetry() => rejected = false;

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) async {
    if (!rejected) commands++;
    rejected = true;
    throw StateError('${SDCardWalSyncImpl.readRejectionMessagePrefix}06');
  }
}

class _WalService implements IWalService {
  _WalService(this.syncs);
  final WalSyncs syncs;

  @override
  WalSyncs getSyncs() => syncs;

  @override
  void subscribe(IWalServiceListener subscription, Object context) {}
  @override
  void unsubscribe(Object context) {}
  @override
  void start() {}
  @override
  Future<void> stop() => syncs.stop();
}

// Regression: background/auto-sync discovery read firmware off the raw connect
// object, which is frequently 'Unknown'. isRingBufferFirmware('Unknown') is
// false, so ring-buffer devices (fw >= 3.0.20 — current firmware) were routed
// to the multi-file enumerator and their offline recordings were never
// enumerated, uploaded, or turned into conversations (#10033). The fix resolves
// the enriched firmware first; only the Auto Sync page used to pass it.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('remote pendant drain route', () {
    final cases = <(String, Future<bool?> Function(String), bool)>[
      ('missing flag', (_) async => null, true),
      ('resolved on', (_) async => true, true),
      ('resolved off', (_) async => false, false),
      ('failed read', (_) async => throw StateError('flags unavailable'), true),
    ];
    for (final (name, read, independent) in cases) {
      test('$name selects the effective cohort and reader', () async {
        final events = <String>[];
        final syncs = WalSyncs(
          _Listener(),
          phoneSync: _PhoneSync(events: events),
          ringSync: _RingSync(events),
          sdcardSync: _SpySdcard(),
        );
        addTearDown(syncs.disableRingDrain);
        final allowed = await PendantRingDrainGate.independentDrainAllowed(
          readFlag: (key) {
            expect(key, 'mobile-pendant-independent-ring-drain');
            return read(key);
          },
        );
        final expectedIndependent = independent && ringDrainRecoveryEnabled;
        expect(allowed, independent);

        final pendant = BtDevice(
          id: 'pendant',
          name: 'Omi',
          type: DeviceType.omi,
          rssi: -40,
        );
        syncs.setDevice(pendant, firmwareVersion: '3.0.19');
        syncs.configureRingDrain(() => true, independentDrainAllowed: allowed);
        expect(syncs.drainCohort, isNull);
        syncs.updateFirmwareVersion(pendant.id, '3.0.25');
        await syncs.wakeRingDrain();
        expect(syncs.drainCohort, expectedIndependent ? 'on' : 'holdout');
        expect(events, expectedIndependent ? ['independent-ring'] : isEmpty);

        await syncs.syncAll();
        expect(
          events,
          expectedIndependent
              ? ['independent-ring', 'phone-live', 'phone-history']
              : ['phone-live', 'legacy-ring', 'phone-history'],
        );

        syncs.setDevice(null);
        expect(syncs.drainCohort, isNull);
      });
    }

    testWidgets('unresolved read defaults on after its deadline', (
      tester,
    ) async {
      final never = Completer<bool?>();
      final decision = PendantRingDrainGate.independentDrainAllowed(
        readFlag: (_) => never.future,
      );
      await tester.pump(const Duration(seconds: 2));
      expect(await decision, isTrue);
    });
  });

  group('phone history after device failures', () {
    test(
      'bounded stalled read settles before history uploads and the failure remains visible',
      () async {
        final events = <String>[];
        final settled = Completer<void>();
        final device = _SettlingStorage(events, settled.future);
        final syncs = WalSyncs(
          _Listener(),
          phoneSync: _PhoneSync(events: events),
          storageSync: device,
        )..setDevice(_pendant, firmwareVersion: '3.0.18');
        final pass = syncs.syncAll();
        final failure = expectLater(pass, throwsA(isA<TimeoutException>()));
        await device.started.future;
        expect(events, ['phone-live', 'device-start']);
        settled.complete(); // The protocol's first-data/idle deadline has finished cleanup.
        await failure;
        expect(events, [
          'phone-live',
          'device-start',
          'device-settled',
          'phone-history',
        ]);
        expect(device.pending.status, WalStatus.miss);
      },
    );

    test(
      'legacy SD exception cannot skip the independent phone backlog',
      () async {
        final events = <String>[];
        final syncs = WalSyncs(
          _Listener(),
          phoneSync: _PhoneSync(events: events),
          sdcardSync: _FailingSdcard(events),
        );
        syncs.setDevice(
          BtDevice(id: 'pendant', name: 'Omi', type: DeviceType.omi, rssi: -40),
          firmwareVersion: '3.0.16',
        );
        await expectLater(syncs.syncAll(), throwsStateError);
        expect(events, ['phone-live', 'sd-failed', 'phone-history']);
      },
    );

    test(
      'user cancellation while device settles does not start a phone upload',
      () async {
        final events = <String>[];
        final settled = Completer<void>();
        final device = _SettlingStorage(events, settled.future)..fail = false;
        final syncs = WalSyncs(
          _Listener(),
          phoneSync: _PhoneSync(events: events),
          storageSync: device,
        )..setDevice(_pendant, firmwareVersion: '3.0.18');
        final pass = syncs.syncAll();
        await device.started.future;
        syncs.cancelSync();
        settled.complete();
        await pass;
        expect(events, ['phone-live', 'device-start', 'device-settled']);
      },
    );
  });

  test(
    'bulk synced deletion reaches later stores after a flash ACK failure',
    () async {
      final events = <String>[];
      final syncs = WalSyncs(
        _Listener(),
        phoneSync: _DeleteSpyPhone(events),
        sdcardSync: _DeleteSpySdcard(events),
        flashPageSync: _DeleteSpyFlashPage(events, fail: true),
        storageSync: _DeleteSpyStorage(events),
        ringSync: _DeleteSpyRing(events),
      );

      await expectLater(syncs.deleteAllSyncedWals(), throwsStateError);
      expect(events, [
        'phone-delete',
        'sdcard-delete',
        'flash-delete',
        'storage-delete',
        'ring-delete',
      ]);
    },
  );

  test(
    'bulk pending deletion reaches later stores after a flash failure',
    () async {
      final events = <String>[];
      final syncs = WalSyncs(
        _Listener(),
        phoneSync: _DeleteSpyPhone(events),
        sdcardSync: _DeleteSpySdcard(events),
        flashPageSync: _DeleteSpyFlashPage(events, fail: true),
        storageSync: _DeleteSpyStorage(events),
        ringSync: _DeleteSpyRing(events),
      );

      await expectLater(syncs.deleteAllPendingWals(), throwsStateError);
      expect(events, [
        'phone-pending-delete',
        'sdcard-pending-delete',
        'flash-pending-delete',
        'storage-pending-delete',
        'ring-pending-delete',
      ]);
    },
  );

  group('legacy SD isolation', () {
    for (final firmware in [null, '', 'Unknown', '3.0.bad', '3.1']) {
      test(
        'unknown firmware ($firmware) keeps the multi-file fallback and defers legacy SD',
        () async {
          final sdcard = _SpySdcard();
          final storage = _SpyStorage()..refreshConfirmed = true;
          final syncs = WalSyncs(
            _Listener(),
            sdcardSync: sdcard,
            phoneSync: _PhoneSync(),
            storageSync: storage,
          );
          final raw = BtDevice(
            id: 'pendant',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: -40,
            firmwareRevision: firmware,
          );
          syncs.setDevice(raw, firmwareVersion: firmware);
          expect(sdcard.attached, isNull);
          expect(storage.attached?.id, raw.id);
          expect(await syncs.getMissingWals(), [storage.pending]);
          expect(await syncs.getAllWals(), [storage.pending]);
          await expectLater(
            syncs.syncWal(wal: sdcard.phantom),
            throwsStateError,
          );
          syncs.start();
          await syncs.syncAll();
          expect(sdcard.starts, 0);
          expect(sdcard.syncAllCalls, 0);
          expect(sdcard.listings, 0);
          expect(sdcard.reads, 0);
          expect(storage.refreshes, 1);
          expect(storage.reads, 1);
        },
      );
    }

    for (final firmware in ['1.0.2', '3.0.16', '3.0.21']) {
      test(
        'a later resolution to $firmware re-routes the attached unknown device',
        () async {
          final sdcard = _SpySdcard();
          final syncs = WalSyncs(
            _Listener(),
            sdcardSync: sdcard,
            phoneSync: _PhoneSync(),
          );
          final raw = BtDevice(
            id: 'pendant',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: -40,
          );
          syncs.setDevice(raw, firmwareVersion: '');
          expect(sdcard.attached, isNull);
          syncs.updateFirmwareVersion('other-device', '3.0.10');
          expect(
            sdcard.attached,
            isNull,
            reason: 'ignore another device\'s late read',
          );
          syncs.updateFirmwareVersion(raw.id, firmware);
          if (firmware == '3.0.21') {
            expect(sdcard.attached, isNull);
            expect(await syncs.getAllWals(), isEmpty);
          } else {
            expect(sdcard.attached?.id, raw.id);
            expect(sdcard.attached?.firmwareRevision, firmware);
            expect(await syncs.getAllWals(), [sdcard.phantom]);
            await syncs.syncWal(wal: sdcard.phantom);
            syncs.start();
            expect(sdcard.starts, 1);
            expect(sdcard.reads, 1);
          }
          syncs.setDevice(null);
          syncs.updateFirmwareVersion(raw.id, '3.0.10');
          expect(
            sdcard.attached,
            isNull,
            reason: 'a late retry cannot reattach after disconnect',
          );
        },
      );
    }

    for (final firmware in ['3.0.17', '3.0.18', '3.0.19']) {
      test(
        '$firmware uses multi-file sync and never asks the legacy SD reader',
        () async {
          final sdcard = _SpySdcard();
          final storage = _SpyStorage()..refreshConfirmed = true;
          final syncs = WalSyncs(
            _Listener(),
            sdcardSync: sdcard,
            phoneSync: _PhoneSync(),
            storageSync: storage,
          );
          syncs.setDevice(_pendant);
          expect(storage.attached?.firmwareRevision, 'Unknown');
          syncs.updateFirmwareVersion(_pendant.id, firmware);
          expect(storage.attached?.firmwareRevision, firmware);
          expect(sdcard.attached, isNull);
          expect(await syncs.getAllWals(), [storage.pending]);
          await expectLater(
            syncs.syncWal(wal: sdcard.phantom),
            throwsStateError,
          );
          syncs.start();
          await syncs.syncAll();
          expect(storage.refreshes, 1);
          expect(storage.reads, 1);
          expect(sdcard.starts, 0);
          expect(sdcard.syncAllCalls, 0);
          expect(sdcard.listings, 0);
          expect(sdcard.reads, 0);
        },
      );
    }

    for (final firmware in ['3.0.20', '3.0.21', '3.1.0']) {
      test('$firmware never attaches, lists or reads legacy SD WALs', () async {
        final sdcard = _SpySdcard();
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          phoneSync: _PhoneSync(),
        );
        final raw = BtDevice(
          id: 'pendant',
          name: 'Omi',
          type: DeviceType.omi,
          rssi: -40,
        );
        syncs.setDevice(raw, firmwareVersion: firmware);
        // Ring-owned recordings remain visible; the spy still holds a phantom SD recording.
        final ringWal = Wal(
          timerStart: 1704067200,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          device: 'pendant',
          fileNum: -1,
        );
        syncs.ring.testWals = [ringWal];
        expect(sdcard.attached, isNull);
        expect(await syncs.getMissingWals(), [ringWal]);
        expect(await syncs.getAllWals(), [ringWal]);
        await expectLater(syncs.syncWal(wal: sdcard.phantom), throwsStateError);
        syncs.start();
        await syncs.syncAll();
        expect(sdcard.starts, 0);
        expect(sdcard.syncAllCalls, 0);
        expect(sdcard.listings, 0);
        expect(sdcard.reads, 0);
      });
    }

    for (final firmware in ['1.0.2', '3.0.10', '3.0.16']) {
      test(
        '$firmware keeps legacy attachment, listing and read routing',
        () async {
          final sdcard = _SpySdcard();
          final syncs = WalSyncs(
            _Listener(),
            sdcardSync: sdcard,
            phoneSync: _PhoneSync(),
          );
          final device = BtDevice(
            id: 'pendant',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: -40,
            firmwareRevision: firmware,
          );
          syncs.setDevice(device);
          expect(sdcard.attached, same(device));
          expect(await syncs.getMissingWals(), [sdcard.phantom]);
          expect(await syncs.getAllWals(), [sdcard.phantom]);
          await syncs.syncWal(wal: sdcard.phantom);
          syncs.start();
          await syncs.syncAll();
          expect(sdcard.starts, 1);
          expect(sdcard.syncAllCalls, 1);
          expect(sdcard.listings, 4);
          expect(sdcard.reads, 1);
        },
      );
    }

    test(
      'switching from legacy to multi-file hides cached legacy inventory',
      () async {
        final sdcard = _SpySdcard();
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          phoneSync: _PhoneSync(),
        );
        final device = BtDevice(
          id: 'pendant',
          name: 'Omi',
          type: DeviceType.omi,
          rssi: -40,
        );
        syncs.setDevice(device, firmwareVersion: '3.0.16');
        expect(await syncs.getAllWals(), [sdcard.phantom]);
        syncs.updateFirmwareVersion(device.id, '3.0.18');
        expect(await syncs.getAllWals(), isEmpty);
        expect(sdcard.attached, isNull);
        expect(sdcard.listings, 1);
      },
    );
  });

  test(
    'Try Again retries a legacy rejection, and multi-file enrichment retires the error',
    () async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      final sdcard = _RejectingSdcard();
      final storage = _SpyStorage();
      final syncs = WalSyncs(
        _Listener(),
        sdcardSync: sdcard,
        phoneSync: _PhoneSync(),
        storageSync: storage,
      )..setDevice(_pendant, firmwareVersion: '3.0.16');
      final provider = SyncProvider(
        walService: _WalService(syncs),
        startBackgroundSync: false,
        uploadGate: SyncUploadGate(
          limiter: SyncRateLimiter.instance,
          uploader: (
            _, {
            onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation,
          }) async =>
              throw StateError('unexpected upload'),
          fairUseStatusLoader: () async => {'stage': 'none'},
        ),
      );
      addTearDown(provider.dispose);
      await provider.initialized;

      await provider.syncWals(trigger: WakeTrigger.deviceConnected);
      expect(sdcard.commands, 1);
      expect(provider.syncError, contains('status=0x06'));
      expect(provider.missingWals, [sdcard.phantom]);

      await provider.syncWals(trigger: WakeTrigger.deviceConnected);
      expect(sdcard.commands, 1);
      await provider.retrySync();
      expect(sdcard.commands, 2);

      syncs.updateFirmwareVersion(_pendant.id, '3.0.18');
      await provider.refreshWals();
      expect(provider.syncState.hasError, isFalse);
      expect(provider.missingWals, [storage.pending]);
    },
  );

  group('resolveDiscoveryFirmware', () {
    test('enriched value wins over a raw Unknown connect object', () {
      expect(WalSyncs.resolveDiscoveryFirmware('3.0.20', 'Unknown'), '3.0.20');
    });

    test('falls back to raw when enriched is Unknown/empty/null', () {
      expect(WalSyncs.resolveDiscoveryFirmware('Unknown', '3.0.20'), '3.0.20');
      expect(WalSyncs.resolveDiscoveryFirmware('', '3.0.20'), '3.0.20');
      expect(WalSyncs.resolveDiscoveryFirmware(null, '3.0.17'), '3.0.17');
    });
  });

  group('end-to-end routing decision', () {
    test(
      'unsupported multi-file deletion gate is limited to known legacy firmware',
      () {
        expect(
          RingProtocol.hasUnsupportedMultiFileStorageFirmware('3.0.16'),
          isTrue,
        );
        expect(
          RingProtocol.hasUnsupportedMultiFileStorageFirmware('3.0.17'),
          isFalse,
        );
        expect(
          RingProtocol.hasUnsupportedMultiFileStorageFirmware('3.0.20'),
          isFalse,
        );
        expect(
          RingProtocol.hasUnsupportedMultiFileStorageFirmware('Unknown'),
          isFalse,
        );
      },
    );

    test(
      'a ring-buffer device with a raw Unknown object now routes to ring',
      () {
        // Before the fix this classified false (raw 'Unknown') -> multi-file
        // enumerator -> recordings never discovered.
        final resolved = WalSyncs.resolveDiscoveryFirmware('3.0.20', 'Unknown');
        expect(WalSyncs.isRingBufferFirmware(resolved), isTrue);
      },
    );

    test('ring WAL inventory identity survives display timestamp changes', () {
      Wal ringWal(int timerStart, String device) => Wal(
            timerStart: timerStart,
            codec: BleAudioCodec.opus,
            seconds: 60,
            status: WalStatus.miss,
            storage: WalStorage.sdcard,
            device: device,
            fileNum: -1,
          );
      final listed = ringWal(1704067200, 'pendant');
      final refreshed = ringWal(1704067260, 'pendant');
      final otherDevice = ringWal(1704067260, 'other-pendant');

      expect(refreshed.id, isNot(listed.id));
      expect(listed.hasSameDeviceInventoryIdentity(refreshed), isTrue);
      expect(listed.hasSameDeviceInventoryIdentity(otherDevice), isFalse);
    });

    test(
      'ring delete fails when the virtual WAL left the current inventory',
      () async {
        final staleWal = Wal(
          timerStart: 1704067200,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          device: 'pendant',
          fileNum: -1,
        );
        final ring = RingStorageSyncImpl(_Listener())..testWals = [];
        ring.setDevice(
          BtDevice(id: 'pendant', name: 'Omi', type: DeviceType.omi, rssi: -40),
        );

        await expectLater(
          ring.deleteWal(staleWal),
          throwsA(
            isA<StateError>().having(
              (error) => error.message,
              'message',
              contains('current device inventory'),
            ),
          ),
        );
      },
    );

    test('older multi-file firmware still routes to storage', () {
      final resolved = WalSyncs.resolveDiscoveryFirmware('3.0.18', 'Unknown');
      expect(WalSyncs.isRingBufferFirmware(resolved), isFalse);
    });

    test(
      'legacy SD firmware confirms deletes from the SD-card inventory',
      () async {
        final sdcard = _SpySdcard();
        final storage = _InventoryStorage(confirmed: false);
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          storageSync: storage,
          flashPageSync: _ReadyFlashPage(),
          phoneSync: _PhoneSync(),
        );
        syncs.setDevice(
          BtDevice(
            id: 'pendant',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: -40,
            firmwareRevision: '3.0.16',
          ),
        );

        expect(await syncs.refreshWalsFromDevice(), isTrue);
        expect(
          storage.refreshCalls,
          0,
          reason: 'pre-3.0.17 firmware has no multi-file inventory command',
        );
        expect(sdcard.refreshCalls, 1);
      },
    );

    test(
      'legacy SD firmware does not confirm stale cached multi-file rows',
      () async {
        final sdcard = _SpySdcard();
        final storage = _InventoryStorage(confirmed: false)
          ..testWals = [
            Wal(
              timerStart: 1704067200,
              codec: BleAudioCodec.opus,
              seconds: 60,
              status: WalStatus.miss,
              storage: WalStorage.sdcard,
              device: 'pendant',
              fileNum: 2,
            ),
          ];
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          storageSync: storage,
          flashPageSync: _ReadyFlashPage(),
          phoneSync: _PhoneSync(),
        );
        syncs.setDevice(
          BtDevice(
            id: 'pendant',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: -40,
            firmwareRevision: '3.0.16',
          ),
        );

        expect(await syncs.refreshWalsFromDevice(), isFalse);
        expect(
          storage.refreshCalls,
          0,
          reason: 'the old firmware cannot confirm the cached multi-file row',
        );
        expect(sdcard.refreshCalls, 1);
      },
    );

    test(
      'tracked previous-device multi-file WAL cannot fall through to legacy SD read',
      () async {
        final stale = Wal(
          timerStart: 1704067200,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          device: 'previous-pendant',
          fileNum: 0,
        );
        final storage = StorageSyncImpl(_Listener())..testWals = [stale];
        final sdcard = _SpySdcard();
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          storageSync: storage,
          flashPageSync: _ReadyFlashPage(),
          phoneSync: _PhoneSync(),
        )..setDevice(
            BtDevice(
              id: 'current-pendant',
              name: 'Omi',
              type: DeviceType.omi,
              rssi: -40,
              firmwareRevision: '3.0.16',
            ),
          );

        await expectLater(
          syncs.syncWal(wal: stale),
          throwsA(
            isA<StateError>().having(
              (error) => error.message,
              'message',
              contains('unavailable on this device'),
            ),
          ),
        );

        expect(
          sdcard.reads,
          0,
          reason: 'cached storage rows must not use the legacy reader for another device',
        );
      },
    );

    test(
      'device disconnect during inventory refresh leaves the result unconfirmed',
      () async {
        final storage = _PendingInventoryStorage();
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: _SpySdcard(),
          storageSync: storage,
          flashPageSync: _ReadyFlashPage(),
          phoneSync: _PhoneSync(),
        )..setDevice(
            BtDevice(
              id: 'pendant',
              name: 'Omi',
              type: DeviceType.omi,
              rssi: -40,
              firmwareRevision: '3.0.18',
            ),
          );

        final refresh = syncs.refreshWalsFromDevice();
        await storage.started.future;
        syncs.setDevice(null);
        storage.result.complete(true);

        expect(await refresh, isFalse);
      },
    );

    test(
      'unconfirmed pre-multi-file delete remains cached through inventory refresh',
      () async {
        final device = BtDevice(
          id: 'pendant',
          name: 'Omi',
          type: DeviceType.omi,
          rssi: -40,
          firmwareRevision: 'Unknown',
        );
        final wal = Wal(
          timerStart: 1704067200,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          device: device.id,
          fileNum: 2,
        );
        final storage = StorageSyncImpl(_Listener())..testWals = [wal];
        final sdcard = _SpySdcard();
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          storageSync: storage,
          flashPageSync: _ReadyFlashPage(),
          phoneSync: _PhoneSync(),
        )..setDevice(device, firmwareVersion: '3.0.16');

        await expectLater(syncs.deleteWal(wal), throwsStateError);

        // A later device-info retry must update StorageSync too, not leave its
        // firmware gate on the raw connect object's Unknown revision.
        syncs.setDevice(device);
        syncs.updateFirmwareVersion(device.id, '3.0.16');
        await expectLater(syncs.deleteWal(wal), throwsStateError);

        expect(await storage.getMissingWals(), [wal]);
        expect(await syncs.refreshWalsFromDevice(), isFalse);
        expect(await storage.getMissingWals(), [wal]);
      },
    );

    for (final status in [WalStatus.synced, WalStatus.miss]) {
      test(
        'unconfirmed pre-multi-file bulk ${status.name} delete retains rows',
        () async {
          final device = BtDevice(
            id: 'pendant',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: -40,
            firmwareRevision: 'Unknown',
          );
          final wal = Wal(
            timerStart: 1704067200,
            codec: BleAudioCodec.opus,
            seconds: 60,
            status: status,
            storage: WalStorage.sdcard,
            device: device.id,
            fileNum: 2,
          );
          final storage = StorageSyncImpl(_Listener())..testWals = [wal];
          final deleteEvents = <String>[];
          final syncs = WalSyncs(
            _Listener(),
            sdcardSync: _SpySdcard(),
            storageSync: storage,
            flashPageSync: _ReadyFlashPage(),
            phoneSync: _DeleteSpyPhone(deleteEvents),
          )..setDevice(device, firmwareVersion: '3.0.16');
          final deleteAll = status == WalStatus.synced ? syncs.deleteAllSyncedWals : syncs.deleteAllPendingWals;

          await expectLater(deleteAll(), throwsStateError);

          expect(storage.hasCachedWalsForDevice(device.id), isTrue);
          if (status == WalStatus.miss) expect(await storage.getMissingWals(), [wal]);
          expect(await syncs.refreshWalsFromDevice(), isFalse);
          expect(storage.hasCachedWalsForDevice(device.id), isTrue);
        },
      );
    }

    test(
      'multi-file firmware confirms supported inventories without an SD-card listing',
      () async {
        final sdcard = _SpySdcard();
        final storage = _InventoryStorage(confirmed: true);
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          storageSync: storage,
          flashPageSync: _ReadyFlashPage(),
          phoneSync: _PhoneSync(),
        );
        syncs.setDevice(
          BtDevice(
            id: 'pendant',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: -40,
            firmwareRevision: '3.0.18',
          ),
        );

        expect(await syncs.refreshWalsFromDevice(), isTrue);
        expect(storage.refreshCalls, 1);
        expect(sdcard.refreshCalls, 0);
      },
    );

    test(
      'multi-file firmware fails confirmation when its storage inventory is unavailable',
      () async {
        final sdcard = _SpySdcard()..refreshConfirmed = false;
        final storage = _InventoryStorage(confirmed: false);
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          storageSync: storage,
          flashPageSync: _ReadyFlashPage(),
          phoneSync: _PhoneSync(),
        );
        syncs.setDevice(
          BtDevice(
            id: 'pendant',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: -40,
            firmwareRevision: '3.0.18',
          ),
        );

        expect(await syncs.refreshWalsFromDevice(), isFalse);
        expect(storage.refreshCalls, 1);
        expect(sdcard.refreshCalls, 0);
      },
    );

    test(
      'Limitless delete confirmation uses the supported flash-page inventory',
      () async {
        final sdcard = _SpySdcard();
        final storage = _InventoryStorage(confirmed: false);
        final flash = _ReadyFlashPage();
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: sdcard,
          storageSync: storage,
          flashPageSync: flash,
          phoneSync: _PhoneSync(),
        )..setDevice(
            BtDevice(
              id: 'limitless',
              name: 'Limitless',
              type: DeviceType.limitless,
              rssi: -40,
            ),
          );

        expect(await syncs.refreshWalsFromDevice(), isTrue);
        expect(flash.refreshCalls, 1);
        expect(
          storage.refreshCalls,
          0,
          reason: 'Limitless does not implement multi-file storage stats',
        );
        expect(
          sdcard.refreshCalls,
          0,
          reason: 'Limitless deletion is confirmed by its flash-page protocol',
        );
      },
    );

    test(
      'sync skips stale multi-file rows when current inventory is unconfirmed',
      () async {
        final storage = _UnconfirmedMultiFileStorage();
        final syncs = WalSyncs(
          _Listener(),
          sdcardSync: _SpySdcard(),
          storageSync: storage,
          flashPageSync: _ReadyFlashPage(),
          phoneSync: _PhoneSync(),
        )..setDevice(
            BtDevice(
              id: 'current-pendant',
              name: 'Omi',
              type: DeviceType.omi,
              rssi: -40,
              firmwareRevision: '3.0.18',
            ),
          );

        await syncs.syncAll();

        expect(
          storage.syncAllCalls,
          0,
          reason: 'a failed current inventory cannot authorize an old file index',
        );
      },
    );
  });
}
