import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/recording_blocks.dart' show groupRecordingBlocksCallsForTesting;
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/pages/conversations/widgets/phone_recordings.dart';
import 'package:omi/pages/conversations/widgets/sync_details_sheet.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/upload_health.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';
import '../helpers/sfpro_font_fixtures.dart';

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals);
  final List<Wal> wals;
  @override
  SyncState syncState = const SyncState();
  @override
  bool get isRingDownloading => false;
  @override
  int get readyRingSeconds => freshRingBacklog?.seconds ?? 0;
  @override
  ({int seconds, int bytes})? freshRingBacklog;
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
  int get needsAttentionWalsCount => wals.where((w) => w.status == WalStatus.corrupted).length;
  @override
  List<Wal> get syncedWals => wals.where((wal) => wal.status == WalStatus.synced).toList();
  @override
  List<Wal> get pendingDeletableWals => missingWals;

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

  List<Wal>? shared;
  @override
  bool canPlayOrShareWal(Wal wal) => wal.filePath != null;
  bool? requireComplete;
  bool failShare = false;
  Completer<void>? pendingShare;
  int shareAttempts = 0;
  @override
  Future<void> shareRecordingAsWav(List<Wal> wals, {bool requireAllParts = false}) async {
    shareAttempts++;
    if (failShare) throw StateError('Share failed');
    if (pendingShare != null) await pendingShare!.future;
    shared = wals;
    requireComplete = requireAllParts;
  }

  String? retainedPendingId;
  List<Wal>? discoveredWals;

  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(wals);
  @override
  Future<StorageClearOutcome> clearStorage(
    StorageClearScope scope, {
    String? firmwareVersion,
    void Function(StorageClearProgress progress)? onProgress,
    Duration settleTimeout = const Duration(seconds: 20),
  }) async {
    final targets = storageClearTargets(wals, scope);
    final ids = targets.map((wal) => wal.id).toSet();
    wals.removeWhere((wal) => ids.contains(wal.id) && wal.id != retainedPendingId);
    if (targets.any(isDeviceStoredWal)) await discoverDeviceWals(firmwareVersion: firmwareVersion);
    notifyListeners();
    return verifyStorageClear(targets: targets, current: wals, elapsed: Duration.zero, failed: false);
  }

  @override
  int get pendingStatusCount => missingWals.length + uploadedWals.length;
  @override
  int get syncedStatusCount => wals.where((w) => w.status == WalStatus.synced).length;
  @override
  int get corruptedStatusCount => needsAttentionWalsCount;
  @override
  List<Wal> get filteredByStatusWals => [...missingWals, ...uploadedWals];
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) =>
      filter == WalDisplayFilter.pending ? wals.where((w) => w.status != WalStatus.synced).toList() : wals;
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
  RingStatus? get ringStatus => null;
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

Future<_Sync> _pump(WidgetTester tester, Widget page, WalStatus status, {List<Wal>? recordings, String? uid}) async {
  SharedPreferences.setMockInitialValues({if (uid != null) 'uid': uid});
  await SharedPreferencesUtil.init();
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final sync = _SyncWithDiscovery(recordings ??
      [
        Wal(
            timerStart: 1790730000,
            codec: BleAudioCodec.opus,
            seconds: 30,
            status: status,
            storage: WalStorage.disk,
            device: 'phone')
      ]);
  final device = _Device(), user = _User();
  addTearDown(sync.dispose);
  addTearDown(device.dispose);
  addTearDown(user.dispose);
  final previous = OmiColors.active;
  OmiColors.active = OmiPalette.dark;
  addTearDown(() => OmiColors.active = previous);
  const evidence = String.fromEnvironment('OMI_SYNC_UI_EVIDENCE_DIR');
  if (evidence.isNotEmpty) {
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
    snackBarTheme: baseTheme.snackBarTheme.copyWith(
      contentTextStyle: baseTheme.snackBarTheme.contentTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
    ),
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
  if (status == WalStatus.uploaded) {
    // An indeterminate processing spinner is expected until the server settles.
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
  } else {
    await tester.pumpAndSettle();
  }
  // The phone knows an upload arrived, never that it is being transcribed.
  expect(find.textContaining(RegExp(r'^Transcribing($| ·)')), findsNothing);
  return sync;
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

Future<AppLocalizations> _clearPending(WidgetTester tester, {bool onOmi = false}) async {
  final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
  await tester.tap(find.byTooltip(l.manageStorage));
  await tester.pumpAndSettle();
  await tester.tap(find.text(onOmi ? l.storageDeleteFromOmi : l.storageDeleteFromPhone));
  await tester.pumpAndSettle();
  expect(find.text(l.storageDeletePendingMessage), findsOneWidget);
  await tester.tap(find.text(l.delete).last);
  await tester.pumpAndSettle();
  return l;
}

void main() {
  testWidgets('classic inventory counts recordings, hides backups and opens all files', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal part(int i, WalStatus status) => Wal(
        timerStart: now - i * 10,
        seconds: 10,
        device: 'omi',
        codec: BleAudioCodec.opus,
        storage: WalStorage.disk,
        status: status,
        filePath: 'audio_$i.bin');
    final files = [
      for (var i = 1; i <= 25; i++) part(i, WalStatus.miss)..originalStorage = WalStorage.sdcard,
      for (var i = 26; i <= 28; i++) part(i, WalStatus.miss)..conversationId = 'live',
      for (var i = 29; i <= 31; i++) part(i, WalStatus.synced),
      for (var i = 32; i <= 34; i++) part(i, WalStatus.outsideRecoveryWindow),
    ];
    final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: files);
    final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
    expect(find.text('${l.pending}  1'), findsOneWidget);
    expect(find.text('${l.synced}  1'), findsOneWidget);
    expect(find.text('${l.failedStatus}  1'), findsOneWidget);
    expect(find.text('${l.storageOnThisPhone} · 1'), findsOneWidget);
    expect(find.text('${l.syncStatusOnDevice} · 1'), findsNothing);
    // Backup copies are internal custody, not a pending section (ruling David 2026-12-14).
    expect(find.text(l.syncBackupChecking), findsNothing);
    expect(find.textContaining(l.syncDetailsBeingChecked), findsNothing);
    expect(find.textContaining('4m 10s · From SD'), findsOneWidget);
    expect(sync.storageAmounts.phonePendingCount, 28);
    expect(sync.storageAmounts.phonePendingSeconds, 280);
    await _capture(tester, '006-mobile-ios-sync-recordings.png');
    await tester.tap(find.textContaining('4m 10s · From SD'));
    await tester.pumpAndSettle();
    expect(find.textContaining('0:10 · 10s · From SD'), findsOneWidget);
    await _capture(tester, '007-mobile-ios-sync-files.png');
    await tester.tap(find.byType(OmiCloseButton));
    await tester.pumpAndSettle();
    await tester.drag(find.byType(Dismissible).first, const Offset(-500, 0));
    await tester.pumpAndSettle();
    expect(find.textContaining(l.syncDeleteWholeRecording(25)), findsOneWidget);
    await _capture(tester, '008-mobile-ios-sync-confirm.png');
    await tester.tap(find.text(l.cancel));
    await tester.pumpAndSettle();
    expect(sync.allWals, hasLength(34));
    await tester.tap(find.text('${l.failedStatus}  1'));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('too_old_download')));
    await tester.pumpAndSettle();
    expect(sync.shared, files.sublist(31));
    expect(sync.allWals, hasLength(34));
    expect(tester.takeException(), isNull);
  });

  testWidgets("a grouped recording's file list offers Share Recording for the audio on the phone", (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal part(int i, {String? path}) => Wal(
        timerStart: now - i * 10,
        seconds: 10,
        device: 'omi',
        codec: BleAudioCodec.opus,
        storage: WalStorage.disk,
        status: WalStatus.miss,
        filePath: path);
    final files = [for (var i = 1; i <= 3; i++) part(i, path: 'audio_$i.bin')];
    final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: files);
    final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
    await tester.tap(find.textContaining('· 30s'));
    await tester.pumpAndSettle();
    expect(find.text(l.shareRecording), findsOneWidget);
    await tester.tap(find.text(l.shareRecording));
    await tester.pumpAndSettle();
    expect(sync.shared, orderedEquals(files.reversed));
    expect(sync.requireComplete, isTrue);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Share Recording outlives the Pending row when it moves to Synced', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal part(int i) => Wal(
        timerStart: now - i * 10,
        seconds: 10,
        device: 'omi',
        codec: BleAudioCodec.opus,
        storage: WalStorage.disk,
        status: WalStatus.miss,
        filePath: 'audio_$i.bin');
    final files = [part(1), part(2), part(3)];
    final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: [...files]);
    final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
    final row = tester.element(find.byType(WalListItem));
    await tester.tap(find.textContaining('· 30s'));
    await tester.pumpAndSettle();

    for (final file in files) {
      file.status = WalStatus.synced;
    }
    sync.notifyListeners();
    await tester.pumpAndSettle();
    expect(row.mounted, isFalse);
    expect(find.text('${l.synced}  1'), findsOneWidget);

    // A new file rebuilds the open sheet after the row that launched it is gone.
    sync.wals.add(part(100));
    sync.notifyListeners();
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    sync.failShare = true;
    await tester.tap(find.text(l.shareRecording));
    await tester.pumpAndSettle();
    // A SnackBar in the page behind the modal is in the tree but invisible.
    final feedback = find.text(l.wrappedFailedToShare);
    expect(feedback, findsOneWidget);
    expect(ModalRoute.of(tester.element(feedback))!.isCurrent, isTrue);

    sync.failShare = false;
    sync.pendingShare = Completer<void>();
    await tester.tap(find.text(l.shareRecording));
    await tester.pump();
    expect(find.byType(OmiSpinner), findsOneWidget);
    expect(feedback, findsNothing);
    await tester.tap(find.text(l.shareRecording));
    expect(sync.shareAttempts, 2);
    sync.pendingShare!.complete();
    await tester.pumpAndSettle();
    expect(find.byType(OmiSpinner), findsNothing);
    expect(feedback, findsNothing);
    expect(sync.shared, orderedEquals(files.reversed));
    expect(sync.requireComplete, isTrue);
    expect(tester.takeException(), isNull);
  });

  testWidgets('closing the file sheet ignores a late share failure', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: [
      for (var i = 1; i <= 3; i++)
        Wal(
          timerStart: now - i * 10,
          seconds: 10,
          device: 'omi',
          codec: BleAudioCodec.opus,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          filePath: 'audio_$i.bin',
        ),
    ]);
    final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
    await tester.tap(find.textContaining('· 30s'));
    await tester.pumpAndSettle();
    sync.pendingShare = Completer<void>();
    await tester.tap(find.text(l.shareRecording));
    await tester.pump();
    expect(find.byType(OmiSpinner), findsOneWidget);
    expect(sync.shareAttempts, 1);
    await tester.tap(find.byType(OmiCloseButton));
    await tester.pumpAndSettle();
    expect(find.text(l.shareRecording), findsNothing);
    sync.pendingShare!.completeError(StateError('Late share failure'));
    await tester.pumpAndSettle();
    expect(find.text(l.wrappedFailedToShare), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('a missing middle file never offers a shorter WAV as the entire recording', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final files = [
      for (var i = 1; i <= 3; i++)
        Wal(
          timerStart: now - i * 10,
          seconds: 10,
          device: 'omi',
          codec: BleAudioCodec.opus,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          filePath: i == 2 ? null : 'audio_$i.bin',
        ),
    ];
    final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: files);
    final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
    await tester.tap(find.textContaining('· 30s'));
    await tester.pumpAndSettle();
    expect(find.text(l.shareRecording), findsNothing);
    expect(sync.shared, isNull);
    expect(tester.takeException(), isNull);
  });

  for (final change in ['missing file', 'replaced file', 'account switch']) {
    testWidgets('a $change while the file sheet is open prevents sharing', (tester) async {
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final files = [
        for (var i = 1; i <= 3; i++)
          Wal(
              timerStart: now - i * 10,
              seconds: 10,
              device: 'omi',
              codec: BleAudioCodec.opus,
              storage: WalStorage.disk,
              status: WalStatus.miss,
              filePath: 'audio_$i.bin'),
      ];
      final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: files);
      final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
      await tester.tap(find.textContaining('· 30s'));
      await tester.pumpAndSettle();
      if (change == 'account switch') {
        SharedPreferencesUtil().uid = 'another-user';
      } else {
        files[1].filePath = change == 'missing file' ? null : 'replacement.bin';
      }
      await tester.tap(find.text(l.shareRecording));
      await tester.pumpAndSettle();
      expect(sync.shared, isNull);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('server wait shows automatic retry without a deadline and clears after success', (tester) async {
    final previous = UploadHealth.instance;
    var now = DateTime.now();
    final health = UploadHealth.instance = UploadHealth(clock: () => now);
    addTearDown(() => UploadHealth.instance = previous);
    for (var i = 0; i < 3; i++) {
      health.recordFailure(UploadFailureKind.server);
      now = now.add(const Duration(minutes: 5));
    }
    final files = [
      for (var i = 1; i <= 25; i++)
        Wal(
            timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000 - i * 10,
            seconds: 10,
            device: 'omi',
            codec: BleAudioCodec.opus,
            storage: WalStorage.disk,
            status: WalStatus.miss,
            filePath: 'audio_$i.bin'),
    ];
    final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: files);
    final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
    expect(find.text(l.syncWaitingAutoRetry), findsOneWidget);
    await _capture(tester, '009-mobile-ios-sync-server-wait.png');
    health.recordAccepted();
    sync.notifyListeners();
    await tester.pumpAndSettle();
    expect(find.text(l.syncWaitingAutoRetry), findsNothing);
  });

  testWidgets('legacy Offline Sync never claims completion while a recording needs attention', (tester) async {
    await _pump(tester, const SyncPage(), WalStatus.corrupted);
    expect(find.text('Needs attention · 1 recording'), findsOneWidget);
    expect(find.text('All recordings synced'), findsNothing);
    expect(find.text('All caught up'), findsNothing);
    expect(tester.takeException(), isNull);
    await _capture(tester, '003-mobile-ios-sync-needs-attention.png');
  });

  for (final legacy in [false, true]) {
    testWidgets('phone-only and allowance-held work stay out of cloud totals (legacy=$legacy)', (tester) async {
      final start = DateTime.now().subtract(const Duration(hours: 2)).millisecondsSinceEpoch ~/ 1000;
      Wal phone(int offset, int seconds) => Wal(
            timerStart: start + offset,
            codec: BleAudioCodec.opus,
            seconds: seconds,
            status: WalStatus.miss,
            storage: WalStorage.disk,
            onDeviceOnly: true,
          );
      final kept = phone(0, 300)..keptForAllowance = true;
      final sync =
          await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.miss, recordings: [kept]);
      expect(find.text('All recordings synced'), findsNothing);
      expect(find.text('Review recordings'), findsNothing);
      sync.wals.addAll([phone(600, 120), phone(1200, 60)..onDeviceOnly = false]);
      sync.notifyListeners();
      await tester.pumpAndSettle();
      expect(find.text('1m ready to sync'), findsOneWidget);
      expect(find.textContaining('2m on this phone'), findsOneWidget);
      expect(find.text('Review recordings'), findsNothing);
    });

    testWidgets('expired upload cannot hide ready Sync action (legacy=$legacy)', (tester) async {
      final stale = Wal(
          timerStart: 1700000000,
          codec: BleAudioCodec.opus,
          seconds: 120,
          status: WalStatus.uploaded,
          storage: WalStorage.disk);
      final ready = Wal(
          timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk);
      await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.miss, recordings: [stale, ready]);
      final l = AppLocalizations.of(tester.element(find.byType(legacy ? SyncPage : AutoSyncPage)));
      expect(find.text(l.syncCardReadyAmount(OmiDuration.compact(60, l))), findsOneWidget);
      expect(find.text(l.sync), findsOneWidget);
      expect(stale.status, WalStatus.uploaded);
      expect(ready.status, WalStatus.miss);
      expect(tester.takeException(), isNull);
      await _capture(
          tester,
          legacy
              ? '006-mobile-ios-legacy-ready-with-stalled-upload.png'
              : '005-mobile-ios-sync-ready-with-stalled-upload.png');
    });

    testWidgets('an upload the server keeps reporting as processing cannot hide ready Sync action (legacy=$legacy)',
        (tester) async {
      // #27618: one job answered "processing, 1/1 segments" for over a day. Each answer renews its
      // pending span, so the card kept naming the upload with no way to upload the hours behind it.
      final nowSeconds = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final stuck = Wal(
          timerStart: nowSeconds - 2 * 86400,
          codec: BleAudioCodec.opus,
          seconds: 18,
          status: WalStatus.uploaded,
          storage: WalStorage.disk)
        ..jobId = 'bp_synthetic'
        ..uploadedAt = nowSeconds - 2 * 86400
        ..jobPendingConfirmedAt = nowSeconds;
      final ready = Wal(
          timerStart: nowSeconds - 3600,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk);
      await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
          recordings: [stuck, ready]);
      final l = AppLocalizations.of(tester.element(find.byType(legacy ? SyncPage : AutoSyncPage)));
      expect(find.text('${l.syncSectionUploaded} · ${OmiDuration.compact(18, l)}'), findsOneWidget);
      expect(find.text(l.sync), findsOneWidget);
      expect(stuck.status, WalStatus.uploaded);
      expect(tester.takeException(), isNull);
      await _capture(
          tester,
          legacy
              ? '012-mobile-ios-legacy-ready-behind-processing-upload.png'
              : '011-mobile-ios-sync-ready-behind-processing-upload.png');
    });

    testWidgets('expired uploads wait on the server calmly, without a processing spinner (legacy=$legacy)',
        (tester) async {
      final wal = Wal(
          timerStart: DateTime.now().subtract(const Duration(days: 40)).millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: 120,
          status: WalStatus.uploaded,
          storage: WalStorage.disk);
      await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded, recordings: [wal]);
      // Card header and per-row label share one predicate (stalledUploadsAt), so they share one meaning.
      expect(find.text('Uploads waiting on the server'), findsNWidgets(2));
      expect(find.text('Transcribing'), findsNothing);
      // Classic names its section the same way; the multi-file card keeps one Sync details link, no pill.
      if (legacy) expect(find.text('Uploads waiting on the server · 1'), findsOneWidget);
      if (!legacy) expect(find.text('Sync details'), findsOneWidget);
      expect(find.text('Transcription unavailable'), findsNothing);
      expect(find.byType(OmiSpinner), findsNothing);
      expect(find.textContaining('Turning'), findsNothing);
      expect(wal.status, WalStatus.uploaded);
      expect(walDeletionAllowed(wal), isFalse);
    });
  }

  for (final legacy in [false, true]) {
    Wal upload(int offset, {bool fresh = false, bool held = false}) => Wal(
          timerStart: 1790730000 + offset,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.uploaded,
          storage: WalStorage.disk,
          device: 'phone',
          uploadedAt: fresh ? DateTime.now().millisecondsSinceEpoch ~/ 1000 : 1790730100,
          serverHeld: held,
        );

    // Held for the monthly allowance with no saved date, read one minute into a new month. The
    // page has no clock seam (freshness reads DateTime.now), so the held label must not depend on it.
    for (final fresh in [true, false]) {
      testWidgets('an allowance-held upload reads Waiting to process (legacy=$legacy, fresh=$fresh)', (tester) async {
        await withClock(Clock.fixed(DateTime.utc(2027, 1, 1, 0, 1)), () async {
          await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
              recordings: [upload(0, fresh: fresh)..allowanceHeld = true]);
        });
        final l = AppLocalizations.of(tester.element(find.byType(legacy ? SyncPage : AutoSyncPage)));
        expect(find.text(l.heldAudioWaitingStatus), findsOneWidget);
        expect(find.text(l.syncSectionUploaded), findsNothing);
        expect(find.text(l.processing), findsNothing);
      });
    }

    testWidgets('an upload the server no longer holds reads Uploaded (legacy=$legacy)', (tester) async {
      await withClock(Clock.fixed(DateTime.utc(2027, 1, 1, 0, 1)), () async {
        await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
            recordings: [upload(0, fresh: true)]);
      });
      final l = AppLocalizations.of(tester.element(find.byType(legacy ? SyncPage : AutoSyncPage)));
      expect(find.text(l.syncSectionUploaded), findsOneWidget);
      expect(find.text(l.heldAudioWaitingStatus), findsNothing);
    });

    // The card and the classic heading agree with their rows: audio held for the allowance waits and
    // never counts as uploaded. Read one minute into a new month, with no saved date.
    group('totals with allowance-held uploads (legacy=$legacy)', () {
      final now = DateTime.now().toUtc();
      final boundary = DateTime.utc(now.year, now.month + 1, 1, 0, 1);
      // Fresh against the fixed clock and the wall clock alike, on any day.
      final uploadedAt = boundary.subtract(const Duration(minutes: 1)).millisecondsSinceEpoch ~/ 1000;
      Wal heldUpload({int offset = 0, int seconds = 60, bool held = true}) => Wal(
            timerStart: 1790730000 + offset,
            codec: BleAudioCodec.opus,
            seconds: seconds,
            status: WalStatus.uploaded,
            storage: WalStorage.disk,
            device: 'phone',
            uploadedAt: uploadedAt,
          )..allowanceHeld = held;

      late _Sync pumped;
      Future<AppLocalizations> pumpHeld(WidgetTester tester, List<Wal> recordings) async {
        await withClock(Clock.fixed(boundary), () async {
          pumped = await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
              recordings: recordings);
        });
        return AppLocalizations.of(tester.element(find.byType(legacy ? SyncPage : AutoSyncPage)));
      }

      testWidgets('all held: the card waits with the held notice, no uploaded amount or progress', (tester) async {
        final l = await pumpHeld(tester, [heldUpload()]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsOneWidget);
        expect(find.text(l.heldAudioKeptNotice), findsOneWidget);
        expect(find.textContaining(l.syncSectionUploaded), findsNothing);
        expect(find.text(l.syncProcessingBackgroundHint), findsNothing);
        expect(find.byType(OmiSpinner), findsNothing);
        if (legacy) expect(find.text('${l.heldAudioWaitingStatus} · 1'), findsOneWidget);
      });

      testWidgets('mixed: the card counts only the audio that is not held', (tester) async {
        final l = await pumpHeld(tester, [heldUpload(offset: 7200, seconds: 120, held: false), heldUpload()]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text('${l.syncSectionUploaded} · ${dur(120)}'), findsOneWidget);
        expect(find.text('${l.syncSectionUploaded} · ${dur(180)}'), findsNothing);
        expect(find.text(l.heldAudioWaitingStatus), findsOneWidget);
        expect(find.text(l.syncProcessingBackgroundHint), findsOneWidget);
        if (legacy) {
          expect(find.text('${l.syncSectionUploaded} · 2'), findsOneWidget);
        }
      });

      testWidgets('cleared: the card and heading read Uploaded again', (tester) async {
        final l = await pumpHeld(tester, [heldUpload(held: false)]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text('${l.syncSectionUploaded} · ${dur(60)}'), findsOneWidget);
        expect(find.textContaining(l.heldAudioWaitingStatus), findsNothing);
        expect(find.text(l.heldAudioKeptNotice), findsNothing);
        if (legacy) expect(find.text('${l.syncSectionUploaded} · 1'), findsOneWidget);
      });

      testWidgets('a hold set and then cleared while the page is open updates the card and heading', (tester) async {
        final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
        final wal = heldUpload(held: false)
          ..uploadedAt = now - 60
          ..jobPendingConfirmedAt = now - 30;
        final l = await pumpHeld(tester, [wal]);
        final sync = pumped;
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text('${l.syncSectionUploaded} · ${dur(60)}'), findsOneWidget);
        // What the reconciler does on an allowance_held reply without retry_after.
        wal
          ..allowanceHeld = true
          ..jobPendingConfirmedAt = now;
        sync.notifyListeners();
        await tester.pump();
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsOneWidget);
        expect(find.textContaining(l.syncSectionUploaded), findsNothing);
        if (legacy) expect(find.text('${l.heldAudioWaitingStatus} · 1'), findsOneWidget);
        // A later poll no longer reports the hold.
        wal.allowanceHeld = false;
        sync.notifyListeners();
        await tester.pump();
        expect(find.text('${l.syncSectionUploaded} · ${dur(60)}'), findsOneWidget);
        expect(find.textContaining(l.heldAudioWaitingStatus), findsNothing);
        if (legacy) expect(find.text('${l.syncSectionUploaded} · 1'), findsOneWidget);
      });

      // The server re-asks about a held job every 5 minutes; reconcile passes land 20-120 s apart.
      Wal oldHeld(int confirmedAgo) {
        final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
        return heldUpload()
          ..uploadedAt = now - 2 * 86400
          ..jobPendingConfirmedAt = now - confirmedAgo;
      }

      testWidgets('a held upload older than a day, confirmed 400 s ago, still waits', (tester) async {
        final l = await pumpHeld(tester, [oldHeld(400)]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsOneWidget);
        expect(find.text(l.deviceUploadsWaitingOnServer), findsNothing);
        if (legacy) expect(find.text('${l.heldAudioWaitingStatus} · 1'), findsOneWidget);
      });

      testWidgets('a held upload confirmed 902 s ago counts as waiting on the server', (tester) async {
        final l = await pumpHeld(tester, [oldHeld(902)]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text(l.deviceUploadsWaitingOnServer), findsOneWidget);
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsNothing);
      });

      testWidgets('held audio next to a recording ready to sync keeps the Sync button', (tester) async {
        final ready = Wal(
            timerStart: 1790740000,
            codec: BleAudioCodec.opus,
            seconds: 600,
            status: WalStatus.miss,
            storage: WalStorage.disk,
            device: 'phone');
        final l = await pumpHeld(tester, [heldUpload(), ready]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text(l.syncCardReadyAmount(dur(600))), findsOneWidget);
        expect(find.text(l.sync), findsOneWidget);
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsNothing);
      });

      testWidgets('held audio next to a recording that needs attention keeps the attention card', (tester) async {
        // The classic card counts corrupted files; the multi-file card offers Retry for a spent retry budget.
        final attention = Wal(
            timerStart: 1790750000,
            codec: BleAudioCodec.opus,
            seconds: 30,
            status: legacy ? WalStatus.corrupted : WalStatus.miss,
            storage: WalStorage.disk,
            device: 'phone',
            retryCount: legacy ? 0 : walMaxAutoRetries);
        final l = await pumpHeld(tester, [heldUpload(), attention]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.textContaining('${l.activityNeedsAttention} · '), findsOneWidget);
        if (!legacy) expect(find.byKey(const Key('offline_sync_card_retry_attention')), findsOneWidget);
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsNothing);
      });

      if (!legacy) {
        Future<Finder> openSheet(WidgetTester tester, AppLocalizations l) async {
          await tester.tap(find.text(l.syncDetailsTitle));
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 400));
          return find.byType(SyncDetailsSheet);
        }

        Finder rowValue(Finder sheet, String label, String value) => find.descendant(
            of: sheet,
            matching: find.byWidgetPredicate((w) => w is OmiSettingsRow && w.title == label && w.value == value));

        testWidgets('Sync details sheet: held audio waits apart from uploaded', (tester) async {
          final l = await pumpHeld(tester, [heldUpload(offset: 7200, seconds: 120, held: false), heldUpload()]);
          String dur(int s) => OmiDuration.compact(s, l);
          final sheet = await openSheet(tester, l);
          expect(find.descendant(of: sheet, matching: find.text(l.heldAudioWaitingStatus)), findsOneWidget);
          expect(rowValue(sheet, l.syncSectionUploaded, dur(120)), findsWidgets);
          expect(rowValue(sheet, l.heldAudioWaitingStatus, dur(60)), findsWidgets);
          expect(find.descendant(of: sheet, matching: find.text(dur(180))), findsNothing);
        });

        testWidgets('Sync details sheet: all held reads nothing uploaded', (tester) async {
          final l = await pumpHeld(tester, [heldUpload()]);
          String dur(int s) => OmiDuration.compact(s, l);
          final sheet = await openSheet(tester, l);
          expect(rowValue(sheet, l.syncSectionUploaded, dur(0)), findsWidgets);
          expect(rowValue(sheet, l.heldAudioWaitingStatus, dur(60)), findsWidgets);
        });

        testWidgets('Sync details sheet: a held upload older than a day, confirmed 400 s ago, still waits',
            (tester) async {
          final l = await pumpHeld(tester, [oldHeld(400)]);
          String dur(int s) => OmiDuration.compact(s, l);
          final sheet = await openSheet(tester, l);
          expect(rowValue(sheet, l.heldAudioWaitingStatus, dur(60)), findsWidgets);
          expect(find.descendant(of: sheet, matching: find.text(l.deviceUploadsWaitingOnServer)), findsNothing);
        });

        testWidgets('Sync details sheet: a cleared hold has no waiting line', (tester) async {
          final l = await pumpHeld(tester, [heldUpload(held: false)]);
          String dur(int s) => OmiDuration.compact(s, l);
          final sheet = await openSheet(tester, l);
          expect(find.descendant(of: sheet, matching: find.text(l.heldAudioWaitingStatus)), findsNothing);
          expect(rowValue(sheet, l.syncSectionUploaded, dur(60)), findsWidgets);
        });
      }
    });

    testWidgets('a fresh upload in the same recording keeps Uploaded (legacy=$legacy)', (tester) async {
      await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
          recordings: [upload(60, fresh: true), upload(0)]);
      expect(find.text('Uploaded'), findsWidgets);
      expect(find.text('Uploads waiting on the server'), findsNothing);
      if (legacy) expect(find.text('Uploaded · 1'), findsOneWidget);
    });

    testWidgets('fresh, stalled and mixed uploads each get a truthful heading and row labels (legacy=$legacy)',
        (tester) async {
      Future<AppLocalizations> pump(List<Wal> recordings) async {
        await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
            recordings: recordings);
        return AppLocalizations.of(tester.element(find.byType(legacy ? SyncPage : AutoSyncPage)));
      }

      // Two separate fresh recordings.
      var l = await pump([upload(3600, fresh: true), upload(0, fresh: true)]);
      expect(find.text(l.syncSectionUploaded), findsNWidgets(2));
      expect(find.text(l.deviceUploadsWaitingOnServer), findsNothing);
      if (legacy) expect(find.text('${l.syncSectionUploaded} · 2'), findsOneWidget);

      // Two separate stalled recordings (plus the multi-file card header).
      l = await pump([upload(3600), upload(0)]);
      expect(find.text(l.syncSectionUploaded), findsNothing);
      expect(find.text(l.deviceUploadsWaitingOnServer), findsNWidgets(3));
      if (legacy) expect(find.text('${l.deviceUploadsWaitingOnServer} · 2'), findsOneWidget);

      // One of each: each row keeps its own label; classic names the section neutrally.
      l = await pump([upload(3600, fresh: true), upload(0)]);
      expect(find.text(l.syncSectionUploaded), findsOneWidget);
      expect(find.text(l.deviceUploadsWaitingOnServer), findsOneWidget);
      if (legacy) {
        expect(find.text('${l.syncSectionUploaded} · 2'), findsOneWidget);
      }
    });

    testWidgets('stalled and fresh recordings each keep their own label (legacy=$legacy)', (tester) async {
      await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
          recordings: [upload(3600, fresh: true), upload(0)]);
      expect(find.text('Uploaded'), findsOneWidget);
      expect(find.text('Uploads waiting on the server'), findsOneWidget);
      // A mixed classic section says only what is true of both.
      if (legacy) expect(find.text('Uploaded · 2'), findsOneWidget);
    });

    testWidgets('a server-held result still reads as unavailable beside a stalled upload (legacy=$legacy)',
        (tester) async {
      await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
          recordings: [upload(3600, held: true), upload(0)]);
      expect(find.text('Uploads waiting on the server'), findsWidgets);
      expect(find.text('Transcribing'), findsNothing);
    });
  }

  testWidgets('a failed piece outranks a stalled upload in the same recording', (tester) async {
    final stale = Wal(
        timerStart: 1790730060,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'phone',
        uploadedAt: 1790730100);
    final failed = Wal(
        timerStart: 1790730000,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone',
        retryCount: walMaxAutoRetries);
    await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [stale, failed]);
    final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
    expect(find.byKey(const Key('offline_sync_card_retry_attention')), findsOneWidget);
    expect(find.text(l.deviceUploadsWaitingOnServer), findsNothing);
  });

  testWidgets('Sync details counts stalled recordings apart from the moving amounts', (tester) async {
    Wal stale(int offset) => Wal(
        timerStart: 1790730000 + offset,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'phone',
        uploadedAt: 1790730100);
    // Two files of one recording, as in the reproduction: one recording, not two.
    await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [stale(60), stale(0)]);
    final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
    await tester.tap(find.text(l.syncDetailsTitle));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    final sheet = find.byType(SyncDetailsSheet);
    expect(find.descendant(of: sheet, matching: find.text(l.deviceUploadsWaitingOnServer)), findsOneWidget);
    expect(find.descendant(of: sheet, matching: find.text(l.captureRecordingsCount(1))), findsOneWidget);
    // Queue times stay truthful: no recent upload.
    expect(find.descendant(of: sheet, matching: find.text(l.syncSectionUploaded)), findsOneWidget);
    expect(find.descendant(of: sheet, matching: find.text(OmiDuration.compact(0, l))), findsWidgets);
  });

  testWidgets('Sync details has no stalled line for a fresh upload', (tester) async {
    await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [
      Wal(
          timerStart: 1790730000,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.uploaded,
          storage: WalStorage.disk,
          device: 'phone',
          uploadedAt: DateTime.now().millisecondsSinceEpoch ~/ 1000)
    ]);
    final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
    await tester.tap(find.text(l.syncDetailsTitle));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.descendant(of: find.byType(SyncDetailsSheet), matching: find.text(l.deviceUploadsWaitingOnServer)),
        findsNothing);
  });

  group('Sync details counts recordings the way the list shows them', () {
    final fresh = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal upload(int offset, {bool isFresh = false}) => Wal(
          timerStart: 1790730000 + offset,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.uploaded,
          storage: WalStorage.disk,
          device: 'phone',
          uploadedAt: isFresh ? fresh : 1790730100,
        );

    Future<List<String>> copyDetails(WidgetTester tester, AppLocalizations l) async {
      String? copied;
      OmiClipboard.debugSystemConfirmsCopy = true;
      addTearDown(() => OmiClipboard.debugSystemConfirmsCopy = null);
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String;
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(SystemChannels.platform, null));
      final button = find.text(l.syncDetailsCopy);
      await tester.ensureVisible(button);
      await tester.tap(button.hitTestable());
      await tester.pump();
      expect(copied, isNotNull);
      return copied!.split('\n');
    }

    Future<List<String>> openAndCopy(WidgetTester tester, List<Wal> recordings,
        {required int listedWaiting, required int listedUploaded}) async {
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: recordings);
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      // The list's own rows, before the sheet opens.
      expect(find.text(l.deviceUploadsWaitingOnServer), findsNWidgets(listedWaiting));
      expect(find.text(l.syncSectionUploaded), findsNWidgets(listedUploaded));
      await tester.tap(find.text(l.syncDetailsTitle));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      return copyDetails(tester, l);
    }

    Wal failed(int offset) => Wal(
          timerStart: 1790730000 + offset,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'phone',
          retryCount: walMaxAutoRetries,
          ownerUid: 'owner-a',
        );

    testWidgets('Sync details excludes terminal failures that have no Try Again', (tester) async {
      final files = [
        failed(1800)..markCorrupted(),
        failed(1200)..markOutsideRecoveryWindow(),
        failed(600)..markUnsupportedAudio(),
        failed(0)..status = WalStatus.uploadRejected,
      ];
      await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: files, uid: 'owner-a');
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      expect(find.byKey(const Key('offline_sync_card_retry_attention')), findsNothing);
      expect(find.text(l.tryAgain), findsNothing);
      await tester.tap(find.text(l.syncDetailsTitle));
      await tester.pumpAndSettle();
      final lines = await copyDetails(tester, l);
      expect(lines.where((line) => line.startsWith(l.activityNeedsAttention)), isEmpty);
      expect(find.descendant(of: find.byType(SyncDetailsSheet), matching: find.text(l.activityNeedsAttention)),
          findsNothing);
      expect(lines, contains('${l.syncDetailsAudioFiles}: 4'));
    });

    testWidgets('the status card counts corrupt files separately across a waiting bridge', (tester) async {
      final files = [failed(240)..markCorrupted(), failed(120)..retryCount = 0, failed(0)..markCorrupted()];
      await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: files, uid: 'owner-a');
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      expect(find.text('${l.activityNeedsAttention} · ${l.captureRecordingsCount(2)}'), findsOneWidget);
      expect(find.textContaining('· 3m'), findsOneWidget);
      expect(find.text(l.tryAgain), findsNothing);
      await tester.tap(find.text(l.syncDetailsTitle));
      await tester.pumpAndSettle();
      final lines = await copyDetails(tester, l);
      expect(lines.where((line) => line.startsWith(l.activityNeedsAttention)), isEmpty);
      expect(find.descendant(of: find.byType(SyncDetailsSheet), matching: find.text(l.activityNeedsAttention)),
          findsNothing);
    });

    testWidgets('Sync details groups a waiting bridge before counting retryable failures', (tester) async {
      final bridge = failed(120)..retryCount = 0;
      final files = [failed(240), bridge, failed(0)];
      final sync = await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: files, uid: 'owner-a');
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      expect(find.text('${l.activityNeedsAttention} · ${l.captureRecordingsCount(2)}'), findsOneWidget);
      expect(find.textContaining('· 3m'), findsOneWidget);
      expect(find.text(l.syncStatusFailed), findsOneWidget);
      final groupings = groupRecordingBlocksCallsForTesting;
      await tester.tap(find.text(l.syncDetailsTitle));
      await tester.pumpAndSettle();
      Future<void> checkCount(int count) async {
        final text = l.captureRecordingsCount(count);
        final lines = await copyDetails(tester, l);
        expect(
            lines.where((line) => line.startsWith(l.activityNeedsAttention)), ['${l.activityNeedsAttention}: $text']);
        expect(find.descendant(of: find.byType(SyncDetailsSheet), matching: find.text(text)), findsOneWidget);
      }

      await checkCount(1);
      expect(groupRecordingBlocksCallsForTesting, groupings, reason: 'opening the sheet reuses the list');
      bridge.syncEtaSeconds = 5;
      sync.notifyListeners();
      await tester.pump(const Duration(seconds: 15));
      await checkCount(1);
      expect(groupRecordingBlocksCallsForTesting, groupings);
      bridge.conversationId = 'linked';
      sync.notifyListeners();
      await tester.pump();
      await checkCount(2);
      bridge.conversationId = null;
      sync.notifyListeners();
      await tester.pump();
      await checkCount(1);
      bridge.status = WalStatus.synced;
      sync.notifyListeners();
      await tester.pump();
      await checkCount(2);
    });

    testWidgets('classic Failed keeps nearby recordings with distinct sessions separate', (tester) async {
      final files = [failed(120)..recordingSessionId = 'second', failed(0)..recordingSessionId = 'first'];
      await _pump(tester, const SyncPage(), WalStatus.miss, recordings: files, uid: 'owner-a');
      final l = AppLocalizations.of(tester.element(find.byType(SyncPage)));
      expect(find.text(l.syncDetailsTitle), findsNothing);
      await tester.tap(find.text('${l.failedStatus}  2'));
      await tester.pumpAndSettle();
      expect(find.text(l.tryAgain), findsNWidgets(2));
    });

    testWidgets('Needs attention groups exhausted files once in the sheet and support copy, then clears on retry',
        (tester) async {
      final files = [failed(120), failed(0)];
      final sync = await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: files, uid: 'owner-a');
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      final title = l.activityNeedsAttention;
      final one = l.captureRecordingsCount(1);
      expect(find.text('$title · $one'), findsOneWidget);
      await tester.tap(find.text(l.syncDetailsTitle));
      await tester.pumpAndSettle();
      final sheet = find.byType(SyncDetailsSheet);
      final label = find.descendant(of: sheet, matching: find.text(title));
      final count = find.descendant(of: sheet, matching: find.text(one));
      expect(label, findsOneWidget);
      expect(count, findsOneWidget);
      final lines = await copyDetails(tester, l);
      expect(lines.where((line) => line.startsWith(title)), ['$title: $one']);
      expect(lines, contains('${l.syncDetailsWaitingToUpload}: 0s'));
      expect(lines, contains('${l.syncDetailsAudioFiles}: 2'));

      for (final file in files) {
        file.holdForUser = true;
      }
      sync.notifyListeners();
      await tester.pump();
      expect(label, findsNothing);
      for (final file in files) {
        file.holdForUser = false;
      }
      files.first.retryCount = 1;
      sync.notifyListeners();
      await tester.pump();
      expect(count, findsOneWidget);
      files.last.retryCount = 0;
      sync.notifyListeners();
      await tester.pump();
      expect(label, findsNothing);
      final recovered = await copyDetails(tester, l);
      expect(recovered.where((line) => line.startsWith(title)), isEmpty);
      expect(recovered, contains('${l.syncDetailsWaitingToUpload}: 2m'));
    });

    testWidgets('Needs attention label and count fit at the largest text size', (tester) async {
      tester.platformDispatcher.textScaleFactorTestValue = 3.1;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await _pump(tester, Builder(builder: (context) {
        return Scaffold(
          body: SyncDetailsSheet(
            sync: context.read<SyncProvider>(),
            device: context.read<DeviceProvider>(),
            onHowSyncingWorks: () {},
          ),
        );
      }), WalStatus.miss, recordings: [failed(0)], uid: 'owner-a');
      final l = AppLocalizations.of(tester.element(find.byType(SyncDetailsSheet)));
      for (final text in [l.activityNeedsAttention, l.captureRecordingsCount(1)]) {
        final finder = find.text(text);
        await tester.ensureVisible(finder);
        await tester.pump();
        expect(tester.renderObject<RenderParagraph>(finder).didExceedMaxLines, isFalse);
      }
    });

    testWidgets('Needs attention keeps other states, copies, holds and another owner out of the count', (tester) async {
      final files = [
        failed(8400)..uploadRejectionReason = WalUploadRejection.tooLarge,
        failed(7800)..allowanceHeld = true,
        failed(7200)..holdForUser = true,
        failed(6600)..onDeviceOnly = true,
        failed(6000)..conversationId = 'linked',
        failed(5400)..noteRecordWait(nowSeconds: fresh, longestServerHint: false),
        failed(4800)..status = WalStatus.uploadRejected,
        failed(4200)..retryCount = 1,
        upload(3600)..serverHeld = true,
        upload(3000, isFresh: true)..allowanceHeld = true,
        upload(2400, isFresh: true),
        upload(1800),
        failed(1200)..ownerUid = 'owner-b',
        failed(600),
        failed(0),
      ];
      final sync = await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: files, uid: 'owner-a');
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      await tester.tap(find.text(l.syncDetailsTitle));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      final lines = await copyDetails(tester, l);
      expect(lines, contains('${l.activityNeedsAttention}: ${l.captureRecordingsCount(2)}'));
      expect(lines, contains('${l.deviceUploadsWaitingOnServer}: ${l.captureRecordingsCount(1)}'));
      expect(lines, contains('${l.syncSectionUploaded}: 1m'));
      expect(lines, contains('${l.heldAudioWaitingStatus}: 1m'));
      expect(lines, contains('${l.syncDetailsWaitingToUpload}: 1m'));
      SharedPreferencesUtil().uid = 'owner-b';
      sync.notifyListeners();
      await tester.pump();
      expect(await copyDetails(tester, l), contains('${l.activityNeedsAttention}: ${l.captureRecordingsCount(1)}'));
      SharedPreferencesUtil().uid = '';
      sync.notifyListeners();
      await tester.pump();
      expect((await copyDetails(tester, l)).where((line) => line.startsWith(l.activityNeedsAttention)), isEmpty);
    });

    for (final heldNewest in [true, false]) {
      testWidgets('manual hold beside a stalled upload follows the server (heldNewest=$heldNewest)', (tester) async {
        final held = Wal(
          timerStart: 1790730000 + (heldNewest ? 60 : 0),
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'phone',
          filePath: 'held.bin',
          ownerUid: 'owner-a',
          holdForUser: true,
          retryCount: 1,
        );
        final stale = upload(heldNewest ? 0 : 60);
        final files = heldNewest ? [held, stale] : [stale, held];
        final original = HeldOnPhone.fileBytes;
        HeldOnPhone.fileBytes = (_) async => 16384;
        addTearDown(() => HeldOnPhone.fileBytes = original);
        final sync = await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: files, uid: 'owner-a');
        final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
        expect(find.textContaining('· 2m'), findsOneWidget);
        expect(find.text(l.deviceUploadsWaitingOnServer), findsNWidgets(2), reason: 'card and grouped row');
        expect(find.text(l.syncSectionUploaded), findsNothing);
        await _capture(tester, 'manual-hold-$heldNewest.png');

        await tester.tap(find.text(l.syncDetailsTitle));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));
        final count =
            find.descendant(of: find.byType(SyncDetailsSheet), matching: find.text(l.captureRecordingsCount(1)));
        expect(count, findsOneWidget);
        await _capture(tester, 'manual-hold-details-$heldNewest.png');
        final waiting = await copyDetails(tester, l);
        expect(waiting, contains('Uploaded files awaiting results: 1'));
        expect(waiting, contains('Uploads waiting on the server: 1 recording'));

        SharedPreferencesUtil().uid = 'owner-b';
        sync.notifyListeners();
        await tester.pump();
        expect(count, findsNothing, reason: 'the hold belongs to another account');
        SharedPreferencesUtil().uid = 'owner-a';
        sync.notifyListeners();
        await tester.pump();
        expect(count, findsOneWidget);
        stale.jobPendingConfirmedAt = DateTime.now().millisecondsSinceEpoch ~/ 1000;
        sync.notifyListeners();
        await tester.pump();
        expect(count, findsNothing);
        final recovered = await copyDetails(tester, l);
        expect(recovered, contains('Uploaded files awaiting results: 1'));
        expect(recovered.where((line) => line.startsWith(l.deviceUploadsWaitingOnServer)), isEmpty);
        Navigator.of(tester.element(find.byType(SyncDetailsSheet))).pop();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.text(l.deviceUploadsWaitingOnServer), findsNothing);
        expect(find.text(l.syncSectionUploaded), findsOneWidget);
        expect(find.textContaining('· 2m'), findsOneWidget);
        await _capture(tester, 'manual-hold-recovered-$heldNewest.png');
      });
    }

    testWidgets('five files bridged by fresh uploads stay one uploaded recording', (tester) async {
      final lines = await openAndCopy(tester,
          [upload(240), upload(180, isFresh: true), upload(120, isFresh: true), upload(60, isFresh: true), upload(0)],
          listedWaiting: 0, listedUploaded: 1);
      expect(lines.where((line) => line.startsWith('Uploads waiting on the server')), isEmpty);
      // Support keeps the raw file count.
      expect(lines, contains('Uploaded files awaiting results: 5'));
    });

    testWidgets('a stale newest file beside a fresh older one is not counted as waiting', (tester) async {
      final lines =
          await openAndCopy(tester, [upload(60), upload(0, isFresh: true)], listedWaiting: 0, listedUploaded: 1);
      expect(lines.where((line) => line.startsWith('Uploads waiting on the server')), isEmpty);
      expect(lines, contains('Uploaded files awaiting results: 2'));
    });

    testWidgets('a mixed queue counts only the waiting recording', (tester) async {
      final lines = await openAndCopy(tester, [upload(3600, isFresh: true), upload(60), upload(0)],
          listedWaiting: 1, listedUploaded: 1);
      expect(lines, contains('Uploads waiting on the server: 1 recording'));
      expect(lines, contains('Uploaded files awaiting results: 3'));
    });

    testWidgets('two separate stalled recordings count as two, with the count stacked under the status',
        (tester) async {
      // Two rows plus the card header.
      final lines = await openAndCopy(tester, [upload(3600), upload(0)], listedWaiting: 3, listedUploaded: 0);
      expect(lines, contains('Uploads waiting on the server: 2 recordings'));
      expect(lines, contains('Uploaded files awaiting results: 2'));
      final sheet = find.byType(SyncDetailsSheet);
      final status = find.descendant(of: sheet, matching: find.text('Uploads waiting on the server'));
      final count = find.descendant(of: sheet, matching: find.text('2 recordings'));
      // Beneath, not beside: the count starts below the status on its own line.
      expect(tester.getTopLeft(count).dy, greaterThan(tester.getBottomLeft(status).dy - 0.5));
    });
  });

  for (final legacy in [false, true]) {
    testWidgets('the waiting status and its count show in full at the largest text size (legacy=$legacy)',
        (tester) async {
      tester.platformDispatcher.textScaleFactorTestValue = 3.1;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      Wal stale(int offset) => Wal(
          timerStart: 1790730000 + offset,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.uploaded,
          storage: WalStorage.disk,
          device: 'phone',
          uploadedAt: 1790730100);
      await _pump(tester, legacy ? const SyncPage() : const AutoSyncPage(), WalStatus.uploaded,
          recordings: [stale(3600), stale(0)]);
      final l = AppLocalizations.of(tester.element(find.byType(legacy ? SyncPage : AutoSyncPage)));
      // Scroll the whole page: each row's 12 pt status, below the first screen at this size, is laid
      // out in full, never cut short.
      var rowsChecked = 0;
      final scrollable = find.byType(Scrollable).first;
      for (var i = 0; i < 30; i++) {
        for (final element in find.text(l.deviceUploadsWaitingOnServer).evaluate()) {
          final paragraph = element.renderObject! as RenderParagraph;
          if (paragraph.text.style?.fontSize != 12) continue;
          expect(paragraph.didExceedMaxLines, isFalse);
          rowsChecked++;
        }
        await tester.drag(scrollable, const Offset(0, -200));
        await tester.pump();
      }
      expect(rowsChecked, greaterThan(0));
      // Classic's storage settings row overflows at this size before and after this change (design §5,
      // out of scope here); the multi-file page lays out cleanly.
      final layout = tester.takeException();
      if (legacy) return;
      expect(layout, isNull);

      await tester.scrollUntilVisible(find.text(l.syncDetailsTitle), -200);
      await tester.tap(find.text(l.syncDetailsTitle));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      final sheet = find.byType(SyncDetailsSheet);
      final status = find.descendant(of: sheet, matching: find.text(l.deviceUploadsWaitingOnServer));
      final count = find.descendant(of: sheet, matching: find.text(l.captureRecordingsCount(2)));
      await tester.ensureVisible(count);
      await tester.pump();
      for (final text in [status, count]) {
        final paragraph = tester.renderObject<RenderParagraph>(text);
        expect(paragraph.didExceedMaxLines, isFalse);
      }
      await _capture(tester, 'sync-details-stalled-ax5.png');
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('Sync details follows a confirmation without waiting for a tick', (tester) async {
    final stale = Wal(
        timerStart: 1790730000,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'phone',
        uploadedAt: 1790730100);
    final sync = await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [stale]);
    final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
    await tester.tap(find.text(l.syncDetailsTitle));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    final sheet = find.byType(SyncDetailsSheet);
    expect(find.descendant(of: sheet, matching: find.text(l.captureRecordingsCount(1))), findsOneWidget);
    // Progress notifications and the 15 s tick keep the line.
    for (var i = 0; i < 3; i++) {
      sync.notifyListeners();
      await tester.pump(const Duration(seconds: 15));
    }
    expect(find.descendant(of: sheet, matching: find.text(l.captureRecordingsCount(1))), findsOneWidget);
    // The server confirms the job again: the line goes, the sheet counts it as uploaded.
    stale.jobPendingConfirmedAt = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    sync.notifyListeners();
    await tester.pump();
    expect(find.descendant(of: sheet, matching: find.text(l.deviceUploadsWaitingOnServer)), findsNothing);
    expect(find.descendant(of: sheet, matching: find.text(OmiDuration.compact(60, l))), findsOneWidget);
  });

  testWidgets('an expired upload cannot hide another recording Retry action', (tester) async {
    final stale = Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.opus,
        seconds: 120,
        status: WalStatus.uploaded,
        storage: WalStorage.disk);
    final failed = Wal(
        timerStart: 1700001000,
        codec: BleAudioCodec.opus,
        seconds: 30,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        retryCount: walMaxAutoRetries);
    await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [stale, failed]);
    expect(find.byKey(const Key('offline_sync_card_retry_attention')), findsOneWidget);
  });

  testWidgets('Auto Sync keeps idle work in preparation until a transfer phase starts', (tester) async {
    final sync = await _pump(tester, const AutoSyncPage(), WalStatus.miss);
    sync.syncState = const SyncState(status: SyncStatus.syncing, phase: SyncPhase.idle);
    sync.notifyListeners();
    await tester.pump();

    final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
    expect(find.text(l.syncCardSyncingTitle), findsOneWidget);
    expect(find.text(l.syncCardProcessing), findsNothing);
    expect(find.text(l.syncSectionUploaded), findsNothing);
    await tester.pump(const Duration(milliseconds: 300));
    await _capture(tester, '001-mobile-ios-sync-preparation.png');
  });

  testWidgets('Sync details shows fresh ring audio without a virtual WAL and otherwise shows unknown', (tester) async {
    final sync = await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: []);
    final element = tester.element(find.byType(AutoSyncPage));
    final device = element.read<DeviceProvider>() as _Device;
    device.currentFirmwareVersion = '3.0.25';
    device.isConnected = true;
    final l = AppLocalizations.of(element);

    sync.freshRingBacklog = (seconds: 90, bytes: 800000);
    sync.notifyListeners();
    await tester.pump();
    expect(find.text(l.syncCardReadyAmount(OmiDuration.compact(90, l))), findsOneWidget);
    await tester.tap(find.text(l.syncDetailsTitle));
    await tester.pumpAndSettle();
    expect(find.byType(SyncDetailsSheet), findsOneWidget);
    expect(
      find.descendant(
        of: find.byType(SyncDetailsSheet),
        matching: find.textContaining(OmiDuration.compact(90, l)),
      ),
      findsOneWidget,
    );
    expect(find.text(l.unknown), findsNothing);
    await _capture(tester, '002-mobile-ios-fresh-ring-backlog.png');

    sync.freshRingBacklog = null;
    sync.notifyListeners();
    await tester.pump();
    expect(find.text(l.unknown), findsOneWidget);
    await _capture(tester, '003-mobile-ios-unknown-ring-backlog.png');
  });

  testWidgets('Sync details copies uploaded files awaiting results without inferring completed jobs', (tester) async {
    String? copied;
    OmiClipboard.debugSystemConfirmsCopy = true;
    addTearDown(() => OmiClipboard.debugSystemConfirmsCopy = null);
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String;
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(SystemChannels.platform, null));

    Wal row(int offset, WalStatus status, {String? jobId}) => Wal(
          timerStart: 1790730000 + offset,
          codec: BleAudioCodec.opus,
          seconds: 30,
          status: status,
          storage: WalStorage.disk,
          device: 'phone',
          jobId: jobId,
        );
    final first = Wal.fromJson(row(0, WalStatus.uploaded, jobId: 'shared-receipt').toJson());
    final second = Wal.fromJson(row(60, WalStatus.uploaded, jobId: 'shared-receipt').toJson());
    final sync = await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [
      first,
      second,
      row(120, WalStatus.miss),
      row(180, WalStatus.synced, jobId: 'earlier-receipt'),
      row(240, WalStatus.uploadRejected),
    ]);
    final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
    await tester.tap(find.text(l.syncDetailsTitle));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.byType(SyncDetailsSheet), findsOneWidget);
    await _capture(tester, 'sync-details-default-text.png');

    tester.view.physicalSize = const Size(320, 568);
    tester.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await tester.pump();
    final button = find.text(l.syncDetailsCopy);
    final help = find.text(l.howSyncingWorks);
    await tester.ensureVisible(help);
    await tester.pump();
    expect(tester.renderObject<RenderParagraph>(button).didExceedMaxLines, isFalse);
    expect(tester.renderObject<RenderParagraph>(help).didExceedMaxLines, isFalse);
    expect(tester.takeException(), isNull);
    await _capture(tester, 'sync-details-compact-large-text.png');

    Future<List<String>> copyLines() async {
      copied = null;
      await tester.ensureVisible(button);
      await tester.tap(button.hitTestable());
      await tester.pump();
      expect(copied, isNotNull);
      return copied!.split('\n');
    }

    final restored = await copyLines();
    expect(restored, contains('Uploaded files awaiting results: 2'));
    expect(restored.where((line) => line.startsWith('Server jobs')), isEmpty);

    first.status = WalStatus.synced;
    sync.notifyListeners();
    await tester.pump();
    expect(await copyLines(), contains('Uploaded files awaiting results: 1'));

    second.status = WalStatus.synced;
    sync.notifyListeners();
    await tester.pump();
    expect((await copyLines()).where((line) => line.startsWith('Uploaded files awaiting results')), isEmpty);
    await tester.ensureVisible(help);
    await tester.tap(help.hitTestable());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text(l.syncFlowIntro), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Auto Sync reports processing without inventing a conversation result', (tester) async {
    await _pump(tester, const AutoSyncPage(), WalStatus.synced);
    await tester.tap(find.text('Synced'));
    await tester.pumpAndSettle();
    expect(find.text('Processed'), findsOneWidget);
    expect(find.text('Conversation created'), findsNothing);
    expect(find.textContaining('Cloud copies are kept'), findsNothing);
    expect(tester.takeException(), isNull);
    await _capture(tester, '004-mobile-ios-sync-processed.png');
  });

  testWidgets('127 uploaded recordings remain processing, not complete or a queue-clearing instruction',
      (tester) async {
    await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [
      for (var i = 0; i < 127; i++)
        Wal(
            timerStart: 1790730000 + i * 10,
            codec: BleAudioCodec.opus,
            seconds: 10,
            status: WalStatus.uploaded,
            uploadedAt: DateTime.now().millisecondsSinceEpoch ~/ 1000,
            storage: WalStorage.disk,
            device: 'pendant')
          ..jobId = 'job-$i',
    ]);
    final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
    expect(find.text('${l.syncSectionUploaded} · ${OmiDuration.compact(1270, l)}'), findsOneWidget);
    expect(find.text('All recordings synced'), findsNothing);
    expect(find.text('All caught up'), findsNothing);
    expect(find.text('Conversation created'), findsNothing);
    expect(tester.takeException(), isNull);
    await _capture(tester, '005-mobile-ios-sync-pending-backlog.png');
  });

  for (final retainOne in [true, false]) {
    testWidgets('Classic Delete not-uploaded reports the verified result (retained: $retainOne)', (tester) async {
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final pending = [
        for (final secondsAgo in [30, 60])
          Wal(
              timerStart: now - secondsAgo,
              codec: BleAudioCodec.opus,
              seconds: 30,
              storage: WalStorage.disk,
              status: WalStatus.miss),
      ];
      final retained = pending.first;
      final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: pending);
      if (retainOne) sync.retainedPendingId = retained.id;
      final l = await _clearPending(tester);

      expect(sync.allWals, retainOne ? [retained] : isEmpty);
      expect(find.text(l.storageClearPartial('30s', '30s')), retainOne ? findsOneWidget : findsNothing);
      expect(find.text(l.storageClearDone('1m')), retainOne ? findsNothing : findsOneWidget);
      await _capture(tester, retainOne ? '001-mobile-ios-pending-retained.png' : '002-mobile-ios-pending-cleared.png');
    });
  }

  testWidgets('Classic Delete reports a retained pendant ring after its virtual row is rebuilt', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    // Two minutes: more than the pendant could record during the clear itself.
    Wal ring(int start) => Wal(
          timerStart: start,
          codec: BleAudioCodec.opus,
          seconds: 120,
          storage: WalStorage.sdcard,
          status: WalStatus.miss,
          device: 'synthetic-pendant',
          fileNum: -1,
        );

    final original = ring(now - 30);
    final rediscovered = ring(now - 29);
    final sync = await _pump(tester, const SyncPage(), WalStatus.miss, recordings: [original]);
    sync.retainedPendingId = original.id;
    sync.discoveredWals = [rediscovered];
    expect(rediscovered.id, isNot(original.id));

    final l = await _clearPending(tester, onOmi: true);

    expect(sync.allWals, [rediscovered]);
    expect(find.text(l.storageClearOmiUnreachable('2m')), findsOneWidget);
    expect(find.textContaining('Deleted'), findsNothing);
  });
}

class _SyncWithDiscovery extends _Sync {
  _SyncWithDiscovery(super.wals);

  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {
    final refreshed = discoveredWals;
    if (refreshed == null) return;
    wals
      ..clear()
      ..addAll(refreshed);
    notifyListeners();
  }
}
