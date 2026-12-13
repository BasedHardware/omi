import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversation_detail/summary_tab_presence.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_tabs.dart';
import 'package:omi/pages/conversation_detail/widgets/summary_tab.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/platform/platform_manager.dart';

// Experimental design: the conversation page offers its Summary tab only once a read of the
// conversation carried summary text, while the server still reports it as going or being written.
// The app applies no threshold of its own (it used to fill the tab with the last transcript lines).

final _started = DateTime.utc(2026, 11, 28, 18, 29);

class _Syncs {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Wal implements IWalService {
  @override
  dynamic getSyncs() => _Syncs();

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _NoopBle implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}

  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

ServerConversation _row({
  String status = 'in_progress',
  String tile = 'live',
  String overview = '',
  Map<String, dynamic>? recap,
}) =>
    ServerConversation.fromJson({
      'id': 'open',
      'created_at': _started.toIso8601String(),
      'started_at': _started.toIso8601String(),
      'finished_at': _started.add(const Duration(seconds: 4)).toIso8601String(),
      'source': 'omi',
      'status': status,
      'structured': {'title': '', 'overview': overview, 'emoji': '💬'},
      'transcript_segments': [
        {'id': 's1', 'text': 'Server words.', 'start': 0.0, 'end': 4.0, 'is_user': true},
      ],
      'kind': 'conversation',
      'tile_state': tile,
      'v3_recording_ids': ['uploaded-1'],
      if (recap != null) 'live_summary': recap,
    });

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({'has_first_conversation': true, 'uid': 'owner-1'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  tearDown(() => ExperimentalDesign.debugOverride = null);

  group('the rule', () {
    test('a conversation still going or being written has no tab until summary text was fetched', () {
      expect(SummaryTabPresence.hidden(_row()), isTrue);
      expect(SummaryTabPresence.hidden(_row(status: 'processing', tile: 'writing')), isTrue);
      expect(SummaryTabPresence.hidden(_row(overview: 'They planned the week.')), isFalse);
      expect(
          SummaryTabPresence.hidden(_row(recap: {
            'structured': {'title': '', 'overview': 'So far: the week.', 'emoji': '💬'},
            'summary_covers_through': _started.add(const Duration(minutes: 3)).toIso8601String(),
          })),
          isFalse);
      // A stored recap with no text is not a summary.
      expect(
          SummaryTabPresence.hidden(_row(recap: {
            'structured': {'title': '', 'overview': '  ', 'emoji': '💬'},
            'summary_covers_through': _started.add(const Duration(minutes: 3)).toIso8601String(),
          })),
          isTrue);
    });

    test('any other conversation keeps the tab, where a missing summary is generated or retried', () {
      expect(SummaryTabPresence.hidden(_row(status: 'completed', tile: 'done')), isFalse);
      expect(SummaryTabPresence.hidden(_row(status: 'failed', tile: 'done')), isFalse);
    });
  });

  group('the conversation page', () {
    late ServerConversation served;
    late ConversationDetailProvider detail;

    Future<void> open(WidgetTester tester, ServerConversation row) async {
      tester.view.physicalSize = const Size(800, 1600);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      served = row;
      final capture = CaptureProvider(
        walService: _Wal(),
        connectivity: CaptureConnectivityBoundary(
            initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
        bleListeners: _NoopBle(),
        inProgressConversationLoader: () async {},
        localSegmentStore: LocalSegmentStore.disabled(),
      );
      final v3 = ConversationsV3Provider(
          uid: () => 'owner-1',
          cached: 'owner-1:1',
          fetchLive: () async =>
              ApiSuccess(ConversationsLiveRead(v3: true, conversation: served.v3?.tileState == null ? null : served)));
      await v3.refresh();
      final conversations = ConversationProvider(isSignedIn: () => false)..conversations = [row];
      detail = ConversationDetailProvider(fetchConversation: (_) async => served);
      final apps = AppProvider();
      final home = HomeProvider();
      detail.setProviders(apps, conversations);
      addTearDown(() {
        detail.dispose();
        conversations.dispose();
        apps.dispose();
        capture.dispose();
        v3.dispose();
        home.dispose();
      });
      await tester.pumpWidget(MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: MultiProvider(
          providers: [
            ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
            ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
            ChangeNotifierProvider<AppProvider>.value(value: apps),
            ChangeNotifierProvider<CaptureProvider>.value(value: capture),
            ChangeNotifierProvider<ConversationsV3Provider>.value(value: v3),
            ChangeNotifierProvider<HomeProvider>.value(value: home),
            ChangeNotifierProvider(create: (_) => FolderProvider(foldersFetcher: () async => [])),
            ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
            ChangeNotifierProvider(create: (_) => PeopleProvider()),
            ChangeNotifierProvider(
              create: (_) => IntegrationProvider(
                fetchStatus: (_) async => null,
                saveStatus: (_, __) async => false,
                deleteStatus: (_) async => false,
                persistPref: (_, __) async {},
              ),
            ),
          ],
          child: ConversationDetailPage(conversation: row),
        ),
      ));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
    }

    final tabs = find.byType(ConversationDetailTabs);

    testWidgets('a live conversation with no summary shows its transcript and no tab row', (tester) async {
      ExperimentalDesign.debugOverride = true;
      await open(tester, _row());
      expect(tabs, findsNothing);
      expect(find.textContaining('Server words', findRichText: true), findsWidgets);
      expect(find.byKey(const Key('live_summary_recent_transcript')), findsNothing);

      // A sideways swipe does not reach the tab the page does not offer.
      await tester.drag(find.byType(TabBarView), const Offset(600, 0));
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.byType(SummaryTab), findsNothing);

      // The summary arrives with a later read: the row comes in, and the page stays on the transcript
      // the person opened it on.
      served = _row(status: 'completed', tile: 'done', overview: 'They planned the week.');
      await detail.refreshConversation();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(tabs, findsOneWidget);
      expect(find.textContaining('Server words', findRichText: true), findsWidgets);
    });

    testWidgets('one opened while its summary is written lands on Summary when it arrives', (tester) async {
      ExperimentalDesign.debugOverride = true;
      await open(tester, _row(status: 'processing', tile: 'writing'));
      expect(tabs, findsNothing);
      expect(find.textContaining('Server words', findRichText: true), findsWidgets);

      served = _row(status: 'completed', tile: 'done', overview: 'They planned the week.');
      await detail.refreshConversation();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 800));
      expect(tabs, findsOneWidget);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.textContaining('They planned the week.', findRichText: true), findsWidgets);
    });

    testWidgets('a live conversation with a stored recap has the tab', (tester) async {
      ExperimentalDesign.debugOverride = true;
      await open(
          tester,
          _row(recap: {
            'structured': {'title': '', 'overview': 'So far: the week.', 'emoji': '💬'},
            'summary_covers_through': _started.add(const Duration(seconds: 4)).toIso8601String(),
          }));
      expect(tabs, findsOneWidget);
    });

    testWidgets('a finished conversation with no summary keeps the tab', (tester) async {
      ExperimentalDesign.debugOverride = true;
      await open(tester, _row(status: 'completed', tile: 'done'));
      expect(tabs, findsOneWidget);
    });

    testWidgets('outside the experimental design the tab row is unchanged', (tester) async {
      ExperimentalDesign.debugOverride = false;
      await open(tester, _row());
      expect(tabs, findsOneWidget);
    });
  });
}
