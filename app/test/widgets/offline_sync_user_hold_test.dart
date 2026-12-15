import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/pages/conversations/widgets/phone_recordings.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';

/// Offline Sync with recordings the owner kept on this phone for their own upload (design 2026-12-15,
/// Offline Sync #1): two minutes held while the card said "All recordings synced" and the row said
/// "Couldn't process, retrying".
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
  List<Wal> get missingWals => wals.where((w) => w.status == WalStatus.miss).toList();
  @override
  int get missingWalsInSeconds => missingWals.fold(0, (sum, wal) => sum + wal.seconds);
  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds =>
      (doneSeconds: 0, totalSeconds: 0, tracked: true);
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(const []);
  @override
  bool get syncCompleted => false;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  int get pendingStatusCount => missingWals.length;
  @override
  int get syncedStatusCount => 0;
  @override
  int get corruptedStatusCount => 0;
  @override
  List<Wal> get filteredByStatusWals => missingWals;
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) => wals
      .where((w) => (w.syncDisplayState == WalSyncDisplayState.synced) == (filter == WalDisplayFilter.synced))
      .toList();
  @override
  List<Wal> get retryableAttentionWals => derivedWals.retryable;
  @override
  Future<void> refreshWals() async {}
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {}
  void changed() => notifyListeners();

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// The held list as [LocalRecordingsProvider] reads it: this account's held files, with their size on disk.
class _Held extends ChangeNotifier implements LocalRecordingsProvider {
  _Held(this.list);
  List<LocalRecording> list;
  int refreshes = 0;
  @override
  List<LocalRecording> get recordings => list;
  @override
  Future<void> refresh() async => refreshes++;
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

class _User extends ChangeNotifier implements UserProvider {
  @override
  bool get privateCloudSyncEnabled => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

final _start = DateTime(2026, 12, 15, 5, 5).millisecondsSinceEpoch ~/ 1000;

Wal _phone(int i,
        {bool held = true,
        int tries = 1,
        String? conversationId,
        bool playbackCopy = false,
        WalStatus status = WalStatus.miss}) =>
    Wal(
      timerStart: _start + i * 60,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: status,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: 'audio_hold_$i.bin',
      ownerUid: 'owner-a',
      holdForUser: held,
      retryCount: tries,
      conversationId: conversationId,
      playbackCopy: playbackCopy,
    );

LocalRecording _onDisk(Wal w, {int bytes = 16384}) =>
    LocalRecording.fromWal(w, filePath: '/docs/${w.filePath}', sizeBytes: bytes);

Future<void> _pump(WidgetTester tester, Widget page, _Sync sync, _Held held) async {
  SharedPreferences.setMockInitialValues({'autoSyncOfflineRecordings': false});
  await SharedPreferencesUtil.init();
  tester.view.physicalSize = const Size(402, 1400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final device = _Device(), user = _User();
  addTearDown(device.dispose);
  addTearDown(user.dispose);
  await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<DeviceProvider>.value(value: device),
        ChangeNotifierProvider<UserProvider>.value(value: user),
        ChangeNotifierProvider<LocalRecordingsProvider>.value(value: held),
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

void main() {
  const allSynced = 'All recordings synced';
  const retrying = 'Couldn’t process — retrying';
  const saved = 'Saved on this phone';

  group('selector', () {
    test('counts an available held file of this account once, and nothing else', () {
      final held = _phone(0), other = _phone(1);
      final linked = _phone(2, conversationId: 'conv-1');
      final playback = _phone(3, playbackCopy: true);
      final released = _phone(4, held: false);
      final onPhone = heldFilesOnPhone([_onDisk(held), _onDisk(held), _onDisk(linked), _onDisk(playback)]);
      final sync = _Sync([held, other, linked, playback, released]);
      addTearDown(sync.dispose);
      // `other` is held but absent from this account's on-disk list (another account or a missing file).
      expect(userHeldSeconds(sync, onPhone), 60);
      expect(isUserHeldOnPhone(other, onPhone), isFalse);
      expect(isUserHeldOnPhone(linked, onPhone), isFalse, reason: 'linked conversations stay out (#28564)');
      expect(isUserHeldOnPhone(playback, onPhone), isFalse, reason: 'playback copies stay out (#28564)');
      expect(isUserHeldOnPhone(released, onPhone), isFalse);
    });

    test('a zero-byte file is not available', () {
      expect(heldFilesOnPhone([_onDisk(_phone(0), bytes: 0)]), isEmpty);
      expect(heldFilesOnPhone(null), isEmpty);
    });
  });

  group('Offline Sync (multi-file)', () {
    testWidgets('held audio vetoes the synced claim and reads as saved on this phone', (tester) async {
      final wals = [_phone(0), _phone(1)];
      final sync = _Sync(wals), held = _Held(wals.map(_onDisk).toList());
      addTearDown(sync.dispose);
      addTearDown(held.dispose);
      await _pump(tester, const AutoSyncPage(), sync, held);
      expect(find.text(allSynced), findsNothing);
      expect(find.text('2m audio saved locally'), findsOneWidget);
      expect(find.text(saved), findsNWidgets(2));
      expect(find.text(retrying), findsNothing);
      expect(find.text('Try Again'), findsNWidgets(2), reason: 'actions are unchanged');
      expect(held.refreshes, greaterThan(0), reason: 'availability is re-read when the page opens');
      expect(tester.takeException(), isNull);
    });

    testWidgets('without an available file the card is unchanged', (tester) async {
      final wals = [_phone(0), _phone(1)];
      final sync = _Sync(wals), held = _Held([_onDisk(wals[0], bytes: 0)]);
      addTearDown(sync.dispose);
      addTearDown(held.dispose);
      await _pump(tester, const AutoSyncPage(), sync, held);
      expect(find.text(allSynced), findsOneWidget);
      expect(find.text(saved), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('backup copies of saved conversations still read all synced (#28564)', (tester) async {
      final wals = [_phone(0, held: false, tries: 0, conversationId: 'conv-1')..onDeviceOnly = true];
      final sync = _Sync(wals), held = _Held(const []);
      addTearDown(sync.dispose);
      addTearDown(held.dispose);
      await _pump(tester, const AutoSyncPage(), sync, held);
      expect(find.text(allSynced), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('mixed with automatic work: ready amount leads, held amount apart, no double count', (tester) async {
      final held1 = _phone(0), held2 = _phone(1), ready = _phone(10, held: false, tries: 0);
      final sync = _Sync([held1, held2, ready]), held = _Held([_onDisk(held1), _onDisk(held2)]);
      addTearDown(sync.dispose);
      addTearDown(held.dispose);
      await _pump(tester, const AutoSyncPage(), sync, held);
      expect(find.text('1m ready to sync'), findsOneWidget);
      expect(find.text('2m audio saved locally'), findsOneWidget);
      expect(find.textContaining('3m'), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('failed work keeps priority over a hold', (tester) async {
      final hold = _phone(0), failed = _phone(10, held: false, tries: 3);
      final sync = _Sync([hold, failed]), held = _Held([_onDisk(hold)]);
      addTearDown(sync.dispose);
      addTearDown(held.dispose);
      await _pump(tester, const AutoSyncPage(), sync, held);
      expect(find.textContaining('Needs attention'), findsOneWidget);
      expect(find.text('1m audio saved locally'), findsNothing);
      expect(find.text(allSynced), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('releasing the hold returns the ready amount; removing the file restores the old card', (tester) async {
      final wals = [_phone(0), _phone(1)];
      final sync = _Sync(wals), held = _Held(wals.map(_onDisk).toList());
      addTearDown(sync.dispose);
      addTearDown(held.dispose);
      await _pump(tester, const AutoSyncPage(), sync, held);
      expect(find.text('2m audio saved locally'), findsOneWidget);
      for (final w in wals) {
        w.holdForUser = false;
      }
      sync.changed();
      await tester.pump();
      expect(find.text('2m audio saved locally'), findsNothing);
      expect(find.text(saved), findsNothing);
      expect(find.text('2m ready to sync'), findsOneWidget);
      for (final w in wals) {
        w.holdForUser = true;
      }
      held.list = const [];
      sync.changed();
      held.notifyListeners();
      await tester.pump();
      expect(find.text('2m audio saved locally'), findsNothing);
      expect(find.text(allSynced), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  });

  testWidgets('classic Offline Sync: same headline and row wording', (tester) async {
    final wals = [_phone(0), _phone(1)];
    final sync = _Sync(wals), held = _Held(wals.map(_onDisk).toList());
    addTearDown(sync.dispose);
    addTearDown(held.dispose);
    await _pump(tester, const SyncPage(), sync, held);
    expect(find.text(allSynced), findsNothing);
    expect(find.text('2m audio saved locally'), findsOneWidget);
    expect(find.text(saved), findsWidgets);
    expect(find.text(retrying), findsNothing);
    expect(tester.takeException(), isNull);
  });
}
