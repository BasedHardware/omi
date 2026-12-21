import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';

/// Offline Sync after a typed 409 (record_capture_conflict) parked a phone file. The upload gate
/// never sends that file again, yet the row offered Try Again and promised a retry. Synthetic
/// server answers; the park goes through a real gate into preferences and the page reads it back
/// through the production gate, as after a relaunch.
class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals);
  List<Wal> wals;
  final synced = <Wal>[];
  int bulkRetries = 0;
  int errorRetries = 0;
  SyncState state = const SyncState();
  @override
  SyncState get syncState => state;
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
  @override
  Future<void> syncWal(Wal wal) async => synced.add(wal);
  @override
  Future<void> retryNeedsAttentionWals() async => bulkRetries++;
  @override
  Future<void> retrySync() async => errorRetries++;
  int manualSyncs = 0;
  @override
  Future<void> syncWalsAfterConfirmation() async => manualSyncs++;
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

final _start = DateTime(2026, 12, 21, 9, 5).millisecondsSinceEpoch ~/ 1000;

Wal _phone(int minute, String file, {int tries = 1}) => Wal(
      timerStart: _start + minute * 60,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'phone',
      filePath: file,
      ownerUid: 'owner',
      retryCount: tries,
    );

const tryAgain = 'Try Again';
const parkedLabel = 'Couldn\'t upload · Only on this phone';
const _headerRetry = Key('offline_sync_card_retry_attention');

/// The status card never offers a parked-only recording as ready, synced or retryable.
void _expectNoClaim() {
  expect(find.textContaining('ready to sync'), findsNothing);
  expect(find.text('Sync'), findsNothing);
  expect(find.text('All recordings synced'), findsNothing);
  expect(find.byKey(_headerRetry), findsNothing);
}

/// One upload through a real, persisted gate that answers with [body] at [status].
Future<void> _answer(String file, int status, Map<String, Object?> body) async {
  final gate = SyncUploadGate(
    limiter: SyncRateLimiter.instance,
    recordingWaits: RecordingWaitDeferrals(DateTime.now, persist: true),
    fairUseStatusLoader: () async => null,
    uploader: (files,
        {onUploadProgress,
        conversationId,
        captureEvidence,
        recordingSessionId,
        audioStartSeconds,
        audioEndSeconds,
        claimLiveCapture = false,
        geolocation}) async {
      final response = http.Response(jsonEncode(body), status);
      // As uploadLocalFilesV2 maps a refusal it has no special case for.
      throw SyncUploadHttpException(
        response.statusCode,
        'Upload failed unexpectedly',
        reasonCode: syncUploadRetainsLocalAudio(response) ? 'retain_local_audio' : null,
        serverCode: syncUploadRefusalServerCode(response),
      );
    },
  );
  await expectLater(gate.upload([File(file)]), throwsA(isA<SyncUploadHttpException>()));
}

var _owners = 0;

Future<void> _pump(WidgetTester tester, _Sync sync,
    {Map<String, (int, Map<String, Object?>)> answers = const {},
    bool autoSync = true,
    Map<String, Object> prefs = const {},
    VoidCallback? afterFirstFrame,
    bool firstFrameOnly = false}) async {
  // A new owner per test: the production gate loads each owner's parks once.
  SharedPreferences.setMockInitialValues(
      {'autoSyncOfflineRecordings': autoSync, 'uid': 'owner-${_owners++}', ...prefs});
  await SharedPreferencesUtil.init();
  SyncRateLimiter.instance.clear();
  await tester.runAsync(() async {
    for (final entry in answers.entries) {
      await _answer(entry.key, entry.value.$1, entry.value.$2);
    }
  });
  tester.view.physicalSize = const Size(402, 1600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final device = _Device(), user = _User();
  addTearDown(device.dispose);
  addTearDown(user.dispose);
  addTearDown(sync.dispose);
  if (afterFirstFrame != null) WidgetsBinding.instance.addPostFrameCallback((_) => afterFirstFrame());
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
        home: const AutoSyncPage(),
      )));
  if (firstFrameOnly) return;
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
}

const _conflict = (409, {'code': 'record_capture_conflict', 'detail': 'conflict'});

void main() {
  testWidgets('a parked file says it was not uploaded and offers no Try Again', (tester) async {
    final parked = _phone(0, 'audio_parked.bin');
    final sync = _Sync([parked]);
    await _pump(tester, sync, answers: {'audio_parked.bin': _conflict});

    expect(SyncUploadGate.instance.isFileParked(parked.filePath), isTrue);
    expect(find.text(parkedLabel), findsOneWidget);
    expect(find.text(tryAgain), findsNothing);
    expect(find.textContaining('retrying'), findsNothing);
    expect(find.text('Waiting to sync'), findsNothing);
    // The row still opens the recording for playback and sharing.
    final row = find.ancestor(of: find.text(parkedLabel), matching: find.byType(GestureDetector)).first;
    final chevron =
        find.byWidgetPredicate((w) => w is FaIcon && w.icon?.codePoint == FontAwesomeIcons.chevronRight.codePoint);
    expect(find.descendant(of: row, matching: chevron), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('a parked file with a fresh budget never reads as waiting to sync', (tester) async {
    final parked = _phone(0, 'audio_parked.bin', tries: 0);
    await _pump(tester, _Sync([parked]), answers: {'audio_parked.bin': _conflict});
    expect(find.text(parkedLabel), findsOneWidget);
    expect(find.text('Waiting to sync'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('a mixed recording keeps Try Again for the file that can still go', (tester) async {
    final parked = _phone(1, 'audio_parked.bin');
    final sibling = _phone(0, 'audio_sibling.bin');
    final sync = _Sync([parked, sibling]);
    await _pump(tester, sync, answers: {'audio_parked.bin': _conflict});

    expect(find.text(parkedLabel), findsNothing, reason: 'the row speaks for the file that can still go');
    await tester.tap(find.text(tryAgain));
    await tester.pump();
    expect(sync.synced, [sibling]);
    expect(tester.takeException(), isNull);
  });

  testWidgets('negative control: a generic 409 and an untouched failure keep Try Again', (tester) async {
    final generic = _phone(0, 'audio_generic.bin');
    final spent = _phone(30, 'audio_spent.bin', tries: walMaxAutoRetries);
    final sync = _Sync([generic, spent]);
    await _pump(tester, sync, answers: {
      'audio_generic.bin': (409, {'detail': 'conflict'})
    });

    expect(SyncUploadGate.instance.isFileParked(generic.filePath), isFalse);
    expect(find.text(parkedLabel), findsNothing);
    // Both rows keep their own Try Again (the status card may add one more).
    expect(find.text(tryAgain), findsAtLeastNWidgets(2));
    expect(tester.takeException(), isNull);
  });

  for (final tries in [0, 1, walMaxAutoRetries]) {
    testWidgets('a sole parked file at $tries tries: counted, never ready, synced or retried', (tester) async {
      final parked = _phone(0, 'audio_parked.bin', tries: tries);
      await _pump(tester, _Sync([parked]), answers: {'audio_parked.bin': _conflict});
      expect(SyncUploadGate.instance.isFileParked(parked.filePath), isTrue);
      expect(find.text('Needs attention · 1 recording'), findsOneWidget);
      _expectNoClaim();
      expect(find.text(tryAgain), findsNothing);
      expect(find.text(parkedLabel), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a parked file at $tries tries next to a spent recording: Try Again only moves the sibling',
        (tester) async {
      final parked = _phone(0, 'audio_parked.bin', tries: tries);
      final spent = _phone(30, 'audio_spent.bin', tries: walMaxAutoRetries);
      final sync = _Sync([parked, spent]);
      await _pump(tester, sync, answers: {'audio_parked.bin': _conflict});
      expect(find.text('Needs attention · 2 recordings'), findsOneWidget);
      expect(find.byKey(_headerRetry), findsOneWidget);
      await tester.tap(find.byKey(_headerRetry));
      await tester.pump();
      expect(sync.bulkRetries, 1, reason: 'the provider skips the parked file and keeps its budget');
      // One row Try Again, for the spent sibling.
      expect(find.text(tryAgain), findsNWidgets(2));
      expect(find.text(parkedLabel), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a parked file at $tries tries next to a waiting recording: only the sibling is ready', (tester) async {
      final parked = _phone(0, 'audio_parked.bin', tries: tries);
      final waiting = _phone(30, 'audio_waiting.bin', tries: 0);
      final sync = _Sync([parked, waiting]);
      await _pump(tester, sync, answers: {'audio_parked.bin': _conflict});
      expect(find.text(parkedLabel), findsOneWidget);
      expect(find.byKey(_headerRetry), findsNothing);
      expect(find.text('1m ready to sync'), findsOneWidget, reason: 'only the healthy minute is ready');
      await tester.tap(find.text('Sync'));
      await tester.pump();
      expect(sync.manualSyncs, 1);
      expect(tester.takeException(), isNull);
    });

    testWidgets('Auto-Sync off, parked at $tries tries plus a waiting recording: Sync sends the healthy one',
        (tester) async {
      final parked = _phone(0, 'audio_parked.bin', tries: tries);
      final waiting = _phone(30, 'audio_waiting.bin', tries: 0);
      final sync = _Sync([parked, waiting]);
      await _pump(tester, sync, autoSync: false, answers: {'audio_parked.bin': _conflict});
      expect(find.text('1m ready to sync'), findsOneWidget);
      expect(find.byKey(const Key('offline_sync_auto_upload_off')), findsOneWidget);
      expect(find.text(parkedLabel), findsOneWidget);
      expect(find.byKey(_headerRetry), findsNothing);
      await tester.tap(find.text('Sync'));
      await tester.pump();
      expect(sync.manualSyncs, 1);
      expect(tester.takeException(), isNull);
    });

    testWidgets('Auto-Sync off, sole parked file at $tries tries: no Sync and no Sync promise', (tester) async {
      final parked = _phone(0, 'audio_parked.bin', tries: tries);
      await _pump(tester, _Sync([parked]), autoSync: false, answers: {'audio_parked.bin': _conflict});
      expect(find.text('Needs attention · 1 recording'), findsOneWidget);
      _expectNoClaim();
      expect(find.byKey(const Key('offline_sync_auto_upload_off')), findsNothing);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('custom transcription: Sync for the healthy recording still asks first', (tester) async {
    final parked = _phone(0, 'audio_parked.bin', tries: 1);
    final waiting = _phone(30, 'audio_waiting.bin', tries: 0);
    final sync = _Sync([parked, waiting]);
    await _pump(tester, sync,
        autoSync: false,
        prefs: {'customSttConfig': '{"provider":"deepgramLive"}'},
        answers: {'audio_parked.bin': _conflict});
    await tester.tap(find.text('Sync'));
    await tester.pumpAndSettle();
    expect(find.text('Sync uses Omi transcription'), findsOneWidget);
    expect(sync.manualSyncs, 0);
    await tester.tap(find.text('Sync').last);
    await tester.pumpAndSettle();
    expect(sync.manualSyncs, 1);
    expect(tester.takeException(), isNull);
  });

  testWidgets('the gate loading the owner in line during the first frame still updates the page', (tester) async {
    final parked = _phone(0, 'audio_parked.bin', tries: 1);
    var gateRead = false;
    await _pump(tester, _Sync([parked]),
        answers: {'audio_parked.bin': _conflict},
        afterFirstFrame: () => gateRead = SyncUploadGate.instance.hasActiveRecordingWaits);
    await tester.pumpAndSettle();
    expect(gateRead, isTrue, reason: 'the gate read the park in line after the first frame');
    expect(find.text('Needs attention · 1 recording'), findsOneWidget);
    _expectNoClaim();
    expect(find.text(tryAgain), findsNothing);
    expect(find.text(parkedLabel), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('a temporary wait is not a park: the row and card keep their own state', (tester) async {
    final waiting = _phone(0, 'audio_wait.bin', tries: 1);
    await _pump(tester, _Sync([waiting]), answers: {
      'audio_wait.bin': (503, {'code': 'record_capture_pending', 'retry_after_seconds': 30})
    });
    expect(SyncUploadGate.instance.isFileParked(waiting.filePath), isFalse);
    expect(find.text(parkedLabel), findsNothing);
    expect(find.textContaining('ready to sync'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('the first 409 on screen: no "tap Retry" and no Retry for the parked file', (tester) async {
    final parked = _phone(0, 'audio_parked.bin', tries: 0);
    final sync = _Sync([parked])..state = const SyncState().toError(message: 'sync_pending_upload', failedWal: parked);
    await _pump(tester, sync, answers: {'audio_parked.bin': _conflict});
    expect(find.text('Failed — tap Retry'), findsNothing);
    expect(find.text('Couldn\'t upload'), findsOneWidget);
    expect(find.text(tryAgain), findsNothing);
    _expectNoClaim();
    expect(tester.takeException(), isNull);
  });

  testWidgets('a parked failure next to a waiting recording keeps the error card Retry', (tester) async {
    final parked = _phone(0, 'audio_parked.bin', tries: 0);
    final waiting = _phone(30, 'audio_waiting.bin', tries: 0);
    final sync = _Sync([parked, waiting])
      ..state = const SyncState().toError(message: 'sync_pending_upload', failedWal: parked);
    await _pump(tester, sync, answers: {'audio_parked.bin': _conflict});
    expect(find.text('Couldn\'t upload'), findsOneWidget);
    await tester.tap(find.text(tryAgain).first);
    await tester.pump();
    expect(sync.errorRetries, 1);
    expect(tester.takeException(), isNull);
  });

  testWidgets('negative control: an ordinary failure keeps "tap Retry" and Retry', (tester) async {
    final wal = _phone(0, 'audio_plain.bin', tries: 1);
    final sync = _Sync([wal])..state = const SyncState().toError(message: 'sync_pending_upload', failedWal: wal);
    await _pump(tester, sync);
    expect(find.text('Failed — tap Retry'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('before the parks are read, no row or card offers Try Again or Sync', (tester) async {
    final parked = _phone(0, 'audio_parked.bin', tries: 1);
    final healthy = _phone(30, 'audio_healthy.bin', tries: 1);
    await _pump(tester, _Sync([parked, healthy]), answers: {'audio_parked.bin': _conflict}, firstFrameOnly: true);
    expect(find.text(tryAgain), findsNothing);
    expect(find.text('Sync'), findsNothing);
    await tester.pump();
    expect(find.text(parkedLabel), findsOneWidget);
    expect(find.text(tryAgain), findsOneWidget, reason: 'the healthy row gets its Try Again once resolved');
    expect(find.text('Sync'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  for (final autoSync in [true, false]) {
    testWidgets('a spent parked file joined to a waiting one (Auto-Sync ${autoSync ? 'on' : 'off'}): Sync sends it',
        (tester) async {
      final parked = _phone(0, 'audio_parked.bin', tries: walMaxAutoRetries);
      final joined = _phone(1, 'audio_joined.bin', tries: 0);
      final sync = _Sync([parked, joined]);
      await _pump(tester, sync, autoSync: autoSync, answers: {'audio_parked.bin': _conflict});
      expect(find.text('1m ready to sync'), findsOneWidget);
      expect(find.byKey(_headerRetry), findsNothing);
      expect(find.byKey(const Key('offline_sync_auto_upload_off')), autoSync ? findsNothing : findsOneWidget);
      await tester.tap(find.text('Sync'));
      await tester.pump();
      expect(sync.manualSyncs, 1);
      expect(tester.takeException(), isNull);
    });

    for (final tries in [0, 1, walMaxAutoRetries]) {
      testWidgets(
          'parked at $tries tries, Auto-Sync ${autoSync ? 'on' : 'off'}: after the card Try Again, Sync sends the rest',
          (tester) async {
        final parked = _phone(0, 'audio_parked.bin', tries: tries);
        final spent = _phone(30, 'audio_spent.bin', tries: walMaxAutoRetries);
        final sync = _Sync([parked, spent]);
        await _pump(tester, sync, autoSync: autoSync, answers: {'audio_parked.bin': _conflict});
        await tester.tap(find.byKey(_headerRetry));
        await tester.pump();
        expect(sync.bulkRetries, 1);
        // As the provider leaves it: the spent file has a fresh budget, the parked one keeps its own.
        spent.retryCount = 0;
        sync.changed();
        await tester.pump();
        expect(find.text('1m ready to sync'), findsOneWidget);
        expect(find.text(parkedLabel), findsOneWidget);
        await tester.tap(find.text('Sync'));
        await tester.pump();
        expect(sync.manualSyncs, 1);
        expect(tester.takeException(), isNull);
      });
    }
  }
}
