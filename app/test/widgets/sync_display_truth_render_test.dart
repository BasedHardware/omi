import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/conversations/widgets/sync_details_sheet.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/ui/ui.dart';
import '../helpers/sfpro_font_fixtures.dart';

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals, {this.state = const SyncState()});
  final SyncState state;
  final List<Wal> wals;
  @override
  SyncState get syncState => state;
  @override
  bool get isRateLimited => false;
  @override
  bool get isSyncing => state.isSyncing;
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

class _CountingSync extends _Sync {
  _CountingSync(super.wals);
  int builds = 0;
  @override
  SyncState get syncState {
    builds++;
    return super.syncState;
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

Future<void> _pump(WidgetTester tester, Widget page, WalStatus status,
    {List<Wal>? recordings, SyncState state = const SyncState()}) async {
  SharedPreferences.setMockInitialValues({});
  await SharedPreferencesUtil.init();
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final sync = _Sync(
      recordings ??
          [
            Wal(
                timerStart: 1790730000,
                codec: BleAudioCodec.opus,
                seconds: 30,
                status: status,
                storage: WalStorage.disk,
                device: 'phone')
          ],
      state: state);
  final device = _Device(), user = _User();
  addTearDown(sync.dispose);
  addTearDown(device.dispose);
  addTearDown(user.dispose);
  final previous = OmiColors.active;
  OmiColors.active = OmiPalette.dark;
  addTearDown(() => OmiColors.active = previous);
  {
    await tester.runAsync(() async {
      for (final entry in jsonDecode(await rootBundle.loadString('FontManifest.json')) as List<dynamic>) {
        final loader = FontLoader(entry['family'] as String);
        for (final font in entry['fonts'] as List<dynamic>) {
          loader.addFont(rootBundle.load(font['asset'] as String));
        }
        await loader.load();
      }

      for (final family in [
        'SF Pro Display',
        '.SF UI Text',
        '.SF UI Display',
        '.SF Pro Text',
        '.SF Pro Display',
        'CupertinoSystemText',
        'CupertinoSystemDisplay',
        'FlutterTest',
        'Roboto'
      ]) {
        final loader = FontLoader(family);
        loader.addFont(sfProFont('SFPRODISPLAYREGULAR.OTF'));
        loader.addFont(sfProFont('SFPRODISPLAYMEDIUM.OTF'));
        await loader.load();
      }
    });
  }
  final baseTheme = buildOmiTheme();
  final theme = baseTheme.copyWith(
    platform: TargetPlatform.iOS,
    textTheme: baseTheme.textTheme.apply(fontFamily: 'SF Pro Display'),
    primaryTextTheme: baseTheme.primaryTextTheme.apply(fontFamily: 'SF Pro Display'),
    appBarTheme: baseTheme.appBarTheme
        .copyWith(titleTextStyle: baseTheme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display')),
  );
  await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<DeviceProvider>.value(value: device),
        ChangeNotifierProvider<UserProvider>.value(value: user),
      ],
      child: RepaintBoundary(
          key: const ValueKey('sync-completion-evidence'),
          child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            theme: theme,
            debugShowCheckedModeBanner: false,
            home: page,
          ))));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
  // The phone knows an upload arrived, never that it is being transcribed.
  expect(find.textContaining(RegExp(r'^Transcribing($| ·)')), findsNothing);
}

Future<void> _capture(WidgetTester tester, String name) async {
  const evidence = String.fromEnvironment('OMI_SYNC_UI_EVIDENCE_DIR');
  if (evidence.isEmpty) return;
  await tester.runAsync(() async {
    final boundary = tester.renderObject<RenderRepaintBoundary>(find.byKey(const ValueKey('sync-completion-evidence')));
    final image = await boundary.toImage(pixelRatio: 2);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    final dir = await Directory(evidence).create(recursive: true);
    await File('${dir.path}/$name').writeAsBytes(bytes!.buffer.asUint8List());
    image.dispose();
  });
}

void main() {
  // Midday, so recordings minutes "ago" never cross midnight into a collapsed Yesterday group
  // (with the wall clock this test failed every night between 00:00 and about 01:00).
  final today = DateTime.now();
  final now = DateTime(today.year, today.month, today.day, 12);
  List<Wal> rows() {
    Wal row(int ago, int seconds, WalStatus status, {WalStorage storage = WalStorage.disk}) => Wal(
          timerStart: now.subtract(Duration(seconds: ago)).millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: seconds,
          status: status,
          storage: storage,
          device: 'synthetic',
          uploadedAt: now.millisecondsSinceEpoch ~/ 1000,
        );
    return [
      row(600, 74, WalStatus.miss, storage: WalStorage.sdcard),
      row(1800, 960, WalStatus.miss),
      row(86400, 120, WalStatus.uploaded),
      row(40 * 86400, 3600, WalStatus.uploaded)..uploadedAt = 0,
    ];
  }

  testWidgets('On the Way separates pending audio stalled uploads and server-only work', (tester) async {
    final store = PendingWorkStore(
        loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
        loadPending: () async => ApiSuccess(PendingWorkSnapshot(enabled: true, attentionUnseenCount: 0, items: [
              PendingWorkItem(
                id: 'synthetic-server',
                kind: 'recording',
                state: 'transcribing',
                conversationIds: const [],
                startedAt: now.subtract(const Duration(days: 2)),
                durationSeconds: 720,
              )
            ])));
    addTearDown(store.dispose);
    await store.refresh();
    await _pump(tester, OnTheWayPage(clock: () => now, pendingWork: store, multiFileSync: true), WalStatus.uploaded,
        recordings: rows());
    expect(find.text('Uploaded'), findsOneWidget);
    expect(find.text('Transcribing…'), findsOneWidget, reason: 'the server says so for its own work');
    expect(find.text('Your audio is safe on your device or phone'), findsOneWidget);
    expect(find.text('Server-reported work'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await _capture(tester, '001-mobile-ios-pending-work-truth.png');
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('Sync details counts only active folded pending audio', (tester) async {
    final sync = _Sync(rows()), device = _Device();
    addTearDown(sync.dispose);
    addTearDown(device.dispose);
    await _pump(
        tester,
        Scaffold(
            appBar: AppBar(title: const Text('Sync details')),
            body: SyncDetailsSheet(sync: sync, device: device, onHowSyncingWorks: () {})),
        WalStatus.uploaded);
    expect(find.text('Uploaded'), findsOneWidget);
    expect(find.text('2m'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await _capture(tester, '002-mobile-ios-sync-details-truth.png');
  });

  testWidgets('Offline Sync banner includes active server waits in its audio total', (tester) async {
    await _pump(tester, const AutoSyncPage(), WalStatus.uploaded,
        recordings: rows(), state: const SyncState(status: SyncStatus.syncing, phase: SyncPhase.downloadingFromDevice));
    expect(find.text('Syncing 19m of audio'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await _capture(tester, '003-mobile-ios-sync-banner-truth.png');
  });

  testWidgets('Offline Sync card never headlines backup copies of saved conversations', (tester) async {
    Wal phone(int ago, int seconds, {String? conversationId}) => Wal(
          timerStart: now.subtract(Duration(seconds: ago)).millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: seconds,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'synthetic',
        )..conversationId = conversationId;
    await _pump(tester, const AutoSyncPage(), WalStatus.miss,
        recordings: [phone(7200, 9 * 3600, conversationId: 'conv-1'), phone(3600, 6 * 3600, conversationId: 'conv-2')]);
    expect(find.textContaining('ready to sync'), findsNothing);
    // Backup copies are internal custody, never user work (ruling David 2026-12-14): with nothing
    // else pending the card says everything is synced, and the copies are not listed.
    expect(find.text('All recordings synced'), findsOneWidget);
    expect(find.text('No new recordings to sync'), findsNothing);
    expect(find.textContaining('Backup copies'), findsNothing);
    expect(find.text('On this phone'), findsNothing);
    expect(find.textContaining('15h'), findsNothing);
    expect(find.textContaining('Pending · 15h'), findsNothing, reason: 'the pending chip leaves copies out too');
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());

    // A copy retrying after a transient upload failure is still custody: the card claims synced, so
    // the Pending list must not show it either.
    await _pump(tester, const AutoSyncPage(), WalStatus.miss,
        recordings: [phone(7200, 9 * 3600, conversationId: 'conv-1')..retryCount = 1]);
    expect(find.text('All recordings synced'), findsOneWidget);
    expect(find.textContaining('9h'), findsNothing, reason: 'a retrying copy is not listed under Pending');
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());

    await _pump(tester, const AutoSyncPage(), WalStatus.miss,
        recordings: [phone(7200, 9 * 3600, conversationId: 'conv-1'), phone(600, 20 * 60)]);
    expect(find.text('20m ready to sync'), findsOneWidget, reason: 'copies never inflate the ready amount');
  });

  testWidgets('Sync details: the 15 s freshness tick makes no callbacks while the app is hidden (SCA-9445)',
      (tester) async {
    final sync = _CountingSync(rows()), device = _Device();
    addTearDown(sync.dispose);
    addTearDown(device.dispose);
    await _pump(
        tester, Scaffold(body: SyncDetailsSheet(sync: sync, device: device, onHowSyncingWorks: () {})), WalStatus.miss);
    await tester.pump(const Duration(seconds: 15));
    final shown = sync.builds;
    expect(shown, greaterThan(1), reason: 'in front, the tick refreshes the relative times');
    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    final hidden = sync.builds;
    for (var i = 0; i < 40; i++) {
      await tester.pump(const Duration(seconds: 15));
    }
    expect(sync.builds, hidden, reason: 'zero tick callbacks over 10 min hidden');
    for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    expect(sync.builds, hidden + 1, reason: 'one refresh on return');
    await tester.pump(const Duration(seconds: 15));
    expect(sync.builds, hidden + 2, reason: 'then the normal tick');
    await tester.pumpWidget(const SizedBox.shrink());
  });

  group('backup copies of saved conversations are internal custody, never shown as waiting', () {
    Wal phoneOnly(int ago, int seconds, {String? conversationId}) => Wal(
          timerStart: now.subtract(Duration(seconds: ago)).millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: seconds,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'synthetic',
          onDeviceOnly: true,
          capturedOnDeviceOnly: true,
        )..conversationId = conversationId;

    testWidgets('Sync details shows the user pipeline; backup copies only in the support export', (tester) async {
      String? copied;
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String?;
        return null;
      });
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, null));
      final sync = _Sync([phoneOnly(7200, 2 * 3600, conversationId: 'conv-1'), phoneOnly(600, 20 * 60)]);
      final device = _Device();
      addTearDown(sync.dispose);
      addTearDown(device.dispose);
      await _pump(
          tester,
          Scaffold(
              appBar: AppBar(title: const Text('Sync details')),
              body: SyncDetailsSheet(sync: sync, device: device, onHowSyncingWorks: () {})),
          WalStatus.miss);
      for (final label in ['Your Omi', 'On your Omi', 'Waiting to upload', 'Uploaded']) {
        expect(find.text(label), findsOneWidget, reason: label);
      }
      // Untranscribed phone-only audio only; the 2h linked copy is not counted.
      expect(find.text('On-device only'), findsOneWidget);
      expect(find.text('20m'), findsOneWidget);
      expect(find.text('2h'), findsNothing);
      for (final old in ['Waiting on your Omi', 'Waiting on this phone', 'Audio waiting on phone']) {
        expect(find.text(old), findsNothing, reason: old);
      }
      expect(find.text('Backup copies of saved conversations'), findsNothing);
      expect(tester.takeException(), isNull);
      await _capture(tester, '004-mobile-ios-sync-details-phone-backups.png');
      await tester.tap(find.text('Copy details for support'));
      await tester.pump();
      expect(copied, contains('On-device only: 20m'));
      expect(copied, contains('Backup copies of saved conversations: 2h'));
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(seconds: 5));
    });

    testWidgets('Offline Sync and On the Way read caught up when only backup copies remain', (tester) async {
      await _pump(tester, const AutoSyncPage(), WalStatus.miss,
          recordings: [phoneOnly(7200, 2 * 3600, conversationId: 'conv-1')]);
      expect(find.text('All recordings synced'), findsOneWidget);
      expect(find.text('No new recordings to sync'), findsNothing);
      expect(find.textContaining('without confirmed transcription'), findsNothing);
      expect(find.textContaining('Backup copies'), findsNothing);
      expect(tester.takeException(), isNull);
      await _capture(tester, '005-mobile-ios-offline-sync-phone-backups.png');
      await tester.pumpWidget(const SizedBox.shrink());

      await _pump(tester, OnTheWayPage(clock: () => now, multiFileSync: true), WalStatus.miss,
          recordings: [phoneOnly(7200, 2 * 3600, conversationId: 'conv-1')]);
      expect(find.text('All recordings are synced'), findsOneWidget);
      expect(find.textContaining('Backup copies'), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });

  // The server answers `processing` + `batch_unit_held` for these forever; the phone keeps its copy.
  group('a server-held upload is not shown as waiting', () {
    Wal upload(int ago, int seconds, {bool held = false, int? uploadedAgo}) => Wal(
          timerStart: now.subtract(Duration(seconds: ago)).millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: seconds,
          status: WalStatus.uploaded,
          storage: WalStorage.disk,
          device: 'synthetic',
          uploadedAt: now.subtract(Duration(seconds: uploadedAgo ?? 0)).millisecondsSinceEpoch ~/ 1000,
          serverHeld: held,
        )..jobId = 'job-$ago';

    testWidgets('On the Way lists neither a day row nor a stalled row for it', (tester) async {
      await _pump(tester, OnTheWayPage(clock: () => now, multiFileSync: true), WalStatus.uploaded,
          recordings: [upload(3600, 120, held: true), upload(40 * 86400, 600, held: true, uploadedAgo: 39 * 86400)]);
      expect(find.text('All recordings are synced'), findsOneWidget);
      expect(find.byKey(const Key('on_the_way_days')), findsNothing);
      expect(find.byKey(const Key('on_the_way_stalled_details')), findsNothing);
      expect(find.text('Uploaded'), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());

      // An upload still being worked on keeps its row, with its own audio only.
      await _pump(tester, OnTheWayPage(clock: () => now, multiFileSync: true), WalStatus.uploaded,
          recordings: [upload(3600, 120, held: true), upload(1800, 300)]);
      expect(find.byKey(const Key('on_the_way_days')), findsOneWidget);
      expect(find.text('Uploaded'), findsOneWidget);
      expect(find.textContaining('5m'), findsOneWidget);
      expect(find.textContaining('7m'), findsNothing);
      expect(find.byKey(const Key('on_the_way_stalled_details')), findsNothing);
    });

    testWidgets('Sync details leaves it out of Uploaded and of the awaiting-results count', (tester) async {
      String? copied;
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String?;
        return null;
      });
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, null));
      final sync = _Sync([upload(3600, 120, held: true), upload(7200, 240, held: true), upload(1800, 300)]);
      final device = _Device();
      addTearDown(sync.dispose);
      addTearDown(device.dispose);
      await _pump(
          tester,
          Scaffold(
              appBar: AppBar(title: const Text('Sync details')),
              body: SyncDetailsSheet(sync: sync, device: device, onHowSyncingWorks: () {})),
          WalStatus.uploaded);
      expect(find.text('Uploaded'), findsOneWidget);
      expect(find.text('5m'), findsOneWidget);
      expect(find.text('11m'), findsNothing);
      await tester.tap(find.text('Copy details for support'));
      await tester.pump();
      expect(copied, contains('Uploaded: 5m'));
      expect(copied, contains('Uploaded files awaiting results: 1'));
      expect(copied, contains('Audio files: 3'), reason: 'the file total is unchanged');
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(seconds: 5));
    });

    testWidgets('the Offline Sync card is calm when only held uploads remain', (tester) async {
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded,
          recordings: [upload(3600, 120, held: true), upload(40 * 86400, 600, held: true, uploadedAgo: 39 * 86400)]);
      // Calm, but no completion claim: the server made no conversation from them.
      expect(find.text('No new recordings to sync'), findsOneWidget);
      expect(find.text('All recordings synced'), findsNothing);
      expect(find.textContaining('Uploaded ·'), findsNothing);
      expect(find.text('Processing on Omi…'), findsNothing);
      expect(find.text('Uploads waiting on the server'), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());

      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded,
          recordings: [upload(3600, 120, held: true), upload(1800, 300)]);
      expect(find.text('Uploaded · 5m'), findsOneWidget);
    });

    testWidgets('Offline Sync lists it under Synced, not Pending, and leaves it out of the Pending total',
        (tester) async {
      // Only held uploads: nothing is pending, and both are listed as synced recordings.
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded,
          recordings: [upload(3600, 120, held: true), upload(40 * 86400, 600, held: true, uploadedAgo: 39 * 86400)]);
      expect(find.text('No new recordings to sync'), findsOneWidget);
      expect(find.text('Pending'), findsOneWidget, reason: 'no amount beside Pending');
      expect(find.textContaining('Pending ·'), findsNothing);
      expect(find.text('No pending recordings'), findsOneWidget);
      expect(find.text('Uploaded'), findsNothing);
      expect(find.text('Transcription unavailable'), findsNothing);
      await tester.tap(find.text('Synced'));
      await tester.pump();
      expect(find.text('Transcription unavailable'), findsNWidgets(2));
      expect(find.text('Processed'), findsNothing, reason: 'the server made no conversation from them');
      expect(find.text('Uploaded'), findsNothing);
      expect(find.text('No synced recordings yet'), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());

      // With an upload the server is still working on: Pending holds that one only, with its own length.
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded,
          recordings: [upload(3600, 120, held: true), upload(1800, 300)]);
      expect(find.text('Pending · 5m'), findsOneWidget);
      expect(find.text('Uploaded'), findsOneWidget);
      expect(find.textContaining('· 2m'), findsNothing, reason: 'the held recording is not in the Pending list');
      expect(find.text('Transcription unavailable'), findsNothing);
      await tester.tap(find.text('Synced'));
      await tester.pump();
      expect(find.text('Transcription unavailable'), findsOneWidget);
      expect(find.text('Processed'), findsNothing);
      expect(find.textContaining('· 2m'), findsOneWidget);
      expect(find.text('Uploaded'), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a synced recording with a held file is not labelled Processed', (tester) async {
      // Two consecutive files of one recording: the first transcribed, the second held.
      final done = upload(3600, 75)..status = WalStatus.synced;
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded,
          recordings: [upload(3525, 75, held: true), done, upload(9 * 3600, 60)..status = WalStatus.synced]);
      expect(find.text('No new recordings to sync'), findsOneWidget);
      await tester.tap(find.text('Synced'));
      await tester.pump();
      expect(find.text('Transcription unavailable'), findsOneWidget, reason: 'the two-file recording');
      expect(find.text('Processed'), findsOneWidget, reason: 'the recording with no held file');
      expect(tester.takeException(), isNull);
    });

    testWidgets('without a held upload the card still reads All recordings synced', (tester) async {
      await _pump(tester, const AutoSyncPage(), WalStatus.synced);
      expect(find.text('All recordings synced'), findsOneWidget);
      expect(find.text('No new recordings to sync'), findsNothing);
    });
  });

  testWidgets('backup copy rows are not listed as pending; new audio beside them still waits', (tester) async {
    Wal phone(int ago, int seconds, {bool refused = false}) {
      final wal = Wal(
        timerStart: now.subtract(Duration(seconds: ago)).millisecondsSinceEpoch ~/ 1000,
        codec: BleAudioCodec.opus,
        seconds: seconds,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'synthetic',
      );
      if (refused) wal.noteRecordWait(nowSeconds: now.millisecondsSinceEpoch ~/ 1000, longestServerHint: false);
      return wal;
    }

    // One refused copy, and one recording made of two refused files (a grouped row).
    await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: [
      phone(3500, 60, refused: true),
      phone(3600, 60, refused: true),
      phone(7200, 60, refused: true),
    ]);
    expect(find.text('All recordings synced'), findsOneWidget);
    expect(find.text('On this phone'), findsNothing);
    expect(find.text('Waiting to sync'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());

    // A new recording next to them still waits, and a recording that mixes a copy with new audio does too.
    await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: [
      phone(3500, 60),
      phone(3600, 60, refused: true),
      phone(7200, 60),
      phone(10800, 60, refused: true),
    ]);
    expect(find.text('On this phone'), findsNothing);
    expect(find.text('Waiting to sync'), findsNWidgets(2));
    expect(tester.takeException(), isNull);
  });

  // The refused backup copy rule and the server-held rule on one phone.
  testWidgets('a refused backup copy next to a server-held recording: neither waits, the held one is not done',
      (tester) async {
    final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
    List<Wal> phone() => [
          Wal(
            timerStart: nowSeconds - 7200,
            codec: BleAudioCodec.opus,
            seconds: 60,
            status: WalStatus.miss,
            storage: WalStorage.disk,
            device: 'synthetic',
          )..noteRecordWait(nowSeconds: nowSeconds, longestServerHint: false),
          Wal(
            timerStart: nowSeconds - 3600,
            codec: BleAudioCodec.opus,
            seconds: 120,
            status: WalStatus.uploaded,
            storage: WalStorage.disk,
            device: 'synthetic',
            uploadedAt: nowSeconds - 3000,
            serverHeld: true,
          )..jobId = 'job-held',
        ];

    await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: phone());
    expect(find.text('No new recordings to sync'), findsOneWidget);
    expect(find.text('All recordings synced'), findsNothing);
    expect(find.textContaining('ready to sync'), findsNothing);
    expect(find.textContaining('Uploaded'), findsNothing);
    expect(find.text('Uploads waiting on the server'), findsNothing);
    // Pending tab: the copy is internal custody and not listed; no amount beside Pending.
    expect(find.text('Pending'), findsOneWidget);
    expect(find.textContaining('Pending ·'), findsNothing);
    expect(find.text('On this phone'), findsNothing);
    expect(find.text('Waiting to sync'), findsNothing);
    expect(find.text('Transcription unavailable'), findsNothing);
    expect(find.textContaining('· 2m'), findsNothing, reason: 'the held recording is not in the Pending list');
    // Synced tab: the held recording only.
    await tester.tap(find.text('Synced'));
    await tester.pump();
    expect(find.text('Transcription unavailable'), findsOneWidget);
    expect(find.textContaining('· 2m'), findsOneWidget);
    expect(find.text('On this phone'), findsNothing);
    expect(find.text('Processed'), findsNothing);
    expect(find.text('No new recordings to sync'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());

    // Sync details: nothing waiting, nothing transcribing; the copy only in the support export.
    String? copied;
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String?;
      return null;
    });
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, null));
    final sync = _Sync(phone());
    final device = _Device();
    addTearDown(sync.dispose);
    addTearDown(device.dispose);
    await _pump(
        tester,
        Scaffold(
            appBar: AppBar(title: const Text('Sync details')),
            body: SyncDetailsSheet(sync: sync, device: device, onHowSyncingWorks: () {})),
        WalStatus.miss);
    expect(find.text('Backup copies of saved conversations'), findsNothing);
    expect(find.text('1m'), findsNothing);
    expect(find.text('2m'), findsNothing);
    await tester.tap(find.text('Copy details for support'));
    await tester.pump();
    expect(copied, contains('Waiting to upload: 0s'));
    expect(copied, contains('Backup copies of saved conversations: 1m'));
    expect(copied, contains('Uploaded: 0s'));
    expect(copied, isNot(contains('Uploaded files awaiting results')));
    expect(copied, contains('Audio files: 2'));
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 5));
  });
}
