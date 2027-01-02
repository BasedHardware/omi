import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/conversations/widgets/home_freshness_line.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';

import '../../../integration_test/visual_audit/scenarios/capture.dart' show AuditCaptureProvider, AuditLive;
import '../../helpers/render_shells.dart';

class _RenderConnectivityProvider extends ChangeNotifier implements ConnectivityProvider {
  _RenderConnectivityProvider({required this.connected});

  final bool connected;

  @override
  bool get isConnected => connected;

  @override
  bool get previousConnection => connected;

  @override
  bool get isInitialized => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FailingConversationApi extends ConversationApi {
  _FailingConversationApi() : super(baseUrl: 'http://127.0.0.1:1/');

  @override
  Future<ApiResult<List<ServerConversation>>> list({
    int limit = 50,
    int offset = 0,
    String? cursor,
    String? homeMode,
    List<ConversationStatus> statuses = const [],
    bool includeDiscarded = true,
    DateTime? startDate,
    DateTime? endDate,
    String? folderId,
    bool? starred,
    bool acceptHomeListTranscriptEvidence = false,
    bool acceptVerifiedPrefix = false,
    bool dayCursor = false,
    Map<String, List<ServerConversation>> heldHomeEpisodes = const {},
    void Function(int storageCount)? onStorageCount,
    void Function(ConversationPageHeaders headers)? onPageHeaders,
  }) async =>
      const ApiFailure(ApiProblem(ApiProblemKind.transport));
}

List<ServerConversation> _yesterdayRows(DateTime yesterday) => [
      ServerConversation(
        id: 'render-1',
        createdAt: yesterday,
        startedAt: yesterday,
        finishedAt: yesterday.add(const Duration(minutes: 4, seconds: 33)),
        structured: Structured('Transcription pipeline quality and latency', 'Reviewed STT pipeline metrics.'),
        status: ConversationStatus.completed,
      ),
      ServerConversation(
        id: 'render-2',
        createdAt: yesterday.subtract(const Duration(minutes: 42)),
        startedAt: yesterday.subtract(const Duration(minutes: 42)),
        finishedAt: yesterday.subtract(const Duration(minutes: 24)),
        structured: Structured('Persimmon and device power measurements', 'Reviewed pendant battery telemetry.'),
        status: ConversationStatus.completed,
      ),
      ServerConversation(
        id: 'render-3',
        createdAt: yesterday.subtract(const Duration(minutes: 69)),
        startedAt: yesterday.subtract(const Duration(minutes: 69)),
        finishedAt: yesterday.subtract(const Duration(minutes: 50)),
        structured: Structured('Flight options, shared plans, and itinerary', 'Compared direct flights.'),
        status: ConversationStatus.completed,
      ),
    ];

/// Real Home render evidence for [HomeFreshnessLine] inside [HomeRenderShell].
/// Run with `--dart-define=OMI_RENDER_OUTPUT=<dir>` to write PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);

  final now = DateTime(2026, 12, 29, 14, 46);
  final yesterday = DateTime(2026, 12, 28, 22, 28);

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
  });

  testWidgets('Home offline with cached yesterday rows shows quiet freshness line (dark)', (tester) async {
    await withClock(Clock.fixed(now), () async {
      await SharedPreferencesUtil().cacheConversations(_yesterdayRows(yesterday), updatedAt: yesterday);
      final provider = ConversationProvider(
        conversationApi: _FailingConversationApi(),
        isSignedIn: () => true,
        dailySummariesChecker: () async => false,
      );
      await provider.showCachedConversations();
      await provider.fetchConversations();

      await pumpHomeShell(
        tester,
        brightness: Brightness.dark,
        capture: AuditCaptureProvider(AuditLive.pendant),
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: provider),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: _RenderConnectivityProvider(connected: false)),
        ],
      );

      expect(find.byKey(const Key('home_freshness_line')), findsOneWidget);
      expect(find.textContaining('Offline · Updated Yesterday at 10:28'), findsOneWidget);
      await captureRenderFrame(tester, '001-mobile-ios-home-freshness-offline-dark');
      await tester.pumpWidget(const SizedBox.shrink());
      provider.dispose();
    });
  });

  testWidgets('Home offline with cached yesterday rows shows quiet freshness line (light)', (tester) async {
    await withClock(Clock.fixed(now), () async {
      await SharedPreferencesUtil().cacheConversations(_yesterdayRows(yesterday), updatedAt: yesterday);
      final provider = ConversationProvider(
        conversationApi: _FailingConversationApi(),
        isSignedIn: () => true,
        dailySummariesChecker: () async => false,
      );
      await provider.showCachedConversations();
      await provider.fetchConversations();

      await pumpHomeShell(
        tester,
        brightness: Brightness.light,
        capture: AuditCaptureProvider(AuditLive.pendant),
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: provider),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: _RenderConnectivityProvider(connected: false)),
        ],
      );

      expect(find.byKey(const Key('home_freshness_line')), findsOneWidget);
      expect(find.textContaining('Offline · Updated Yesterday at 10:28'), findsOneWidget);
      await captureRenderFrame(tester, '002-mobile-ios-home-freshness-offline-light');
      await tester.pumpWidget(const SizedBox.shrink());
      provider.dispose();
    });
  });
}
