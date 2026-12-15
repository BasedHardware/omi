import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/pages/conversations/widgets/phone_recordings.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/ui/ui.dart';

/// Offline Sync with recordings the owner kept on this phone for their own upload (design 2026-12-15,
/// Offline Sync #1): two minutes held while the card said "All recordings synced" and the row said
/// "Couldn't process, retrying". Review round 1 of #28705: record-wait copies, failure and activity
/// precedence, whole-recording rows, the ready count, a read-only availability check and no
/// inventory work on progress.
class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals);
  final List<Wal> wals;
  Wal? failed;
  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isRateLimited => false;
  @override
  bool get isSyncing => false;
  @override
  String? get syncError => null;
  @override
  Wal? get failedWal => failed;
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
  List<Wal> get displaySortedWals => List.of(wals)..sort((a, b) => b.timerStart.compareTo(a.timerStart));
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
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) => displaySortedWals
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
        int seconds = 60,
        String? owner = 'owner-a',
        String? conversationId,
        bool playbackCopy = false,
        WalStatus status = WalStatus.miss}) =>
    Wal(
      timerStart: _start + i * 60,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: status,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: 'audio_hold_$i.bin',
      ownerUid: owner,
      holdForUser: held,
      retryCount: tries,
      conversationId: conversationId,
      playbackCopy: playbackCopy,
    );

/// Disk as the read-only check sees it: bytes per file, every read counted. A file with a
/// [Completer] answers only when the test completes it.
class _Disk {
  _Disk(this.bytes) {
    final previous = HeldOnPhone.fileBytes;
    HeldOnPhone.fileBytes = read;
    addTearDown(() => HeldOnPhone.fileBytes = previous);
  }
  final Map<String, int> bytes;
  final delayed = <String, Completer<int>>{};
  final queued = <String, List<Completer<int>>>{};
  final reads = <String>[];
  Future<int> read(String file) {
    reads.add(file);
    final next = queued[file];
    if (next != null && next.isNotEmpty) return next.removeAt(0).future;
    final wait = delayed[file];
    return wait != null ? wait.future : Future.value(bytes[file] ?? 0);
  }

  static _Disk of(Iterable<Wal> wals) => _Disk({for (final w in wals) w.filePath!: 16384});
}

Future<void> _pump(WidgetTester tester, Widget page, _Sync sync, {bool autoSync = false}) async {
  SharedPreferences.setMockInitialValues({'autoSyncOfflineRecordings': autoSync, 'uid': 'owner-a'});
  await SharedPreferencesUtil.init();
  tester.view.physicalSize = const Size(402, 1600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final device = _Device(), user = _User();
  addTearDown(device.dispose);
  addTearDown(user.dispose);
  addTearDown(sync.dispose);
  // No LocalRecordingsProvider in the tree: the pages run no native intake and watch no playback.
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

HeldOnPhone _heldOf(WidgetTester tester) =>
    Provider.of<HeldOnPhone>(tester.element(find.text(saved).first), listen: false);

const allSynced = 'All recordings synced';
const noNew = 'No new recordings to sync';
const retrying = 'Couldn’t process — retrying';
const saved = 'Saved on this phone';
const waiting = 'Waiting to sync';
const autoOff = 'Automatic upload off';

final _pages = <String, Widget Function()>{
  'multi-file': () => const AutoSyncPage(),
  'classic': () => const SyncPage(),
};

void main() {
  group('held candidates', () {
    test('backups, playback, record-wait copies and released files never count (#28564)', () {
      final waitCopy = _phone(5)..noteRecordWait(nowSeconds: _start, longestServerHint: false);
      expect(waitCopy.recordWaitCopy, isTrue);
      expect(waitCopy.conversationId, isNull);
      expect(walIsUserHeldCandidate(_phone(0)), isTrue);
      expect(walIsUserHeldCandidate(_phone(2, conversationId: 'conv-1')), isFalse);
      expect(walIsUserHeldCandidate(_phone(3, playbackCopy: true)), isFalse);
      expect(walIsUserHeldCandidate(_phone(4, held: false)), isFalse);
      expect(walIsUserHeldCandidate(waitCopy), isFalse);
    });

    test('the held revision moves on hold, length and status changes, never on progress', () {
      final hold = _phone(0), other = _phone(1, held: false);
      final views = WalDerivedViews([hold, other]);
      addTearDown(views.dispose);
      expect(views.userHeldCandidates, [hold]);
      var revision = views.heldRevision;
      hold.storageOffset = 100; // progress
      other.storageOffset = 100;
      views.refresh();
      expect(views.heldRevision, revision);
      hold.seconds = 75;
      views.refresh();
      expect(views.heldRevision, greaterThan(revision));
      revision = views.heldRevision;
      hold.holdForUser = false; // in-place release
      views.refresh();
      expect(views.heldRevision, greaterThan(revision));
      expect(views.userHeldCandidates, isEmpty);
      revision = views.heldRevision;
      other.holdForUser = true;
      views.refresh();
      expect(views.userHeldCandidates, [other]);
      other.status = WalStatus.synced;
      views.refresh();
      expect(views.heldRevision, greaterThan(revision));
      expect(views.userHeldCandidates, isEmpty);
    });
  });

  for (final MapEntry(key: name, value: page) in _pages.entries) {
    group('Offline Sync ($name)', () {
      testWidgets('confirmed held audio vetoes the synced claim and reads as saved', (tester) async {
        final wals = [_phone(0, tries: 1), _phone(1, tries: 1)];
        final disk = _Disk.of(wals);
        await _pump(tester, page(), _Sync(wals));
        expect(find.text(allSynced), findsNothing);
        expect(find.text('2m audio saved locally'), findsOneWidget);
        expect(find.text(saved), findsWidgets);
        expect(find.text(retrying), findsNothing);
        expect(find.text('Try Again'), findsWidgets, reason: 'actions are unchanged');
        expect(disk.reads.toSet(), wals.map((w) => w.filePath).toSet());
        expect(tester.takeException(), isNull);
      });

      // Finding 1.
      testWidgets('a held record-wait copy with bytes is a backup, not saved audio', (tester) async {
        final copy = _phone(0)..noteRecordWait(nowSeconds: _start, longestServerHint: false);
        _Disk.of([copy]);
        await _pump(tester, page(), _Sync([copy]));
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(find.text(saved), findsNothing);
        expect(find.text(allSynced), findsOneWidget);
        expect(tester.takeException(), isNull);
      });

      // Finding 2.
      testWidgets('a failed held recording keeps its failure on the card and the row', (tester) async {
        final failed = _phone(0, tries: 3);
        expect(failed.syncDisplayState, WalSyncDisplayState.failed);
        _Disk.of([failed]);
        await _pump(tester, page(), _Sync([failed]));
        expect(find.textContaining('Needs attention'), findsOneWidget);
        expect(find.text(saved), findsNothing);
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(tester.takeException(), isNull);
      });

      // Finding 5.
      testWidgets('no claim before the file is confirmed, then saved', (tester) async {
        final wals = [_phone(0)];
        final disk = _Disk.of(wals)..delayed[wals[0].filePath!] = Completer<int>();
        await _pump(tester, page(), _Sync(wals));
        expect(find.text(allSynced), findsNothing, reason: 'cold check: not all synced');
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(find.text(saved), findsNothing);
        expect(find.text(retrying), findsNothing, reason: 'no automatic retry for a held file');
        expect(find.text(noNew), findsOneWidget);
        disk.delayed[wals[0].filePath!]!.complete(16384);
        await tester.pump();
        await tester.pump();
        expect(find.text('1m audio saved locally'), findsOneWidget);
        expect(find.text(saved), findsWidgets);
        expect(tester.takeException(), isNull);
      });

      testWidgets('a deleted or empty held file is never saved and never retrying', (tester) async {
        final wals = [_phone(0), _phone(1)];
        _Disk({wals[0].filePath!: 0});
        await _pump(tester, page(), _Sync(wals));
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(find.text(saved), findsNothing);
        expect(find.text(retrying), findsNothing);
        expect(find.text(allSynced), findsOneWidget, reason: 'the settled missing-file card is unchanged');
        expect(tester.takeException(), isNull);
      });

      testWidgets('a late answer from an earlier sign-in is ignored', (tester) async {
        // Signed out and back in while the first read was still out: only the new read counts.
        final hold = _phone(0);
        final first = Completer<int>(), second = Completer<int>();
        _Disk.of([hold]).queued[hold.filePath!] = [first, second];
        final sync = _Sync([hold]);
        await _pump(tester, page(), sync);
        SharedPreferencesUtil().uid = '';
        sync.changed();
        await tester.pump();
        SharedPreferencesUtil().uid = 'owner-a';
        sync.changed();
        await tester.pump();
        first.complete(16384); // read before the file went away
        await tester.pump();
        await tester.pump();
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(find.text(saved), findsNothing);
        second.complete(0);
        await tester.pump();
        await tester.pump();
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(find.text(saved), findsNothing);
        expect(find.text(allSynced), findsOneWidget);
        expect(tester.takeException(), isNull);
      });

      testWidgets('an owner-unknown held file is never claimed for the signed-in account', (tester) async {
        final legacy = _phone(0, owner: null);
        _Disk.of([legacy]);
        await _pump(tester, page(), _Sync([legacy]));
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(find.text(saved), findsNothing);
        expect(tester.takeException(), isNull);
      });

      testWidgets('sign-out drops the claim, and a late answer for the old account is ignored', (tester) async {
        final wals = [_phone(0), _phone(1)];
        final disk = _Disk.of(wals)..delayed[wals[1].filePath!] = Completer<int>();
        final sync = _Sync(wals);
        await _pump(tester, page(), sync);
        expect(find.text(noNew), findsOneWidget, reason: 'one file is still being checked');
        SharedPreferencesUtil().uid = '';
        sync.changed();
        await tester.pump();
        disk.delayed[wals[1].filePath!]!.complete(16384);
        await tester.pump();
        await tester.pump();
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(find.text(saved), findsNothing);
        expect(tester.takeException(), isNull);
      });

      // Finding 6.
      testWidgets('progress does no held-inventory work; a release does', (tester) async {
        final wals = [_phone(0), _phone(1)];
        final disk = _Disk.of(wals);
        final sync = _Sync(wals);
        await _pump(tester, page(), sync);
        final held = _heldOf(tester);
        final recomputes = held.recomputes, reads = disk.reads.length;
        for (var i = 0; i < 5; i++) {
          wals[0].storageOffset = i * 10;
          sync.changed();
          await tester.pump();
        }
        expect(held.recomputes, recomputes);
        expect(disk.reads.length, reads);
        for (final w in wals) {
          w.holdForUser = false;
        }
        sync.changed();
        await tester.pump();
        expect(held.recomputes, greaterThan(recomputes));
        expect(find.textContaining('audio saved locally'), findsNothing);
        expect(find.text(saved), findsNothing);
        expect(find.text('2m ready to sync'), findsOneWidget);
        expect(disk.reads.length, reads, reason: 'no disk read for a release');
        expect(tester.takeException(), isNull);
      });

      // Finding 3: a two-file hold with one file missing, both orders.
      for (final missingNewest in [true, false]) {
        testWidgets('two held files, ${missingNewest ? 'newest' : 'oldest'} missing: not saved, not retrying',
            (tester) async {
          final wals = [_phone(0), _phone(1)];
          final present = missingNewest ? wals[0] : wals[1];
          _Disk({present.filePath!: 16384});
          await _pump(tester, page(), _Sync(wals));
          expect(find.text(retrying), findsNothing);
          expect(find.text(saved), findsNothing, reason: 'every file must be confirmed');
          expect(find.text(waiting), findsWidgets);
          expect(find.text('1m audio saved locally'), findsOneWidget, reason: 'the card counts the confirmed file');
          expect(tester.takeException(), isNull);
        });
      }
    });
  }

  // Finding 3: the multi-file page joins adjacent files into one row.
  for (final autoSync in [true, false]) {
    for (final heldNewest in [true, false]) {
      testWidgets(
          'multi-file: held file with one try next to a ready file (Auto Sync ${autoSync ? 'on' : 'off'}, '
          'held ${heldNewest ? 'newest' : 'oldest'})', (tester) async {
        final hold = _phone(heldNewest ? 1 : 0, tries: 1);
        final ready = _phone(heldNewest ? 0 : 1, held: false, tries: 0);
        _Disk.of([hold]);
        await _pump(tester, const AutoSyncPage(), _Sync([hold, ready]), autoSync: autoSync);
        expect(find.text('2m'), findsNothing);
        expect(find.textContaining('· 2m'), findsOneWidget, reason: 'membership is unchanged: one row');
        expect(find.text(retrying), findsNothing, reason: 'only the held file has a try');
        expect(find.text(saved), findsNothing, reason: 'a mixed recording is not all saved');
        expect(find.text(autoSync ? waiting : autoOff), findsOneWidget);
        expect(find.text('1m ready to sync'), findsOneWidget);
        expect(find.text('1m audio saved locally'), findsOneWidget);
        expect(tester.takeException(), isNull);
      });
    }
  }

  // Finding 2: the last failed manual attempt.
  testWidgets('classic: the failed sync of a held file still reads Failed', (tester) async {
    final hold = _phone(0);
    final sync = _Sync([hold])..failed = hold;
    _Disk.of([hold]);
    await _pump(tester, const SyncPage(), sync);
    // The row label (two lines); the filter chip says Failed too.
    expect(find.byWidgetPredicate((w) => w is Text && w.data == 'Failed' && w.maxLines == 2), findsOneWidget);
    expect(find.text(saved), findsNothing);
    expect(tester.takeException(), isNull);
  });

  // Finding 4.
  for (final MapEntry(key: name, value: page) in _pages.entries) {
    testWidgets('$name: a ready file of unknown length next to a hold counts one ready recording', (tester) async {
      final ready = _phone(10, held: false, tries: 0, seconds: 0), hold = _phone(0);
      _Disk.of([hold]);
      await _pump(tester, page(), _Sync([ready, hold]));
      expect(find.text('1 recording ready to sync'), findsOneWidget);
      expect(find.text('2 recordings ready to sync'), findsNothing);
      expect(find.text('1m audio saved locally'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }
}
