import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';

// With a third-party transcription provider selected (or Auto-Sync switched off) the app never
// uploads phone-held recordings by itself. The sync screens must say so instead of "Waiting to
// sync", and keep the existing Sync action and its confirmation.

const _status = 'Automatic upload off';
const _customLine =
    'Automatic upload is off because you use your own transcription provider. Sync sends these recordings to Omi.';
const _autoSyncLine = 'Automatic upload is off because Auto-Sync is turned off. Sync sends these recordings to Omi.';

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals, {this.syncing = false});
  final List<Wal> wals;
  final bool syncing;
  @override
  SyncState get syncState => syncing ? const SyncState(status: SyncStatus.syncing) : const SyncState();
  @override
  bool get isRateLimited => false;
  @override
  bool get isSyncing => syncing;
  @override
  double? get syncSpeedKBps => null;
  @override
  double get walsSyncedProgress => 0;
  @override
  bool get isSdCardSyncing => false;
  @override
  String? get syncError => null;
  @override
  Wal? get failedWal => null;
  @override
  bool get isLoadingWals => false;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get uploadedWals => wals.where((w) => w.status == WalStatus.uploaded).toList();
  @override
  List<Wal> get missingWals => wals.where((w) => w.status == WalStatus.miss).toList();
  @override
  int get missingWalsInSeconds => missingWals.fold(0, (sum, wal) => sum + wal.seconds);
  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds =>
      (doneSeconds: 0, totalSeconds: 0, tracked: true);
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  int get needsAttentionWalsCount => 0;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(const []);
  @override
  bool get syncCompleted => false;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  int get pendingStatusCount => missingWals.length + uploadedWals.length;
  @override
  int get syncedStatusCount => 0;
  @override
  int get corruptedStatusCount => 0;
  @override
  List<Wal> get filteredByStatusWals => [...missingWals, ...uploadedWals];
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) => wals
      .where((w) => (w.syncDisplayState == WalSyncDisplayState.synced) == (filter == WalDisplayFilter.synced))
      .toList();
  @override
  Future<void> refreshWals() async {}
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Device extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;
  @override
  String get currentFirmwareVersion => 'Unknown';
  @override
  bool get isConnected => true;
  @override
  Future<void> refreshRingStorageStatus() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User extends ChangeNotifier implements UserProvider {
  @override
  bool get privateCloudSyncEnabled => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

final _today = DateTime.now();
final _now = DateTime(_today.year, _today.month, _today.day, 12);

Wal _phone(int ago, {int seconds = 600, WalStorage storage = WalStorage.disk}) => Wal(
      timerStart: _now.subtract(Duration(seconds: ago)).millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: WalStatus.miss,
      storage: storage,
      device: 'synthetic',
    );

/// A third-party provider: the provider name is never read by the screens.
final _customStt = {
  'customSttConfig': jsonEncode({'provider': 'deepgramLive'})
};
const _autoSyncOff = {'autoSyncOfflineRecordings': false};

Future<void> _pump(WidgetTester tester, Widget page, Map<String, Object> prefs,
    {List<Wal>? recordings, bool syncing = false}) async {
  SharedPreferences.setMockInitialValues(prefs);
  await SharedPreferencesUtil.init();
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final sync = _Sync(recordings ?? [_phone(1800), _phone(3 * 3600)], syncing: syncing);
  final device = _Device(), user = _User();
  addTearDown(sync.dispose);
  addTearDown(device.dispose);
  addTearDown(user.dispose);
  await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<DeviceProvider>.value(value: device),
        ChangeNotifierProvider<UserProvider>.value(value: user),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(),
        home: page,
      )));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
}

Future<OnTheWayPage> _onTheWay() async {
  final store = PendingWorkStore(
      loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
      loadPending: () async =>
          const ApiSuccess(PendingWorkSnapshot(enabled: true, attentionUnseenCount: 0, items: [])));
  addTearDown(store.dispose);
  await store.refresh();
  return OnTheWayPage(clock: () => _now, pendingWork: store, multiFileSync: true);
}

void main() {
  group('Offline Sync, custom transcription provider', () {
    testWidgets('rows say automatic upload is off, the line says why, and Sync still confirms', (tester) async {
      await _pump(tester, const AutoSyncPage(), _customStt);
      expect(find.text('Waiting to sync'), findsNothing);
      expect(find.text(_status), findsNWidgets(2));
      expect(find.text(_customLine), findsOneWidget);
      expect(find.textContaining('ready to sync'), findsOneWidget);

      // The existing Sync action and its existing confirmation: nothing new to tap.
      await tester.tap(find.text('Sync'));
      await tester.pumpAndSettle();
      expect(find.text('Sync uses Omi transcription'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('the single-file page says the same', (tester) async {
      await _pump(tester, const SyncPage(), _customStt);
      expect(find.text('Waiting to sync'), findsNothing);
      expect(find.text(_status), findsNWidgets(2));
      expect(find.text(_customLine), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a backup copy and audio still on the device keep their own status', (tester) async {
      final copy = _phone(7200)..conversationId = 'conv-1';
      await _pump(tester, const AutoSyncPage(), _customStt,
          recordings: [_phone(1800), copy, _phone(5400, storage: WalStorage.sdcard)]);
      expect(find.text(_status), findsOneWidget);
      expect(find.text('On this phone'), findsOneWidget);
      expect(find.text('On your device'), findsOneWidget);
      expect(find.text('Waiting to sync'), findsNothing);
    });

    testWidgets('audio still on the device says where it is on the single-file page', (tester) async {
      await _pump(tester, const SyncPage(), _customStt,
          recordings: [_phone(1800), _phone(5400, storage: WalStorage.sdcard)]);
      expect(find.text(_status), findsOneWidget);
      expect(find.text('On your device'), findsOneWidget);
      expect(find.text('Waiting to sync'), findsNothing);
    });

    testWidgets('while a Sync runs, the recordings behind it wait to sync and the line is gone', (tester) async {
      final uploading = _phone(1800)
        ..isSyncing = true
        ..syncStartedAt = DateTime.now();
      for (final page in <Widget>[const AutoSyncPage(), const SyncPage()]) {
        await _pump(tester, page, _customStt, recordings: [uploading, _phone(3 * 3600)], syncing: true);
        expect(find.text(_status), findsNothing, reason: '$page');
        expect(find.textContaining('Automatic upload is off'), findsNothing, reason: '$page');
        expect(find.text('Waiting to sync'), findsWidgets, reason: '$page');
        await tester.pumpWidget(const SizedBox.shrink());
      }
    });

    testWidgets('On the Way does not claim it uploads by itself, and names no button it lacks', (tester) async {
      await _pump(tester, await _onTheWay(), _customStt);
      expect(find.textContaining('Uploads by itself'), findsNothing);
      expect(find.textContaining('Sync sends'), findsNothing);
      expect(find.text(_status), findsOneWidget);
      expect(find.text('Next'), findsNothing);
      expect(find.text('Queued'), findsNothing);
      expect(tester.takeException(), isNull);
    });
  });

  group('Offline Sync, Auto-Sync switched off', () {
    testWidgets('rows and the line name the switch', (tester) async {
      await _pump(tester, const AutoSyncPage(), _autoSyncOff);
      expect(find.text('Waiting to sync'), findsNothing);
      expect(find.text(_status), findsNWidgets(2));
      expect(find.text(_autoSyncLine), findsOneWidget);
      expect(find.text(_customLine), findsNothing);
    });
  });

  group('Offline Sync, Omi transcription (unchanged)', () {
    testWidgets('rows wait to sync and there is no line', (tester) async {
      await _pump(tester, const AutoSyncPage(), const {});
      expect(find.text('Waiting to sync'), findsNWidgets(2));
      expect(find.text(_status), findsNothing);
      expect(find.textContaining('Automatic upload is off'), findsNothing);

      await tester.pumpWidget(const SizedBox.shrink());
      await _pump(tester, const SyncPage(), const {});
      expect(find.text('Waiting to sync'), findsNWidgets(2));
      expect(find.textContaining('Automatic upload is off'), findsNothing);
    });

    testWidgets('On the Way still uploads by itself', (tester) async {
      await _pump(tester, await _onTheWay(), const {});
      expect(find.textContaining('Uploads by itself'), findsOneWidget);
      expect(find.text('Next'), findsOneWidget);
      expect(find.textContaining('Automatic upload'), findsNothing);
    });

    testWidgets('no line when nothing is waiting on the phone', (tester) async {
      await _pump(tester, const AutoSyncPage(), _customStt, recordings: const []);
      expect(find.textContaining('Automatic upload is off'), findsNothing);
    });
  });
}
