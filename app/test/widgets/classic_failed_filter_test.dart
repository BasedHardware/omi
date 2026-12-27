import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';

/// Classic Offline Sync said "Needs attention · 1 recording" under Pending, then its Failed
/// filter showed a checkmark and "No failed recordings": the filter read only unreadable files,
/// while an exhausted upload is still stored as missing. Failed now lists the same grouped
/// attention recordings the heading counts; Pending keeps them too.
class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals);
  List<Wal> wals;
  @override
  SyncState syncState = const SyncState();
  @override
  bool get isRingDownloading => false;
  @override
  int get readyRingSeconds => 0;
  @override
  ({int seconds, int bytes})? get freshRingBacklog => null;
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
  List<Wal> get missingWals => wals.where((w) => w.status == WalStatus.miss).toList();
  @override
  int get missingWalsInSeconds => missingWals.fold(0, (sum, wal) => sum + wal.seconds);
  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds =>
      (doneSeconds: 0, totalSeconds: uploadedWals.fold(0, (sum, wal) => sum + wal.seconds), tracked: true);
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  List<Wal> get syncedWals => derivedWals.synced;
  @override
  List<Wal> get pendingDeletableWals => derivedWals.deletable;
  @override
  List<Wal> get retryableAttentionWals => derivedWals.retryable;
  @override
  bool get syncCompleted => false;
  @override
  WalStatusFilter statusFilter = WalStatusFilter.pending;
  @override
  void setStatusFilter(WalStatusFilter filter) {
    statusFilter = filter;
    notifyListeners();
  }

  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(wals);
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
  String currentFirmwareVersion = 'Unknown';
  @override
  bool isConnected = false;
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

final _start = DateTime.now().subtract(const Duration(hours: 3)).millisecondsSinceEpoch ~/ 1000;

/// One file of a recording; [offset] in seconds from [_start].
Wal _file(int offset, {WalStatus status = WalStatus.miss, int retries = 0, int seconds = 60}) => Wal(
      timerStart: _start + offset,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: status,
      storage: WalStorage.disk,
      device: 'phone',
      filePath: 'audio_$offset.bin',
    )..retryCount = retries;

Wal _exhausted(int offset) => _file(offset, retries: walMaxAutoRetries);

Future<_Sync> _pump(WidgetTester tester, List<Wal> wals) async {
  SharedPreferences.setMockInitialValues({});
  await SharedPreferencesUtil.init();
  tester.view.physicalSize = const Size(390, 1400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final sync = _Sync(wals);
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
      home: const SyncPage(),
    ),
  ));
  await tester.pumpAndSettle();
  return sync;
}

Finder _chip(String text) => find.text(text);

Future<void> _show(WidgetTester tester, _Sync sync, WalStatusFilter filter) async {
  sync.setStatusFilter(filter);
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('an exhausted upload is listed under Failed and stays under Pending', (tester) async {
    // Three parts of one recording, all past their automatic retries.
    final sync = await _pump(tester, [_exhausted(0), _exhausted(60), _exhausted(120)]);

    expect(find.text('Needs attention · 1 recording'), findsOneWidget);
    expect(_chip('Failed  1'), findsOneWidget);

    await tester.tap(_chip('Failed  1'));
    await tester.pumpAndSettle();
    expect(sync.statusFilter, WalStatusFilter.corrupted);
    expect(find.text('No failed recordings'), findsNothing);
    expect(find.text('Try Again'), findsOneWidget, reason: 'one grouped recording, one retry');
    expect(find.text('Needs attention · 1 recording'), findsOneWidget);

    await tester.tap(find.textContaining('Pending'));
    await tester.pumpAndSettle();
    expect(find.text('Try Again'), findsOneWidget, reason: 'Pending access is preserved');
  });

  testWidgets('unreadable and exhausted recordings are counted once each', (tester) async {
    final sync = await _pump(tester, [
      _exhausted(0),
      _file(3600, status: WalStatus.corrupted),
      _file(7200), // waiting: not failed
    ]);

    expect(find.text('Needs attention · 2 recordings'), findsOneWidget);
    expect(_chip('Failed  2'), findsOneWidget);

    await _show(tester, sync, WalStatusFilter.corrupted);
    expect(find.text('Try Again'), findsOneWidget, reason: 'unreadable audio keeps its own row without Retry');
    expect(find.text('No failed recordings'), findsNothing);
  });

  testWidgets('Failed separates unreadable audio from a retryable sibling in place', (tester) async {
    final older = _exhausted(0), newest = _exhausted(60);
    final sync = await _pump(tester, [older, newest]);
    await tester.tap(_chip('Failed  1'));
    await tester.pumpAndSettle();

    WalListItem rowFor(String action) =>
        tester.widget<WalListItem>(find.ancestor(of: find.text(action), matching: find.byType(WalListItem)));
    expect(rowFor('Try Again').recording!.members, unorderedEquals([older, newest]));
    expect(find.text('Delete'), findsNothing);

    final attention = sync.attentionWals;
    newest.syncSpeedKBps = 12;
    sync.notifyListeners();
    await tester.pumpAndSettle();
    expect(sync.attentionWals, same(attention));

    newest.markCorrupted();
    sync.notifyListeners();
    await tester.pumpAndSettle();
    expect(find.text('Needs attention · 2 recordings'), findsOneWidget);
    expect(_chip('Failed  2'), findsOneWidget);
    expect(rowFor('Try Again').recording!.members, [older]);
    expect(rowFor('Delete').recording!.members, [newest]);

    await tester.tap(find.textContaining('Pending'));
    await tester.pumpAndSettle();
    expect(rowFor('Try Again').recording!.members, [older]);
  });

  testWidgets('a retry, a fresh failure and an account change refresh Failed live', (tester) async {
    final failed = _exhausted(0);
    final waiting = _file(3600);
    final sync = await _pump(tester, [failed, waiting]);
    await _show(tester, sync, WalStatusFilter.corrupted);
    expect(_chip('Failed  1'), findsOneWidget);

    // Retry starts: the row moves back to the moving queue.
    failed.isSyncing = true;
    sync.notifyListeners();
    await tester.pumpAndSettle();
    expect(find.text('No failed recordings'), findsOneWidget);
    expect(find.text('Failed'), findsOneWidget, reason: 'zero shows no count');
    expect(find.textContaining('Needs attention'), findsNothing);

    // The retry ends and another recording exhausts its budget meanwhile.
    failed
      ..isSyncing = false
      ..retryCount = 0;
    waiting.retryCount = walMaxAutoRetries;
    sync.notifyListeners();
    await tester.pumpAndSettle();
    expect(_chip('Failed  1'), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);

    // Another account: none of the previous recordings belong on this page.
    sync.wals = [];
    sync.notifyListeners();
    await tester.pumpAndSettle();
    expect(find.text('Try Again'), findsNothing);
    expect(_chip('Failed  1'), findsNothing);
  });

  testWidgets('synced, uploaded and waiting recordings stay out of Failed', (tester) async {
    final sync = await _pump(tester, [
      _file(3600, status: WalStatus.synced),
      _file(7200, status: WalStatus.uploaded),
      _file(10800, retries: 1), // retrying on its own
      _file(14400),
    ]);

    expect(find.text('Failed'), findsOneWidget);
    await _show(tester, sync, WalStatusFilter.corrupted);
    expect(find.text('No failed recordings'), findsOneWidget);
    expect(find.textContaining('Needs attention'), findsNothing);
  });

  testWidgets('a refused recording is listed under Failed but not counted as needing attention', (tester) async {
    final sync = await _pump(tester, [_exhausted(0), _file(3600, status: WalStatus.uploadRejected)]);
    expect(find.text('Needs attention · 1 recording'), findsOneWidget);
    expect(_chip('Failed  2'), findsOneWidget);

    await _show(tester, sync, WalStatusFilter.corrupted);
    expect(find.text('Rejected by server'), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget, reason: 'no upload the user starts can change a refusal');
  });
}
