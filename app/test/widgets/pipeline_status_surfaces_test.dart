import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/activity/needs_attention_section.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';

/// The one pipeline status on the surfaces that name it: "Catching up" only for pendant transfer,
/// and upload failures named as failures (ruling David 2026-11-29).
class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals, {this.state = const SyncState(), this.failing = false});

  final List<Wal> wals;
  final SyncState state;
  final bool failing;

  @override
  bool get uploadsFailing => failing;
  @override
  SyncState get syncState => state;
  @override
  bool get isSyncing => state.isSyncing;
  @override
  bool get isRateLimited => false;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => [...wals]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

final _now = DateTime(2026, 11, 29, 9);

Wal _phone(int minutesAgo, int minutes) => Wal(
      timerStart: _now.subtract(Duration(minutes: minutesAgo)).millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: minutes * 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'pendant',
    );

Wal _onPendant(int minutesAgo, int minutes) => _phone(minutesAgo, minutes)..storage = WalStorage.sdcard;

Widget _app(Widget home, SyncProvider sync) => MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<ConversationProvider>.value(
          value: ConversationProvider(
            conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
            isSignedIn: () => true,
          ),
        ),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: home,
      ),
    );

PendingWorkStore _emptyStore() => PendingWorkStore(
      loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
      loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
    );

CaptureWedgeMonitor _monitor() => CaptureWedgeMonitor(
      featureGate: () async => true,
      track: (_, __) {},
      bleRetry: (_) async {},
      transferRetry: () async {},
      appBuild: () => '1',
      platform: () => 'ios',
    );

void main() {
  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('On the Way', () {
    testWidgets('says audio is moving from the Omi while it transfers', (tester) async {
      final sync = _Sync(
        [_onPendant(120, 70)],
        state: const SyncState(status: SyncStatus.syncing, phase: SyncPhase.downloadingFromDevice),
      );
      await tester.pumpWidget(_app(OnTheWayPage(multiFileSync: true, clock: () => _now), sync));
      await tester.pump();
      expect(find.text('Moving audio from your Omi to this phone. Conversations fill in as it lands.'), findsOneWidget);
      expect(find.text('Uploads by itself. Conversations fill in as it lands.'), findsNothing);
    });

    testWidgets('names failing uploads as an error, with how many recordings are safe', (tester) async {
      final sync = _Sync([_phone(300, 40), _phone(200, 43)], failing: true);
      await tester.pumpWidget(_app(OnTheWayPage(multiFileSync: true, clock: () => _now), sync));
      await tester.pump();
      final row = find.byKey(const Key('on_the_way_not_uploading'));
      expect(row, findsOneWidget);
      expect(find.descendant(of: row, matching: find.text("Uploads aren't going through")), findsOneWidget);
      expect(
        find.descendant(
            of: row, matching: find.text('2 recordings are safe on this phone. Omi keeps trying on its own.')),
        findsOneWidget,
      );
      expect(find.textContaining('Catching up'), findsNothing);
    });

    testWidgets('a transfer and failing uploads both show', (tester) async {
      final sync = _Sync(
        [_onPendant(120, 70), _phone(300, 40)],
        state: const SyncState(status: SyncStatus.syncing, phase: SyncPhase.downloadingFromDevice),
        failing: true,
      );
      await tester.pumpWidget(_app(OnTheWayPage(multiFileSync: true, clock: () => _now), sync));
      await tester.pump();
      expect(find.textContaining('Moving audio from your Omi'), findsOneWidget);
      expect(find.byKey(const Key('on_the_way_not_uploading')), findsOneWidget);
    });

    testWidgets('healthy uploads show no error row', (tester) async {
      final sync = _Sync([_phone(30, 10)]);
      await tester.pumpWidget(_app(OnTheWayPage(multiFileSync: true, clock: () => _now), sync));
      await tester.pump();
      expect(find.byKey(const Key('on_the_way_not_uploading')), findsNothing);
    });
  });

  group('Activity', () {
    testWidgets('a held part of an uploaded recording stays visible until transcription completes', (tester) async {
      final monitor = _monitor();
      final store = _emptyStore();
      addTearDown(monitor.dispose);
      addTearDown(store.dispose);
      final held = _phone(9, 1)
        ..status = WalStatus.uploaded
        ..serverHeld = true;
      final sync = _Sync([held, _phone(10, 1)..status = WalStatus.synced]);
      await tester.pumpWidget(_app(Scaffold(body: NeedsAttentionSection(store: store, captureMonitor: monitor)), sync));
      final row = find.byKey(const Key('activity_attention_recordings'));
      expect(find.descendant(of: row, matching: find.text('Transcription unavailable')), findsOneWidget);
      expect(find.text('Retry'), findsNothing);
      expect(held.status, WalStatus.uploaded);

      held.status = WalStatus.synced;
      sync.notifyListeners();
      await tester.pump();
      expect(row, findsNothing);
    });

    testWidgets('failing uploads earn one Needs attention row before any two-hour stall', (tester) async {
      final monitor = _monitor();
      addTearDown(monitor.dispose);
      final sync = _Sync([for (var i = 0; i < 56; i++) _phone(90 + i, 1)], failing: true);
      await tester.pumpWidget(_app(
        Scaffold(
          body: SingleChildScrollView(
            child: NeedsAttentionSection(store: _emptyStore(), captureMonitor: monitor, syncProvider: sync),
          ),
        ),
        sync,
      ));
      await tester.pump();
      final row = find.byKey(const Key('activity_attention_upload_stalled'));
      expect(row, findsOneWidget);
      expect(find.descendant(of: row, matching: find.text("Uploads aren't going through")), findsOneWidget);
      expect(
        find.descendant(
            of: row, matching: find.text('56 recordings are safe on this phone. Omi keeps trying on its own.')),
        findsOneWidget,
      );
    });

    testWidgets('healthy uploads add no row', (tester) async {
      final monitor = _monitor();
      addTearDown(monitor.dispose);
      final sync = _Sync([_phone(90, 1)]);
      expect(NeedsAttentionSection.hasContent(_emptyStore(), sync, monitor), isFalse);
    });
  });
}
