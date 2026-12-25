import 'dart:async';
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
  List<Wal> get retryableAttentionWals => const [];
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
    {List<Wal>? recordings, bool syncing = false, UserProvider? account}) async {
  SharedPreferences.setMockInitialValues(prefs);
  await SharedPreferencesUtil.init();
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final sync = _Sync(recordings ?? [_phone(1800), _phone(3 * 3600)], syncing: syncing);
  final device = _Device(), user = account ?? UserProvider(privateCloudSyncFetcher: () async => false);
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
  for (final page in <Widget>[const AutoSyncPage(), const SyncPage()]) {
    testWidgets('$page only reports a confirmed cloud storage setting', (tester) async {
      bool? answer;
      final write = Completer<bool>();
      final user =
          UserProvider(privateCloudSyncFetcher: () async => answer, privateCloudSyncSetter: (_) => write.future);
      await _pump(tester, page, {}, account: user);
      final title = find.text('Store Audio on Cloud');
      await tester.ensureVisible(title);
      await tester.pumpAndSettle();
      expect(title, findsOneWidget);
      expect(find.text('Off'), findsNothing);
      expect(find.text('On'), findsNothing);

      for (final value in [false, true, null]) {
        answer = value;
        await user.loadPrivateCloudSyncStatus();
        await tester.pumpAndSettle();
        expect(find.text(value == false ? 'Off' : 'On'), findsOneWidget);
        expect(find.text(value == false ? 'On' : 'Off'), findsNothing);
      }

      final saving = user.setPrivateCloudSync(false);
      await tester.pumpAndSettle();
      expect(find.text('Saving…'), findsOneWidget);
      expect(find.text('Off'), findsNothing);
      write.complete(true);
      expect(await saving, isTrue);
      await tester.pumpAndSettle();
      expect(find.text('Saving…'), findsNothing);
      expect(find.text('Off'), findsOneWidget);
    });
  }

  group('back on Omi, one recording made with an own provider waits', () {
    // The period covers the older recording only.
    final recordings = [_phone(1800), _phone(3 * 3600)];
    final own = recordings.last.timerStart;
    final prefs = {'uid': 'owner', 'ownProviderPeriods': '[[${own - 60},${own + 1200}]]'};

    testWidgets('Offline Sync marks that row only and says why, not that automatic upload is off', (tester) async {
      for (final page in <Widget>[const AutoSyncPage(), const SyncPage()]) {
        await _pump(tester, page, prefs, recordings: recordings);
        expect(find.text(_status), findsOneWidget, reason: '$page');
        expect(find.text('Waiting to sync'), findsOneWidget, reason: '$page');
        expect(find.text(_customLine), findsNothing, reason: '$page');
        expect(
            find.text('Some recordings were made with your own transcription provider. '
                'Sync sends these recordings to Omi.'),
            findsOneWidget,
            reason: '$page');
        await tester.pumpWidget(const SizedBox.shrink());
      }
    });

    testWidgets('On the Way keeps the status of the day the others upload on', (tester) async {
      await _pump(tester, await _onTheWay(), prefs, recordings: recordings);
      expect(find.text(_status), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
      await _pump(tester, await _onTheWay(), prefs, recordings: [recordings.last]);
      expect(find.text(_status), findsOneWidget);
    });
  });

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

    testWidgets('a backup copy stays out of the list and audio still on the device keeps its own status',
        (tester) async {
      final copy = _phone(7200)..conversationId = 'conv-1';
      await _pump(tester, const AutoSyncPage(), _customStt,
          recordings: [_phone(1800), copy, _phone(5400, storage: WalStorage.sdcard)]);
      expect(find.text(_status), findsOneWidget);
      // Backup copies of saved conversations are internal custody, never user work (David 2026-12-14).
      expect(find.text('On this phone'), findsNothing);
      // The last recording can be beyond the sliver's build cache on a phone.
      await tester.scrollUntilVisible(find.text('On your device'), 200);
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

  // The footnote says failed recordings keep retrying in the background. Nothing retries by itself
  // while automatic upload is off, so On the Way does not say it then.
  group('On the Way footnote', () {
    final footnote = find.byKey(const Key('on_the_way_footnote'));

    testWidgets('hidden while automatic upload is off, in both modes', (tester) async {
      for (final prefs in <Map<String, Object>>[_customStt, _autoSyncOff]) {
        await _pump(tester, await _onTheWay(), prefs, recordings: [_phone(1800), _phone(3 * 3600)..retryCount = 1]);
        expect(footnote, findsNothing, reason: '$prefs');
        expect(find.textContaining('keep retrying'), findsNothing, reason: '$prefs');
        expect(find.text(_status), findsOneWidget, reason: '$prefs');
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
      }
    });

    testWidgets('shown as today in default mode and while a Sync runs', (tester) async {
      await _pump(tester, await _onTheWay(), const {});
      expect(footnote, findsOneWidget);
      expect(find.textContaining('keep retrying in the background'), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());

      await _pump(tester, await _onTheWay(), _customStt, syncing: true);
      expect(footnote, findsOneWidget, reason: 'a Sync is running: its failures are retried by that Sync');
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

  // A manual Sync tried the recording and it failed short of the retry limit. With automatic upload
  // on, the app retries it; with it off nothing does, so "retrying" and "Waiting to sync" are false.
  group('a recording a Sync already tried', () {
    const retrying = 'Couldn’t process — retrying';
    Wal tried(int ago, {int tries = 1}) => _phone(ago)..retryCount = tries;

    testWidgets('custom provider: both pages say automatic upload is off, with the line', (tester) async {
      for (final page in <Widget>[const AutoSyncPage(), const SyncPage()]) {
        await _pump(tester, page, _customStt, recordings: [tried(1800), tried(3 * 3600, tries: 2)]);
        expect(find.text(_status), findsNWidgets(2), reason: '$page');
        expect(find.text(retrying), findsNothing, reason: '$page');
        expect(find.text('Waiting to sync'), findsNothing, reason: '$page');
        expect(find.text(_customLine), findsOneWidget, reason: '$page');
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
      }
    });

    testWidgets('Auto-Sync off: both pages say automatic upload is off and name the switch', (tester) async {
      for (final page in <Widget>[const AutoSyncPage(), const SyncPage()]) {
        await _pump(tester, page, _autoSyncOff, recordings: [tried(1800)]);
        expect(find.text(_status), findsOneWidget, reason: '$page');
        expect(find.text(retrying), findsNothing, reason: '$page');
        expect(find.text(_autoSyncLine), findsOneWidget, reason: '$page');
        await tester.pumpWidget(const SizedBox.shrink());
      }
    });

    testWidgets('On the Way says the same in both modes and promises no upload', (tester) async {
      for (final prefs in <Map<String, Object>>[_customStt, _autoSyncOff]) {
        await _pump(tester, await _onTheWay(), prefs, recordings: [tried(1800)]);
        expect(find.text(_status), findsOneWidget, reason: '$prefs');
        expect(find.text('Waiting to sync'), findsNothing, reason: '$prefs');
        expect(find.textContaining('Uploads by itself'), findsNothing, reason: '$prefs');
        expect(find.text('Next'), findsNothing, reason: '$prefs');
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
      }
    });

    testWidgets('the row keeps its own retry action', (tester) async {
      await _pump(tester, const SyncPage(), _customStt, recordings: [tried(1800)]);
      expect(find.text('Try Again'), findsOneWidget);
    });

    testWidgets('while a Sync runs it reads as it does today', (tester) async {
      for (final page in <Widget>[const AutoSyncPage(), const SyncPage()]) {
        await _pump(tester, page, _customStt, recordings: [tried(1800)], syncing: true);
        expect(find.text(_status), findsNothing, reason: '$page');
        expect(find.textContaining('Automatic upload is off'), findsNothing, reason: '$page');
        expect(find.text(retrying), findsOneWidget, reason: '$page');
        await tester.pumpWidget(const SizedBox.shrink());
      }
    });

    testWidgets('failed for good, refused, kept on the phone, held and backup copies keep their wording',
        (tester) async {
      final refused = _phone(2 * 3600)
        ..status = WalStatus.uploadRejected
        ..retryCount = 1;
      final keep = <Wal>[
        tried(1800, tries: 3),
        refused,
        tried(3 * 3600)..onDeviceOnly = true,
        tried(4 * 3600)..holdForUser = true,
        tried(5 * 3600)..conversationId = 'conv-1',
      ];
      for (final page in <Widget>[const AutoSyncPage(), const SyncPage()]) {
        final labels = <List<String>>[];
        for (final prefs in <Map<String, Object>>[const {}, _customStt]) {
          await _pump(tester, page, prefs, recordings: keep);
          expect(find.text(_status), findsNothing, reason: '$page $prefs');
          expect(find.textContaining('Automatic upload is off'), findsNothing, reason: '$page $prefs');
          labels.add([
            for (final text in tester.widgetList<Text>(find.byType(Text)))
              if (text.data != null) text.data!
          ]);
          await tester.pumpWidget(const SizedBox.shrink());
        }
        expect(labels[1], labels[0], reason: 'custom mode words these rows as default mode does: $page');
        expect(labels[0], contains('Upload failed'), reason: '$page');
      }
    });

    testWidgets('Omi transcription with Auto-Sync on: unchanged, it retries by itself', (tester) async {
      for (final page in <Widget>[const AutoSyncPage(), const SyncPage()]) {
        await _pump(tester, page, const {}, recordings: [tried(1800)]);
        expect(find.text(retrying), findsOneWidget, reason: '$page');
        expect(find.textContaining('Automatic upload'), findsNothing, reason: '$page');
        await tester.pumpWidget(const SizedBox.shrink());
      }
      await _pump(tester, await _onTheWay(), const {}, recordings: [tried(1800)]);
      expect(find.textContaining('Uploads by itself'), findsOneWidget);
      expect(find.text('Next'), findsOneWidget);
      expect(find.textContaining('Automatic upload'), findsNothing);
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
