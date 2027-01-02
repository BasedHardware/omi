import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/pages/settings/device/device_catching_up_card.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Service extends Fake implements IWalService {
  final rows = <Wal>[];
  @override
  dynamic getSyncs() => this;
  Future<List<Wal>> getAllWals() async => List.of(rows);
  @override
  void subscribe(IWalServiceListener subscription, Object context) {}
  @override
  void unsubscribe(Object context) {}
}

class _Monitor extends CaptureWedgeMonitor {
  _Monitor({super.now})
      : super(
            featureGate: () async => true,
            track: (_, __) {},
            bleRetry: (_) async {},
            appBuild: () => '1',
            platform: () => 'ios');
  late CaptureStallSnapshot latest;
  @override
  Future<void> observeCaptureStall(CaptureStallSnapshot snapshot) async => latest = snapshot;
  late ({int count, DateTime? oldest, int seconds}) backlog;
  @override
  void observeWalBacklog({required int pendingCount, required DateTime? oldestPendingAt, int pendingSeconds = 0}) {
    backlog = (count: pendingCount, oldest: oldestPendingAt, seconds: pendingSeconds);
    super.observeWalBacklog(
        pendingCount: pendingCount, oldestPendingAt: oldestPendingAt, pendingSeconds: pendingSeconds);
  }
}

class _Row extends Wal {
  _Row(int i)
      : super(
            timerStart: 1700000000 + i * 10,
            seconds: 10,
            codec: BleAudioCodec.opus,
            status: WalStatus.miss,
            storage: WalStorage.disk,
            device: 'phone');

  static int secondsReads = 0;
  @override
  int get seconds {
    secondsReads++;
    return super.seconds;
  }

  static int startReads = 0;
  @override
  int get timerStart {
    startReads++;
    return super.timerStart;
  }
}

class _User extends ChangeNotifier implements UserProvider {
  @override
  bool get privateCloudSyncEnabled => false;
  @override
  bool get privateCloudSyncKnown => true;
  @override
  bool get privateCloudSyncSaving => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Device extends ChangeNotifier implements DeviceProvider {
  @override
  String get currentFirmwareVersion => 'Unknown';
  @override
  bool get isConnected => false;
  @override
  Future<void> refreshRingStorageStatus() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Uploading extends SyncProvider {
  _Uploading(_Service service, _Monitor monitor)
      : super(walService: service, startBackgroundSync: false, captureWedgeMonitor: monitor);
  @override
  SyncState get syncState => const SyncState(status: SyncStatus.syncing, phase: SyncPhase.uploadingToCloud);
  @override
  bool get isSyncing => true;
  @override
  bool get isPendantTransferActive => false;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.synced;
  void progress() => notifyListeners();
}

class _Item {
  _Item(this.id, [this.retry = 0]);
  String id;
  int retry;
}

CaptureStallSnapshotBuilder<T> _builder<T>(String Function(T) idOf, int Function(T) retryOf,
        [String Function(T)? statusOf]) =>
    CaptureStallSnapshotBuilder<T>(
      idOf: idOf,
      statusOf: statusOf ?? (_) => 'miss',
      statusNameOf: statusOf ?? (_) => 'miss',
      retryCountOf: retryOf,
      isOnConnectedDevice: (_, __) => false,
      secondsOf: (_) => 0,
      deviceSlotOf: (_) => '',
      storageOffsetOf: (_) => 0,
      downloadFractionOf: (_) => null,
    );

Map<String, String> _phoneStates<T>(CaptureStallSnapshotBuilder<T> builder, [List<T>? items]) => Map.of(builder.build(
    phoneItems: items,
    phonePendingSeconds: 0,
    hasNetwork: true,
    connectedDeviceId: null,
    missingItems: const []).phoneWalStates);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('Settings and the Pending chip exclude processing, held audio and saved copies', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final waiting = _Row(0)..seconds = 16 * 60;
    final processing = _Row(1)
      ..status = WalStatus.uploaded
      ..uploadedAt = now
      ..seconds = 25 * 60;
    final service = _Service()..rows.addAll([waiting, processing]);
    final monitor = _Monitor();
    final provider = _Uploading(service, monitor);
    addTearDown(monitor.dispose);
    addTearDown(provider.dispose);
    await provider.initialized;

    Future<void> check(int minutes) async {
      await provider.refreshWals();
      final pending = pendingWorkRows(service.rows).where((w) => !walIsConversationCopy(w));
      expect(walSeconds(pending), minutes * 60);
      final phone = waiting.status == WalStatus.miss ? 16 * 60 : 0;
      expect(provider.missingWalsInSeconds, phone);
      expect(provider.audioBacklog.phoneSeconds, phone);
    }

    await check(41);
    service.rows.addAll([
      _Row(1)..storage = WalStorage.sdcard,
      _Row(2)..conversationId = 'saved',
      _Row(3)..noteRecordWait(nowSeconds: now, longestServerHint: false),
      _Row(4)..status = WalStatus.synced,
      _Row(5)..onDeviceOnly = true,
    ]);
    await check(41);
    processing.serverHeld = true;
    await check(16);
    processing.serverHeld = false;
    processing.uploadedAt = now - 90000;
    await check(catchUpStaleHandleOff ? 41 : 16);
    processing.jobPendingConfirmedAt = now;
    await check(41);
    processing.status = WalStatus.synced;
    await check(16);
    waiting.status = WalStatus.synced;
    await check(0);
  });

  for (final size in [20, 6800]) {
    testWidgets('$size WALs: Settings skips sorting and upload progress reuses the Sync page snapshot', (tester) async {
      SharedPreferences.setMockInitialValues({'autoSyncOfflineRecordings': true});
      await SharedPreferencesUtil.init();
      final service = _Service()..rows.addAll(List.generate(size, (i) => _Row(i)..timerStart = 1735689600 + 10 * i));
      final monitor = _Monitor();
      final provider = _Uploading(service, monitor);
      final user = _User();
      addTearDown(monitor.dispose);
      addTearDown(provider.dispose);
      addTearDown(user.dispose);
      await provider.initialized;
      await provider.refreshWals();
      final views = provider.derivedWals;
      _Row.startReads = 0;
      expect(provider.missingWalsInSeconds, size * 10);
      final pending = views.pendingMembers;
      expect(pending, hasLength(size));
      expect(_Row.startReads, 0);
      expect(views.missingMaterializedForTesting, isFalse);
      _Row.secondsReads = 0;
      expect(provider.missingWalsInSeconds, size * 10);
      expect(_Row.secondsReads, 0);

      var notifications = 0;
      provider.addListener(() => notifications++);
      service.rows.add(_Row(size)..status = WalStatus.synced);
      await provider.refreshWals();
      expect(notifications, 1);
      expect(provider.derivedWals.pendingMembers, same(pending));
      service.rows.first.conversationId = 'saved';
      expect(provider.missingWalsInSeconds, (size - 1) * 10);
      service.rows.last.seconds = 15;
      expect(provider.missingWalsInSeconds, (size - 1) * 10);

      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<SyncProvider>.value(value: provider),
          ChangeNotifierProvider<UserProvider>.value(value: user),
          ChangeNotifierProvider<DeviceProvider>(create: (_) => _Device()),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          theme: buildOmiTheme(),
          home: const AutoSyncPage(),
        ),
      ));
      await tester.pump();
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      expect(find.text('Pending · ${OmiDuration.compact((size - 1) * 10, l)}'), findsOneWidget,
          reason: 'the saved copy is not counted');
      // The Synced tab has no row for the 6800-file recording, whose own length is read per tick.
      await tester.tap(find.text(l.synced));
      await tester.pump();
      _Row.startReads = _Row.secondsReads = 0;
      provider.progress();
      await tester.pump();
      expect(_Row.startReads, lessThan(16));
      // Three plain sums over the files (run progress, card amounts, storage), two reads each; nothing more.
      expect(_Row.secondsReads, lessThan(6 * size + 16));
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  test('one flush publishes once and only updates changed backlog and phone entries', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final service = _Service()..rows.addAll(List.generate(6800, _Row.new));
    final monitor = _Monitor();
    final provider = SyncProvider(walService: service, startBackgroundSync: false, captureWedgeMonitor: monitor);
    addTearDown(monitor.dispose);
    addTearDown(provider.dispose);
    await provider.initialized;
    await provider.refreshWals();
    final before = monitor.latest.phoneWalStates;
    final detector = CaptureStallDetector();
    final now = DateTime.utc(2026, 12, 6);
    detector.evaluate(monitor.latest, now);
    final notifications = <bool>[];
    provider.addListener(() => notifications.add(provider.isLoadingWals));
    service.rows.add(_Row(6900));
    _Row.startReads = 0;
    await provider.refreshWals();
    expect(notifications, [false]);
    // One minimum scan and one comparison against each frozen fragment.
    // A full sort would also read both starts for every comparison.
    expect(_Row.startReads, lessThan(3 * service.rows.length));
    expect(provider.derivedWals.missingMaterializedForTesting, isFalse);
    expect(provider.backlogChangesForTesting, 1);
    expect(provider.stallBuilderForTesting.entriesCopiedForTesting, lessThan(200));
    expect(monitor.backlog.count, 2);
    expect(monitor.backlog.seconds, 68010);
    expect(before.length, 6800);
    final appended = monitor.latest.phoneWalStates;
    expect(appended.length, 6801);
    detector.evaluate(monitor.latest, now.add(const Duration(minutes: 1)));
    expect(detector.clocks?.phoneProgressAt, now);
    final middle = service.rows[3000];
    middle.retryCount++;
    await provider.refreshWals();
    expect(provider.backlogChangesForTesting, 0);
    expect(provider.stallBuilderForTesting.entriesCopiedForTesting, lessThan(200));
    expect(appended[middle.id], 'miss:0');
    expect(monitor.latest.phoneWalStates[middle.id], 'miss:1');
    detector.evaluate(monitor.latest, now.add(const Duration(minutes: 2)));
    expect(detector.clocks?.phoneProgressAt, now.add(const Duration(minutes: 2)));
    middle.status = WalStatus.synced;
    await provider.refreshWals();
    expect(provider.backlogChangesForTesting, 1);
    expect(provider.stallBuilderForTesting.entriesCopiedForTesting, lessThan(200));
    expect(monitor.latest.phoneWalStates.containsKey(middle.id), isFalse);
    detector.evaluate(monitor.latest, now.add(const Duration(minutes: 3)));
    expect(detector.clocks?.phoneProgressAt, now.add(const Duration(minutes: 3)));
    expect(appended[middle.id], 'miss:0');

    final elapsed = <int>[];
    for (var i = 0; i < 30; i++) {
      service.rows.add(_Row(6901 + i));
      final timer = Stopwatch()..start();
      await provider.refreshWals();
      elapsed.add(timer.elapsedMicroseconds);
    }
    elapsed.sort();
    debugPrint('6800 WAL append refresh (us): median ${elapsed[15]}, p90 ${elapsed[26]}');
  });

  test('out-of-order insertion, bridging, mutation and removal match recording blocks', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final service = _Service();
    final monitor = _Monitor();
    final provider = SyncProvider(walService: service, startBackgroundSync: false, captureWedgeMonitor: monitor);
    addTearDown(monitor.dispose);
    addTearDown(provider.dispose);
    await provider.initialized;
    Future<void> check() async {
      await provider.refreshWals();
      final newest = service.rows.toList()..sort((a, b) => b.timerStart.compareTo(a.timerStart));
      expect(monitor.backlog.count, groupRecordingBlocks(newest).length);
    }

    final bridge = _Row(13);
    service.rows.addAll([_Row(26), _Row(0), _Row(12)..device = 'other']);
    await check();
    service.rows.add(bridge);
    await check();
    bridge.seconds = 9;
    await check();
    bridge.timerStart++;
    await check();
    bridge.device = 'other';
    await check();
    service.rows.clear();
    await check();
    service.rows.add(_Row(3));
    await check();
  });

  test('missing seconds equal a full fold across inserts, conversation copies, mutations and removals', () {
    final rows = List.generate(40, _Row.new);
    final views = WalDerivedViews(rows);
    addTearDown(views.dispose);
    void check() {
      views.sync(rows);
      final fold =
          rows.fold(0, (sum, w) => w.status != WalStatus.miss || walIsConversationCopy(w) ? sum : sum + w.seconds);
      expect(views.pendingNonConversationSeconds, fold);
      expect(views.pendingNonConversationSeconds,
          views.missingMembers.fold(0, (sum, w) => walIsConversationCopy(w) ? sum : sum + w.seconds));
    }

    check();
    rows.add(_Row(50)..seconds = 7);
    check();
    rows[3].conversationId = 'saved';
    check();
    rows[3].conversationId = null;
    check();
    rows[4]
      ..storage = WalStorage.sdcard
      ..conversationId = 'saved'; // An on-device row is never a conversation copy.
    check();
    rows[5].seconds = 33;
    check();
    rows[6].status = WalStatus.synced;
    check();
    rows[6].status = WalStatus.miss;
    check();
    rows.removeAt(8);
    check();
    rows.removeRange(0, 10);
    check();
    rows.clear();
    check();
  });

  test('draining a 6800-WAL backlog one upload at a time matches a full rescan with O(1) work per tick', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    // Three devices, gaps every 37 rows, mixed lengths and retries, so blocks, minimum and states all move.
    final service = _Service()
      ..rows.addAll(List.generate(6800, (i) {
        final row = _Row(i)
          ..timerStart = 1735689600 + i * 10 + (i ~/ 37) * 3600
          ..seconds = i % 11
          ..device = 'phone${i % 3}';
        if (i % 5 == 0) row.retryCount = i % 4;
        return row;
      }));
    final observedAt = DateTime.utc(2026, 12, 27);
    final monitor = _Monitor(now: () => observedAt);
    final provider = SyncProvider(walService: service, startBackgroundSync: false, captureWedgeMonitor: monitor);
    addTearDown(monitor.dispose);
    addTearDown(provider.dispose);
    await provider.initialized;

    void expectFullScanParity() {
      final eligible = service.rows
          .where((w) => w.status == WalStatus.miss && w.processing == WalProcessing.cloud && w.movingToCloud)
          .toList();
      final newest = eligible.toList()..sort((a, b) => b.timerStart.compareTo(a.timerStart));
      expect(monitor.backlog.count, groupRecordingBlocks(newest).length);
      expect(monitor.backlog.oldest, eligible.isEmpty ? null : observedAt);
      expect(monitor.backlog.seconds, eligible.fold(0, (sum, w) => w.seconds > 0 ? sum + w.seconds : sum));
      expect(Map.of(monitor.latest.phoneWalStates), {for (final w in eligible) w.id: 'miss:${w.retryCount}'});
      expect(monitor.latest.phoneWalStates.length, eligible.length);
    }

    await provider.refreshWals();
    expectFullScanParity();
    final visited = provider.refreshRowsVisitedForTesting;
    expect(visited, greaterThanOrEqualTo(6800));
    for (var i = 0; i < 30; i++) {
      // Uploads finish oldest first (the minimum moves), mid-backlog, or the row leaves the inventory.
      final row = service.rows[i.isEven ? 0 : (i * 211) % service.rows.length];
      if (i % 3 == 0) {
        service.rows.remove(row);
      } else {
        row.status = WalStatus.uploaded;
        if (i % 3 == 1) service.rows.remove(row);
      }
      if (i % 7 == 0) service.rows[100 + i].retryCount++;
      await provider.refreshWals();
      expectFullScanParity();
      expect(provider.backlogChangesForTesting, lessThan(3));
      expect(provider.stallBuilderForTesting.entriesCopiedForTesting, lessThan(200));
    }
    // A full rescan per tick would visit 30 * 6800 rows.
    expect(provider.refreshRowsVisitedForTesting - visited, lessThan(200));
  });

  test('6800 WALs with 10 duplicate-id pairs drain one upload at a time without a full phone-state rebuild', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final rows = List.generate(6800, _Row.new);
    // Ten late rows reuse an earlier row's device and start, so each pair shares one id.
    for (var k = 0; k < 10; k++) {
      rows[6790 + k].timerStart = rows[1001 + 500 * k].timerStart;
    }
    final pairs = [for (var k = 0; k < 10; k++) (rows[1001 + 500 * k], rows[6790 + k])];
    final shared = {for (final (a, _) in pairs) a.id};
    expect(shared, hasLength(10));
    expect(pairs.every((p) => p.$1.id == p.$2.id), isTrue);
    final service = _Service()..rows.addAll(rows);
    final monitor = _Monitor();
    final provider = SyncProvider(walService: service, startBackgroundSync: false, captureWedgeMonitor: monitor);
    addTearDown(monitor.dispose);
    addTearDown(provider.dispose);
    await provider.initialized;

    void expectFreshBuildParity() {
      final eligible = [
        for (final w in provider.derivedWals.missingMembers)
          if (w.processing == WalProcessing.cloud && w.movingToCloud) w
      ];
      final fresh = _builder<Wal>((w) => w.id, (w) => w.retryCount, (w) => w.status.name);
      expect(Map.of(monitor.latest.phoneWalStates), _phoneStates(fresh, eligible));
      expect(monitor.latest.phoneWalStates.length, eligible.map((w) => w.id).toSet().length);
    }

    await provider.refreshWals();
    expectFreshBuildParity();
    final builder = provider.stallBuilderForTesting;
    final rebuilds = builder.phoneRebuildsForTesting;
    final drained = rows.where((w) => !shared.contains(w.id)).toList();
    for (var i = 0; i < 30; i++) {
      final row = drained[(i * 211) % drained.length];
      if (i.isEven) {
        service.rows.remove(row);
      } else {
        row.status = WalStatus.uploaded;
      }
      await provider.refreshWals();
      expectFreshBuildParity();
      expect(builder.entriesCopiedForTesting, lessThan(200));
    }
    // Every tick took the delta: unrelated shared ids no longer force a rebuild.
    expect(builder.phoneRebuildsForTesting, rebuilds);

    // A changed pair member falls back once and keeps the full build's last-wins state.
    final (first, second) = pairs.first;
    second.retryCount = 1;
    await provider.refreshWals();
    expect(builder.phoneRebuildsForTesting, rebuilds + 1);
    expectFreshBuildParity();
    expect(provider.derivedWals.isMissing(second), isTrue);
    service.rows.remove(second);
    await provider.refreshWals();
    expect(builder.phoneRebuildsForTesting, rebuilds + 2);
    expectFreshBuildParity();
    expect(monitor.latest.phoneWalStates[first.id], 'miss:${first.retryCount}');
    // The survivor now owns its id alone, so its next change is a delta again.
    first.retryCount++;
    await provider.refreshWals();
    expect(builder.phoneRebuildsForTesting, rebuilds + 2);
    expectFreshBuildParity();
  });

  test('a phone-state delta falls back only when a changed item touches a shared id, keeping last-wins', () {
    final a1 = _Item('x'), b = _Item('y'), a2 = _Item('x', 1), c = _Item('z');
    final builder = _builder<_Item>((i) => i.id, (i) => i.retry);
    var items = [a1, b, a2, c];
    bool phone(_Item i) => items.contains(i);
    void expectParity() =>
        expect(_phoneStates(builder), _phoneStates(_builder<_Item>((i) => i.id, (i) => i.retry), items));

    expect(_phoneStates(builder, items), {'x': 'miss:1', 'y': 'miss:0', 'z': 'miss:0'});
    final rebuilds = builder.phoneRebuildsForTesting;
    // Unrelated items update in place, add and leave around the shared id.
    c.retry = 4;
    expect(builder.applyPhoneDelta([c], phone), isTrue);
    expectParity();
    final d = _Item('w');
    items = [a1, b, a2, c, d];
    expect(builder.applyPhoneDelta([d], phone), isTrue);
    items = [a1, a2, c, d];
    expect(builder.applyPhoneDelta([b], phone), isTrue);
    expectParity();
    expect(builder.phoneRebuildsForTesting, rebuilds);

    // Changing, removing or joining a shared id needs list order: nothing changes until a build.
    final before = _phoneStates(builder);
    a2.retry = 2;
    expect(builder.applyPhoneDelta([a2], phone), isFalse);
    a1.retry = 5;
    expect(builder.applyPhoneDelta([a1], phone), isFalse);
    d.id = 'x';
    expect(builder.applyPhoneDelta([d], phone), isFalse);
    expect(_phoneStates(builder), before);
    d.id = 'w';
    items = [a1, c, d];
    expect(builder.applyPhoneDelta([a2], phone), isFalse);
    expect(_phoneStates(builder, items), {'x': 'miss:5', 'z': 'miss:4', 'w': 'miss:0'});
    expectParity();

    // Taking another item's unique id, or two changed items claiming one id, also falls back.
    c.id = 'w';
    expect(builder.applyPhoneDelta([c], phone), isFalse);
    c.id = 'v';
    d.id = 'v';
    expect(builder.applyPhoneDelta([c, d], phone), isFalse);
    d.id = 'w';
    // A unique id moving to a fresh one is a delta.
    expect(builder.applyPhoneDelta([c], phone), isTrue);
    a1.retry = 6;
    expect(builder.applyPhoneDelta([a1], phone), isTrue);
    expect(_phoneStates(builder), {'x': 'miss:6', 'v': 'miss:4', 'w': 'miss:0'});
    expectParity();
  });

  test('the catch-up span over 60 days of history equals sorting every span', () {
    final first = DateTime(2026, 10, 1, 8).millisecondsSinceEpoch ~/ 1000;
    final rows = <Wal>[];
    for (var i = 0; i < 6800; i++) {
      // ~113 recordings a day over 60 days, out of order, some crossing midnight; the last day ends
      // with a contiguous run behind a gap.
      final day = (i * 7919) % 60;
      final start = first + day * 86400 + (i % 113) * 450 + (i % 4) * 60;
      rows.add(_Row(i)
        ..timerStart = start
        ..seconds = 60 + (i % 9) * 30);
    }
    final now = DateTime.fromMillisecondsSinceEpoch((first + 61 * 86400) * 1000);
    final expected = pendingCatchUpSpan([
      for (final w in rows)
        (
          DateTime.fromMillisecondsSinceEpoch(w.timerStart * 1000),
          DateTime.fromMillisecondsSinceEpoch(w.timerStart * 1000).add(Duration(seconds: w.seconds))
        )
    ]);
    final local = deviceCatchUpLocal(rows, now: now, alreadyCollapsed: true);
    expect(expected.$1, isNotNull);
    expect((local.start, local.end), expected);
    expect(local.pendingSeconds, rows.fold(0, (sum, w) => sum + w.seconds));
    // Ascending input moves the latest day forward on every row; reversed never does.
    for (final order in [rows.toList()..sort((a, b) => a.timerStart.compareTo(b.timerStart)), rows.reversed.toList()]) {
      final span = deviceCatchUpLocal(order, now: now, alreadyCollapsed: true);
      expect((span.start, span.end), expected);
    }
  });
}
