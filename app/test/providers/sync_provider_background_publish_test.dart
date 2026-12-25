import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/wals/backlog_pacing.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_syncs.dart';

/// SCA-7171: in the background SyncProvider keeps its state current but withholds widget rebuilds and
/// callback-driven inventory reads, and paces the live-capture drain while unplugged.
class _FakeSyncs {
  _FakeSyncs(this.wals);

  final List<Wal> wals;
  Completer<List<Wal>>? hangGetAllWals;
  int getAllWalsCalls = 0;
  final liveCaptureAges = <Duration?>[];

  Future<List<Wal>> getAllWals() async {
    getAllWalsCalls++;
    final hang = hangGetAllWals;
    if (hang != null) return hang.future;
    return List<Wal>.of(wals);
  }

  Future<void> refreshWalsFromDevice({String? firmwareVersion}) async {}
  bool get isStorageSyncing => false;
  bool get isSdCardSyncing => false;
  SyncLocalFilesResponse? get accumulatedResponse => null;
  FlashSyncStallReason get flashStallReason => FlashSyncStallReason.none;
  void cancelSync() {}
  void clearUserData({String? ownerUid}) {}

  Future<SyncLocalFilesResponse?> syncLiveCaptureOnly({IWalSyncProgressListener? progress, Duration? maxCaptureAge}) {
    liveCaptureAges.add(maxCaptureAge);
    return Future.value(null);
  }
}

class _FakeWalService implements IWalService {
  _FakeWalService(this.syncs);

  final Object syncs;

  @override
  void start() {}

  @override
  Future stop() async {}

  @override
  void subscribe(IWalServiceListener subscription, Object context) {}

  @override
  void unsubscribe(Object context) {}

  @override
  dynamic getSyncs() => syncs;
}

/// The typed ledger the pacing risk check reads; nothing else of it is used.
class _RiskSyncs extends _FakeSyncs implements WalSyncs {
  _RiskSyncs(super.wals, this.phone);

  @override
  final LocalWalSyncImpl phone;
  @override
  int get uploadCancellation => 0;
  @override
  bool get isLegacyStorageSyncing => false;
  @override
  bool get transfersHeldForClear => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _RiskPhone implements LocalWalSyncImpl {
  _RiskPhone(String reason)
      : retentionRisk =
            WalRetentionRisk(engagedAt: DateTime.utc(2026), retainedCount: 900, blockedCount: 0, reason: reason);

  @override
  final WalRetentionRisk retentionRisk;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _CountingWedgeMonitor extends CaptureWedgeMonitor {
  _CountingWedgeMonitor()
      : super(
            featureGate: () async => true,
            track: (_, __) {},
            bleRetry: (_) async {},
            appBuild: () => 'test',
            platform: () => 'test');
  int backlogObservations = 0;
  @override
  void observeWalBacklog({required int pendingCount, required DateTime? oldestPendingAt, int pendingSeconds = 0}) {
    backlogObservations++;
  }
}

Wal _diskWal(int timerStart) => Wal(
      timerStart: timerStart,
      codec: BleAudioCodec.pcm16,
      seconds: 30,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'phone',
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late ValueNotifier<bool> foreground;
  late _FakeSyncs syncs;
  late BacklogPacing pacing;
  Map<String, Object?>? battery;
  late int notifications;
  late _CountingWedgeMonitor wedge;
  late List<WakeTrigger> wakes;

  Future<SyncProvider> start({List<Wal>? wals, String? risk}) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    syncs = risk == null ? _FakeSyncs(wals ?? []) : _RiskSyncs(wals ?? [], _RiskPhone(risk));
    wakes = [];
    final provider = SyncProvider(
      walService: _FakeWalService(syncs),
      startBackgroundSync: false,
      wakeTransfer: (trigger) async => wakes.add(trigger),
      foregroundState: foreground,
      backlogPacing: pacing,
      captureWedgeMonitor: wedge = _CountingWedgeMonitor(),
      uploadGate: SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        uploader: (files,
                {onUploadProgress,
                conversationId,
                captureEvidence,
                recordingSessionId,
                audioStartSeconds,
                audioEndSeconds,
                claimLiveCapture = false,
                geolocation}) async =>
            throw StateError('the fake syncs never upload'),
        fairUseStatusLoader: () async => {'stage': 'none'},
      ),
    );
    await provider.initialized;
    notifications = 0;
    provider.addListener(() => notifications++);
    return provider;
  }

  setUp(() {
    foreground = ValueNotifier(true);
    battery = null;
    pacing = BacklogPacing(readBattery: () async => battery);
  });

  // SCA-9445 (M7 trace): coordinator passes refreshed the inventory every ~10 s through the whole locked
  // window, parked too, and each refresh rebuilt the display and stall views nobody could see (4 % of CPU).
  test('a locked refresh keeps the inventory current but builds no display views; resume rebuilds once', () async {
    final provider = await start(wals: [_diskWal(1000)]);
    addTearDown(provider.dispose);
    foreground.value = false;
    final observedBeforeLock = wedge.backlogObservations;
    syncs.wals.add(_diskWal(2000));
    for (var i = 0; i < 30; i++) {
      await provider.refreshWals(); // 5 minutes of 10 s coordinator passes
    }
    expect(wedge.backlogObservations, observedBeforeLock, reason: 'no display or stall views while locked');
    expect(provider.missingWals.map((w) => w.timerStart), containsAll([1000, 2000]),
        reason: 'the drain still sees the current inventory');

    final readsBeforeResume = syncs.getAllWalsCalls;
    foreground.value = true;
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(wedge.backlogObservations, observedBeforeLock + 1, reason: 'one rebuild on resume');
    expect(syncs.getAllWalsCalls, readsBeforeResume + 1);
    foreground.value = false;
    foreground.value = true;
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(syncs.getAllWalsCalls, readsBeforeResume + 1, reason: 'nothing deferred, nothing to rebuild');
  });

  group('background publication', () {
    test('notifications are withheld in the background and published exactly once on return', () async {
      final provider = await start();
      addTearDown(provider.dispose);

      foreground.value = false;
      provider.setStatusFilter(WalStatusFilter.synced);
      provider.setStatusFilter(WalStatusFilter.corrupted);
      provider.setStatusFilter(WalStatusFilter.pending);
      expect(notifications, 0);
      expect(provider.hasDeferredNotification, isTrue);
      expect(provider.statusFilter, WalStatusFilter.pending, reason: 'state stays current');

      foreground.value = true;
      expect(notifications, 1);
      expect(provider.hasDeferredNotification, isFalse);

      foreground.value = false;
      foreground.value = true;
      expect(notifications, 1, reason: 'nothing pending, nothing published');

      provider.setStatusFilter(WalStatusFilter.synced);
      expect(notifications, 2, reason: 'the foreground publishes at once');
    });

    test('a background refresh skips the loading pre-publish', () async {
      final provider = await start();
      addTearDown(provider.dispose);

      foreground.value = false;
      final hang = syncs.hangGetAllWals = Completer<List<Wal>>();
      final refresh = provider.refreshWals();
      await Future<void>.delayed(Duration.zero);
      expect(provider.isLoadingWals, isFalse);
      hang.complete([]);
      await refresh;
      expect(notifications, 0);

      foreground.value = true;
      expect(notifications, 1);
      final foregroundHang = syncs.hangGetAllWals = Completer<List<Wal>>();
      final foregroundRefresh = provider.refreshWals();
      await Future<void>.delayed(Duration.zero);
      expect(provider.isLoadingWals, isTrue);
      foregroundHang.complete([]);
      await foregroundRefresh;
      expect(provider.isLoadingWals, isFalse);
    });

    testWidgets('callback-driven inventory reads wait for the foreground and then run once', (tester) async {
      final provider = await start();
      final before = syncs.getAllWalsCalls;

      foreground.value = false;
      for (var i = 0; i < 20; i++) {
        provider.onWalUpdated();
      }
      await tester.pump(const Duration(hours: 1));
      expect(syncs.getAllWalsCalls, before, reason: 'no timer and no read while locked');

      foreground.value = true;
      await tester.pump(const Duration(milliseconds: 100));
      expect(syncs.getAllWalsCalls, before + 1, reason: 'one read for the whole stretch');

      provider.onWalUpdated();
      await tester.pump(const Duration(milliseconds: 100));
      expect(syncs.getAllWalsCalls, before + 2, reason: 'the foreground keeps its 100 ms window');
      provider.dispose();
    });

    test('dispose stops listening to the foreground state', () async {
      final provider = await start();
      foreground.value = false;
      provider.setStatusFilter(WalStatusFilter.synced);
      provider.dispose();
      foreground.value = true;
      expect(notifications, 0);
    });
  });

  group('paced live-capture drain', () {
    test('an unplugged phone in the background uploads this stretch and the 10 minutes before it', () async {
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      battery = {'battery_charging': false, 'thermal_state': 'nominal', 'os_battery_saver': false};
      final provider = await start(wals: [_diskWal(now - 120), _diskWal(now - 3600)]);
      addTearDown(provider.dispose);
      foreground.value = false;

      await provider.drainLiveCaptureForTesting();
      final age = syncs.liveCaptureAges.single!;
      expect(age, greaterThanOrEqualTo(BacklogPacing.pacedCaptureAge));
      expect(age, lessThan(BacklogPacing.pacedCaptureAge + const Duration(minutes: 1)));
      expect(pacing.active, isTrue);

      // The window grows with the stretch, so its earliest audio still uploads hours later.
      await Future<void>.delayed(const Duration(milliseconds: 50));
      await provider.drainLiveCaptureForTesting();
      expect(syncs.liveCaptureAges.last! - age, greaterThanOrEqualTo(const Duration(milliseconds: 50)));
    });

    test('a process that was never in front still uploads its fresh audio', () async {
      foreground = ValueNotifier(false);
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      battery = {'battery_charging': false, 'thermal_state': 'nominal', 'os_battery_saver': false};
      final provider = await start(wals: [_diskWal(now - 120)]);
      addTearDown(provider.dispose);
      await provider.drainLiveCaptureForTesting();
      expect(syncs.liveCaptureAges.single, greaterThanOrEqualTo(BacklogPacing.pacedCaptureAge));
    });

    test('the count-cap warning does not end pacing; a risk that refuses audio does', () async {
      battery = {'battery_charging': false, 'thermal_state': 'nominal', 'os_battery_saver': false};
      for (final (risk, paced) in [(WalRetentionRisk.countCapReason, true), ('disk_reserve', false)]) {
        foreground = ValueNotifier(true);
        final provider = await start(risk: risk);
        foreground.value = false;
        await provider.drainLiveCaptureForTesting();
        expect(pacing.active, paced, reason: risk);
        provider.dispose();
      }
    });

    test('plugging in wakes the backlog drain in the background only', () async {
      final provider = await start();
      pacing.onChargingStarted!();
      expect(wakes, isEmpty, reason: 'the foreground holds nothing back');
      foreground.value = false;
      pacing.onChargingStarted!();
      expect(wakes, [WakeTrigger.chargingStarted]);
      provider.dispose();
      expect(pacing.onChargingStarted, isNull);
    });

    test('an unpaced drain passes no age limit', () async {
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      battery = {'battery_charging': true, 'thermal_state': 'serious', 'os_battery_saver': false};
      final provider = await start(wals: [_diskWal(now - 120)]);
      addTearDown(provider.dispose);
      foreground.value = false;

      await provider.drainLiveCaptureForTesting();
      expect(syncs.liveCaptureAges, [null]);
      expect(pacing.active, isFalse);
    });

    test('when only older live audio waits, a paced drain is skipped instead of uploading it', () async {
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      battery = {'battery_charging': false, 'thermal_state': 'fair', 'os_battery_saver': true};
      final provider = await start(wals: [_diskWal(now - 3600)]);
      addTearDown(provider.dispose);
      foreground.value = false;

      final result = await provider.drainLiveCaptureForTesting();
      expect(result.attempted, isFalse);
      expect(syncs.liveCaptureAges, isEmpty);
    });

    test('returning to the foreground ends pacing', () async {
      battery = {'battery_charging': false, 'thermal_state': 'critical', 'os_battery_saver': false};
      final provider = await start();
      addTearDown(provider.dispose);
      foreground.value = false;
      expect(await pacing.shouldPace(foreground: false, retentionRisk: false), isTrue);
      foreground.value = true;
      expect(pacing.active, isFalse);
    });
  });
}
