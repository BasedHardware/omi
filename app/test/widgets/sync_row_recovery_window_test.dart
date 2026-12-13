import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/recording_display_date.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// A recording the server will never accept must say so on its row, and must
/// not offer a Retry that can never succeed: too old for the automatic-recovery
/// window (#10975), or audio the transcription job cannot read. Both offer
/// deletion instead, because otherwise the "needs attention" banner is permanent
/// and the only way out is an unlabelled swipe.

class _Listener implements IWalSyncListener {
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}

  @override
  void onWalUpdated() {}
}

class _LocalSyncs {
  _LocalSyncs(this.phone);

  final LocalWalSyncImpl phone;

  Future<List<Wal>> getAllWals() => phone.getAllWals();

  final deleted = <Wal>[];
  Future<void> deleteWal(Wal wal) async {
    deleted.add(wal);
    phone.testWals = (await phone.getAllWals()).where((w) => !identical(w, wal)).toList();
  }
}

class _WalService implements IWalService {
  _WalService(this.syncs);

  final _LocalSyncs syncs;

  @override
  dynamic getSyncs() => syncs;

  @override
  void start() {}

  @override
  Future<void> stop() async {}

  @override
  void subscribe(IWalServiceListener subscription, Object context) {}

  @override
  void unsubscribe(Object context) {}

  @override
  noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

SyncUploadGate _offlineGate() => SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      uploader: (
        files, {
        onUploadProgress,
        conversationId,
        captureEvidence,
        recordingSessionId,
        audioStartSeconds,
        audioEndSeconds,
        claimLiveCapture = false,
        geolocation,
      }) async {
        throw StateError('unexpected upload in a widget test');
      },
      fairUseStatusLoader: () async => {'stage': 'none'},
    );

Widget _app(Widget child, SyncProvider provider) {
  return MaterialApp(
    localizationsDelegates: const [
      AppLocalizations.delegate,
      GlobalMaterialLocalizations.delegate,
      GlobalWidgetsLocalizations.delegate,
      GlobalCupertinoLocalizations.delegate,
    ],
    supportedLocales: AppLocalizations.supportedLocales,
    home: ChangeNotifierProvider<SyncProvider>.value(
      value: provider,
      child: Scaffold(backgroundColor: Colors.black, body: child),
    ),
  );
}

void main() {
  late Directory tempDir;
  late LocalWalSyncImpl localSync;
  SyncProvider? provider;

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();

    tempDir = await Directory.systemTemp.createTemp(
      'sync_row_recovery_window_',
    );
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async {
        if (call.method == 'getApplicationDocumentsDirectory') return tempDir.path;
        return null;
      },
    );
    await WalFileManager.init();
    localSync = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate());
  });

  tearDown(() async {
    provider?.dispose();
    provider = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    SyncRateLimiter.instance.clear();
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  Future<SyncProvider> pumpRow(WidgetTester tester, Wal wal) async {
    localSync.testWals = [wal];
    final syncProvider = SyncProvider(
      walService: _WalService(_LocalSyncs(localSync)),
      uploadGate: _offlineGate(),
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;
    await tester.pumpWidget(
      _app(
        WalListItem(
          wal: wal,
          recordingStart: recordingDisplayDate(wal.timerStart),
        ),
        syncProvider,
      ),
    );
    await tester.pump();
    return syncProvider;
  }

  Wal makeWal(WalStatus status) => Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: status,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: 'too_old_audio.bin',
      );

  for (final racing in [false, true]) {
    testWidgets(
      'group swipe confirms the whole selection and preserves newly syncing audio (race: $racing)',
      (tester) async {
        final a = makeWal(WalStatus.miss)..timerStart = 1790730000;
        final b = makeWal(WalStatus.miss)
          ..timerStart = 1790730060
          ..filePath = 'second.bin';
        final other = makeWal(WalStatus.miss)
          ..timerStart = 1790720000
          ..filePath = 'unrelated.bin';
        localSync.testWals = [a, b, other];
        final syncs = _LocalSyncs(localSync);
        final sync = provider = SyncProvider(
          walService: _WalService(syncs),
          uploadGate: _offlineGate(),
          startBackgroundSync: false,
        );
        await sync.initialized;
        await tester.pumpWidget(
          _app(
            CustomScrollView(
              slivers: [
                AnimatedBuilder(
                  animation: sync,
                  builder: (_, __) => OptimizedWalsListWidget(
                    wals: sync.derivedWals.legacyPending,
                  ),
                ),
              ],
            ),
            sync,
          ),
        );
        await tester.pumpAndSettle();
        expect(find.byType(Dismissible), findsNWidgets(2));
        await tester.drag(
          find.byType(Dismissible).first,
          const Offset(-700, 0),
        );
        await tester.pumpAndSettle();
        expect(
          find.textContaining('This deletes all 2 audio files'),
          findsOneWidget,
        );
        if (racing) a.isSyncing = true;
        await tester.tap(find.text('Delete').last);
        // The racing member keeps spinning after the dialog closes.
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));
        expect(syncs.deleted, racing ? [b] : [b, a]);
        expect(sync.allWals, racing ? [a, other] : [other]);
        expect(tester.takeException(), isNull);
      },
    );
  }

  testWidgets(
    'legacy inventory groups untrusted dates without losing duration or source',
    (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1;
      tester.view.viewInsets = const FakeViewPadding(bottom: 200);
      addTearDown(tester.view.reset);
      Wal recording(DateTime date, int seconds, WalStorage storage) => Wal(
            timerStart: date.millisecondsSinceEpoch ~/ 1000,
            codec: BleAudioCodec.opus,
            seconds: seconds,
            status: WalStatus.miss,
            storage: storage,
            device: 'pendant',
          );
      final now = DateTime.now();
      final valid = recording(
        DateTime(now.year, now.month, now.day, 5, 37),
        60,
        WalStorage.disk,
      );
      final future = recording(
        DateTime(2050, 1, 15, 11, 59),
        180,
        WalStorage.sdcard,
      );
      final unknown = recording(
        DateTime(1985, 2, 13, 9, 41),
        120,
        WalStorage.disk,
      );
      final wals = [future, valid, unknown];
      final sync = _FailedWalSync(wals, const SyncState());
      addTearDown(sync.dispose);
      await tester.pumpWidget(
        _app(
          CustomScrollView(slivers: [OptimizedWalsListWidget(wals: wals)]),
          sync,
        ),
      );
      await tester.pump();

      expect(find.textContaining('Today'), findsOneWidget);
      expect(find.text('No date'), findsOneWidget);
      expect(find.text('3m · SD Card'), findsOneWidget);
      expect(find.text('2m'), findsOneWidget);
      expect(
        find.textContaining(RegExp(r'2050|1985|11:59|9:41')),
        findsNothing,
      );
      expect(
        tester.getTopLeft(find.textContaining('Today')).dy,
        lessThan(tester.getTopLeft(find.text('No date')).dy),
      );
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'a server-held upload reads Transcription unavailable, not Processed or Transcribing',
    (tester) async {
      await pumpRow(
        tester,
        makeWal(WalStatus.uploaded)
          ..jobId = 'job-held'
          ..serverHeld = true,
      );
      expect(find.text('Transcription unavailable'), findsOneWidget);
      expect(find.text('Processed'), findsNothing);
      expect(find.text('Transcribing'), findsNothing);
    },
  );

  testWidgets(
    'a processed recording without a conversation does not claim one was created',
    (tester) async {
      await pumpRow(tester, makeWal(WalStatus.synced));
      expect(find.text('Processed'), findsOneWidget);
      expect(find.text('Conversation created'), findsNothing);
    },
  );

  testWidgets(
    'a backup copy the server keeps answering with the record wait reads On this phone',
    (tester) async {
      await pumpRow(
        tester,
        makeWal(WalStatus.miss)..noteRecordWait(nowSeconds: 1700000100, longestServerHint: false),
      );
      expect(find.text('On this phone'), findsOneWidget);
      expect(find.text('Waiting to sync'), findsNothing);

      await pumpRow(tester, makeWal(WalStatus.miss));
      expect(find.text('Waiting to sync'), findsOneWidget);
      expect(find.text('On this phone'), findsNothing);
    },
  );

  testWidgets('the row explains the rejection and offers no Retry', (
    tester,
  ) async {
    await pumpRow(tester, makeWal(WalStatus.outsideRecoveryWindow));

    expect(find.text("Too old to sync — Omi can't accept it"), findsOneWidget);
    expect(find.text('Try Again'), findsNothing);
    expect(find.text('Waiting to sync'), findsNothing);
  });

  testWidgets('a still-retryable recording keeps its Retry affordance', (
    tester,
  ) async {
    await pumpRow(
      tester,
      makeWal(WalStatus.miss)..retryCount = walMaxAutoRetries,
    );

    expect(find.text('Failed — tap Retry'), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
    expect(
      find.text('Delete'),
      findsNothing,
      reason: 'a deliberate retry can still succeed here',
    );
  });

  testWidgets('unreadable audio explains itself and offers Delete, not Retry', (
    tester,
  ) async {
    await pumpRow(tester, makeWal(WalStatus.unsupportedAudio));

    expect(
      find.text("Audio couldn't be read — can't be synced"),
      findsOneWidget,
    );
    expect(find.text('Try Again'), findsNothing);
    expect(find.text('Failed — tap Retry'), findsNothing);
    expect(find.text('Delete'), findsOneWidget);
  });

  testWidgets(
    'row Delete reports a WAL that remains after a successful return',
    (tester) async {
      final wal = makeWal(WalStatus.unsupportedAudio);
      final retaining = _RetainingDeleteSync(wal);
      provider = retaining;
      await tester.pumpWidget(
        _app(
          WalListItem(
            wal: wal,
            recordingStart: DateTime.fromMillisecondsSinceEpoch(wal.timerStart * 1000),
            fileOffset: 0,
          ),
          retaining,
        ),
      );
      await tester.pump();

      await tester.tap(find.text('Delete'));
      await tester.pump(const Duration(milliseconds: 500));
      await tester.tap(find.text('Delete').last);
      await tester.pump(const Duration(milliseconds: 500));

      final l10n = AppLocalizations.of(
        tester.element(find.byType(Scaffold).first),
      );
      expect(retaining.deleteCalls, 1);
      expect(find.text(l10n.failedToDeleteSomeItems), findsOneWidget);
    },
  );

  testWidgets(
    'TooOldRecordingHelp reports a WAL that remains after a successful return',
    (tester) async {
      final wal = makeWal(WalStatus.outsideRecoveryWindow);
      final retaining = _RetainingDeleteSync(wal);
      provider = retaining;
      await tester.pumpWidget(
        _app(
          WalListItem(
            wal: wal,
            recordingStart: DateTime.fromMillisecondsSinceEpoch(wal.timerStart * 1000),
            fileOffset: 0,
          ),
          retaining,
        ),
      );
      await tester.pump();

      await tester.tap(find.byKey(const Key('too_old_delete')));
      await tester.pump(const Duration(milliseconds: 500));
      await tester.tap(find.text('Delete').last);
      await tester.pump(const Duration(milliseconds: 500));

      final l10n = AppLocalizations.of(
        tester.element(find.byType(Scaffold).first),
      );
      expect(retaining.deleteCalls, 1);
      expect(find.text(l10n.failedToDeleteSomeItems), findsOneWidget);
    },
  );

  testWidgets('every unsyncable state offers the same way out', (tester) async {
    for (final status in [
      WalStatus.corrupted,
      WalStatus.outsideRecoveryWindow,
      WalStatus.unsupportedAudio,
    ]) {
      await pumpRow(tester, makeWal(status));
      expect(
        find.text('Delete'),
        findsOneWidget,
        reason: '$status has no other resolution',
      );
      expect(
        find.text('Try Again'),
        findsNothing,
        reason: '$status cannot be retried into success',
      );
    }
  });

  testWidgets(
    'a too-large refusal names itself and offers no guaranteed-fail Retry',
    (tester) async {
      await pumpRow(
        tester,
        makeWal(WalStatus.uploadRejected)..uploadRejectionReason = WalUploadRejection.tooLarge,
      );

      expect(find.text('Too large'), findsOneWidget);
      expect(
        find.text('Try Again'),
        findsNothing,
        reason: 'the same bytes are the same size',
      );
      expect(
        find.text('Delete'),
        findsNothing,
        reason: 'a refusal is removed by swiping the row, after confirmation',
      );
    },
  );

  testWidgets('an invalid-date refusal offers no manual Retry', (tester) async {
    await pumpRow(
      tester,
      makeWal(WalStatus.uploadRejected)..uploadRejectionReason = WalUploadRejection.invalidCaptureTime,
    );

    expect(find.text('Invalid recording date'), findsOneWidget);
    expect(
      find.text('Try Again'),
      findsNothing,
      reason: 'Omi owns automatic refusal recovery',
    );
    expect(
      find.text('Delete'),
      findsNothing,
      reason: 'a refusal is removed by swiping the row, after confirmation',
    );
  });

  testWidgets(
    'a too-large refusal stays without Retry even while the failed-sync banner points at its row',
    (tester) async {
      // The row's own upload hit the 413: the row carries the bounded token and
      // is also the provider's failedWal. The banner state must not put a
      // guaranteed-fail Retry back on the row.
      final wal = makeWal(WalStatus.uploadRejected)..uploadRejectionReason = WalUploadRejection.tooLarge;
      final failed = _FailedWalSync([
        wal,
      ], SyncState(status: SyncStatus.error, failedWal: wal));
      await tester.pumpWidget(
        _app(
          WalListItem(
            wal: wal,
            recordingStart: recordingDisplayDate(wal.timerStart),
          ),
          failed,
        ),
      );
      await tester.pump();

      expect(
        failed.syncState.hasError,
        isTrue,
        reason: 'fixture: this row is the reported failed sync',
      );
      expect(failed.failedWal?.id, wal.id);
      expect(
        find.text('Too large'),
        findsOneWidget,
        reason: 'the refusal label outranks the generic Failed banner',
      );
      expect(
        find.text('Try Again'),
        findsNothing,
        reason: 'the same bytes are the same size',
      );
      expect(
        find.text('Delete'),
        findsNothing,
        reason: 'a refusal is removed by swiping the row, after confirmation',
      );
    },
  );
}

/// The row renders against the provider's error state alone; this fake stands
/// in for a SyncProvider whose last single-wal sync failed on this row.
class _FailedWalSync extends ChangeNotifier implements SyncProvider {
  _FailedWalSync(this.wals, this._state);

  final List<Wal> wals;
  final SyncState _state;

  @override
  SyncState get syncState => _state;

  @override
  Wal? get failedWal => _state.failedWal;

  @override
  List<Wal> get allWals => wals;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _RetainingDeleteSync extends ChangeNotifier implements SyncProvider {
  _RetainingDeleteSync(this.wal);

  final Wal wal;
  int deleteCalls = 0;

  @override
  bool get supportsGroupedRecordingDelete => false;

  @override
  List<Wal> get allWals => [wal];

  @override
  SyncState get syncState => const SyncState();

  @override
  Wal? get failedWal => null;

  @override
  Future<SyncJobCancelResult?> deleteWal(
    Wal wal, {
    String? firmwareVersion,
    bool refreshDevice = true,
  }) async {
    deleteCalls++;
    return null;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
