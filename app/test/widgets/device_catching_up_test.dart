import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/settings/device/device_live_sections.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';

class _Device extends ChangeNotifier implements DeviceProvider {
  @override
  BtDevice? get pairedDevice => null;
  @override
  bool get supportsInteractiveTutorial => false;

  @override
  BtDevice? get connectedDevice => null;
  @override
  bool get isConnected => false;
  @override
  bool get isSyncStalled => false; // The watchdog's stall (#15501) is not under test here.
  @override
  bool get isConnecting => false;
  @override
  int get batteryLevel => 0;

  @override
  int get displayBatteryLevel => batteryLevel;

  @override
  bool get batteryReadingStuck => false;
  @override
  bool get awaitingFirstBatteryReading => false;
  @override
  bool get isCharging => false;
  @override
  bool get havingNewFirmware => false;
  @override
  Future<void> getDeviceInfo({bool forceRefresh = false}) async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  bool get pendantCaptureActionRequired => false;
  @override
  bool get pendantCaptureVerified => true;
  @override
  bool get pendantReconnectInFlight => false;
  @override
  bool get isPaused => false;
  @override
  bool get pausePending => false;
  @override
  bool get havingRecordingDevice => false;
  @override
  BtDevice? get recordingDevice => null;
  @override
  String? get liveCaptureSource => null;
  @override
  List<TranscriptSegment> get segments => const [];
  @override
  DateTime? get liveCaptureStartedAt => null;
  @override
  void addMetricsListener() {}
  @override
  void removeMetricsListener() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync({this.wals = const [], this.state = const SyncState(), this.failing = false, this.pausedFor});
  List<Wal> wals;
  SyncState state;
  bool failing;

  /// A server cooldown in force, as [SyncRateLimiter] reports it.
  RateLimitReason? pausedFor;
  @override
  RateLimitReason? get rateLimitReason => pausedFor;
  @override
  bool get uploadsFailing => failing;
  @override
  int get readyRingSeconds => 0;
  @override
  SyncState get syncState => state;
  @override
  bool get isSyncing => state.isSyncing;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  bool get isRateLimited => pausedFor != null;
  @override
  int get missingWalsInSeconds => wals.fold(0, (v, w) => v + w.seconds);
  void pause(RateLimitReason? reason) {
    pausedFor = reason;
    notifyListeners();
  }

  void update(List<Wal> next, {SyncState? state}) {
    wals = next;
    if (state != null) this.state = state;
    notifyListeners();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

final _start = DateTime(2026, 10, 20, 11);
Wal _wal({int minutes = 180, WalStatus status = WalStatus.miss}) => Wal(
    timerStart: _start.millisecondsSinceEpoch ~/ 1000,
    codec: BleAudioCodec.opus,
    seconds: minutes * 60,
    status: status,
    storage: WalStorage.sdcard,
    device: 'omi');

/// A pendant recording stamped before the device clock was ever set.
final _unsetClockStart = DateTime(1985, 9, 5, 16, 17);
Wal _unsetClockWal({int minutes = 1}) => Wal(
    timerStart: _unsetClockStart.millisecondsSinceEpoch ~/ 1000,
    codec: BleAudioCodec.opus,
    seconds: minutes * 60,
    status: WalStatus.miss,
    storage: WalStorage.sdcard,
    device: 'omi');

const _transferring = SyncState(status: SyncStatus.syncing, phase: SyncPhase.downloadingFromDevice);

Wal _phone({int minutes = 60, String? conversationId}) => _wal(minutes: minutes)
  ..storage = WalStorage.disk
  ..conversationId = conversationId;

void main() {
  Future<PendingWorkStore> pump(WidgetTester tester, _Sync sync,
      {List<PendingWorkItem> pending = const [],
      List<ServerConversation> conversations = const [],
      Brightness brightness = Brightness.dark,
      Map<String, Object> prefs = const {}}) async {
    SharedPreferences.setMockInitialValues(prefs);
    await SharedPreferencesUtil.init();
    final store = PendingWorkStore(
      loadPending: () async => ApiSuccess(PendingWorkSnapshot(enabled: true, items: pending, attentionUnseenCount: 0)),
      loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
    );
    final device = _Device();
    final capture = _Capture();
    final conversationProvider = ConversationProvider(isSignedIn: () => false)..conversations = conversations;
    final home = HomeProvider();
    addTearDown(store.dispose);
    addTearDown(device.dispose);
    addTearDown(capture.dispose);
    addTearDown(conversationProvider.dispose);
    addTearDown(home.dispose);
    addTearDown(sync.dispose);
    tester.view.physicalSize = const Size(390, 1100);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<DeviceProvider>.value(value: device),
          ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ChangeNotifierProvider<SyncProvider>.value(value: sync),
          ChangeNotifierProvider<ConversationProvider>.value(value: conversationProvider),
          ChangeNotifierProvider<HomeProvider>.value(value: home),
        ],
        child: MaterialApp(
            theme: buildOmiTheme(brightness: brightness),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: DeviceSettings(pendingWork: store))));
    await tester.pump();
    return store;
  }

  final tile = find.byKey(const Key('device_stat_catching_up'));
  final onDevice = find.byKey(const Key('device_stat_on_device'));
  final notUploading = find.byKey(const Key('device_stat_not_uploading'));
  String valueOf(WidgetTester tester, Finder finder) =>
      tester.widget<Text>(find.descendant(of: finder, matching: find.byType(Text)).at(1)).data!;
  String tileValue(WidgetTester tester) => valueOf(tester, tile);

  /// Option C: no stage words, date ranges or conversation titles anywhere on the device page.
  void expectQuiet() {
    expect(find.text('Waiting to sync'), findsNothing);
    expect(find.text('Processing'), findsNothing);
    expect(find.text('Transcribing…'), findsNothing);
    expect(find.byKey(const Key('device_catching_up_span')), findsNothing);
    expect(find.byKey(const Key('device_catching_up_targets')), findsNothing);
    expect(find.textContaining('Conversation '), findsNothing);
  }

  testWidgets('audio moving from the pendant is Catching up, and the tile opens On the Way', (tester) async {
    await pump(tester, _Sync(wals: [_wal()], state: _transferring));
    expect(tile, findsOneWidget);
    expect(onDevice, findsNothing);
    expect(tileValue(tester), '3h');
    expect(find.descendant(of: tile, matching: find.text('from your Omi')), findsOneWidget);
    expect(find.byKey(const Key('device_right_now_catching_up')), findsNothing,
        reason: 'Right now keeps only Listening');
    expect(find.byType(LinearProgressIndicator), findsNothing);
    expectQuiet();
    await tester.tap(tile);
    await tester.pumpAndSettle();
    expect(find.byType(OnTheWayPage), findsOneWidget);
    expect(find.text('All recordings are synced'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a backlog waiting on the pendant with nothing moving it is On Device, never Catching up',
      (tester) async {
    await pump(tester, _Sync(wals: [_wal()]));
    expect(find.text('Catching up'), findsNothing);
    expect(valueOf(tester, onDevice), '3h');
    expect(find.descendant(of: onDevice, matching: find.text('to sync')), findsOneWidget);
    await tester.tap(onDevice);
    await tester.pumpAndSettle();
    expect(find.byType(OnTheWayPage), findsOneWidget, reason: 'On the Way stays reachable');
    await tester.pumpWidget(const SizedBox.shrink());
  });

  for (final ids in <List<String>>[
    [],
    ['a', 'b']
  ]) {
    testWidgets('server work is never Catching up, and On the Way still lists it (targets=$ids)', (tester) async {
      final item = PendingWorkItem(
          id: 'sync:j',
          kind: 'sync_job',
          state: 'transcribing',
          conversationIds: ids,
          startedAt: _start,
          durationSeconds: 720);
      final pending = [item];
      final store = await pump(tester, _Sync(), pending: pending, conversations: [
        for (final id in ids)
          ServerConversation(
              id: id,
              createdAt: _start,
              structured: Structured('Conversation $id', ''),
              status: ConversationStatus.completed),
      ]);
      await store.refresh();
      await tester.pump();
      expect(find.text('Catching up'), findsNothing);
      expect(onDevice, findsOneWidget);
      expectQuiet();
      await tester.tap(onDevice);
      await tester.pumpAndSettle();
      expect(find.byType(OnTheWayPage), findsOneWidget);
      expect(find.text('All recordings are synced'), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  testWidgets('a never-set device clock still counts its audio but never names 1985', (tester) async {
    await pump(tester, _Sync(wals: [_unsetClockWal(), _wal(minutes: 180)], state: _transferring));
    expect(tileValue(tester), '3h 1m');
    expect(find.textContaining('1985'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('Catching up ends with the transfer; terminal failures do not masquerade as progress', (tester) async {
    final sync = _Sync(wals: [_wal()], state: _transferring);
    await pump(tester, sync);
    expect(find.text('Catching up'), findsOneWidget);
    sync.update([_wal()], state: const SyncState());
    await tester.pump();
    expect(find.text('Catching up'), findsNothing);
    expect(onDevice, findsOneWidget);
    sync.update([_wal()..retryCount = 99]);
    await tester.pump();
    expect(find.text('Catching up'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('phone audio uploading normally is a quiet caption, never Catching up', (tester) async {
    await pump(tester, _Sync(wals: [_phone(minutes: 83)]));
    expect(find.text('Catching up'), findsNothing);
    final uploading = find.byKey(const Key('device_stat_uploading'));
    expect(find.descendant(of: uploading, matching: find.text('Uploading')), findsOneWidget);
    expect(valueOf(tester, uploading), '1h 23m');
    expect(onDevice, findsNothing, reason: 'nothing is on the pendant: no "On Device 0s"');
    expectQuiet();
    await tester.pumpWidget(const SizedBox.shrink());
  });

  // A third-party transcription provider turns automatic upload off: the tile must not claim an
  // upload the app will not start, and must agree with On the Way, which it opens.
  group('automatic upload off', () {
    const customStt = {'customSttConfig': '{"provider":"deepgramLive"}'};
    final off = find.byKey(const Key('device_stat_auto_upload_off'));

    testWidgets('phone audio waiting for a manual Sync reads Automatic upload off, never Uploading', (tester) async {
      await pump(tester, _Sync(wals: [_phone(minutes: 83)]), prefs: customStt);
      expect(find.descendant(of: off, matching: find.text('Automatic upload off')), findsOneWidget);
      expect(valueOf(tester, off), '1h 23m');
      expect(find.text('Uploading'), findsNothing);
      expect(find.byKey(const Key('device_stat_uploading')), findsNothing);
      await tester.tap(off);
      await tester.pumpAndSettle();
      expect(find.byType(OnTheWayPage), findsOneWidget, reason: 'the tile still opens On the Way');
      expect(find.text('Automatic upload off'), findsOneWidget, reason: 'and that page says the same');
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('the Auto-Sync switch off reads the same', (tester) async {
      await pump(tester, _Sync(wals: [_phone(minutes: 20)]), prefs: const {'autoSyncOfflineRecordings': false});
      expect(valueOf(tester, off), '20m');
      expect(find.text('Uploading'), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('with pendant audio too it never says the phone audio is uploading', (tester) async {
      await pump(tester, _Sync(wals: [_wal(minutes: 180), _phone(minutes: 20)..timerStart += 4 * 3600]),
          prefs: customStt);
      expect(valueOf(tester, off), '20m');
      expect(find.text('20m uploading'), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('while a manual Sync runs the audio is uploading', (tester) async {
      await pump(tester, _Sync(wals: [_phone(minutes: 83)], state: const SyncState(status: SyncStatus.syncing)),
          prefs: customStt);
      expect(off, findsNothing);
      expect(find.byKey(const Key('device_stat_uploading')), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    // A manual Sync tried it once and it failed: nothing retries it while automatic upload is off.
    testWidgets('a recording a Sync already tried reads Automatic upload off, never Uploading', (tester) async {
      for (final prefs in <Map<String, Object>>[
        customStt,
        const {'autoSyncOfflineRecordings': false}
      ]) {
        await pump(tester, _Sync(wals: [_phone(minutes: 20)..retryCount = 1]), prefs: prefs);
        expect(find.descendant(of: off, matching: find.text('Automatic upload off')), findsOneWidget, reason: '$prefs');
        expect(valueOf(tester, off), '20m');
        expect(find.text('Uploading'), findsNothing, reason: '$prefs');
        expect(find.byKey(const Key('device_stat_uploading')), findsNothing, reason: '$prefs');
        await tester.tap(off);
        await tester.pumpAndSettle();
        expect(find.byType(OnTheWayPage), findsOneWidget);
        expect(find.text('Automatic upload off'), findsOneWidget, reason: 'On the Way says the same: $prefs');
        expect(find.text('Waiting to sync'), findsNothing, reason: '$prefs');
        await tester.pumpWidget(const SizedBox.shrink());
      }
    });

    testWidgets('with automatic upload on, a recording due a retry is still uploading', (tester) async {
      await pump(tester, _Sync(wals: [_phone(minutes: 20)..retryCount = 1]));
      expect(off, findsNothing);
      expect(valueOf(tester, find.byKey(const Key('device_stat_uploading'))), '20m');
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('a backup copy of a saved conversation shows no tile for it', (tester) async {
      await pump(tester, _Sync(wals: [_phone(minutes: 20, conversationId: 'conv-1')]), prefs: customStt);
      expect(off, findsNothing);
      expect(find.text('Automatic upload off'), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });

  // A server cooldown is a pause, not an upload: the tile and On the Way say what Offline Sync says.
  group('server pause', () {
    final uploading = find.byKey(const Key('device_stat_uploading'));
    const paused = 'Uploads paused for now';

    void expectReadable(WidgetTester tester, String text) {
      final color = tester.widget<Text>(find.text(text)).style!.color!;
      final surface = OmiPalette.light.surface0;
      final ink = Color.alphaBlend(color, surface);
      expect((surface.computeLuminance() + 0.05) / (ink.computeLuminance() + 0.05), greaterThanOrEqualTo(4.5),
          reason: text);
    }

    testWidgets('phone audio reads paused with its amount, On the Way agrees, and expiry restores Uploading',
        (tester) async {
      final sync = _Sync(wals: [_phone(minutes: 2)], pausedFor: RateLimitReason.backendBusy);
      await pump(tester, sync, brightness: Brightness.light);
      // The amount is recordings, labelled as such; the pause is its own caption, not the amount's label.
      expect(find.descendant(of: uploading, matching: find.text('Recordings')), findsOneWidget);
      expect(find.descendant(of: uploading, matching: find.text(paused)), findsOneWidget);
      expect(valueOf(tester, uploading), '2m');
      expectReadable(tester, 'Recordings');
      expectReadable(tester, paused);
      expect(find.text('Uploading'), findsNothing);
      await tester.tap(uploading);
      await tester.pumpAndSettle();
      expect(find.byType(OnTheWayPage), findsOneWidget);
      expect(find.text(paused), findsOneWidget);
      expectReadable(tester, paused);
      expect(find.textContaining('Uploads by itself'), findsNothing);
      // The cooldown ends: the limiter's expiry notify flips both screens back.
      sync.pause(null);
      await tester.pump();
      expect(find.text('Uploads by itself. Conversations fill in as it lands.'), findsOneWidget);
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(find.descendant(of: uploading, matching: find.text('Uploading')), findsOneWidget);
      expect(valueOf(tester, uploading), '2m');
      expect(find.descendant(of: uploading, matching: find.text('Recordings')), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('with pendant audio too, the phone amount is labelled and reads paused', (tester) async {
      await pump(
          tester,
          _Sync(
              wals: [_wal(minutes: 180), _phone(minutes: 20)..timerStart += 4 * 3600],
              pausedFor: RateLimitReason.backendBusy),
          brightness: Brightness.light);
      expect(valueOf(tester, onDevice), '3h');
      expect(find.descendant(of: onDevice, matching: find.text('Recordings 20m · $paused')), findsOneWidget);
      expect(find.text('20m uploading'), findsNothing);
      expectReadable(tester, 'Recordings 20m · $paused');
      await tester.pumpWidget(const SizedBox.shrink());
    });

    // Recordings kept on this phone do not hide the cloud queue's pause, and never earn the promise.
    testWidgets('a mixed queue shows the pause and the phone-only notice, then no promise once it clears',
        (tester) async {
      final sync = _Sync(wals: [
        _phone(minutes: 2),
        _phone(minutes: 5)
          ..timerStart += 3600
          ..onDeviceOnly = true
      ], pausedFor: RateLimitReason.backendBusy);
      await pump(tester, sync);
      await tester.tap(uploading);
      await tester.pumpAndSettle();
      expect(find.byType(OnTheWayPage), findsOneWidget);
      expect(find.text(paused), findsOneWidget);
      expect(find.textContaining('5m on this phone without confirmed transcription'), findsOneWidget);
      expect(find.textContaining('Uploads by itself'), findsNothing);
      sync.pause(null);
      await tester.pump();
      expect(find.text(paused), findsNothing);
      expect(find.textContaining('Uploads by itself'), findsNothing);
      expect(find.textContaining('5m on this phone without confirmed transcription'), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('phone-only recordings alone stay as they were during a pause', (tester) async {
      await pump(
          tester, _Sync(wals: [_phone(minutes: 5)..onDeviceOnly = true], pausedFor: RateLimitReason.backendBusy));
      expect(find.text(paused), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    for (final pendant in [false, true]) {
      testWidgets('at the largest text on a small screen the paused tile wraps and reads its amount (pendant=$pendant)',
          (tester) async {
        await tester.pumpWidget(MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: MediaQuery(
              data: const MediaQueryData(size: Size(320, 844), textScaler: TextScaler.linear(3.1)),
              child: Scaffold(
                  body: SizedBox(
                      width: 320,
                      child: SingleChildScrollView(
                          child: DeviceStatsRow(
                        batteryLevel: 72,
                        isCharging: false,
                        heardTodaySeconds: 33 * 60,
                        onDeviceSeconds: pendant ? 3 * 3600 : 0,
                        pipeline: const AudioPipelineStatus(state: AudioPipelineState.uploading, phoneSeconds: 20 * 60),
                        uploadsPausedTitle: paused,
                        onOpenCatchUp: () {},
                      )))),
            )));
        expect(tester.takeException(), isNull);
        final target = pendant ? onDevice : uploading;
        expect(find.descendant(of: target, matching: find.textContaining(paused)), findsOneWidget);
        expect(tester.getSize(target).width, lessThanOrEqualTo(320));
        expect(tester.getSize(target).height, greaterThanOrEqualTo(44));
        // Spoken with the long duration and the amount named, never a bare "20m" after the pause.
        final semantics = tester.ensureSemantics();
        expect(tester.getSemantics(target).label,
            pendant ? 'On Device, 3h, to sync, Recordings, 20 mins, $paused' : 'Recordings, 20 mins, $paused');
        semantics.dispose();
      });
    }

    testWidgets('a transfer or failing uploads keep their own tiles', (tester) async {
      await pump(tester, _Sync(wals: [_wal()], state: _transferring, pausedFor: RateLimitReason.backendBusy));
      expect(tile, findsOneWidget);
      expect(find.text(paused), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
      await pump(tester, _Sync(wals: [_phone(minutes: 20)], failing: true, pausedFor: RateLimitReason.backendBusy));
      expect(notUploading, findsOneWidget);
      expect(find.text(paused), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('an edge throttle clears by itself and stays Uploading', (tester) async {
      await pump(tester, _Sync(wals: [_phone(minutes: 2)], pausedFor: RateLimitReason.edgeThrottle));
      expect(find.descendant(of: uploading, matching: find.text('Uploading')), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });

  testWidgets('audio on the pendant and phone uploads share one tile', (tester) async {
    await pump(tester, _Sync(wals: [_wal(minutes: 180), _phone(minutes: 20)..timerStart += 4 * 3600]));
    expect(valueOf(tester, onDevice), '3h');
    expect(find.descendant(of: onDevice, matching: find.text('20m uploading')), findsOneWidget);
    expect(find.text('Catching up'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('uploads failing with a server error read Not uploading, safe on this phone', (tester) async {
    await pump(
        tester, _Sync(wals: [for (var i = 0; i < 4; i++) _phone(minutes: 20)..timerStart += i * 1200], failing: true));
    expect(find.text('Catching up'), findsNothing);
    expect(notUploading, findsOneWidget);
    expect(valueOf(tester, notUploading), '1h 20m');
    expect(find.descendant(of: notUploading, matching: find.text('safe on this phone')), findsOneWidget);
    expect(find.textContaining('waiting'), findsNothing);
    await tester.tap(notUploading);
    await tester.pumpAndSettle();
    expect(find.byType(OnTheWayPage), findsOneWidget);
    expect(find.text("Uploads aren't going through"), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a pendant transfer never hides failing uploads, and the failure never hides the transfer',
      (tester) async {
    await pump(tester,
        _Sync(wals: [_wal(minutes: 60), _phone(minutes: 20)..timerStart += 7200], state: _transferring, failing: true));
    expect(find.descendant(of: notUploading, matching: find.text('safe on this phone')), findsOneWidget);
    expect(find.descendant(of: notUploading, matching: find.text('catching up from your Omi')), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('backup copies of saved conversations never count on the device page', (tester) async {
    await pump(tester, _Sync(wals: [_phone(minutes: 900, conversationId: 'conv-1')]));
    expect(find.text('Catching up'), findsNothing);
    expect(find.descendant(of: find.byType(DeviceStatsRow), matching: find.textContaining('15h')), findsNothing);
    expect(find.textContaining('being checked'), findsNothing);
    expect(find.text('Checking'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('real phone audio counts without its backup copies', (tester) async {
    await pump(
        tester, _Sync(wals: [_phone(minutes: 60), _phone(minutes: 900, conversationId: 'conv-1')..timerStart += 3600]));
    expect(valueOf(tester, find.byKey(const Key('device_stat_uploading'))), '1h');
    expect(find.textContaining('being checked'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a synced phone twin hides its lagging device source', (tester) async {
    final phone = _wal(minutes: 4, status: WalStatus.synced)..storage = WalStorage.disk;
    final deviceTwin = _wal(minutes: 4);
    await pump(tester, _Sync(wals: [phone, deviceTwin], state: _transferring));
    expect(tileValue(tester), '—', reason: 'the twin moved; the transfer has nothing measured left');
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('retry-exhausted audio never counts', (tester) async {
    final failed = _wal(minutes: 180)
      ..retryCount = 99
      ..timerStart += 60;
    final waiting = _wal(minutes: 1);
    final sync = _Sync(wals: [failed, waiting], state: _transferring);
    await pump(tester, sync);
    expect(tileValue(tester), '1m', reason: 'the exhausted recording is not counted as on its way');
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('the tile wraps at 200 percent text scale', (tester) async {
    var opened = 0;
    await tester.pumpWidget(MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: MediaQuery(
          data: const MediaQueryData(size: Size(320, 844), textScaler: TextScaler.linear(2)),
          child: Scaffold(
              body: SizedBox(
                  width: 320,
                  child: SingleChildScrollView(
                      child: DeviceStatsRow(
                    batteryLevel: 72,
                    isCharging: true,
                    heardTodaySeconds: 33 * 60,
                    onDeviceSeconds: 0,
                    pipeline: const AudioPipelineStatus(
                        state: AudioPipelineState.catchingUp, deviceSeconds: 8 * 3600 + 14 * 60),
                    onOpenCatchUp: () => opened++,
                  )))),
        )));
    expect(tester.takeException(), isNull);
    final semantics = tester.ensureSemantics();
    expect(tester.getSemantics(tile).label, 'Catching up, 8h 14m, from your Omi');
    expect(tester.getSemantics(tile).flagsCollection.isButton, isTrue);
    expect(tester.getSize(tile).height, greaterThanOrEqualTo(44));
    semantics.dispose();
    await tester.tap(tile);
    expect(opened, 1);
  });

  testWidgets('a WAL-less server phase keeps On the Way reachable without Catching up', (tester) async {
    await pump(tester, _Sync(state: const SyncState(status: SyncStatus.fetchingConversations)));
    expect(find.text('Catching up'), findsNothing);
    await tester.tap(onDevice);
    await tester.pumpAndSettle();
    expect(find.byType(OnTheWayPage), findsOneWidget);
    expect(find.text('All recordings are synced'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
