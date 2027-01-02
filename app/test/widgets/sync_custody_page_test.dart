// The one Sync page over the custody state machine (SCA-9544 Stage 2): the headline is only audio
// still to upload, the page never claims "All recordings synced" without proof (SCA-11884), every
// stuck recording names its reason with Retry and the raw file, and lost audio is named.
// PNGs: --dart-define=OMI_RENDER_OUTPUT=<dir>
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/sync_custody_view_model.dart';
import 'package:omi/pages/conversations/wal_item_detail/wal_item_detail_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/devices/connectors/device_connection.dart' show RingStatus;
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/raw_audio_export.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart' show RateLimitReason;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import '../helpers/render_shells.dart';

final _l = lookupAppLocalizations(const Locale('en'));

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals, {this.ring, this.ready = 0, this.listed = true});
  final List<Wal> wals;
  late final _views = WalDerivedViews(wals,
      backlogInputs: () => (
            loading: !listed,
            device: ring == null ? null : 'omi',
            usedBytes: ring?.bytes,
            ring: ring == null
                ? null
                : (
                    device: 'omi',
                    ringId: 1,
                    start: 0,
                    end: ready,
                    observedAt: _nowSeconds,
                    usedBytes: ring!.bytes,
                    secondsPerRecord: 1.0
                  )
          ));
  @override
  WalDerivedViews get derivedWals => _views..refresh();
  @override
  void dispose() {
    _views.dispose();
    super.dispose();
  }

  ({int seconds, int bytes})? ring;
  int ready;
  final bool listed;
  final retried = <String>[];
  int discoveries = 0;

  @override
  Future<void> retryRecording(String walId) async => retried.add(walId);

  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => [...wals]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) =>
      displaySortedWals.where((w) => w.syncDisplayState == WalSyncDisplayState.synced).toList();
  @override
  List<Wal> get retryableAttentionWals => derivedWals.retryable;
  @override
  List<Wal> get missingWals => derivedWals.missing;
  @override
  SyncState get syncState => const SyncState();
  @override
  ({int seconds, int bytes})? get freshRingBacklog => ring;
  @override
  int get readyRingSeconds => ready;
  @override
  bool get isRingDownloading => false;
  @override
  bool get isRateLimited => false;
  @override
  RateLimitReason? get rateLimitReason => null;
  @override
  bool get syncCompleted => false;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(wals);
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {
    discoveries++;
    if (!listed) await Future<void>.delayed(const Duration(hours: 1));
  }

  @override
  Wal? get failedWal => null;
  @override
  bool isWalPlaying(Wal wal) => false;
  @override
  bool get isProcessingAudio => false;
  @override
  bool canPlayOrShareWal(Wal wal) => false;
  @override
  Duration get currentPosition => Duration.zero;
  @override
  Duration get totalDuration => Duration.zero;
  @override
  double get playbackProgress => 0;
  @override
  Wal? phoneReviewCandidate(String id) => null;
  @override
  Future<List<double>?> getWaveformForWal(Wal wal) async => null; // the audio does not decode
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Device extends ChangeNotifier implements DeviceProvider {
  _Device({this.ring = false, this.connected = false, this.status});
  final bool ring;
  final bool connected;
  final RingStatus? status;
  @override
  String get currentFirmwareVersion => ring ? '3.0.25' : 'Unknown';
  @override
  bool get isConnected => connected;
  @override
  RingStatus? get ringStatus => status;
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

final _now = DateTime.now();
final _nowSeconds = _now.millisecondsSinceEpoch ~/ 1000;

/// Hours apart, so each file is its own recording.
Wal _wal(int hoursAgo, int minutes, {WalStatus status = WalStatus.miss, String? file}) => Wal(
      timerStart: _nowSeconds - hoursAgo * 3600,
      codec: BleAudioCodec.opus,
      seconds: minutes * 60,
      status: status,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: file ?? 'audio_$hoursAgo.bin',
      uploadedAt: status == WalStatus.uploaded ? _nowSeconds : 0,
    );

RingStatus _used(int megabytes) =>
    RingStatus(usedBytes: megabytes << 20, unreadPackets: megabytes * 2300, freeBytes: 60 << 20, rtcValid: 1);

Future<void> _pump(WidgetTester tester, _Sync sync,
    {_Device? device, Widget? page, Size? size, Brightness brightness = Brightness.dark}) async {
  SharedPreferences.setMockInitialValues({'autoSyncOfflineRecordings': true});
  await SharedPreferencesUtil.init();
  final shown = device ?? _Device(), user = _User();
  addTearDown(sync.dispose);
  addTearDown(shown.dispose);
  addTearDown(user.dispose);
  await pumpRenderApp(tester, page ?? const AutoSyncPage(),
      viewport: size ?? const Size(390, 844),
      brightness: brightness,
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<DeviceProvider>.value(value: shown),
        ChangeNotifierProvider<UserProvider>.value(value: user),
      ]);
  // Pump the platform path lookup, then let the real file stat complete outside FakeAsync.
  for (var i = 0; i < 3; i++) {
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
    await tester.pump();
  }
}

void main() {
  setUpAll(loadFonts);

  late Directory documents;
  late List<ShareParams> shared;
  setUp(() {
    documents = Directory.systemTemp.createTempSync('sync_custody_page_');
    shared = [];
    shareRawAudio = (params) async => shared.add(params);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => documents.path);
  });
  tearDown(() => documents.deleteSync(recursive: true));

  group('never claims everything is synced without proof (SCA-11884)', () {
    final claim = find.text(_l.syncCardAllBackedUp);

    testWidgets('while the recordings are still loading', (tester) async {
      await _pump(tester, _Sync([], listed: false));
      expect(find.text(_l.syncCheckingRecordings), findsOneWidget);
      expect(claim, findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(hours: 1));
    });

    testWidgets('while a connected Omi has no fresh reading and holds 410 MB', (tester) async {
      await _pump(tester, _Sync([]), device: _Device(ring: true, connected: true, status: _used(410)));
      expect(find.text(_l.syncCheckingOmi), findsWidgets);
      expect(claim, findsNothing);
      await captureRenderFrame(tester, '002-mobile-ios-sync-stale-pendant');
    });

    testWidgets('while the Omi is not connected', (tester) async {
      await _pump(tester, _Sync([]), device: _Device(ring: true));
      expect(find.text(_l.syncPendantUnknown), findsWidgets);
      expect(claim, findsNothing);
    });

    testWidgets('when a fresh reading disagrees with what the Omi stores', (tester) async {
      await _pump(tester, _Sync([], ring: (seconds: 0, bytes: 0)),
          device: _Device(ring: true, connected: true, status: _used(410)));
      expect(find.text(_l.syncCheckingOmi), findsWidgets);
      expect(claim, findsNothing);
    });

    testWidgets('while only the live tail is unread: calm, and still no claim', (tester) async {
      await _pump(tester, _Sync([], ring: (seconds: 2, bytes: 8000)),
          device: _Device(
              ring: true,
              connected: true,
              status: RingStatus(usedBytes: 8000, unreadPackets: 18, freeBytes: 1 << 28, rtcValid: 1)));
      expect(find.text(_l.syncCardNoNewRecordings), findsOneWidget);
      expect(claim, findsNothing);
    });

    testWidgets('a reading that goes stale with the page open drops the claim and reads the Omi again', (tester) async {
      final sync = _Sync([], ring: (seconds: 0, bytes: 0));
      await _pump(tester, sync, device: _Device(ring: true, connected: true, status: _used(0)));
      expect(claim, findsOneWidget, reason: 'loaded, fresh and empty');
      final reads = sync.discoveries;
      sync.ring = null;
      await tester.pump(const Duration(seconds: 30)); // drops the claim
      await tester.pump(const Duration(seconds: 30));
      expect(claim, findsNothing);
      expect(sync.discoveries, greaterThan(reads));
    });
  });

  for (final brightness in [Brightness.dark, Brightness.light]) {
    testWidgets('the headline is only audio still to upload; the rest is listed apart (${brightness.name})',
        (tester) async {
      final conflict = _wal(3, 8), processing = _wal(5, 12, status: WalStatus.uploaded);
      final blocked = _wal(7, 6), kept = _wal(9, 4), queued = _wal(1, 15);
      conflict.noteRecordWait(
          nowSeconds: _nowSeconds,
          longestServerHint: false,
          reason: CustodyReason.recordCaptureConflict,
          retryAt: _nowSeconds + 5 * 3600 + 30);
      processing.jobId = 'job';
      blocked
        ..status = WalStatus.uploadRejected
        ..uploadRejectionReason = WalUploadRejection.tooLarge;
      kept.onDeviceOnly = true;
      for (final w in [blocked, conflict]) {
        File('${documents.path}/${w.filePath}').writeAsBytesSync([1]);
      }
      final sync = _Sync([queued, conflict, processing, blocked, kept],
          ready: 27 * 60, ring: (seconds: 27 * 60, bytes: 7 << 20));
      await _pump(tester, sync,
          device: _Device(ring: true, connected: true, status: _used(7)),
          size: const Size(390, 1500),
          brightness: brightness);
      expect(find.text(_l.syncNotUploadedAmount('42m')), findsOneWidget, reason: '27m on the Omi and 15m on the phone');
      Finder line(String label, String value) => find.byWidgetPredicate((w) =>
          w is Wrap &&
          w.children.length == 2 &&
          w.children.every((c) => c is Text) &&
          (w.children.first as Text).data == label &&
          (w.children.last as Text).data == value);
      expect(find.text('${_l.pending} · 15m'), findsOneWidget);
      expect(line(_l.storageOnYourOmi, '27m'), findsOneWidget);
      expect(line(_l.syncOnPhoneNotUploaded, '15m'), findsOneWidget);
      expect(line(_l.syncOmiIsChecking, '20m'), findsOneWidget);
      expect(line(_l.syncNeedsYourAttention, '1 recording'), findsOneWidget);
      expect(line(_l.syncKeptOnPhone, '4m'), findsOneWidget);
      expect(find.text(_l.syncCardAllBackedUp), findsNothing);

      expect(find.text('${_l.syncReasonConflict} · ${_l.syncNextTryIn('5h')}'), findsOneWidget);
      expect(find.text(_l.syncReasonTooLarge), findsOneWidget);
      expect(find.text(_l.exportRawFile), findsNWidgets(2));
      expect(find.text(_l.storageOnThisPhone), findsOneWidget, reason: 'a kept recording is not waiting to sync');
      expect(find.text(_l.syncStatusWaiting), findsOneWidget);
      await captureRenderFrame(
          tester,
          brightness == Brightness.dark
              ? '001-mobile-ios-sync-honest-backlog'
              : '005-mobile-ios-sync-honest-backlog-light');

      await tester.tap(find.text(_l.retry).first);
      await tester.pump();
      expect(sync.retried, [conflict.id]);
    });
  }

  testWidgets('a 503 names the server, the next try and a working Retry', (tester) async {
    final wal = _wal(2, 10);
    wal.noteRecordWait(
        nowSeconds: _nowSeconds,
        longestServerHint: false,
        reason: CustodyReason.serverUnavailable,
        retryAt: _nowSeconds + 330);
    final sync = _Sync([wal]);
    await _pump(tester, sync, size: const Size(390, 1200));
    expect(find.textContaining(_l.syncReasonServerBusy), findsOneWidget);
    expect(find.textContaining('Next try in 5m'), findsOneWidget);
    await tester.tap(find.text(_l.retry));
    await tester.pump();
    expect(sync.retried, [wal.id]);
  });

  testWidgets('every reason that waits on the server or the user has a sentence', (tester) async {
    for (final reason in CustodyReason.values) {
      for (final state in [CustodyState.waitingServer, CustodyState.needsUser, CustodyState.lost]) {
        final problem = custodyProblem(CustodyRow(state, reason: reason), _l, nowSeconds: 0);
        final named = CustodyReason.values.indexOf(reason) >= CustodyReason.recordCapturePending.index &&
            reason.index <= CustodyReason.privacyBlocked.index &&
            // Both have a line and row wording of their own.
            reason != CustodyReason.allowanceHeld &&
            reason != CustodyReason.serverHeld;
        if (named || reason.index >= CustodyReason.ringOverwrite.index) {
          expect(problem, isNotNull, reason: '$state $reason');
        }
      }
    }
  });

  testWidgets('lost audio is named above everything, whether or not a recording row is left', (tester) async {
    final missing = _wal(2, 10, status: WalStatus.corrupted), overwritten = _wal(30, 20);
    final sync = _Sync([missing]);
    sync.derivedWals.nativeLosses = {
      overwritten.id: (wal: overwritten, row: const CustodyRow(CustodyState.lost, reason: CustodyReason.ringOverwrite)),
    };
    await _pump(tester, sync, size: const Size(390, 1200));
    final banner = find.byKey(const Key('offline_sync_lost_audio'));
    expect(find.descendant(of: banner, matching: find.text('${_l.syncLostTitle} · 2 recordings')), findsOneWidget);
    expect(find.descendant(of: banner, matching: find.text(_l.syncLostOverwritten)), findsOneWidget);
    expect(find.descendant(of: banner, matching: find.text(_l.syncLostFileMissing)), findsOneWidget);
    expect(find.text(_l.syncCardAllBackedUp), findsNothing);
    expect(find.text(_l.exportRawFile), findsNothing);
    expect(find.text(_l.pending), findsOneWidget);
    await captureRenderFrame(tester, '004-mobile-ios-sync-lost-audio');
  });

  testWidgets('a recording that does not decode exports its exact file, and retries', (tester) async {
    final wal = _wal(3, 8, file: 'audio_undecodable.bin');
    final bytes = List<int>.generate(64, (i) => 255 - i);
    File('${documents.path}/audio_undecodable.bin').writeAsBytesSync(bytes);
    wal.noteRecordWait(
        nowSeconds: _nowSeconds,
        longestServerHint: false,
        reason: CustodyReason.recordCaptureConflict,
        retryAt: _nowSeconds + 5 * 3600 + 30);
    final sync = _Sync([wal]);
    await _pump(tester, sync, page: WalItemDetailPage(wal: wal));
    expect(find.text(_l.errorLoadingAudio), findsOneWidget, reason: 'fixture: it cannot be decoded');
    expect(find.textContaining(_l.syncReasonConflict), findsOneWidget);
    await captureRenderFrame(tester, '003-mobile-ios-recording-export-retry');

    await tester.runAsync(() async {
      await tester.tap(find.byKey(const Key('wal_export_raw')));
      await Future<void>.delayed(const Duration(milliseconds: 100));
    });
    await tester.pump();
    final file = shared.single.files!.single;
    expect(file.path, '${documents.path}/audio_undecodable.bin');
    expect(File(file.path).readAsBytesSync(), bytes);

    await tester.tap(find.byKey(const Key('wal_retry')));
    await tester.pump();
    expect(sync.retried, [wal.id]);
  });

  test('a file that is not on this phone is never shared as an empty or partial recording', () async {
    final present = _wal(1, 1), gone = _wal(2, 1);
    File('${documents.path}/audio_1.bin').writeAsBytesSync([1]);
    expect(await exportRawAudio([present, gone]), isFalse);
    File('${documents.path}/audio_2.bin').writeAsBytesSync([]);
    expect(await exportRawAudio([present, gone]), isFalse);
    expect(shared, isEmpty);
    expect(await exportRawAudio([present]), isTrue);
  });
}
