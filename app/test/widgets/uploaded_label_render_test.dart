import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/pages/conversations/widgets/sync_details_sheet.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';

import '../helpers/render_shells.dart';

/// Every sync surface while uploaded recordings wait for an answer: the phone knows they were
/// uploaded, not that anything is transcribing them. `--dart-define=OMI_RENDER_OUTPUT=<dir>`
/// writes the PNGs.
class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals);
  final List<Wal> wals;
  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isRateLimited => false;
  @override
  bool get isSyncing => false;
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
      (doneSeconds: 0, totalSeconds: uploadedWals.fold(0, (sum, wal) => sum + wal.seconds), tracked: true);
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  int get needsAttentionWalsCount => wals.where((w) => w.status == WalStatus.corrupted).length;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(const []);
  @override
  bool get syncCompleted => false;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  int get pendingStatusCount => missingWals.length + uploadedWals.length;
  @override
  int get syncedStatusCount => wals.where((w) => w.status == WalStatus.synced).length;
  @override
  int get corruptedStatusCount => needsAttentionWalsCount;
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
  bool get privateCloudSyncKnown => true;
  @override
  bool get privateCloudSyncSaving => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

List<Wal> _recordings(DateTime now) {
  Wal wal(int hoursAgo, int minutes, WalStatus status) => Wal(
        timerStart: now.subtract(Duration(hours: hoursAgo)).millisecondsSinceEpoch ~/ 1000,
        codec: BleAudioCodec.opus,
        seconds: minutes * 60,
        status: status,
        uploadedAt: status == WalStatus.uploaded ? DateTime.now().millisecondsSinceEpoch ~/ 1000 : 0,
        storage: WalStorage.disk,
        device: 'omi',
      );
  return [
    wal(2, 12, WalStatus.miss),
    wal(4, 45, WalStatus.uploaded),
    wal(27, 80, WalStatus.uploaded),
  ];
}

void main() {
  setUpAll(loadFonts);

  // Midday, so no fixture crosses midnight.
  final today = DateTime.now();
  final now = DateTime(today.year, today.month, today.day, 12);

  final screens = <String, Widget Function(_Sync, _Device)>{
    'on-the-way': (_, __) => OnTheWayPage(multiFileSync: true, clock: () => now),
    'offline-sync': (_, __) => const AutoSyncPage(),
    'offline-sync-classic': (_, __) => const SyncPage(),
    'sync-details': (sync, device) => Scaffold(
          appBar: AppBar(title: const Text('Sync details')),
          body: SyncDetailsSheet(sync: sync, device: device, onHowSyncingWorks: () {}),
        ),
  };
  for (final MapEntry(key: name, value: page) in screens.entries) {
    for (final brightness in Brightness.values) {
      testWidgets('$name says Uploaded, not Transcribing (${brightness.name})', (tester) async {
        SharedPreferences.setMockInitialValues({});
        await SharedPreferencesUtil.init();
        final sync = _Sync(_recordings(now)), device = _Device(), user = _User();
        addTearDown(sync.dispose);
        addTearDown(device.dispose);
        addTearDown(user.dispose);
        await pumpRenderApp(
          tester,
          page(sync, device),
          brightness: brightness,
          includeDefaultProviders: false,
          providers: [
            ChangeNotifierProvider<SyncProvider>.value(value: sync),
            ChangeNotifierProvider<DeviceProvider>.value(value: device),
            ChangeNotifierProvider<UserProvider>.value(value: user),
          ],
        );
        await captureRenderFrame(tester, '$name-${brightness.name}');
        expect(find.textContaining('Uploaded'), findsWidgets);
        expect(find.textContaining('Transcribing'), findsNothing);
        await tester.pumpWidget(const SizedBox.shrink());
      });
    }
  }
}
