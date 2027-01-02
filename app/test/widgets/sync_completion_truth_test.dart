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
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/wal.dart';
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
  final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
  await tester.tap(find.text(l.manageStorage));
  await tester.pumpAndSettle();
  await tester.tap(find.text(onOmi ? l.storageDeleteFromOmi : l.storageDeleteFromPhone));
  await tester.pumpAndSettle();
  expect(find.text(l.storageDeletePendingMessage), findsOneWidget);
  await tester.tap(find.text(l.delete).last);
  await tester.pumpAndSettle();
  return l;
}

void main() {
  {
    testWidgets('phone-only and allowance-held work stay out of cloud totals', (tester) async {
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
      final sync = await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: [kept]);
      expect(find.text('All recordings synced'), findsNothing);
      expect(find.text('Review recordings'), findsNothing);
      sync.wals.addAll([phone(600, 120), phone(1200, 60)..onDeviceOnly = false]);
      sync.notifyListeners();
      await tester.pumpAndSettle();
      expect(find.text('1m not uploaded yet'), findsOneWidget);
      expect(find.textContaining('2m on this phone'), findsOneWidget);
      expect(find.text('Review recordings'), findsNothing);
    });

    testWidgets('expired upload cannot hide ready Sync action', (tester) async {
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
      await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: [stale, ready]);
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      expect(find.text(l.syncNotUploadedAmount(OmiDuration.compact(60, l))), findsOneWidget);
      expect(find.text(l.sync), findsOneWidget);
      expect(stale.status, WalStatus.uploaded);
      expect(ready.status, WalStatus.miss);
      expect(tester.takeException(), isNull);
      await _capture(tester, '005-mobile-ios-sync-ready-with-stalled-upload.png');
    });

    testWidgets('expired uploads wait on the server calmly, without a processing spinner', (tester) async {
      final wal = Wal(
          timerStart: DateTime.now().subtract(const Duration(days: 40)).millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: 120,
          status: WalStatus.uploaded,
          storage: WalStorage.disk);
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [wal]);
      expect(find.text('Uploads waiting on the server'), findsOneWidget, reason: 'the row');
      expect(find.text('Omi is checking'), findsOneWidget);
      expect(find.textContaining('not uploaded'), findsNothing, reason: 'the server has it');
      expect(find.text('All recordings synced'), findsNothing);
      expect(find.text('Transcribing'), findsNothing);
      expect(find.text('Transcription unavailable'), findsNothing);
      expect(find.byType(OmiSpinner), findsNothing);
      expect(find.textContaining('Turning'), findsNothing);
      expect(wal.status, WalStatus.uploaded);
      expect(walDeletionAllowed(wal), isFalse);
    });
  }

  {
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
      testWidgets('an allowance-held upload reads Waiting to process (fresh=$fresh)', (tester) async {
        await withClock(Clock.fixed(DateTime.utc(2027, 1, 1, 0, 1)), () async {
          await _pump(tester, const AutoSyncPage(), WalStatus.uploaded,
              recordings: [upload(0, fresh: fresh)..allowanceHeld = true]);
        });
        final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
        expect(find.text(l.heldAudioWaitingStatus), findsWidgets);
        expect(find.text(l.syncSectionUploaded), findsNothing);
        expect(find.text(l.processing), findsNothing);
      });
    }

    testWidgets('an upload the server no longer holds reads Uploaded', (tester) async {
      await withClock(Clock.fixed(DateTime.utc(2027, 1, 1, 0, 1)), () async {
        await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [upload(0, fresh: true)]);
      });
      final l = AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      expect(find.text(l.syncSectionUploaded), findsOneWidget);
      expect(find.text(l.heldAudioWaitingStatus), findsNothing);
    });

    // The card and the classic heading agree with their rows: audio held for the allowance waits and
    // never counts as uploaded. Read one minute into a new month, with no saved date.
    group('totals with allowance-held uploads', () {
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
          pumped = await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: recordings);
        });
        return AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      }

      testWidgets('all held: the card waits with the held notice, no uploaded amount or progress', (tester) async {
        final l = await pumpHeld(tester, [heldUpload()]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsOneWidget);
        expect(find.text(l.heldAudioKeptNotice), findsOneWidget);
        expect(find.textContaining(l.syncSectionUploaded), findsNothing);
        expect(find.text(l.syncProcessingBackgroundHint), findsNothing);
        expect(find.byType(OmiSpinner), findsNothing);
      });

      testWidgets('mixed: the card counts only the audio that is not held', (tester) async {
        final l = await pumpHeld(tester, [heldUpload(offset: 7200, seconds: 120, held: false), heldUpload()]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text(l.syncOmiIsChecking), findsOneWidget);
        expect(find.text(dur(120)), findsOneWidget);
        expect(find.text(dur(180)), findsNothing);
        expect(find.text(l.heldAudioWaitingStatus), findsNWidgets(2), reason: 'its card line and its row');
      });

      testWidgets('cleared: the card and heading read Uploaded again', (tester) async {
        final l = await pumpHeld(tester, [heldUpload(held: false)]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text(l.syncOmiIsChecking), findsOneWidget);
        expect(find.text(dur(60)), findsOneWidget);
        expect(find.textContaining(l.heldAudioWaitingStatus), findsNothing);
        expect(find.text(l.heldAudioKeptNotice), findsNothing);
      });

      testWidgets('a hold set and then cleared while the page is open updates the card and heading', (tester) async {
        final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
        final wal = heldUpload(held: false)
          ..uploadedAt = now - 60
          ..jobPendingConfirmedAt = now - 30;
        final l = await pumpHeld(tester, [wal]);
        final sync = pumped;
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text(l.syncOmiIsChecking), findsOneWidget);
        // What the reconciler does on an allowance_held reply without retry_after.
        wal
          ..allowanceHeld = true
          ..jobPendingConfirmedAt = now;
        sync.notifyListeners();
        await tester.pump();
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsOneWidget);
        expect(find.textContaining(l.syncSectionUploaded), findsNothing);
        // A later poll no longer reports the hold.
        wal.allowanceHeld = false;
        sync.notifyListeners();
        await tester.pump();
        expect(find.text(l.syncOmiIsChecking), findsOneWidget);
        expect(find.textContaining(l.heldAudioWaitingStatus), findsNothing);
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
      });

      testWidgets('a held upload confirmed 902 s ago keeps its own line and is never called synced', (tester) async {
        final l = await pumpHeld(tester, [oldHeld(902)]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text(l.heldAudioWaitingStatus), findsNWidgets(2), reason: 'its card line and its row');
        expect(find.text(dur(60)), findsOneWidget);
        expect(find.text('All recordings synced'), findsNothing);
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
        expect(find.text(l.syncNotUploadedAmount(dur(600))), findsOneWidget);
        expect(find.text(l.sync), findsOneWidget);
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsNothing);
      });

      testWidgets('held audio next to a recording that needs attention keeps the attention card', (tester) async {
        final attention = Wal(
            timerStart: 1790750000,
            codec: BleAudioCodec.opus,
            seconds: 30,
            status: WalStatus.miss,
            storage: WalStorage.disk,
            device: 'phone',
            retryCount: walMaxAutoRetries);
        final l = await pumpHeld(tester, [heldUpload(), attention]);
        String dur(int s) => OmiDuration.compact(s, l);
        expect(find.text(l.syncNeedsYourAttention), findsOneWidget);
        expect(find.byKey(const Key('offline_sync_card_retry_attention')), findsOneWidget);
        expect(find.text('${l.heldAudioWaitingStatus} · ${dur(60)}'), findsNothing);
      });
    });

    testWidgets('a fresh upload in the same recording keeps Uploaded', (tester) async {
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [upload(60, fresh: true), upload(0)]);
      expect(find.text('Uploaded'), findsWidgets);
      expect(find.text('Uploads waiting on the server'), findsNothing);
    });

    testWidgets('fresh, stalled and mixed uploads each get a truthful heading and row labels', (tester) async {
      Future<AppLocalizations> pump(List<Wal> recordings) async {
        await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: recordings);
        return AppLocalizations.of(tester.element(find.byType(AutoSyncPage)));
      }

      // Two separate fresh recordings.
      var l = await pump([upload(3600, fresh: true), upload(0, fresh: true)]);
      expect(find.text(l.syncSectionUploaded), findsNWidgets(2));
      expect(find.text(l.deviceUploadsWaitingOnServer), findsNothing);

      // Two separate stalled recordings.
      l = await pump([upload(3600), upload(0)]);
      expect(find.text(l.syncSectionUploaded), findsNothing);
      expect(find.text(l.deviceUploadsWaitingOnServer), findsNWidgets(2));

      // One of each: each row keeps its own label.
      l = await pump([upload(3600, fresh: true), upload(0)]);
      expect(find.text(l.syncSectionUploaded), findsOneWidget);
      expect(find.text(l.deviceUploadsWaitingOnServer), findsOneWidget);
    });

    testWidgets('stalled and fresh recordings each keep their own label', (tester) async {
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [upload(3600, fresh: true), upload(0)]);
      expect(find.text('Uploaded'), findsOneWidget);
      expect(find.text('Uploads waiting on the server'), findsOneWidget);
    });

    testWidgets('a server-held result still reads as unavailable beside a stalled upload', (tester) async {
      await _pump(tester, const AutoSyncPage(), WalStatus.uploaded, recordings: [upload(3600, held: true), upload(0)]);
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

  testWidgets('the card shows fresh ring audio without a virtual WAL and otherwise shows unknown', (tester) async {
    final sync = await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: []);
    final element = tester.element(find.byType(AutoSyncPage));
    final device = element.read<DeviceProvider>() as _Device;
    device.currentFirmwareVersion = '3.0.25';
    device.isConnected = true;
    final l = AppLocalizations.of(element);

    sync.freshRingBacklog = (seconds: 90, bytes: 800000);
    sync.notifyListeners();
    await tester.pump();
    expect(find.text(l.syncNotUploadedAmount(OmiDuration.compact(90, l))), findsOneWidget);
    expect(find.text(OmiDuration.compact(90, l)), findsOneWidget, reason: 'the On your Omi line');
    expect(find.text(l.syncCheckingOmi), findsNothing);
    await _capture(tester, '002-mobile-ios-fresh-ring-backlog.png');

    sync.freshRingBacklog = null;
    sync.notifyListeners();
    await tester.pump();
    expect(find.text(l.syncCheckingOmi), findsWidgets);
    await _capture(tester, '003-mobile-ios-unknown-ring-backlog.png');
  });

  testWidgets('the card copies uploaded files awaiting results without inferring completed jobs', (tester) async {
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
    await _capture(tester, 'sync-details-default-text.png');

    tester.view.physicalSize = const Size(320, 568);
    tester.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await tester.pump();
    final button = find.text(l.syncDetailsCopy);
    final help = find.text(l.howSyncingWorks);
    await tester.ensureVisible(help);
    await tester.pump();
    expect(tester.renderObject<RenderParagraph>(help).didExceedMaxLines, isFalse);
    await tester.tap(help.hitTestable());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text(l.syncFlowIntro), findsOneWidget);
    await tester.ensureVisible(button);
    await tester.pump();
    expect(tester.renderObject<RenderParagraph>(button).didExceedMaxLines, isFalse);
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
    expect(find.text(l.syncOmiIsChecking), findsOneWidget);
    expect(find.text(OmiDuration.compact(1270, l)), findsOneWidget);
    expect(find.text('All recordings synced'), findsNothing);
    expect(find.text('All caught up'), findsNothing);
    expect(find.text('Conversation created'), findsNothing);
    expect(tester.takeException(), isNull);
    await _capture(tester, '005-mobile-ios-sync-pending-backlog.png');
  });

  for (final retainOne in [true, false]) {
    testWidgets('Delete not-uploaded reports the verified result (retained: $retainOne)', (tester) async {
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
      final sync = await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: pending);
      if (retainOne) sync.retainedPendingId = retained.id;
      final l = await _clearPending(tester);

      expect(sync.allWals, retainOne ? [retained] : isEmpty);
      expect(find.text(l.storageClearPartial('30s', '30s')), retainOne ? findsOneWidget : findsNothing);
      expect(find.text(l.storageClearDone('1m')), retainOne ? findsNothing : findsOneWidget);
      await _capture(tester, retainOne ? '001-mobile-ios-pending-retained.png' : '002-mobile-ios-pending-cleared.png');
    });
  }

  testWidgets('Delete reports a retained pendant ring after its virtual row is rebuilt', (tester) async {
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
    final sync = await _pump(tester, const AutoSyncPage(), WalStatus.miss, recordings: [original]);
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
