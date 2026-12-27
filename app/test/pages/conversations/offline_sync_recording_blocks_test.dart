import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;
import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:omi/env/env.dart';
import 'package:omi/ui/ui.dart';
import '../../helpers/sfpro_font_fixtures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/intl.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/recording_blocks.dart' show RecordingBlocksMemo;
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/device_capture_clock.dart' show deviceCaptureFutureToleranceSeconds;
import 'package:omi/services/wals/local_wal_sync.dart' show PhoneRecordingReview;
import 'package:omi/services/wals/server_cancel_pause.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';

class _EnvFields implements EnvFields {
  const _EnvFields();
  @override
  String? get intercomAppId => 'synthetic-support';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

final _boundary = GlobalKey();
const _output = String.fromEnvironment('OFFLINE_SYNC_RENDER_OUTPUT');

Future<void> _loadFonts() async {
  final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List;
  for (final family in manifest) {
    final loader = FontLoader(family['family'] as String);
    for (final font in family['fonts'] as List) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in [
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'SF Pro Display',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    'FlutterTest',
    'Roboto'
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

Future<void> _frame(WidgetTester tester, String name) async {
  expect(tester.takeException(), isNull);
  if (_output.isEmpty) return;
  await tester.runAsync(() async {
    final render = _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final image = await render.toImage(pixelRatio: 3);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    await Directory(_output).create(recursive: true);
    await File('$_output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
  });
}

class _Review extends Fake implements PhoneRecordingReview {
  @override
  int get seconds => 60;

  @override
  int get count => 1;
}

class _OfflineGate extends Fake implements SyncUploadGate {
  @override
  Future<bool> reconcileFairUseStatus() async => true;
}

// Run the provider's group selection, session checks and refresh against the
// same synthetic device inventory as the rest of the screen.
class _Store extends Fake implements IWalService {
  late _Sync provider;

  @override
  void subscribe(IWalServiceListener subscription, Object context) => provider = subscription as _Sync;
  @override
  void unsubscribe(Object context) {}
  @override
  dynamic getSyncs() => this;

  Future<List<Wal>> getAllWals() async => List.of(provider.wals);
  Future<SyncJobCancelResult?> deleteWal(Wal wal) => provider.deleteWal(wal);
  Future<void> refreshWalsFromDevice({String? firmwareVersion}) =>
      provider.discoverDeviceWals(firmwareVersion: firmwareVersion);
}

class _Sync extends SyncProvider with WalDerivedSyncViews {
  _Sync(this.wals, {this.removeOnDelete = true, this.relistOnDiscover = const []})
      : super(walService: _Store(), uploadGate: _OfflineGate(), startBackgroundSync: false);

  PhoneRecordingReview? review;
  List<Wal> candidates = const [];
  final requested = <List<Wal>>[];
  final confirmed = <PhoneRecordingReview>[];

  @override
  bool get canReviewPhoneRecordings => review != null;
  @override
  List<Wal> get phoneReviewCandidates => candidates;
  @override
  Wal? phoneReviewCandidate(String id) => null;
  @override
  PhoneRecordingReview? reviewPhoneRecordings(Iterable<Wal> selected) {
    requested.add(selected.toList());
    return review;
  }

  @override
  Future<bool> confirmPhoneRecordings(PhoneRecordingReview snapshot) async {
    confirmed.add(snapshot);
    return true;
  }

  final List<Wal> wals;
  final bool removeOnDelete;
  final List<Wal> relistOnDiscover;
  final deleted = <Wal>[];
  final shared = <List<Wal>>[];
  int retried = 0;
  int discovered = 0;
  String? skipDeleteId;
  SyncJobCancelResult? serverCancel;
  final manuallyRetried = <Wal>[];

  @override
  Future<void> syncWal(Wal wal) async => manuallyRetried.add(wal);

  @override
  bool canPlayOrShareWal(Wal wal) => wal.filePath != null;
  @override
  Future<void> shareRecordingAsWav(List<Wal> wals) async => shared.add(wals);

  @override
  List<Wal> get retryableAttentionWals => wals.where((w) => isRetryableSyncState(w.syncDisplayState)).toList();
  @override
  Future<void> retryNeedsAttentionWals() async => retried++;

  @override
  SyncState syncState = const SyncState();
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) => filter == WalDisplayFilter.synced
      ? wals.where((w) => w.syncDisplayState == WalSyncDisplayState.synced).toList()
      : wals;
  @override
  Future<SyncJobCancelResult?> deleteWal(Wal wal) async {
    deleted.add(wal);
    if (removeOnDelete && wal.id != skipDeleteId) {
      wals.remove(wal);
    }
    notifyListeners();
    return serverCancel;
  }

  @override
  List<Wal> get syncedWals => wals.where((w) => w.status == WalStatus.synced).toList();
  @override
  List<Wal> get pendingDeletableWals => wals.where((w) => w.status != WalStatus.synced).toList();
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
    for (final wal in targets) {
      await deleteWal(wal);
    }
    return verifyStorageClear(targets: targets, current: wals, elapsed: Duration.zero, failed: false);
  }

  @override
  bool get syncCompleted => false;
  @override
  bool get isSyncing => false;
  @override
  bool get isRingDownloading => false;
  @override
  int readyRingSeconds = 0;
  @override
  int get needsAttentionWalsCount => 0;
  @override
  int get missingWalsInSeconds => 0;
  @override
  bool get isRateLimited => rateLimitReason != null;
  @override
  RateLimitReason? rateLimitReason;
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {
    discovered++;
    for (final wal in relistOnDiscover) {
      if (!wals.any((w) => w.id == wal.id && w.storage == wal.storage)) {
        wals.add(wal);
      }
    }
    notifyListeners();
  }

  @override
  List<Wal> get uploadedWals => const [];
  @override
  List<Wal> get pendingLocalTranscriptionWals => const [];
  @override
  List<SyncedConversationPointer> get syncedConversationsPointers => const [];
}

class _Device extends ChangeNotifier implements DeviceProvider {
  _Device({this.firmwareVersion = 'Unknown'});

  final String firmwareVersion;

  @override
  bool get havingNewFirmware => false;

  @override
  String get currentFirmwareVersion => firmwareVersion;
  @override
  Future<void> refreshRingStorageStatus() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Ten back-to-back 3 minute files the server refused as too old.
List<Wal> _tooOldAfternoon() {
  final start = DateTime.now().subtract(const Duration(days: 41)).millisecondsSinceEpoch ~/ 1000;
  return [
    for (var i = 9; i >= 0; i--)
      Wal(
        timerStart: start + i * 180,
        codec: BleAudioCodec.opus,
        seconds: 180,
        status: WalStatus.outsideRecoveryWindow,
        storage: WalStorage.disk,
        device: 'pendant',
      ),
  ];
}

Future<_Sync> _pump(
  WidgetTester tester,
  List<Wal> wals, {
  bool removeOnDelete = true,
  List<Wal> relistOnDiscover = const [],
  bool render = false,
  double textScale = 1,
  Size size = const Size(393, 852),
  Locale? locale,
  Brightness brightness = Brightness.dark,
  SyncState syncState = const SyncState(),
  int readyRingSeconds = 0,
  String firmwareVersion = 'Unknown',
}) async {
  final sync = _Sync(wals, removeOnDelete: removeOnDelete, relistOnDiscover: relistOnDiscover)
    ..syncState = syncState
    ..readyRingSeconds = readyRingSeconds;
  addTearDown(sync.dispose);
  await sync.initialized;
  tester.view.physicalSize = render ? size : const Size(1170, 4000);
  tester.view.devicePixelRatio = render ? 1 : 3;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(RepaintBoundary(
      key: _boundary,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        locale: locale,
        theme: buildOmiTheme(brightness: brightness).copyWith(
          appBarTheme: const AppBarTheme(
              titleTextStyle: TextStyle(
                  fontFamily: 'SF Pro Display', fontSize: 20, fontWeight: FontWeight.w600, color: Colors.white)),
        ),
        builder: (context, child) =>
            MediaQuery(data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)), child: child!),
        localizationsDelegates: const [
          AppLocalizations.delegate,
          GlobalMaterialLocalizations.delegate,
          GlobalWidgetsLocalizations.delegate,
          GlobalCupertinoLocalizations.delegate,
        ],
        supportedLocales: AppLocalizations.supportedLocales,
        home: MultiProvider(
          providers: [
            ChangeNotifierProvider<SyncProvider>.value(value: sync),
            ChangeNotifierProvider<UserProvider>(create: (_) => UserProvider()),
            ChangeNotifierProvider<DeviceProvider>(create: (_) => _Device(firmwareVersion: firmwareVersion)),
          ],
          child: const AutoSyncPage(),
        ),
      )));
  await tester.pump();
  return sync;
}

Wal _spentRecording([int hours = 2]) => Wal(
      timerStart: DateTime.now().subtract(Duration(hours: hours)).millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'pendant',
    )..retryCount = walMaxAutoRetries;

/// Words the paragraph breaks across two lines.
List<String> _brokenWords(WidgetTester tester, Finder text) {
  final paragraph = tester.renderObject<RenderParagraph>(find.descendant(of: text, matching: find.byType(RichText)));
  return [
    for (final word in RegExp(r'\S+').allMatches(paragraph.text.toPlainText()))
      if (paragraph
              .getBoxesForSelection(TextSelection(baseOffset: word.start, extentOffset: word.end))
              .map((box) => box.top.round())
              .toSet()
              .length >
          1)
        word[0]!,
  ];
}

void main() {
  setUpAll(() async {
    Env.init(const _EnvFields());
    await _loadFonts();
  });

  testWidgets('too-old recording downloads its whole audio without deleting or retrying it', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    final sync = await _pump(tester, _tooOldAfternoon());
    await tester.tap(find.byKey(const Key('too_old_download')));
    await tester.pumpAndSettle();
    expect(sync.shared.single, hasLength(10), reason: 'one file for the whole recording, not one per chunk');
    expect(sync.deleted, isEmpty);
    expect(sync.manuallyRetried, isEmpty);
    expect(sync.wals, hasLength(10));
    debugDefaultTargetPlatformOverride = null;
  });

  for (final scale in [1.0, 1.5]) {
    testWidgets('render too-old recording at text scale $scale', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      OmiColors.active = OmiColors.forBrightness(Brightness.dark);
      await _pump(tester, _tooOldAfternoon(), render: true, textScale: scale);
      await tester.ensureVisible(find.byKey(const Key('too_old_download')));
      await tester.pumpAndSettle();
      expect(find.text('Download Audio'), findsOneWidget);
      // The copy names no day count: the server lookback is 60 days in production, 30 on dev.
      expect(
          find.text(
              "This recording is older than Omi's sync window, so Omi can't transcribe it. Download the audio to keep it, then delete it here."),
          findsOneWidget);
      for (final locale in AppLocalizations.supportedLocales) {
        expect(lookupAppLocalizations(locale).syncTooOldExplanation, isNot(matches(RegExp(r'\d'))), reason: '$locale');
      }
      await _frame(tester, scale == 1 ? '001-mobile-ios-too-old-recording' : '002-mobile-ios-too-old-larger-text');
      debugDefaultTargetPlatformOverride = null;
    });
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('phone-only recordings stay on the phone unless the user picks and confirms them', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    final start = DateTime.now().subtract(const Duration(hours: 2)).millisecondsSinceEpoch ~/ 1000;
    Wal phone(int offset, int seconds) => Wal(
          timerStart: start + offset,
          codec: BleAudioCodec.opus,
          seconds: seconds,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'phone',
          filePath: 'fixture-$offset.pcm',
          onDeviceOnly: true,
        );
    final newer = phone(600, 120), older = phone(0, 60);
    final sync = await _pump(tester, [newer, older], render: true);
    expect(find.text('All recordings synced'), findsNothing);
    expect(find.textContaining('3m on this phone'), findsOneWidget);
    expect(find.text('Waiting to sync'), findsNothing);
    expect(find.text('Review recordings'), findsNothing);

    final review = _Review();
    sync.review = review;
    sync.candidates = [newer, older];
    sync.notifyListeners();
    await tester.pumpAndSettle();
    await _frame(tester, 'phone-recordings');
    await tester.tap(find.text('Review recordings'));
    await tester.pumpAndSettle();

    // A list to pick from, with nothing picked: the send button cannot send.
    expect(find.text('On-device recordings'), findsOneWidget);
    expect(find.byKey(ValueKey('phone_recording_${newer.id}')), findsOneWidget);
    expect(find.byKey(ValueKey('phone_recording_${older.id}')), findsOneWidget);
    await tester.tap(find.byKey(const Key('phone_recordings_send')));
    await tester.pumpAndSettle();
    expect(sync.requested, isEmpty);

    // Search by day or time; a miss says so.
    await tester.enterText(find.byType(TextField), 'zzz');
    await tester.pumpAndSettle();
    expect(find.text('No results found'), findsOneWidget);
    final weekday = DateFormat.EEEE('en').format(DateTime.fromMillisecondsSinceEpoch(newer.timerStart * 1000));
    await tester.enterText(find.byType(TextField), weekday.toLowerCase());
    await tester.pumpAndSettle();
    expect(find.byKey(ValueKey('phone_recording_${newer.id}')), findsOneWidget);

    await tester.tap(find.byKey(ValueKey('phone_recording_${newer.id}')));
    await tester.pumpAndSettle();
    expect(find.text('1 recording selected'), findsOneWidget);
    expect(find.text('Send 2m to Cloud'), findsOneWidget);
    await _frame(tester, 'phone-recordings-picker');
    await tester.tap(find.byKey(const Key('phone_recordings_send')));
    await tester.pumpAndSettle();
    expect(find.text('Send 1 recording to the cloud?'), findsOneWidget);
    expect(find.textContaining('Send 1 min of recordings'), findsOneWidget);
    expect(find.textContaining('This uses cloud minutes.'), findsOneWidget);
    await _frame(tester, 'phone-recordings-confirm');
    await tester.tap(find.text('Keep on phone'));
    await tester.pumpAndSettle();
    expect(sync.confirmed, isEmpty);
    expect(sync.requested.single, [newer], reason: 'only the picked recording is reviewed');

    await tester.tap(find.byKey(const Key('phone_recordings_send')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Send to cloud'));
    await tester.pumpAndSettle();
    expect(sync.confirmed.single, same(review));
    expect(sync.manuallyRetried, isEmpty);
    expect(find.text('1 recording selected'), findsNothing, reason: 'a sent pick is cleared');

    // Eligibility can change between drawing the row and confirming it.
    sync.review = null;
    await tester.tap(find.byKey(ValueKey('phone_recording_${newer.id}')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('phone_recordings_send')));
    await tester.pumpAndSettle();
    final l = AppLocalizations.of(tester.element(find.byType(Scaffold).last));
    expect(find.text(l.syncPhoneReviewFailed), findsOneWidget);
    expect(find.text('Send to cloud'), findsNothing);
    expect(sync.confirmed, hasLength(1));
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('Offline Sync shows a single No date group and opens the grouped files', (tester) async {
    Wal recording(DateTime start, int seconds) => Wal(
          timerStart: start.millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: seconds,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'pendant',
          filePath: 'fixture.pcm',
        );
    final future = DateTime(2050, 1, 15, 11, 59);
    final wals = [
      recording(future.add(const Duration(seconds: 90)), 90),
      recording(future, 90),
      recording(DateTime(2029, 1, 3, 9, 41), 120),
      recording(DateTime.now().subtract(const Duration(hours: 1)), 60),
    ];
    final timestamps = wals.map((wal) => wal.timerStart).toList();
    final sync = await _pump(tester, wals, render: true, textScale: 1.5);
    final groupedRow = find.text('3m');
    await tester.scrollUntilVisible(groupedRow, 120, scrollable: find.byType(Scrollable).first);
    await tester.pumpAndSettle();
    expect(find.text('No date'), findsOneWidget);
    expect(find.text('2m'), findsOneWidget);
    expect(find.textContaining(RegExp(r'2050|2029|11:59|9:41')), findsNothing);
    await _frame(tester, '003-mobile-offline-sync-no-date');

    await tester.tap(groupedRow);
    await tester.pumpAndSettle();
    expect(find.text('No date · 3m'), findsOneWidget);
    expect(find.text('No date · 1m 30s'), findsNWidgets(2));
    expect(find.text('Share Recording'), findsOneWidget);
    expect(sync.deleted, isEmpty);
    expect(sync.manuallyRetried, isEmpty);
    expect(sync.wals.map((wal) => wal.timerStart), timestamps);
    await _frame(tester, '004-mobile-offline-sync-no-date-files');
  });

  testWidgets('one continuous recording is one row with one Delete, not one per file', (tester) async {
    await _pump(tester, _tooOldAfternoon());

    expect(find.text("Too old to sync — Omi can't accept it"), findsOneWidget);
    expect(find.text('Delete'), findsOneWidget);
    expect(find.textContaining('30m'), findsOneWidget, reason: 'ten 3 min files read as one 30 min recording');
  });

  testWidgets('a sync tick that changes no file groups the recordings zero more times', (tester) async {
    final sync = await _pump(tester, _tooOldAfternoon());
    expect(find.textContaining('30m'), findsOneWidget);
    RecordingBlocksMemo.groupings = 0;
    AutoSyncPage.dayFlattenings = 0;
    for (var i = 0; i < 5; i++) {
      sync.notifyListeners();
      await tester.pump();
    }
    expect(RecordingBlocksMemo.groupings, 0, reason: 'five progress ticks, the same files');
    expect(AutoSyncPage.dayFlattenings, 0, reason: 'the same recordings reuse their day rows');
    expect(find.textContaining('30m'), findsOneWidget);
    sync.wals.removeLast();
    sync.notifyListeners();
    await tester.pump();
    expect(RecordingBlocksMemo.groupings, 1, reason: 'one file left: regroup once');
    expect(AutoSyncPage.dayFlattenings, 1, reason: 'new recordings: one new flattening');
  });

  testWidgets('a recording just past the clock-skew limit gets its day once now reaches it, the same day',
      (tester) async {
    var now = DateTime(2026, 6, 15, 12);
    await withClock(Clock(() => now), () async {
      final startSeconds = now.millisecondsSinceEpoch ~/ 1000 + deviceCaptureFutureToleranceSeconds + 60;
      final sync = await _pump(tester, [
        Wal(
          timerStart: startSeconds,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'pendant',
          filePath: 'fixture.pcm',
        ),
      ]);
      expect(find.text('No date'), findsOneWidget);
      AutoSyncPage.dayFlattenings = 0;
      now = now.add(const Duration(seconds: 30));
      sync.notifyListeners();
      await tester.pump();
      expect(AutoSyncPage.dayFlattenings, 0, reason: 'still before the boundary: the cached rows');
      expect(find.text('No date'), findsOneWidget);

      now = now.add(const Duration(seconds: 31)); // 12:01:01, the same calendar day
      sync.notifyListeners();
      await tester.pump();
      expect(AutoSyncPage.dayFlattenings, 1, reason: 'the boundary passed: one new flattening');
      expect(find.text('No date'), findsNothing);
      sync.notifyListeners();
      await tester.pump();
      expect(AutoSyncPage.dayFlattenings, 1, reason: 'no boundary left: cached again');
    });
  });

  testWidgets("the recording's Delete removes every file it is made of", (tester) async {
    final sync = await _pump(tester, _tooOldAfternoon());

    await tester.tap(find.text('Delete'));
    await tester.pump(const Duration(milliseconds: 500));
    await tester.tap(find.text('Delete').last); // the confirmation
    await tester.pump(const Duration(milliseconds: 500));

    expect(sync.deleted, hasLength(10));
  });

  testWidgets('tapping a recording lists the files behind it', (tester) async {
    final synced = [for (final w in _tooOldAfternoon()) w..status = WalStatus.synced];
    await _pump(tester, synced);

    await tester.tap(find.text('Synced'));
    await tester.pump();
    await tester.tap(find.textContaining('30m'));
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.textContaining('3m'), findsNWidgets(10));
  });

  testWidgets("a recording's files share as one recording", (tester) async {
    // A recording can be hundreds of 10 s files; sharing each one from its own page took a user hours.
    final synced = [
      for (final w in _tooOldAfternoon())
        w
          ..status = WalStatus.synced
          ..filePath = 'audio_${w.timerStart}.bin',
    ];
    final sync = await _pump(tester, synced);

    await tester.tap(find.text('Synced'));
    await tester.pump();
    await tester.tap(find.textContaining('30m'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Share Recording'));
    await tester.pump();

    expect(sync.shared, hasLength(1));
    expect(sync.shared.single, unorderedEquals(synced));
  });

  testWidgets('a recording with no audio on the phone offers no share', (tester) async {
    final synced = [for (final w in _tooOldAfternoon()) w..status = WalStatus.synced];
    await _pump(tester, synced);

    await tester.tap(find.text('Synced'));
    await tester.pump();
    await tester.tap(find.textContaining('30m'));
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.text('Share Recording'), findsNothing);
  });

  testWidgets('recordings that can never upload need attention without a dead Sync button', (tester) async {
    // #21177 follow-up: the card offered Sync for these, and Sync skipped them.
    await _pump(tester, _tooOldAfternoon());

    expect(find.text('Needs attention · 1 recording'), findsOneWidget);
    expect(find.text('Sync'), findsNothing);
    expect(find.byKey(const Key('offline_sync_card_retry_attention')), findsNothing);
  });

  testWidgets('a recording whose retry budget is spent offers Try Again, which retries it', (tester) async {
    final start = DateTime.now().subtract(const Duration(hours: 2)).millisecondsSinceEpoch ~/ 1000;
    final spent = Wal(
      timerStart: start,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'pendant',
    )..retryCount = walMaxAutoRetries;
    final sync = await _pump(tester, [spent]);

    expect(find.text('Sync'), findsNothing);
    expect(find.text('Try Again'), findsOneWidget);
    expect(find.text('Upload failed'), findsOneWidget);
    await tester.tap(find.text('Try Again'));
    await tester.pump();
    expect(sync.manuallyRetried, [spent]);
  });

  testWidgets('the header keeps retry reachable on the Synced tab', (tester) async {
    final sync = await _pump(tester, [_spentRecording()]);
    await tester.tap(find.text('Synced'));
    await tester.pump();
    expect(find.text('Try Again'), findsOneWidget);
    await tester.tap(find.byKey(const Key('offline_sync_card_retry_attention')));
    await tester.pump();
    expect(sync.retried, 1);
  });

  testWidgets('two failed recordings keep both row actions and bulk retry', (tester) async {
    final sync = await _pump(tester, [_spentRecording(), _spentRecording(4)]);
    expect(find.text('Try Again'), findsNWidgets(3));
    await tester.tap(find.byKey(const Key('offline_sync_card_retry_attention')));
    await tester.pump();
    expect(sync.retried, 1);
  });

  testWidgets('dispatch hold explains the pause without a retry instruction in the failure label', (tester) async {
    final sync = await _pump(tester, [_spentRecording()]);
    sync.rateLimitReason = RateLimitReason.dispatchHold;
    sync.notifyListeners();
    await tester.pump();
    expect(find.text('Uploads paused for a moment. They will resume automatically.'), findsOneWidget);
    expect(find.text('Upload failed'), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
  });

  testWidgets('a grouped failure with an upload error has one row retry for both files', (tester) async {
    final older = _spentRecording();
    final newer = _spentRecording()..timerStart = older.timerStart + 60;
    final sync = await _pump(tester, [newer, older],
        syncState: const SyncState().toError(message: SyncProvider.pendingUploadErrorCode, failedWal: older));
    expect(find.text('Try Again'), findsOneWidget);
    await tester.tap(find.text('Try Again'));
    await tester.pump();
    expect(sync.manuallyRetried, unorderedEquals([older, newer]));
  });

  testWidgets('one failed recording plus waiting recordings keeps the header retry and generic error card',
      (tester) async {
    Wal waiting(int hours) => Wal(
          timerStart: DateTime.now().subtract(Duration(hours: hours)).millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'pendant',
        );
    final sync = await _pump(
      tester,
      [waiting(1), waiting(3), waiting(5), _spentRecording(6)],
      syncState: const SyncState().toError(message: SyncProvider.pendingUploadErrorCode),
    );
    final cardRetry = find.byKey(const Key('offline_sync_card_retry_attention'));
    expect(cardRetry, findsOneWidget);
    expect(find.text('Upload failed'), findsNWidgets(2));
    await tester.tap(cardRetry);
    await tester.pump();
    expect(sync.retried, 1);
  });

  testWidgets('a grouped recording with one failed and one waiting file keeps the header retry', (tester) async {
    final failed = _spentRecording();
    final waiting = Wal(
      timerStart: failed.timerStart + 60,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'pendant',
    );
    final sync = await _pump(tester, [waiting, failed]);
    final cardRetry = find.byKey(const Key('offline_sync_card_retry_attention'));
    expect(cardRetry, findsOneWidget);
    await tester.tap(cardRetry);
    await tester.pump();
    expect(sync.retried, 1);
  });

  testWidgets('ready ring audio keeps the header retry even with one failed phone recording', (tester) async {
    final sync = await _pump(
      tester,
      [_spentRecording()],
      firmwareVersion: '3.0.21',
      readyRingSeconds: 120,
    );
    final cardRetry = find.byKey(const Key('offline_sync_card_retry_attention'));
    expect(cardRetry, findsOneWidget);
    await tester.tap(cardRetry);
    await tester.pump();
    expect(sync.retried, 1);
  });

  testWidgets('largest text size keeps Try Again on the first screen for a single failed recording', (tester) async {
    final sync = await _pump(
      tester,
      [_spentRecording()],
      render: true,
      textScale: 3.12,
      size: const Size(393, 852),
    );
    final cardRetry = find.byKey(const Key('offline_sync_card_retry_attention'));
    expect(cardRetry, findsOneWidget);
    expect(tester.getRect(cardRetry).bottom, lessThanOrEqualTo(852));
    await tester.tap(cardRetry);
    await tester.pump();
    expect(sync.retried, 1);
  });

  testWidgets('custom transcription keeps the header retry and shows the plan-minutes warning', (tester) async {
    await SharedPreferencesUtil().saveCustomSttConfig(
      const CustomSttConfig(provider: SttProvider.deepgram, apiKey: 'test-key'),
    );
    addTearDown(() => SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig));
    final sync = await _pump(tester, [_spentRecording()]);
    final cardRetry = find.byKey(const Key('offline_sync_card_retry_attention'));
    expect(cardRetry, findsOneWidget);
    await tester.tap(cardRetry);
    await tester.pumpAndSettle();
    final l = lookupAppLocalizations(const Locale('en'));
    expect(find.text(l.syncCustomSttWarningTitle), findsOneWidget);
    expect(sync.retried, 0);
    await tester.tap(find.text(l.sync));
    await tester.pumpAndSettle();
    expect(sync.retried, 1);
  });

  group('status card heading', () {
    const largest = 3.12;
    final retry = find.byKey(const Key('offline_sync_card_retry_attention'));

    for (final (width, scale, locale) in [
      (393.0, largest, 'en'),
      (320.0, largest, 'en'),
      (320.0, 1.0, 'de'),
    ]) {
      for (final brightness in Brightness.values) {
        testWidgets('keeps words whole and retries ($locale, $width wide, text $scale, ${brightness.name})',
            (tester) async {
          final sync = await _pump(tester, [_spentRecording(), _spentRecording(4)],
              render: true, textScale: scale, size: Size(width, 852), locale: Locale(locale), brightness: brightness);
          final l = lookupAppLocalizations(Locale(locale));
          final title = find.text('${l.activityNeedsAttention} · ${l.captureRecordingsCount(2)}');

          expect(tester.takeException(), isNull);
          expect(_brokenWords(tester, title), isEmpty);
          expect(tester.getRect(retry).bottom, lessThan(852));
          expect(tester.getRect(title).overlaps(tester.getRect(retry)), isFalse);
          await tester.tap(retry);
          await tester.pump();
          expect(sync.retried, 1);
        });
      }
    }

    for (final locale in ['ta', 'de', 'fr', 'ar', 'ja']) {
      testWidgets('the longest labels stay inside the card at the largest text ($locale)', (tester) async {
        final sync = await _pump(tester, [_spentRecording(), _spentRecording(4)],
            render: true, textScale: largest, size: const Size(320, 852), locale: Locale(locale));
        expect(tester.takeException(), isNull);
        await tester.ensureVisible(retry);
        await tester.pump();
        expect(tester.getRect(retry).left, greaterThanOrEqualTo(36));
        expect(tester.getRect(retry).right, lessThanOrEqualTo(320 - 36));
        await tester.tap(retry);
        await tester.pump();
        expect(sync.retried, 1);
      });
    }

    testWidgets('keeps the action beside the title at the default text size', (tester) async {
      await _pump(tester, [_spentRecording(), _spentRecording(4)], render: true);
      final title = tester.getRect(find.text('Needs attention · 2 recordings'));
      expect(tester.getRect(retry).left, greaterThan(title.right));
      expect(tester.getRect(retry).right, 393 - 36);
      expect(tester.getRect(retry).center.dy, title.center.dy);
    });

    testWidgets('keeps Cancel reachable while syncing at the largest text', (tester) async {
      await _pump(tester, [_spentRecording()],
          render: true,
          textScale: largest,
          size: const Size(320, 852),
          syncState: const SyncState(status: SyncStatus.syncing));
      expect(tester.takeException(), isNull);
      expect(_brokenWords(tester, find.text('Syncing your recordings')), isEmpty);
      await tester.tap(find.text('Cancel'));
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.text('Cancel Sync'), findsWidgets);
    });

    testWidgets('a card with no action fits at the largest text', (tester) async {
      await _pump(tester, [], render: true, textScale: largest, size: const Size(320, 852));
      expect(tester.takeException(), isNull);
      expect(retry, findsNothing);
      expect(find.text('Sync details').hitTestable(), findsOneWidget);
    });
  });

  testWidgets('a persisted HTTP refusal hides Retry and keeps Share Recording reachable', (tester) async {
    final wals = _tooOldAfternoon().take(2).toList();
    for (final (i, wal) in wals.indexed) {
      wal
        ..status = WalStatus.uploadRejected
        ..filePath = 'audio_refused_$i.bin';
    }
    final sync = await _pump(tester, wals);

    expect(find.text('Delete'), findsOneWidget);
    expect(find.text('Try Again'), findsNothing);
    expect(sync.manuallyRetried, isEmpty);

    await tester.tap(find.textContaining('6m').last);
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('Share Recording'), findsOneWidget);
    expect(find.text('Try Again'), findsNothing, reason: 'automatic recovery owns deterministic refusals');
  });

  testWidgets('deleting refused files claims nothing about copies on the server or on the Omi', (tester) async {
    final wals = _tooOldAfternoon().take(2).toList();
    for (final (i, wal) in wals.indexed) {
      wal
        ..status = WalStatus.uploadRejected
        ..filePath = 'audio_refused_$i.bin'
        ..originalStorage = WalStorage.sdcard;
    }
    final sync = await _pump(tester, wals);
    final before = tester.widgetList<Text>(find.byType(Text)).map((t) => t.data).toSet();
    await tester.tap(find.text('Delete'));
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('This deletes all 2 audio files in this recording.\n\nThis cannot be undone.'), findsOneWidget);
    await tester.tap(find.text('Delete').last);
    await tester.pump(const Duration(milliseconds: 500));
    expect(sync.deleted, hasLength(2));
    final added = tester.widgetList<Text>(find.byType(Text)).map((t) => t.data).toSet().difference(before);
    expect(added.where((t) => RegExp('server|erase|copy|Omi').hasMatch(t ?? '')), isEmpty);
  });

  testWidgets('swiping a grouped recording row confirms once and deletes every file in the block', (tester) async {
    final sync = await _pump(tester, _tooOldAfternoon());

    await tester.drag(find.byType(Dismissible).first, const Offset(-600, 0));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete').last);
    await tester.pumpAndSettle();

    expect(sync.deleted, hasLength(10));
    expect(sync.wals, isEmpty);
  });

  List<Wal> uploadedHeld() {
    final start = DateTime.now().subtract(const Duration(hours: 3)).millisecondsSinceEpoch ~/ 1000;
    return [
      Wal(
        timerStart: start,
        codec: BleAudioCodec.opus,
        seconds: 600,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'pendant',
        filePath: 'held.bin',
      )..jobId = 'bp_synthetic',
    ];
  }

  for (final render in [false, true]) {
    testWidgets('swiping an uploaded, untranscribed recording says the server copy is erased too (render $render)',
        (tester) async {
      ServerCancelPause.instance.reset();
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      OmiColors.active = OmiColors.forBrightness(Brightness.dark);
      final sync = await _pump(tester, uploadedHeld(), render: render);
      sync.serverCancel = const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
      await tester.drag(find.byType(Dismissible).first, const Offset(-600, 0));
      await tester.pumpAndSettle();
      expect(find.text('Delete Everywhere?'), findsOneWidget);
      expect(
          find.text("This recording is uploaded but not transcribed yet. Deleting it also permanently erases the copy "
              "on Omi's servers, so it will never be transcribed. This can't be undone."),
          findsOneWidget);
      if (render) await _frame(tester, '003-mobile-ios-delete-everywhere-confirm');
      await tester.tap(find.text('Delete').last);
      await tester.pumpAndSettle();
      expect(sync.deleted, hasLength(1));
      expect(find.text('Already transcribed. Delete its conversation to remove it.'), findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });
  }

  testWidgets('deleting a recording the server already transcribed points to its conversation', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    final sync = await _pump(tester, uploadedHeld());
    sync.serverCancel = const SyncJobCancelResult(SyncJobCancelOutcome.alreadyProcessed, conversationIds: ['c1']);
    await tester.drag(find.byType(Dismissible).first, const Offset(-600, 0));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete').last);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('Already transcribed. Delete its conversation to remove it.'), findsOneWidget);
    await tester.pumpAndSettle(const Duration(seconds: 5));
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('swiping a recording whose device delete fails snaps back instead of asserting', (tester) async {
    final start = DateTime.now().subtract(const Duration(minutes: 10)).millisecondsSinceEpoch ~/ 1000;
    final ringWal = Wal(
      timerStart: start,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.flashPage,
      device: 'omi_ring',
    );
    final sync = await _pump(tester, [ringWal], removeOnDelete: false);

    await tester.drag(find.byType(Dismissible).first, const Offset(-600, 0));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete').last);
    await tester.pumpAndSettle();

    expect(sync.deleted, [ringWal]);
    expect(sync.wals, [ringWal]);
    expect(find.byKey(ValueKey('${sync.wals.first.id}#${sync.wals.first.storage.name}')), findsOneWidget);
    expect(find.text('Failed to delete some items'), findsOneWidget);
  });

  testWidgets('swiping an SD-card recording verifies the device listing when StorageSync drops the local row', (
    tester,
  ) async {
    final start = DateTime.now().subtract(const Duration(minutes: 10)).millisecondsSinceEpoch ~/ 1000;
    final sdcardWal = Wal(
      timerStart: start,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'omi_devkit',
    );
    final sync = await _pump(tester, [sdcardWal], removeOnDelete: true, relistOnDiscover: [sdcardWal]);

    await tester.drag(find.byType(Dismissible).first, const Offset(-600, 0));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete').last);
    await tester.pumpAndSettle();

    expect(sync.deleted, [sdcardWal]);
    expect(sync.discovered, greaterThanOrEqualTo(2));
    expect(sync.wals, [sdcardWal]);
    expect(find.byKey(ValueKey('${sync.wals.first.id}#${sync.wals.first.storage.name}')), findsOneWidget);
    expect(find.text('Failed to delete some items'), findsOneWidget);
  });
  group('delete confirmation tells the truth about uploaded audio while server cancel is paused', () {
    // The server's owner-cancel switch was last seen off: the server keeps processing for now.
    setUp(() => ServerCancelPause.instance.reset(pausedUntil: 4102444800));
    tearDown(() => ServerCancelPause.instance.reset());
    final en = lookupAppLocalizations(const Locale('en'));
    const uploadedCopy =
        "This recording is already uploaded and Omi is processing it. Deleting it here removes the phone's copy. If processing fails, Omi can't retry from this phone.";

    Wal phoneWal(int ageMinutes, WalStatus status) => Wal(
          timerStart: DateTime.now().subtract(Duration(minutes: ageMinutes)).millisecondsSinceEpoch ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: status,
          storage: WalStorage.disk,
          device: 'pendant',
        )..jobId = status == WalStatus.uploaded ? 'bp_synthetic' : null;

    Future<void> swipe(WidgetTester tester) async {
      await tester.drag(find.byType(Dismissible).first, const Offset(-600, 0));
      await tester.pumpAndSettle();
    }

    test('the uploaded copy is the phone-only message', () {
      expect(en.deleteWhileProcessingMessage, uploadedCopy);
    });

    testWidgets('an uploaded recording says deleting removes the phone copy and a failure cannot be retried',
        (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      OmiColors.active = OmiColors.forBrightness(Brightness.dark);
      final sync = await _pump(tester, [phoneWal(10, WalStatus.uploaded)], render: true);
      await swipe(tester);
      expect(find.text(en.deleteWhileProcessingTitle), findsOneWidget);
      expect(find.text(uploadedCopy), findsOneWidget);
      expect(find.text(en.thisCannotBeUndone), findsNothing);
      await _frame(tester, '004-mobile-ios-delete-uploaded-cancel-paused');
      await tester.tap(find.text('Delete').last);
      await tester.pumpAndSettle();
      expect(sync.deleted, hasLength(1), reason: 'copy only: the delete itself is unchanged');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a recording not yet uploaded keeps the cannot-be-undone warning', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      OmiColors.active = OmiColors.forBrightness(Brightness.dark);
      await _pump(tester, [phoneWal(10, WalStatus.miss)], render: true);
      await swipe(tester);
      expect(find.text(en.deleteRecording), findsOneWidget);
      expect(find.text(en.thisCannotBeUndone), findsOneWidget);
      expect(find.text(uploadedCopy), findsNothing);
      await _frame(tester, '002-mobile-ios-delete-not-uploaded-warning');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a recording with any file not yet uploaded keeps the warning', (tester) async {
      // Two files one minute apart form one recording; one is uploaded, one is still only on the phone.
      await _pump(tester, [phoneWal(10, WalStatus.uploaded), phoneWal(11, WalStatus.miss)]);
      expect(find.byType(Dismissible), findsOneWidget);
      await swipe(tester);
      expect(find.text('${en.syncDeleteWholeRecording(2)}\n\n${en.thisCannotBeUndone}'), findsOneWidget);
      expect(find.text(uploadedCopy), findsNothing);
    });

    testWidgets('a recording of uploaded and already processed files shows the phone-only message', (tester) async {
      await _pump(tester, [phoneWal(10, WalStatus.uploaded), phoneWal(11, WalStatus.synced)]);
      expect(find.byType(Dismissible), findsOneWidget);
      await swipe(tester);
      expect(find.text(uploadedCopy), findsOneWidget);
    });
  });

  testWidgets('a partial Delete everything reports what is left and keeps the skipped recording', (tester) async {
    final rows = _tooOldAfternoon();
    final kept = rows.first;
    final sync = await _pump(tester, rows);
    sync.skipDeleteId = kept.id;
    await tester.tap(find.text('Manage Storage'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete everything').last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete everything').last);
    await tester.pumpAndSettle();
    expect(sync.wals, [kept]);
    expect(find.text('Deleted 27m. 3m couldn\'t be deleted.'), findsOneWidget);
    expect(find.textContaining('Deleted 30m'), findsNothing);
  });
}
