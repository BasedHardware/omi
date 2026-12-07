import 'dart:async';
import 'dart:developer' show Timeline;
import 'package:omi/utils/analytics/lag_work_registry.dart';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/experiments/background_sync_pacing_gate.dart';
import 'package:omi/services/wals.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

// Count sort-key work rather than elapsed time on the shared host.
class _CountingWal extends Wal {
  _CountingWal(int start)
      : _start = start,
        super(timerStart: start, codec: BleAudioCodec.pcm16, seconds: 30, status: WalStatus.synced);

  int _start;
  int reads = 0;

  @override
  int get timerStart {
    reads++;
    return _start;
  }

  @override
  set timerStart(int value) {
    _start = value;
    super.timerStart = value;
  }
}

class _Syncs {
  final List<Wal> wals;
  _Syncs(this.wals);
  int inventoryReads = 0;
  List<Wal>? _snapshot;
  Completer<List<Wal>>? blockedRead;
  Future<List<Wal>> getAllWals() async {
    inventoryReads++;
    final blocked = blockedRead;
    if (blocked != null) return blocked.future;
    final previous = _snapshot;
    if (previous == null ||
        previous.length != wals.length ||
        List.generate(wals.length, (i) => !identical(wals[i], previous[i])).any((changed) => changed)) {
      _snapshot = List.unmodifiable(wals);
    }
    return _snapshot!; // Match production's membership snapshots and in-place state updates.
  }

  final entered = Completer<void>();
  final finished = Completer<SyncLocalFilesResponse?>();
  FlashSyncStallReason get flashStallReason => FlashSyncStallReason.none;
  void clearUserData() {}
  SyncLocalFilesResponse? get accumulatedResponse => null;
  void cancelSync() {}
  Future<SyncLocalFilesResponse?> syncAll({IWalSyncProgressListener? progress}) {
    entered.complete();
    return finished.future;
  }

  void Function(IWalSyncProgressListener progress)? onSyncWal;
  Future<void> syncWal({required Wal wal, IWalSyncProgressListener? progress}) async => onSyncWal?.call(progress!);
}

class _WalService implements IWalService {
  _WalService(this.syncs);
  final _Syncs syncs;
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

SyncUploadGate _gate() => SyncUploadGate(
      limiter: SyncRateLimiter.instance..clear(),
      fairUseStatusLoader: () async => {'stage': 'none'},
      uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async =>
          UploadFilesResult.queued('unused'),
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('production refresh work is tagged until a blocked inventory read completes', (tester) async {
    final syncs = _Syncs([]);
    final provider = SyncProvider(walService: _WalService(syncs), uploadGate: _gate(), startBackgroundSync: false);
    addTearDown(provider.dispose);
    await provider.initialized;
    final blocked = syncs.blockedRead = Completer<List<Wal>>();
    final refresh = provider.refreshWals();
    await tester.pump();
    expect(lagWork.overlapping(Timeline.now, Timeline.now), contains('walLoad'));
    blocked.complete([]);
    syncs.blockedRead = null;
    await refresh;
    expect(lagWork.overlapping(Timeline.now, Timeline.now), isNot(contains('walLoad')));
  });

  for (final fail in [false, true]) {
    testWidgets('production phase tags close on ${fail ? "error" : "cancel and completion"}', (tester) async {
      final syncs = _Syncs([]);
      final provider = SyncProvider(walService: _WalService(syncs), uploadGate: _gate(), startBackgroundSync: false);
      addTearDown(provider.dispose);
      await provider.initialized;
      final sync = provider.syncWals();
      await tester.pump();
      expect(syncs.entered.isCompleted, isTrue);
      provider.onWalSyncedProgress(0, phase: SyncPhase.downloadingFromDevice);
      expect(lagWork.overlapping(Timeline.now, Timeline.now), containsAll(['sync', 'syncDownload']));
      provider.onWalSyncedProgress(0.5, phase: SyncPhase.uploadingToCloud);
      final tags = lagWork.overlapping(Timeline.now, Timeline.now);
      expect(tags, contains('syncUpload'));
      expect(tags, isNot(contains('syncDownload')));
      if (fail) {
        syncs.finished.completeError(StateError('synthetic upload failed'));
      } else {
        provider.cancelSync();
        expect(lagWork.overlapping(Timeline.now, Timeline.now), isNot(contains('syncUpload')));
        syncs.finished.complete(null);
      }
      await sync;
      await tester.pump(const Duration(milliseconds: 100));
      expect(lagWork.overlapping(Timeline.now, Timeline.now),
          isNot(anyOf(contains('sync'), contains('syncUpload'), contains('syncDownload'))));
    });
  }

  testWidgets('a direct device transfer after a finished sync opens no phase tag', (tester) async {
    final syncs = _Syncs([]);
    final provider = SyncProvider(walService: _WalService(syncs), uploadGate: _gate(), startBackgroundSync: false);
    addTearDown(provider.dispose);
    await provider.initialized;
    final sync = provider.syncWals();
    await tester.pump();
    syncs.finished.complete(null);
    await sync;
    syncs.onSyncWal = (progress) => progress.onWalSyncedProgress(1.0);
    await provider.transferWalToPhone(
        Wal(timerStart: 1, codec: BleAudioCodec.opus, storage: WalStorage.sdcard, status: WalStatus.miss, seconds: 30));
    expect(lagWork.overlapping(Timeline.now, Timeline.now),
        isNot(anyOf(contains('sync'), contains('syncUpload'), contains('syncDownload'))));
  });

  testWidgets('slow background reads stay single-flight and deliver the trailing event', (tester) async {
    final syncs = _Syncs([]);
    final provider = SyncProvider(walService: _WalService(syncs), uploadGate: _gate(), startBackgroundSync: false);
    addTearDown(provider.dispose);
    await provider.initialized;
    syncs.inventoryReads = 0;
    final blocked = syncs.blockedRead = Completer<List<Wal>>();
    provider.onWalUpdated();
    await tester.pump(const Duration(milliseconds: 100));
    expect(syncs.inventoryReads, 1);
    for (var event = 0; event < 20; event++) {
      provider.onWalUpdated();
      await tester.pump(const Duration(milliseconds: 10));
    }
    expect(syncs.inventoryReads, 1, reason: 'a slow inventory read must not overlap more full-index reads');
    syncs.blockedRead = null;
    blocked.complete([]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(syncs.inventoryReads, 2, reason: 'the last event during the slow read must not be lost');
    provider.onWalUpdated();
    await provider.refreshWals();
    final afterExplicitRefresh = syncs.inventoryReads;
    await tester.pump(const Duration(milliseconds: 100));
    expect(syncs.inventoryReads, afterExplicitRefresh, reason: 'an explicit refresh supersedes the queued read');
    provider.onWalUpdated();
    provider.clearUserData();
    await tester.pump(const Duration(milliseconds: 100));
    expect(syncs.inventoryReads, afterExplicitRefresh, reason: 'logout cancels queued work');
  });

  testWidgets('a completion burst costs one inventory refresh, and progress still advances', (tester) async {
    final wals = List<Wal>.generate(40, (i) {
      return Wal(
          timerStart: 1700000000 + i,
          codec: BleAudioCodec.opus,
          seconds: 30,
          status: WalStatus.miss,
          storage: WalStorage.disk);
    });
    final syncs = _Syncs(wals);
    final provider = SyncProvider(walService: _WalService(syncs), uploadGate: _gate(), startBackgroundSync: false);
    addTearDown(provider.dispose);
    await provider.initialized;
    late Future<void> sync;
    sync = provider.syncWals();
    await tester.pump();
    expect(syncs.entered.isCompleted, isTrue);
    var notifications = 0;
    provider.addListener(() => notifications++);
    syncs.inventoryReads = notifications = 0;

    // A reconcile pass over a large backlog delivers one completion per
    // recording fragment, then a single pass-end update.
    for (final wal in wals) {
      wal.status = WalStatus.synced; // the completion flipped it before the callback
      provider.onWalSynced(wal);
      await tester.pump(const Duration(milliseconds: 2));
    }
    provider.onWalUpdated();
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pump(const Duration(milliseconds: 100));
    expect(syncs.inventoryReads, 1, reason: 'N synced WALs must not cost N full inventory reads');
    expect(notifications, lessThanOrEqualTo(4),
        reason: 'one coalesced refresh publishes at most loading, completion and inventory');
    expect(provider.processedWalsCount, wals.length, reason: 'per-completion progress accounting survives coalescing');
    expect(provider.syncState.progress, greaterThan(0));

    syncs.finished.complete(null);
    await sync;
    await tester.pump(const Duration(milliseconds: 100));
  });

  /// A provider for an empty screen. Its pacing answer and background interval
  /// are handed in directly instead of being read from PostHog and the phone.
  SyncProvider offscreenProvider(_Syncs syncs, ValueNotifier<bool> foreground, {required bool pacingEnabled}) {
    BackgroundSyncPacingGate.readFlag = (_) => !pacingEnabled;
    addTearDown(() => BackgroundSyncPacingGate.readFlag = null);
    final provider = SyncProvider(
      walService: _WalService(syncs),
      uploadGate: _gate(),
      startBackgroundSync: false,
      foregroundState: foreground,
      backgroundPublishInterval: () => const Duration(minutes: 1),
    );
    addTearDown(provider.dispose);
    addTearDown(foreground.dispose);
    return provider;
  }

  testWidgets('a minute of background WAL events costs one inventory read and no loading flash', (tester) async {
    final syncs = _Syncs([]);
    final provider = offscreenProvider(syncs, ValueNotifier(false), pacingEnabled: true);
    await provider.initialized;
    var notifications = 0;
    provider.addListener(() => notifications++);
    syncs.inventoryReads = notifications = 0;
    final blocked = syncs.blockedRead = Completer<List<Wal>>();

    for (var second = 0; second < 59; second++) {
      provider.onWalUpdated();
      await tester.pump(const Duration(seconds: 1));
    }
    expect(syncs.inventoryReads, 0, reason: 'nobody is watching, so the refresh can wait');
    await tester.pump(const Duration(seconds: 1));
    expect(syncs.inventoryReads, 1, reason: 'a minute of events is one inventory read');
    expect(notifications, 0, reason: 'a background refresh sends no loading flash');
    syncs.blockedRead = null;
    blocked.complete([]);
    await tester.pump();
    expect(notifications, 1, reason: 'the finished refresh still publishes');

    for (var second = 0; second < 59; second++) {
      provider.onWalUpdated();
      await tester.pump(const Duration(seconds: 1));
    }
    expect(syncs.inventoryReads, 1, reason: 'the next minute of events is still being coalesced');
    await tester.pump(const Duration(seconds: 1));
    expect(syncs.inventoryReads, 2);
    expect(notifications, 2);
  });

  testWidgets('the foreground publishes at once what a background window was holding', (tester) async {
    final syncs = _Syncs([]);
    final foreground = ValueNotifier(false);
    final provider = offscreenProvider(syncs, foreground, pacingEnabled: true);
    await provider.initialized;
    syncs.inventoryReads = 0;

    provider.onWalUpdated();
    await tester.pump(const Duration(seconds: 30));
    expect(syncs.inventoryReads, 0, reason: 'half of a background window has elapsed');
    foreground.value = true;
    await tester.pump(const Duration(milliseconds: 100));
    expect(syncs.inventoryReads, 1, reason: 'a screen that just came back never waits out a background window');

    foreground.value = false;
    provider.onWalUpdated();
    await tester.pump(const Duration(seconds: 59));
    expect(syncs.inventoryReads, 1, reason: 'off screen again, the window is a minute again');
    await tester.pump(const Duration(seconds: 1));
    expect(syncs.inventoryReads, 2);
  });

  testWidgets('background sync progress publishes once a minute and catches up on return', (tester) async {
    final syncs = _Syncs([]);
    final foreground = ValueNotifier(false);
    final provider = offscreenProvider(syncs, foreground, pacingEnabled: true);
    await provider.initialized;
    late Future<void> sync;
    sync = provider.syncWals();
    await tester.pump();
    expect(syncs.entered.isCompleted, isTrue);
    var notifications = 0;
    provider.addListener(() => notifications++);
    void report(double percentage) => provider.onWalSyncedProgress(
          percentage,
          phase: SyncPhase.uploadingToCloud,
          speedKBps: 12,
          currentFile: 1,
          totalFiles: 10,
          uploadedBytes: 100,
          totalBytesToUpload: 1000,
        );
    report(0.1);
    await tester.pump();
    notifications = 0;

    for (var second = 1; second <= 30; second++) {
      report(0.1 + second / 1000);
      await tester.pump(const Duration(seconds: 1));
    }
    expect(notifications, 0, reason: 'progress on an empty screen publishes nothing for a minute');
    expect(provider.syncState.progress, closeTo(0.1 + 30 / 1000, 1e-9), reason: 'the state itself stays current');
    await tester.pump(const Duration(seconds: 30));
    expect(notifications, 1, reason: 'the window closes into a single publication');

    report(0.5);
    await tester.pump(const Duration(seconds: 20));
    expect(notifications, 1);
    foreground.value = true;
    expect(notifications, 2, reason: 'the first frame after return shows the progress the window held back');
    syncs.finished.complete(null);
    await sync;
  });

  testWidgets('the pacing kill switch keeps the 100 ms window off screen', (tester) async {
    final syncs = _Syncs([]);
    final provider = offscreenProvider(syncs, ValueNotifier(false), pacingEnabled: false);
    await provider.initialized;
    var notifications = 0;
    provider.addListener(() => notifications++);
    syncs.inventoryReads = notifications = 0;

    provider.onWalUpdated();
    await tester.pump(const Duration(milliseconds: 100));
    expect(syncs.inventoryReads, 1);
    expect(notifications, 2, reason: 'loading, then the finished refresh, exactly as before');
  });

  for (final semantics in [false, true]) {
    testWidgets('WAL event bursts coalesce before inventory work semantics=$semantics', (tester) async {
      final handle = semantics ? tester.ensureSemantics() : null;
      try {
        final syncs = _Syncs([]);
        final provider = SyncProvider(walService: _WalService(syncs), uploadGate: _gate(), startBackgroundSync: false);
        addTearDown(provider.dispose);
        await provider.initialized;
        var builds = 0;
        var notifications = 0;
        provider.addListener(() => notifications++);
        await tester.pumpWidget(ChangeNotifierProvider.value(
          value: provider,
          child: MaterialApp(
              home: IndexedStack(children: [
            for (final tab in ['Home', 'Tasks', 'Chat'])
              Consumer<SyncProvider>(builder: (context, sync, child) {
                builds++;
                return Text('$tab ${sync.allWals.length}');
              }),
          ])),
        ));
        syncs.inventoryReads = builds = notifications = 0;
        for (var event = 0; event < 20; event++) {
          provider.onWalUpdated();
          await tester.pump(const Duration(milliseconds: 10));
        }
        // Flush the trailing event window, including its provider delivery.
        await tester.pump(const Duration(milliseconds: 100));
        await tester.pump();
        debugPrint('GLOBAL walBurst semantics=$semantics events=20 durationMs=200 '
            'inventoryReads=${syncs.inventoryReads} notifications=$notifications tabConsumerBuilds=$builds');
        final reads = syncs.inventoryReads;
        final fanOut = builds;
        // Logout must invalidate a pending callback and disposal must cancel it.
        provider.onWalUpdated();
        provider.clearUserData();
        await tester.pump(const Duration(milliseconds: 100));
        expect(provider.allWals, isEmpty);
        await tester.pumpWidget(const SizedBox.shrink());
        expect(reads, lessThanOrEqualTo(2));
        expect(fanOut, lessThanOrEqualTo(6));
      } finally {
        handle?.dispose();
      }
    });

    testWidgets('repeated sync progress has no fan-out semantics=$semantics', (tester) async {
      final handle = semantics ? tester.ensureSemantics() : null;
      try {
        final syncs = _Syncs([]);
        final provider = SyncProvider(walService: _WalService(syncs), uploadGate: _gate(), startBackgroundSync: false);
        addTearDown(provider.dispose);
        await provider.initialized;
        late Future<void> sync;
        sync = provider.syncWals();
        await tester.pump();
        expect(syncs.entered.isCompleted, isTrue);
        var builds = 0;
        var notifications = 0;
        provider.addListener(() => notifications++);
        await tester.pumpWidget(ChangeNotifierProvider.value(
          value: provider,
          child: MaterialApp(
              home: IndexedStack(children: [
            for (final tab in ['Home', 'Tasks', 'Chat'])
              Consumer<SyncProvider>(builder: (context, sync, child) {
                builds++;
                return Text('$tab ${sync.syncState.progress}');
              }),
          ])),
        ));
        void report(double percentage, {double speed = 12, int current = 1}) => provider.onWalSyncedProgress(
              percentage,
              phase: SyncPhase.uploadingToCloud,
              speedKBps: speed,
              currentFile: current,
              totalFiles: 10,
              uploadedBytes: 100,
              totalBytesToUpload: 1000,
            );
        report(0.4);
        await tester.pump();
        builds = notifications = 0;
        for (var i = 0; i < 20; i++) {
          report(0.4);
          await tester.pump();
        }
        debugPrint('GLOBAL identicalProgress semantics=$semantics events=20 '
            'notifications=$notifications tabConsumerBuilds=$builds');
        final duplicateNotifications = notifications;
        final duplicateBuilds = builds;
        // Scalar state stays current even before its next UI publication. File
        // and phase transitions must publish immediately.
        report(0.5);
        expect(provider.syncState.progress, 0.5);
        report(0.5, speed: 20);
        expect(provider.syncState.speedKBps, 20);
        report(0.5, speed: 20, current: 2);
        expect(notifications, greaterThan(duplicateNotifications));
        await tester.pump(const Duration(milliseconds: 100));
        builds = notifications = 0;
        for (var event = 1; event <= 20; event++) {
          report(0.5 + event / 1000, speed: 20, current: 2);
          await tester.pump(const Duration(milliseconds: 10));
        }
        await tester.pump(const Duration(milliseconds: 100));
        await tester.pump();
        final progressNotifications = notifications;
        final progressBuilds = builds;
        debugPrint('GLOBAL changingProgress semantics=$semantics events=20 durationMs=200 '
            'notifications=$notifications tabConsumerBuilds=$builds');
        final beforePhase = notifications;
        provider.onWalSyncedProgress(0.6, phase: SyncPhase.waitingForInternet);
        expect(notifications, beforePhase + 1);
        provider.onWalSyncedProgress(1, phase: SyncPhase.waitingForInternet);
        expect(notifications, beforePhase + 2, reason: 'completion publishes without waiting for a timer');
        provider.onWalSyncedProgress(0.9, phase: SyncPhase.waitingForInternet);
        syncs.finished.complete(null);
        await sync;
        expect(provider.syncState.isCompleted, isTrue);
        final afterCompletion = notifications;
        await tester.pump(const Duration(milliseconds: 100));
        expect(notifications, afterCompletion, reason: 'terminal state cancels a pending progress publication');
        await tester.pumpWidget(const SizedBox.shrink());
        expect(duplicateNotifications, 0);
        expect(duplicateBuilds, 0);
        expect(progressNotifications, lessThanOrEqualTo(2));
        expect(progressBuilds, lessThanOrEqualTo(6));
      } finally {
        handle?.dispose();
      }
    });

    testWidgets('progress inventory refresh reuses order with semantics=$semantics', (tester) async {
      final handle = semantics ? tester.ensureSemantics() : null;
      try {
        final wals = List.generate(6000, (i) => _CountingWal(1700000000 + (i * 7919) % 6000));
        final syncs = _Syncs(wals);
        final provider = SyncProvider(walService: _WalService(syncs), uploadGate: _gate(), startBackgroundSync: false);
        addTearDown(provider.dispose);
        await provider.initialized;
        var shellBuilds = 0;
        // Three mounted tab consumers model broad listeners. This is an explicit
        // fan-out probe, not a timing or full production-shell measurement.
        await tester.pumpWidget(ChangeNotifierProvider.value(
          value: provider,
          child: MaterialApp(
            home: IndexedStack(children: [
              for (final tab in ['Home', 'Tasks', 'Chat'])
                Consumer<SyncProvider>(builder: (context, sync, child) {
                  shellBuilds++;
                  return Text('$tab ${sync.displaySortedWals.length}');
                }),
            ]),
          ),
        ));
        final initial = provider.displaySortedWals;
        var prior = initial;
        var orderDerivations = 0;
        for (final wal in wals) {
          wal.reads = 0;
        }
        shellBuilds = 0;
        for (var event = 0; event < 20; event++) {
          // Production reuses membership snapshots across progress updates;
          // mutations to a WAL still notify the incremental derived views.
          wals.first.syncSpeedKBps = event.toDouble();
          await provider.refreshWals();
          await tester.pump();
          final sorted = provider.displaySortedWals;
          if (!identical(sorted, prior)) orderDerivations++;
          prior = sorted;
        }
        final keyReads = wals.fold<int>(0, (n, wal) => n + wal.reads);
        debugPrint('GLOBAL inventory semantics=$semantics refreshes=20 rows=6000 '
            'orderDerivations=$orderDerivations sortKeyReads=$keyReads tabConsumerBuilds=$shellBuilds');
        expect(orderDerivations, 0, reason: 'progress does not change inventory order');
        expect(keyReads, lessThanOrEqualTo(6000 * 20), reason: 'one linear cache validation per inventory refresh');

        // Cache must still invalidate for mutable sort keys, additions, removals
        // and replacement objects, even when the number of rows stays the same.
        final changed = wals.first;
        changed.timerStart = 1900000000;
        await provider.refreshWals();
        expect(provider.displaySortedWals.first, same(changed));
        wals[0] = _CountingWal(2000000000);
        await provider.refreshWals();
        expect(provider.displaySortedWals.first, same(wals.first));
        wals.removeAt(0);
        await provider.refreshWals();
        expect(provider.displaySortedWals.length, 5999);
        wals.add(_CountingWal(2100000000));
        await provider.refreshWals();
        expect(provider.displaySortedWals.first, same(wals.last));
        // Status partitions remain independently invalidated.
        wals.first.status = WalStatus.corrupted;
        await provider.refreshWals();
        expect(provider.corruptedWals, contains(wals.first));
        expect(provider.syncedWals, isNot(contains(wals.first)));
        await tester.pumpWidget(const SizedBox.shrink());
      } finally {
        handle?.dispose();
      }
    });
  }
}
