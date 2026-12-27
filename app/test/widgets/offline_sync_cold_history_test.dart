// SCA-6336 PR 2: Offline Sync's Synced list looks and scrolls the same when
// older history lives in wal_index.sqlite instead of RAM. Render evidence
// (R-20261028-01): --dart-define=OMI_RENDER_OUTPUT=<dir> writes the PNGs.
import 'dart:async';
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

import '../../integration_test/visual_audit/fakes.dart';
import '../helpers/render_shells.dart';

class _EnvFields implements EnvFields {
  const _EnvFields();
  @override
  String? get intercomAppId => 'synthetic-support';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Sync extends InertSyncProvider {
  _Sync(this.wals);
  final List<Wal> wals;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  Future<void> refreshWals() async {}
  @override
  List<Wal> get missingWals => const [];
  @override
  Wal? get failedWal => null;
  @override
  String? get syncError => null;
  @override
  bool get isLoadingWals => false;
  @override
  SyncState get syncState => const SyncState();
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) =>
      filter == WalDisplayFilter.synced ? wals.where(walDisplaySynced).toList() : const [];
  // As SyncProvider.storageAmounts: the working set plus the cold summary.
  @override
  StorageAmounts get storageAmounts {
    final cold = syncedHistory?.summary?.amounts;
    return cold == null ? StorageAmounts.of(wals) : StorageAmounts.of(wals).plus(cold);
  }

  @override
  bool canPlayOrShareWal(Wal wal) => true;
}

/// wal_index.sqlite's cold rows, newest first, served a page at a time.
class _Cold implements WalColdHistory {
  _Cold(this.rows);
  final List<Wal> rows;
  final pages = <int>[];
  @override
  bool get hasColdHistory => true;
  @override
  int get coldHistoryRevision => 1;
  @override
  Future<WalColdPage> coldHistoryPage({WalColdCursor? after, int limit = walColdHistoryPageSize}) async {
    final start = after == null ? 0 : rows.indexWhere((w) => w.filePath == after.rowKey) + 1;
    final page = rows.skip(start).take(limit).toList();
    pages.add(page.length);
    final more = start + page.length < rows.length;
    return WalColdPage(page, next: more ? (timerStart: page.last.timerStart, rowKey: page.last.filePath!) : null);
  }

  @override
  Future<ColdHistorySummary> coldHistorySummary() async => summarizeColdHistory(rows);
}

class _Failing extends _Cold {
  _Failing(super.rows, this.failures);
  int failures;
  @override
  Future<WalColdPage> coldHistoryPage({WalColdCursor? after, int limit = walColdHistoryPageSize}) {
    if (failures-- > 0) throw StateError('store busy');
    return super.coldHistoryPage(after: after, limit: limit);
  }
}

/// Serves the first page at once and later ones when [gate] opens.
class _Slow extends _Cold {
  _Slow(super.rows);
  final gate = Completer<void>();
  @override
  Future<WalColdPage> coldHistoryPage({WalColdCursor? after, int limit = walColdHistoryPageSize}) async {
    if (after != null) await gate.future;
    return super.coldHistoryPage(after: after, limit: limit);
  }
}

/// One synced 4-minute recording every 3 hours, newest first, ending an hour ago.
List<Wal> _history(int count) {
  final newest = DateTime.now().subtract(const Duration(hours: 1)).millisecondsSinceEpoch ~/ 1000;
  return [
    for (var i = 0; i < count; i++)
      Wal(
        timerStart: newest - i * 3 * 3600,
        codec: BleAudioCodec.opus,
        seconds: 240,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'omi-1',
        deviceModel: 'Omi',
        ownerUid: 'owner',
        filePath: 'audio_omi_$i.bin',
        syncedAt: newest - i * 3 * 3600 + 600,
      ),
  ];
}

/// The phone ledger as SyncProvider reaches it (dynamic getSyncs): records each delete.
class _Syncs {
  final deleted = <Wal>[];
  Future<List<Wal>> getAllWals() async => const [];
  Future<Object?> deleteWal(Wal wal) async {
    deleted.add(wal);
    return null;
  }

  bool get isStorageSyncing => false;
  bool get isSdCardSyncing => false;
  void cancelSync() {}
  void clearUserData({String? ownerUid}) {}
}

class _WalService implements IWalService {
  _WalService(this.syncs);
  final _Syncs syncs;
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

Future<ByteData> _pixels(WidgetTester tester) async {
  final boundary = tester.renderObject<RenderRepaintBoundary>(find.byKey(const ValueKey('omi_render_boundary')));
  final image = await boundary.toImage(pixelRatio: 1);
  final bytes = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
  image.dispose();
  return bytes!;
}

void main() {
  setUpAll(() async {
    Env.init(const _EnvFields());
    await loadFonts();
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
  });

  const warm = 10, cold = 250;
  final rows = _history(warm + cold);

  Future<_Sync> pump(WidgetTester tester, {required bool coldHistory, Brightness brightness = Brightness.dark}) async {
    final sync = _Sync(coldHistory ? rows.take(warm).toList() : rows);
    if (coldHistory) {
      final cold = _Cold(rows.skip(warm).toList());
      final pager = SyncedHistoryPager(sync.notifyListeners)..observe(cold);
      sync.syncedHistory = pager;
    }
    await pumpRenderApp(tester, const AutoSyncPage(),
        brightness: brightness, providers: [ChangeNotifierProvider<SyncProvider>.value(value: sync)]);
    await tester.tap(find.text('Synced'));
    await settleRenderFrames(tester, frames: 10);
    return sync;
  }

  testWidgets('attention and Failed retain separate cached history lists on rebuild', (tester) async {
    final data = _history(3);
    final sync = _Sync([data.first..status = WalStatus.corrupted, data[1]..status = WalStatus.uploadRejected]);
    final pager = SyncedHistoryPager(sync.notifyListeners)..observe(_Cold([data.last]));
    sync.syncedHistory = pager;
    await pager.loadMore();
    await pumpRenderApp(tester, const SyncPage(), providers: [ChangeNotifierProvider<SyncProvider>.value(value: sync)]);
    final failed = sync.derivedWals.listedFailed;
    final cached = pager.merge(failed, walListedFailed);
    expect(cached, isNot(same(failed)));
    sync.notifyListeners();
    await tester.pump();
    expect(pager.merge(failed, walListedFailed), same(cached));
  });

  for (final brightness in Brightness.values) {
    testWidgets('Synced list is pixel-identical with history in SQLite (${brightness.name})', (tester) async {
      await pump(tester, coldHistory: false, brightness: brightness);
      await captureRenderFrame(tester, 'offline-sync-synced-before-all-in-ram-${brightness.name}');
      final before = await tester.runAsync(() => _pixels(tester));

      await tester.pumpWidget(const SizedBox.shrink());
      final sync = await pump(tester, coldHistory: true, brightness: brightness);
      await captureRenderFrame(tester, 'offline-sync-synced-after-working-set-${brightness.name}');
      final after = await tester.runAsync(() => _pixels(tester));
      expect(sync.syncedHistory!.older, isEmpty, reason: 'nothing is read from SQLite until the end is in view');
      expect(after!.buffer.asUint8List(), before!.buffer.asUint8List(),
          reason: 'the first screen is the same pixels whether older rows are in RAM or SQLite');
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  testWidgets('scrolling to the end loads older recordings from SQLite a page at a time', (tester) async {
    final sync = await pump(tester, coldHistory: true);
    final pager = sync.syncedHistory!;
    final source = rows.skip(warm).toList();
    final shown = find.byType(CustomScrollView);

    ScrollPosition position() =>
        tester.state<ScrollableState>(find.descendant(of: shown, matching: find.byType(Scrollable)).first).position;
    var guard = 0;
    while (pager.hasMore && guard++ < 200) {
      await tester.drag(shown, const Offset(0, -3000));
      await settleRenderFrames(tester, frames: 3);
      // Loading a page never sends the reader back to the top.
      expect(position().pixels, greaterThan(0));
    }
    expect(guard, greaterThan(1), reason: 'pages load as the user scrolls, not all at once');
    await tester.drag(shown, const Offset(0, -100000));
    await tester.pumpAndSettle(); // no spinner is left to animate
    expect(pager.hasMore, isFalse);
    expect(pager.older, hasLength(cold));
    expect(pager.older.map((w) => w.filePath), source.map((w) => w.filePath), reason: 'newest first, no gaps');
    expect(find.byKey(const ValueKey('synced_history_footer')), findsNothing, reason: 'no spinner after the last page');
    await captureRenderFrame(tester, 'offline-sync-synced-after-scrolled-to-oldest-dark');

    // The oldest recording is listed, exactly once.
    final oldest = source.last;
    final merged = pager.merge(sync.walsForDisplayFilter(WalDisplayFilter.synced), walDisplaySynced);
    expect(merged.where((w) => w.filePath == oldest.filePath), hasLength(1));
    expect(merged, hasLength(warm + cold));
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a spinner marks older history still loading', (tester) async {
    final sync = await pump(tester, coldHistory: true);
    final pager = sync.syncedHistory!;
    final footer = find.byKey(const ValueKey('synced_history_footer'));
    var steps = 0;
    while (footer.evaluate().isEmpty && steps++ < 40) {
      await tester.drag(find.byType(CustomScrollView), const Offset(0, -300));
      await tester.pump();
    }
    expect(footer, findsOneWidget, reason: 'the end of the warm rows shows a spinner while older rows load');
    // The page read as the end came into view (same frame): one page, never the whole history.
    expect(pager.older.length, lessThanOrEqualTo(walColdHistoryPageSize));
    await captureRenderFrame(tester, 'offline-sync-synced-after-warm-to-sqlite-boundary-dark');
    await settleRenderFrames(tester);
    expect(pager.older, hasLength(walColdHistoryPageSize), reason: 'one page until the user scrolls further');
    await tester.drag(find.byType(CustomScrollView), const Offset(0, -600));
    await settleRenderFrames(tester);
    await captureRenderFrame(tester, 'offline-sync-synced-after-first-older-page-dark');
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('an account whose recordings are all older history lists them, and a grouped one opens its files',
      (tester) async {
    // F1 + F2: nothing warm (another account holds the newest terminal rows), a two-file recording in SQLite.
    final singles = _history(3);
    final chunk = singles.last.timerStart - 6 * 3600;
    Wal file(int start, String name) => Wal(
          timerStart: start,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.synced,
          storage: WalStorage.disk,
          device: 'omi-1',
          deviceModel: 'Omi',
          ownerUid: 'owner',
          filePath: name,
          syncedAt: start + 600,
        );
    final grouped = [file(chunk + 60, 'audio_chunk_b.bin'), file(chunk, 'audio_chunk_a.bin')];
    final sync = _Sync(const []);
    final pager = SyncedHistoryPager(sync.notifyListeners)..observe(_Cold([...singles, ...grouped]));
    sync.syncedHistory = pager;
    await pumpRenderApp(tester, const AutoSyncPage(),
        providers: [ChangeNotifierProvider<SyncProvider>.value(value: sync)]);
    await settleRenderFrames(tester, frames: 10);
    await captureRenderFrame(tester, 'offline-sync-cold-only-account-landing-dark');
    await tester.tap(find.text('Synced'));
    await settleRenderFrames(tester, frames: 10);
    var guard = 0;
    while (pager.hasMore && guard++ < 20) {
      await tester.drag(find.byType(CustomScrollView), const Offset(0, -600));
      await settleRenderFrames(tester, frames: 3);
    }
    expect(pager.older, hasLength(5));
    await tester.drag(find.byType(CustomScrollView), const Offset(0, 3000));
    await settleRenderFrames(tester, frames: 5);

    final block = find.byWidgetPredicate(
        (w) => w is Dismissible && grouped.any((f) => w.key == ValueKey('${f.id}#${f.storage.name}')));
    await tester.scrollUntilVisible(block, 200, scrollable: find.byType(Scrollable).first);
    await tester.tap(find.descendant(of: block, matching: find.byType(Text)).first);
    await tester.pumpAndSettle();
    await captureRenderFrame(tester, 'offline-sync-synced-after-cold-recording-files-dark');
    final files = find.byType(ListView);
    expect(files, findsOneWidget, reason: 'the sheet lists the cold recording\'s files, not an empty sheet');
    expect(tester.widget<ListView>(files).semanticChildCount, grouped.length);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  test('deleting a loaded history row reaches the ledger, which reads it in from SQLite (F3)', () async {
    final syncs = _Syncs();
    final provider = SyncProvider(walService: _WalService(syncs), startBackgroundSync: false);
    await provider.initialized;
    final pager = SyncedHistoryPager(() {})..observe(_Cold(rows.skip(warm).toList()));
    provider.syncedHistory = pager;
    await pager.loadMore();
    final cold = pager.older.first;
    final result = await provider.deleteRecordingFiles([RecordingDeleteTarget(cold)]);
    expect(syncs.deleted, [same(cold)]);
    expect(result.complete, isTrue);

    final stray = _history(1).single;
    expect((await provider.deleteRecordingFiles([RecordingDeleteTarget(stray)])).complete, isFalse,
        reason: 'a row neither listed nor loaded is never deleted');
    expect(syncs.deleted, hasLength(1));
    provider.dispose();
  });

  test('sign-out drops loaded history at once, and a late page never lands (F7)', () async {
    final provider = SyncProvider(walService: _WalService(_Syncs()), startBackgroundSync: false);
    await provider.initialized;
    final cold = _Slow(rows.skip(warm).toList());
    final pager = SyncedHistoryPager(() {})..observe(cold);
    provider.syncedHistory = pager;
    await pager.loadMore();
    final loaded = pager.older.first;
    final late = pager.loadMore();

    provider.clearUserData();
    expect(pager.older, isEmpty);
    expect((pager.hasRows, pager.holds(loaded), pager.summary), (false, false, null));
    cold.gate.complete();
    await late;
    expect(pager.older, isEmpty, reason: 'the signed-out account\'s page arrived after sign-out');
    provider.dispose();
  });

  test('a failed page is retried when the end is seen again, and three failures in a row end the list', () async {
    final retried = SyncedHistoryPager(() {})..observe(_Failing(rows.skip(warm).toList(), 1));
    await retried.loadMore();
    expect((retried.older.length, retried.hasMore), (0, true), reason: 'one failure keeps the spinner');
    await retried.loadMore();
    expect(retried.older, hasLength(walColdHistoryPageSize));

    final broken = SyncedHistoryPager(() {})..observe(_Failing(rows.skip(warm).toList(), 99));
    for (var i = 0; i < SyncedHistoryPager.maxPageFailures; i++) {
      await broken.loadMore();
    }
    expect(broken.hasMore, isFalse);
  });
}
