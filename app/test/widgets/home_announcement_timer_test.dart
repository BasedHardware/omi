import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:firebase_auth/firebase_auth.dart' show User, UserMetadata;
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:nested/nested.dart';
import 'package:provider/provider.dart';
import 'package:package_info_plus/package_info_plus.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/pages/home/home_navigation.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/backend/schema/episode.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:omi/pages/home/page.dart';
import 'package:omi/pages/home/widgets/battery_info_widget.dart';
import 'package:omi/pages/home/widgets/home_tab_switcher.dart';
import 'package:omi/pages/settings/settings_attention.dart';
import 'package:omi/services/dev_controls/addressability_catalog.dart';
import 'package:omi/widgets/home_bottom_bar.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/announcement_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/locale_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/pages/home/widgets/page_rail_foot.dart';
import 'package:omi/pages/settings/settings_drawer.dart';
import 'package:omi/pages/goals/goals_page.dart';
import 'package:omi/pages/search/global_search.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;

import '../../integration_test/journeys/support/hermetic_boot.dart';
import '../../integration_test/perf/perf_scenarios.dart' show HarnessLiveCapture;
import '../helpers/render_shells.dart';
import '../support/crashlytics_recorder.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('pendant reconnect on HomePage', () {
    setUpAll(loadFonts);
    for (final (brightness, occupied) in [
      for (final theme in Brightness.values) (theme, false),
      (Brightness.light, true),
    ]) {
      testWidgets(
          occupied ? 'monthly move owns the slot without spending the reconnect cap' : 'treatment ${brightness.name}',
          (tester) async {
        _stubPlugins();
        await installCrashlyticsRecorder();
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        tester.view.physicalSize = defaultRenderViewport;
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        final palette = OmiColors.active;
        OmiColors.active = OmiColors.forBrightness(brightness);
        addTearDown(() => OmiColors.active = palette);
        AnalyticsManager.resetForTesting();
        addTearDown(AnalyticsManager.resetForTesting);
        PromptQueue.instance.reset();
        addTearDown(PromptQueue.instance.reset);
        const uid = 'fixture-1';
        PackageInfo.setMockInitialValues(
            appName: 'Omi', packageName: 'com.omi.test', version: '1', buildNumber: '1', buildSignature: '');
        await tester.runAsync(() async {
          await JourneyHermeticBoot.start(uid: uid, extraPrefs: {
            'onboardingCompleted': true,
            'aiConsentGiven': true,
            'pairedDeviceIds:$uid': [sampleRenderPendant.id],
          });
          try {
            await ServiceManager.init();
          } catch (_) {}
        });
        addTearDown(JourneyHermeticBoot.stop);
        final prefs = SharedPreferencesUtil()..btDevice = sampleRenderPendant;
        prefs.recordPendantLink(sampleRenderPendant, disconnectedAt: DateTime.now().subtract(const Duration(days: 4)));
        final analytics = _NudgeAnalytics();
        AnalyticsManager.configure(analytics);
        AnalyticsManager().bindIdentity(uid);
        await AnalyticsManager.init();
        const boundary = ValueKey('home_nudge_render');
        await JourneyHermeticBoot.pumpPage(tester,
            page: const HomePage(),
            providers: [
              ..._homeProviders(),
              if (occupied)
                ChangeNotifierProvider(
                  create: (_) => UsageProvider()
                    ..debugSetSubscription(_surveySubscription(PlanType.plus,
                        move: const MonthlyMove(amount: 2999, currency: 'usd', movedAt: 1797163200))),
                ),
              ChangeNotifierProvider(
                  create: (_) => AuthenticationProvider(initializeListeners: false)..user = _NudgeUser()),
              ChangeNotifierProvider<ConversationProvider>(create: (_) => seededHomeConversationProvider()),
            ],
            appBuilder: (page) => RepaintBoundary(
                key: boundary,
                child: MaterialApp(
                  navigatorKey: globalNavigatorKey,
                  debugShowCheckedModeBanner: false,
                  localizationsDelegates: AppLocalizations.localizationsDelegates,
                  supportedLocales: const [Locale('en')],
                  theme: renderEvidenceTheme(brightness: brightness),
                  home: page,
                )));
        await settleRenderFrames(tester);
        final row = find.byKey(const ValueKey('pendant_reconnect_nudge'));
        final other = find.byKey(const ValueKey('monthly_move_row'));
        if (occupied) {
          expect(other, findsOneWidget);
          expect(row, findsNothing);
          expect(prefs.pendantReconnectNudgeLastEnrolledAt, 0);
          expect(prefs.pendantReconnectNudgeLastShownAt, 0);
          expect(prefs.pendantDropoffSurfaceLastDay, isEmpty);
          await tester.tap(find.byKey(const ValueKey('monthly_move_close')));
          await settleRenderFrames(tester);
        }
        expect(other, findsNothing);
        expect(find.descendant(of: find.byType(HomePromptSlot), matching: row), findsOneWidget);
        expect(tester.getTopLeft(row).dy, greaterThan(tester.getBottomLeft(find.text('Today')).dy));
        expect(tester.getBottomLeft(row).dy,
            lessThan(tester.getTopLeft(find.text('Device Connection Troubleshooting')).dy));
        if (!occupied) await captureRenderFrame(tester, 'home-${brightness.name}', boundaryKey: boundary);
        if (occupied) {
          final home = tester.element(find.byType(HomePage)).read<HomeProvider>();
          home.setIndex(HomeProvider.tasksTab);
          await tester.pump();
          expect(row, findsNothing);
          home.setIndex(HomeProvider.homeTab);
          await settleRenderFrames(tester);
          expect(row, findsOneWidget);
        }
        AnalyticsManager().deviceConnected(sampleRenderPendant);
        await AnalyticsManager.flushPending(force: true);
        final eligible = analytics.events['Pendant Reconnect Nudge Eligible']!;
        final connection = analytics.events['Device Connected']!;
        expect(eligible['arm'], 'treatment');
        expect(connection['type'], 'omi');
        expect(connection['hardware_family'], 'omi_cv1');
        final start = DateTime.parse(eligible['occurred_at'] as String);
        final end = DateTime.parse(connection['occurred_at'] as String);
        expect(start.isUtc && end.isUtc && !end.isBefore(start), isTrue);
        expect(analytics.events['Pendant Reconnect Nudge Shown']!['event_id'], isNotEmpty);
        await _disposeHomePage(tester);
      });
    }
  });

  group('Home in two panes', () {
    setUpAll(loadFonts);
    for (final brightness in Brightness.values) {
      testWidgets('Ask Omi rests beside Home, and a conversation opens beside it (${brightness.name})', (tester) async {
        const boundary = _panesBoundary;
        await _pumpHomeInPanes(tester, brightness: brightness);
        await settleRenderFrames(tester);
        final askBar = find.descendant(of: find.byType(HomePage), matching: find.byType(HomeChatBarBackdrop));
        expect(askBar, findsOneWidget, reason: 'one pane: Home keeps its bar');
        expect(find.byType(ChatPage), findsNothing);
        await captureRenderFrame(tester, '001-mobile-ios-duo-closed-home-${brightness.name}', boundaryKey: boundary);

        tester.view.physicalSize = const Size(890, 626);
        await settleRenderFrames(tester, frames: 12);
        expect(askBar, findsNothing, reason: 'Ask Omi is beside it');
        expect(find.descendant(of: find.byType(HomePage), matching: find.text('Today')), findsOneWidget);
        expect(tester.getRect(find.byType(ChatPage)), const Rect.fromLTRB(445, 0, 890, 626));
        expect(find.byKey(const Key('chat_close')), findsNothing, reason: 'nothing opened it');
        expect(find.byType(ConversationDetailPage), findsNothing);
        expect(globalNavigatorKey.currentState!.canPop(), isFalse);
        await captureRenderFrame(tester, '002-mobile-ios-duo-home-ask-omi-${brightness.name}', boundaryKey: boundary);

        await tester.tap(find.byType(ConversationListItem).first);
        await settleRenderFrames(tester, frames: 20);
        expect(tester.getTopLeft(find.byType(ConversationDetailPage)).dx, 445);
        expect(askBar, findsOneWidget, reason: 'Ask Omi is covered, so Home offers it again');
        await captureRenderFrame(tester, '003-mobile-ios-duo-home-detail-${brightness.name}', boundaryKey: boundary);

        unawaited(openChatSheet(tester.element(find.byType(ConversationDetailPage)), const ChatPage()));
        await settleRenderFrames(tester, frames: 20);
        expect(tester.getTopLeft(find.byType(ConversationDetailPage)).dx, 0);
        expect(tester.getTopLeft(find.byType(ChatPage)).dx, 445);
        expect(find.byKey(const Key('chat_close')), findsOneWidget);
        await captureRenderFrame(tester, '004-mobile-ios-duo-detail-chat-${brightness.name}', boundaryKey: boundary);

        tester.view.physicalSize = const Size(626, 890);
        await settleRenderFrames(tester, frames: 12);
        await captureRenderFrame(tester, '005-mobile-ios-duo-upright-chat-${brightness.name}', boundaryKey: boundary);

        HomeNavigation.returnHome(tester.element(find.byType(HomePage, skipOffstage: false)));
        await settleRenderFrames(tester, frames: 20);
        await captureRenderFrame(tester, '006-mobile-ios-duo-upright-home-${brightness.name}', boundaryKey: boundary);
        await _closePanes(tester);
      });
    }
  });

  // Sizes from an iPhone Duo: 951 by 669 unfolded, 466 by 678 closed. iOS stands the island, clock
  // and Control Center in a column down one side, so the side safe area is the wide one. The closed
  // insets are what iOS 27.2 reports; there is no top one.
  group('iPhone Duo keeps its clock at the side', () {
    setUpAll(loadFonts);
    const open = Size(951, 669);
    const closed = Size(466, 678);
    const column = 84.0;
    const edge = EdgeInsets.fromLTRB(0, 20, column, 20);
    const edgeClosed = EdgeInsets.fromLTRB(0, 0, column, 34);
    const turned = EdgeInsets.fromLTRB(column, 20, 0, 20);

    for (final (name, side) in [('', edge), ('_rotated', turned)]) {
      final clear = Rect.fromLTRB(side.left, 20, open.width - side.right, open.height);

      testWidgets('unfolded, Home and Ask Omi stay beside it$name', (tester) async {
        await _pumpHomeInPanes(tester, size: open, padding: side);
        tester.element(find.byType(HomePage)).read<MessageProvider>()
          ..messages = [
            ServerMessage('m1', DateTime(2026, 12, 24, 11, 17), 'Hey, are you there?', MessageSender.human,
                MessageType.text, null, false, [], [], []),
            ServerMessage(
                'm2',
                DateTime(2026, 12, 24, 11, 18),
                'I am. You asked me earlier to keep an eye on the plan for tomorrow: the walk is at nine, and '
                    'dinner is still open. Want me to suggest a place near the mall?',
                MessageSender.ai,
                MessageType.text,
                null,
                false,
                [],
                [],
                []),
          ]
          ..notifyListeners();
        await settleRenderFrames(tester, frames: 20);

        final chat = tester.getRect(find.byType(ChatPage));
        expect((chat.left, chat.right), (475.5, clear.right), reason: 'the panes still meet at the fold');
        expect(MediaQuery.sizeOf(tester.element(find.byType(ChatPage))).width, chat.width);
        expect(MediaQuery.paddingOf(tester.element(find.byType(ChatPage))), const EdgeInsets.only(top: 20, bottom: 20));
        expect(tester.getRect(find.byType(HomePage)), Rect.fromLTRB(clear.left, 0, 475.5, open.height));

        final question = tester.getRect(find.text('Hey, are you there?', findRichText: true).last);
        expect(question.right, inInclusiveRange(clear.right - 60, clear.right - 8),
            reason: 'right-aligned in the pane');
        expect(tester.getRect(find.byKey(const ValueKey('omi.chat.input'))).right, lessThan(clear.right));
        _expectNoBarOnTop(tester, find.byType(HomePage));
        _expectNoBarOnTop(tester, find.byType(ChatPage));
        _expectClear(tester, clear);
        await captureRenderFrame(tester, 'duo_unfolded_home_chat$name', boundaryKey: _panesBoundary);
        await _closePanes(tester);
      });

      testWidgets('unfolded, a conversation and its sheet stay beside it$name', (tester) async {
        await _pumpHomeInPanes(tester, size: open, padding: side, conversations: _longConversations());
        await tester.tap(find.byType(ConversationListItem).first);
        await settleRenderFrames(tester, frames: 20);
        final detail = find.byType(ConversationDetailPage);
        final page = tester.getRect(detail);
        expect((page.left, page.right), (475.5, clear.right));
        final title = find.descendant(of: detail, matching: find.textContaining('Dinner, a Mall Walk'));
        expect(title, findsWidgets);
        _expectNoBarOnTop(tester, detail);
        _expectClear(tester, clear);
        await captureRenderFrame(tester, 'duo_unfolded_home_detail$name', boundaryKey: _panesBoundary);

        unawaited(showOmiSheet<void>(
          context: tester.element(detail),
          title: 'Share Conversation',
          builder: (_) => Column(mainAxisSize: MainAxisSize.min, children: [
            for (final label in ['Copy Link', 'Copy Summary', 'Export Transcript'])
              ListTile(title: Text(label), trailing: const Icon(Icons.chevron_right)),
            Padding(
              padding: const EdgeInsets.symmetric(vertical: OmiSpacing.md),
              child: OmiButton(label: 'Done', expand: true, onPressed: () {}),
            ),
          ]),
        ));
        await settleRenderFrames(tester, frames: 12);
        final sheet =
            tester.getRect(find.descendant(of: find.byType(BottomSheet), matching: find.byType(Material)).first);
        expect((sheet.left, sheet.right, sheet.bottom), (475.5, clear.right, open.height));
        expect(tester.getSize(find.byType(ModalBarrier).last), open, reason: 'the scrim covers the whole screen');
        _expectClear(tester, clear);
        await captureRenderFrame(tester, 'duo_unfolded_sheet$name', boundaryKey: _panesBoundary);
        await _closePanes(tester);
      });
    }

    testWidgets('closed, Settings is a page with the rail, and its Tasks tab leads home', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      try {
        await _pumpHomeInPanes(tester, size: closed, padding: edgeClosed, sideRail: true);
        final home = tester.element(find.byType(HomePage)).read<HomeProvider>();
        final strip = closed.width - column;
        unawaited(SettingsDrawer.show(tester.element(find.byType(HomePage))));
        await settleRenderFrames(tester, frames: 40);
        expect(find.byType(BottomSheet), findsNothing);
        expect(tester.getRect(find.byType(OmiBackButton)).left, greaterThan(strip));
        expect(tester.getRect(find.byKey(const Key('page_rail_ask_omi'))).left, greaterThan(strip));

        unawaited(routeToPage(tester.element(find.byType(SettingsDrawer)), const GoalsPage()));
        await settleRenderFrames(tester, frames: 40);
        await tester.tap(find.byKey(OmiKeys.homeTabTasks));
        await settleRenderFrames(tester, frames: 40);
        expect(find.byType(GoalsPage, skipOffstage: false), findsNothing);
        expect(find.byType(SettingsDrawer, skipOffstage: false), findsNothing);
        expect(home.selectedIndex, HomeProvider.tasksTab);

        unawaited(showGlobalSearch(tester.element(find.byType(HomePage))));
        await settleRenderFrames(tester, frames: 40);
        expect(tester.getRect(find.byKey(const ValueKey('global_search_close'))).left, greaterThan(strip));
        await tester.tap(find.byKey(OmiKeys.homeTabHome).last);
        await settleRenderFrames(tester, frames: 40);
        expect(find.byKey(const ValueKey('global_search_close')), findsNothing);
        expect(home.selectedIndex, HomeProvider.homeTab);
        await _closePanes(tester);
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    });

    for (final (name, side) in [('', edge), ('_as_reported', edgeClosed)]) {
      testWidgets('closed, Home and a chat opened over it end where it starts$name', (tester) async {
        final clear = Rect.fromLTRB(0, side.top, closed.width - column, closed.height);
        await _pumpHomeInPanes(tester, size: closed, padding: side, conversations: _longConversations());
        expect(tester.getRect(find.byType(HomePage)), Rect.fromLTRB(0, 0, clear.right, closed.height));
        _expectNoBarOnTop(tester, find.byType(HomePage));
        _expectClear(tester, clear);
        await captureRenderFrame(tester, 'duo_closed_home$name', boundaryKey: _panesBoundary);

        unawaited(openChatSheet(tester.element(find.byType(HomePage)), const ChatPage()));
        await settleRenderFrames(tester, frames: 20);
        expect(tester.getRect(find.byType(ChatPage)), Rect.fromLTRB(0, 0, clear.right, closed.height));
        final blur = find.descendant(of: find.byType(ChatSheetTransition), matching: find.byType(BackdropFilter));
        expect(tester.getSize(blur.first), closed, reason: 'the page behind is soft up to the edge');
        _expectClear(tester, clear);
        await captureRenderFrame(tester, 'duo_closed_chat$name', boundaryKey: _panesBoundary);
        await _closePanes(tester);
      });
    }
  });

  // The strip under that clock holds each page's controls (OmiSideRail), at the insets iOS 27.2 reports.
  group('iPhone Duo side rail', () {
    setUpAll(loadFonts);
    const closed = Size(466, 678);
    const open = Size(951, 669);
    const strip = 84.0;
    const closedEdge = EdgeInsets.fromLTRB(0, 0, strip, 34);
    const openEdge = EdgeInsets.fromLTRB(0, 20, strip, 20);
    final home = find.byType(HomePage);

    /// Runs [body] as on iOS, where the strip is.
    Future<void> onDuo(
      WidgetTester tester,
      Future<void> Function() body, {
      Brightness brightness = Brightness.dark,
      Size size = closed,
      EdgeInsets padding = closedEdge,
    }) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      try {
        await _pumpHomeInPanes(tester,
            brightness: brightness,
            size: size,
            padding: padding,
            conversations: _talkedConversations(),
            sideRail: true);
        await body();
        await _closePanes(tester);
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    }

    /// [control] is in the strip, below the system's items, and big enough to hit.
    void expectInStrip(WidgetTester tester, Finder control, {Size window = closed, double from = 174}) {
      final rect = tester.getRect(control);
      expect(rect.left, greaterThanOrEqualTo(window.width - strip), reason: '$control $rect');
      expect(rect.right, lessThanOrEqualTo(window.width), reason: '$control $rect');
      expect(rect.top, greaterThan(from), reason: '$control $rect');
      expect(rect.shortestSide, greaterThanOrEqualTo(44), reason: '$control $rect');
    }

    final ask = find.byKey(const ValueKey('home_ask_omi_bar'));

    for (final brightness in Brightness.values) {
      testWidgets('closed, Home, a conversation and Ask Omi keep their controls there (${brightness.name})',
          (tester) async {
        await onDuo(tester, brightness: brightness, () async {
          final buttons = [
            for (final key in ['home_calendar_button', 'home_search_button']) find.byKey(ValueKey(key)),
            find.byType(SettingsGearButton),
            find.byKey(OmiKeys.homeTabHome),
            find.byKey(OmiKeys.homeTabTasks),
            ask,
          ];
          for (final button in buttons) {
            expect(button, findsOneWidget);
            expectInStrip(tester, button);
          }
          for (var i = 1; i < buttons.length; i++) {
            expect(tester.getRect(buttons[i]).top, greaterThanOrEqualTo(tester.getRect(buttons[i - 1]).bottom));
          }
          expect(find.byType(HomeChatBarBackdrop), findsNothing, reason: 'nothing covers the foot of the list');
          expect(find.byType(HomeTabSwitcher), findsNothing);
          expect(tester.getRect(find.byType(BatteryInfoWidget)).right, closeTo(closed.width - strip - 16, 6));
          expect(
              tester.getRect(find.byType(ConversationListItem).first).right, lessThanOrEqualTo(closed.width - strip));
          await captureRenderFrame(tester, 'rail-home-${brightness.name}', boundaryKey: _panesBoundary);

          await tester.tap(find.byKey(OmiKeys.homeTabTasks));
          await settleRenderFrames(tester);
          expect(tester.element(home).read<HomeProvider>().selectedIndex, HomeProvider.tasksTab);
          expect(ask, findsOneWidget, reason: 'Ask Omi stays put on both tabs');
          await captureRenderFrame(tester, 'rail-tasks-${brightness.name}', boundaryKey: _panesBoundary);
          await tester.tap(find.byKey(OmiKeys.homeTabHome));
          await settleRenderFrames(tester);

          final askAt = tester.getRect(ask);
          await tester.tap(find.byType(ConversationListItem).first);
          await settleRenderFrames(tester, frames: 20);
          final detail = find.byType(ConversationDetailPage);
          Finder inDetail(Finder finder) => find.descendant(of: detail, matching: finder);
          for (final control in [
            inDetail(find.byType(OmiBackButton)),
            find.byKey(const Key('conversation_star')),
            find.byKey(const Key('conversation_share')),
            find.byKey(const Key('conversation_more')),
            find.byKey(const Key('conversation_rail_ask_omi')),
          ]) {
            expect(control, findsOneWidget);
            expectInStrip(tester, control);
          }
          expect(tester.getRect(find.byKey(const Key('conversation_rail_ask_omi'))), askAt,
              reason: 'Ask Omi does not move between pages');
          await captureRenderFrame(tester, 'rail-conversation-${brightness.name}', boundaryKey: _panesBoundary);

          tester.element(find.byType(HomePage, skipOffstage: false)).read<MessageProvider>()
            ..messages = _dinnerChat()
            ..notifyListeners();
          await tester.tap(find.byKey(const Key('conversation_rail_ask_omi')));
          await settleRenderFrames(tester, frames: 20);
          final mic = find.byKey(const Key('chat_rail_mic'));
          expectInStrip(tester, find.byKey(const Key('chat_close')));
          expectInStrip(tester, mic);
          expect(find.byType(EndDrawerButton), findsNothing);
          expect(find.byIcon(FontAwesomeIcons.microphone.data), findsOneWidget, reason: 'one mic, in the rail');
          await captureRenderFrame(tester, 'rail-chat-${brightness.name}', boundaryKey: _panesBoundary);

          await tester.enterText(find.byKey(const ValueKey('omi.chat.input')), 'And who drives?');
          await tester.pump();
          expect(mic, findsNothing);
          expect(tester.getRect(find.byKey(const ValueKey('omi.chat.send'))).right, lessThan(closed.width - strip));

          await tester.tap(find.byKey(const Key('chat_close')));
          await settleRenderFrames(tester, frames: 20);
          expect(find.byType(ChatPage), findsNothing);
          await tester.tap(inDetail(find.byType(OmiBackButton)));
          await settleRenderFrames(tester, frames: 20);
          expect(detail, findsNothing);
        });
      });
    }

    testWidgets('closed, a recording keeps Finish in the page and Pause above Ask Omi', (tester) async {
      final capture = HarnessLiveCapture();
      addTearDown(capture.dispose);
      await onDuo(tester, () async {
        capture.onSegmentReceived(_dinnerLines());
        const page = LiveEpisodePage();
        unawaited(globalNavigatorKey.currentState!.push(omiPageRoute<void>(
          page: page,
          builder: (_) => ChangeNotifierProvider<CaptureProvider>.value(value: capture, child: page),
        )));
        await settleRenderFrames(tester, frames: 20);
        final pause = find.byKey(const Key('capture_pause_button'));
        final askLive = find.byKey(const Key('live_rail_ask_omi'));
        expectInStrip(tester, askLive);
        expectInStrip(tester, pause);
        expect(tester.getRect(pause).bottom, lessThan(tester.getRect(askLive).top));
        final finish = tester.getRect(find.byKey(const Key('process_now_button')));
        expect(finish.right, lessThan(closed.width - strip));
        await captureRenderFrame(tester, 'rail-recording', boundaryKey: _panesBoundary);

        // A Live Activity makes the island taller, and the rail starts lower.
        final back = find.descendant(of: find.byType(LiveEpisodePage), matching: find.byType(OmiBackButton));
        final usual = tester.getRect(back).top;
        OmiRailSpace.systemItemsEnd.value = 230;
        addTearDown(() => OmiRailSpace.systemItemsEnd.value = null);
        await tester.pump();
        expect(tester.getRect(back).top, greaterThan(usual));
        expect(tester.getRect(back).top, greaterThan(230));
        OmiRailSpace.systemItemsEnd.value = null;
      });
    });

    testWidgets('closed, a recording with episodes on uses the strip too, and keeps Wrap up in the page',
        (tester) async {
      final capture = HarnessLiveCapture();
      addTearDown(capture.dispose);
      await onDuo(tester, () async {
        final episodes = EpisodeProvider(
          fetchLive: () async => const ApiSuccess(EpisodeRead(enabled: true)),
          lookup: (_) async => const ApiSuccess(EpisodeRead.disabled),
        )..debugSetLive(null);
        addTearDown(episodes.dispose);
        capture.onSegmentReceived(_dinnerLines());
        const page = LiveEpisodePage();
        unawaited(globalNavigatorKey.currentState!.push(omiPageRoute<void>(
          page: page,
          builder: (_) => MultiProvider(providers: [
            ChangeNotifierProvider<CaptureProvider>.value(value: capture),
            ChangeNotifierProvider<EpisodeProvider?>.value(value: episodes),
          ], child: page),
        )));
        await settleRenderFrames(tester, frames: 20);
        final live = find.byKey(const Key('live_episode_page'));
        expect(live, findsOneWidget);
        expectInStrip(tester, find.descendant(of: find.byType(LiveEpisodePage), matching: find.byType(OmiBackButton)));
        expectInStrip(tester, find.byKey(const Key('capture_pause_button')));
        expectInStrip(tester, find.byKey(const Key('live_rail_ask_omi')));
        expect(find.byKey(const Key('live_episode_more')), findsNothing);
        expect(tester.getRect(find.byKey(const Key('episode_wrap_up_button'))).right, lessThan(closed.width - strip));
        await captureRenderFrame(tester, 'rail-recording-episodes', boundaryKey: _panesBoundary);
      });
    });

    for (final (name, size, padding) in const [
      ('closed', closed, closedEdge),
      ('an ordinary phone', Size(393, 852), EdgeInsets.only(top: 59, bottom: 34)),
    ]) {
      testWidgets('$name, what a chat is about keeps its remove control, also over the keyboard', (tester) async {
        await onDuo(tester, size: size, padding: padding, () async {
          final messages = tester.element(home).read<MessageProvider>();
          await tester.tap(find.byType(ConversationListItem).first);
          await settleRenderFrames(tester, frames: 20);
          final rail = find.byKey(const Key('conversation_rail_ask_omi'));
          await tester.tap(rail.evaluate().isNotEmpty ? rail : find.bySemanticsLabel('Ask Omi').last);
          await settleRenderFrames(tester, frames: 20);
          final about = find.textContaining('About: Dinner, a Mall Walk');
          final remove = find.descendant(
              of: find.ancestor(of: about, matching: find.byType(Row)).first, matching: find.byIcon(Icons.close));
          expect(tester.getRect(remove).right, lessThan(size.width - padding.right));

          messages
            ..messages = _dinnerChat()
            ..historyProblem = const ApiProblem(ApiProblemKind.transport)
            ..selectedFiles = [for (var i = 0; i < 4; i++) File('/tmp/$i.pdf')]
            ..selectedFileTypes = List.filled(4, 'file')
            ..notifyListeners();
          await settleRenderFrames(tester);
          expect(find.text('Try Again'), findsOneWidget);
          await tester.showKeyboard(find.byKey(const ValueKey('omi.chat.input')));
          tester.view.viewInsets = const FakeViewPadding(bottom: 260);
          await settleRenderFrames(tester);
          expect(tester.takeException(), isNull);
          expect(find.text('Try Again'), findsNothing, reason: 'back when the keyboard closes');
          await tester.tap(remove);
          await tester.pump();
          expect(about, findsNothing);
          tester.view.viewInsets = FakeViewPadding.zero;
          messages
            ..selectedFiles = []
            ..selectedFileTypes = []
            ..notifyListeners();
          await settleRenderFrames(tester);
          expect(find.text('Try Again'), findsOneWidget);
          tester.view.physicalSize = Size(size.width, 540);
          await settleRenderFrames(tester);
          expect(find.text('Try Again'), findsOneWidget, reason: 'a split screen without a keyboard keeps it');
        });
      });
    }

    testWidgets('unfolded, only the page beside the strip uses it, and folding keeps the page', (tester) async {
      await onDuo(tester, size: open, padding: openEdge, () async {
        tester.element(home).read<MessageProvider>()
          ..messages = _dinnerChat()
          ..notifyListeners();
        await settleRenderFrames(tester);
        expect(find.byType(HomeTabSwitcher), findsOneWidget, reason: 'Home does not touch the strip');
        expectInStrip(tester, find.byKey(const Key('chat_rail_mic')), window: open, from: 243);
        await captureRenderFrame(tester, 'rail-unfolded-home', boundaryKey: _panesBoundary);

        await tester.tap(find.byType(ConversationListItem).first);
        await settleRenderFrames(tester, frames: 20);
        final detail = find.byType(ConversationDetailPage);
        final state = tester.state(detail);
        expectInStrip(tester, find.byKey(const Key('conversation_star')), window: open, from: 243);
        expectInStrip(tester, find.byKey(const Key('conversation_rail_ask_omi')), window: open, from: 243);
        final title = find.descendant(of: detail, matching: find.textContaining('Dinner, a Mall Walk'));
        expect(tester.getRect(title.first).top, greaterThanOrEqualTo(36), reason: 'a gap where the top bar was');
        await captureRenderFrame(tester, 'rail-unfolded-conversation', boundaryKey: _panesBoundary);

        const insets = FakeViewPadding(top: 82, bottom: 20);
        tester.view
          ..padding = insets
          ..viewPadding = insets
          ..physicalSize = open.flipped;
        await settleRenderFrames(tester, frames: 12);
        expect(tester.state(detail), same(state));
        expect(find.byKey(const Key('conversation_rail_ask_omi')), findsNothing, reason: 'no strip upright');
        expect(find.byKey(const Key('conversation_star')), findsOneWidget, reason: 'back in the top bar');
      });
    });
  });

  testWidgets('HomePage announcement delay is cancelled on dispose', (tester) async {
    await _pumpHomePage(tester);
    // pumpPage already ran one frame, which arms the 2s announcement Timer.

    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    // Flush tab-prewarm timers (<1s) without elapsing the 2s announcement delay.
    // Advancing a full 2s would fire the old Future.delayed and hide the leak.
    await tester.pump(const Duration(milliseconds: 900));
    expect(tester.takeException(), isNull);
    expect(find.byType(HomePage), findsNothing);
    // Test end is the assertion: Flutter fails if the 2s announcement Timer is still pending.
  });

  testWidgets('HomePage tab prewarm timers are cancelled on dispose', (tester) async {
    await _pumpHomePage(tester);
    // initState arms one Timer per non-selected IndexedStack slot (350ms + n*180ms).

    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    // Flush Duration.zero work (Upgrader.initialize) without elapsing the 350ms
    // first prewarm delay. A leftover prewarm Timer still fails _verifyInvariants.
    await tester.pump(const Duration(milliseconds: 1));
    // A fifth HomePage Timer that is still pending here fails the same way without
    // being stored on State. Duration.zero work that fires in this 1ms pump would
    // not; CaptureLifetime would be required to assert list membership itself.
    expect(tester.takeException(), isNull);
    expect(find.byType(HomePage), findsNothing);
  });

  testWidgets('system back on another tab returns to the Home tab first (D6)', (tester) async {
    await _pumpHomePage(tester);
    final home = tester.element(find.byType(HomePage)).read<HomeProvider>();
    home.setIndex(HomeProvider.tasksTab);
    await tester.pump();

    final handled = await tester.binding.handlePopRoute();
    await tester.pump();

    expect(handled, isTrue, reason: 'the shell consumed back instead of leaving the app');
    expect(home.selectedIndex, 0);
    expect(find.byType(HomePage), findsOneWidget);
    await _disposeHomePage(tester);
  });

  testWidgets('the mounted Home registers as the one shell links open into (nav #3)', (tester) async {
    await _pumpHomePage(tester);
    expect(HomeNavigation.isHomeMounted, isTrue);

    await _disposeHomePage(tester);
    expect(HomeNavigation.isHomeMounted, isFalse);
  });

  for (final (plan, expected) in [(PlanType.plus, 'paid'), (PlanType.basic, 'free'), (null, 'unknown')]) {
    testWidgets('mounted Home startup attributes survey answers to the current $expected plan', (tester) async {
      final analytics = await _mountHomeForSurvey(tester);
      final prefs = SharedPreferencesUtil();
      final uid = prefs.uid;
      _seedSurveyGap(uid);
      final usage = tester.element(find.byType(HomePage)).read<UsageProvider>();

      await _runHomeStartupPrompts(tester);
      expect(find.text(_surveyTitle), findsOneWidget);

      // The plan is read when the user answers, even if it loaded after showing the sheet.
      usage.debugSetSubscription(plan == null ? null : _surveySubscription(plan));
      await tester.pump();
      await tester.tap(find.text('Charging is a hassle'));
      await tester.pumpAndSettle();
      await AnalyticsManager.flushPending(force: true);

      expect(PendantAbsence.instance.questionShown(uid), isTrue);
      expect(analytics.answers.single, containsPair('plan', expected));
      expect(analytics.answers.single, containsPair('days_without_connection', 4));
      await _disposeHomePage(tester);
    });
  }

  for (final gate in [
    'signed-out',
    'onboarding',
    'background',
    'paired device',
    'Friend Dev Kit',
    'Omi Neo',
    'live link',
    'link opening',
  ]) {
    testWidgets('mounted Home startup suppresses the survey for $gate', (tester) async {
      final analytics = await _mountHomeForSurvey(tester);
      try {
        final prefs = SharedPreferencesUtil();
        final uid = prefs.uid;
        final device = tester.element(find.byType(HomePage)).read<DeviceProvider>();
        _seedSurveyGap(uid);
        switch (gate) {
          case 'signed-out':
            prefs.uid = '';
          case 'onboarding':
            prefs.onboardingCompleted = false;
          case 'background':
            tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
          case 'paired device':
            prefs.btDevice = _surveyPendant.copyWith(type: DeviceType.openglass);
          case 'Friend Dev Kit':
            prefs.btDevice = _surveyPendant.copyWith(name: 'Friend Dev Kit 1', modelNumber: 'Omi Device');
          case 'Omi Neo':
            prefs.btDevice = _surveyPendant.copyWith(modelNumber: 'Omi Neo');
          case 'live link':
            device.isConnected = true;
          case 'link opening':
            device.connectedDevice = _surveyPendant;
        }

        await _runHomeStartupPrompts(tester);

        expect(find.text(_surveyTitle), findsNothing);
        expect(PendantAbsence.instance.questionShown(uid), isFalse);
        expect(analytics.answers, isEmpty);
      } finally {
        await _disposeHomePage(tester);
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      }
    });
  }

  testWidgets('mounted Home drops a queued survey when the account changes', (tester) async {
    final analytics = await _mountHomeForSurvey(tester);
    try {
      final prefs = SharedPreferencesUtil();
      final originalUid = prefs.uid;
      _seedSurveyGap(originalUid);
      _seedSurveyGap('second-survey-account');
      final queue = PromptQueue.instance;
      queue.blocked = () => true;
      await _runHomeStartupPrompts(tester);
      expect(queue.pendingIds, contains('pendant-stop-question'));

      prefs.uid = 'second-survey-account';
      queue.blocked = () => false;
      queue.pump();
      await tester.pumpAndSettle();
      expect(find.text(_surveyTitle), findsNothing);
      expect(PendantAbsence.instance.questionShown(originalUid), isFalse);
      expect(PendantAbsence.instance.questionShown(prefs.uid), isFalse);
      expect(analytics.answers, isEmpty);
    } finally {
      await _disposeHomePage(tester);
    }
  });

  testWidgets('mounted Home resume checks the current account and its paired pendant', (tester) async {
    final analytics = await _mountHomeForSurvey(tester);
    final prefs = SharedPreferencesUtil();
    final initialUid = prefs.uid;
    _seedSurveyGap(initialUid);
    final home = tester.element(find.byType(HomePage));
    final device = home.read<DeviceProvider>()..connectedDevice = _surveyPendant;
    await _runHomeStartupPrompts(tester);
    expect(find.text(_surveyTitle), findsNothing);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    device.connectedDevice = null;
    prefs.uid = 'second-survey-account';
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpAndSettle();
    expect(find.text(_surveyTitle), findsNothing, reason: 'the first account’s gap cannot qualify the second');

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    prefs.uid = initialUid;
    home.read<UsageProvider>().debugSetSubscription(_surveySubscription(PlanType.plus));
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpAndSettle();
    expect(find.text(_surveyTitle), findsOneWidget);
    await tester.tap(find.text('Other'));
    await tester.pumpAndSettle();
    await AnalyticsManager.flushPending(force: true);
    expect(PendantAbsence.instance.questionShown(initialUid), isTrue);
    expect(PendantAbsence.instance.questionShown('second-survey-account'), isFalse);
    expect(analytics.answers.single, containsPair('plan', 'paid'));
    await _disposeHomePage(tester);
  });
}

const _panesBoundary = ValueKey('home_panes_render');

/// The real Home and Ask Omi in the real pane host. [padding] is what iOS reports as the safe area.
Future<void> _pumpHomeInPanes(
  WidgetTester tester, {
  Brightness brightness = Brightness.dark,
  Size size = const Size(466, 678),
  EdgeInsets padding = EdgeInsets.zero,
  List<ServerConversation>? conversations,
  bool sideRail = false,
}) async {
  _stubPlugins();
  await installCrashlyticsRecorder();
  final insets = FakeViewPadding(left: padding.left, top: padding.top, right: padding.right, bottom: padding.bottom);
  tester.view
    ..physicalSize = size
    ..devicePixelRatio = 1
    ..padding = insets
    ..viewPadding = insets;
  addTearDown(tester.view.reset);
  final palette = OmiColors.active;
  OmiColors.active = OmiColors.forBrightness(brightness);
  addTearDown(() => OmiColors.active = palette);
  PackageInfo.setMockInitialValues(
      appName: 'Omi', packageName: 'com.omi.test', version: '1', buildNumber: '1', buildSignature: '');
  await tester.runAsync(() async {
    await JourneyHermeticBoot.start(extraPrefs: {'onboardingCompleted': true, 'aiConsentGiven': true});
    try {
      await ServiceManager.init();
    } catch (_) {}
  });
  addTearDown(JourneyHermeticBoot.stop);
  final panes = OmiPanesController();
  await JourneyHermeticBoot.pumpPage(tester,
      page: OmiPaneHost(primary: const HomePage(), companion: (_) => const ChatPage(resting: true), sideRail: sideRail),
      providers: [
        ..._homeProviders(),
        ChangeNotifierProvider<ConversationProvider>(
            create: (_) => seededHomeConversationProvider(items: conversations)),
        ChangeNotifierProxyProvider2<AppProvider, ConversationProvider, ConversationDetailProvider>(
          create: (_) => ConversationDetailProvider(
            fetchConversation: (id) async => conversations?.where((c) => c.id == id).firstOrNull,
            fetchEnabledSummaryApps: () async => [],
            fetchSuggestedSummaryApps: (_) async => [],
          ),
          update: (_, apps, conversations, detail) => detail!..setProviders(apps, conversations),
        ),
      ],
      appBuilder: (page) => RepaintBoundary(
          key: _panesBoundary,
          child: CustomPaint(
            foregroundPainter: _SystemColumn(padding, OmiColors.active.textPrimary),
            child: MaterialApp(
              navigatorKey: globalNavigatorKey,
              navigatorObservers: [panes],
              debugShowCheckedModeBanner: false,
              localizationsDelegates: AppLocalizations.localizationsDelegates,
              supportedLocales: const [Locale('en')],
              theme: renderEvidenceTheme(brightness: brightness),
              builder: (_, child) => OmiPanes(controller: panes, railFoot: pageRailFoot, child: child!),
              onGenerateRoute: (_) => omiPageRoute<void>(builder: (_) => page),
            ),
          )));
  await settleRenderFrames(tester);
}

Future<void> _closePanes(WidgetTester tester) async {
  await _disposeHomePage(tester);
  await tester.pump(const Duration(seconds: 5));
}

List<TranscriptSegment> _dinnerLines() => [
      for (final (i, (user, text)) in const [
        (true, 'So the plan is to walk first and eat after, if the table works out.'),
        (false, 'Right, I will call them before noon. If they cannot take six, we go to the noodle place.'),
        (true, 'Perfect. I can bring the car around at nine, from the north entrance.'),
        (false, 'Then everyone brings their own water, and we decide the evening after lunch.'),
      ].indexed)
        TranscriptSegment(
          id: 'dinner-$i',
          text: text,
          speaker: user ? 'SPEAKER_00' : 'SPEAKER_01',
          isUser: user,
          personId: null,
          start: i * 9,
          end: i * 9 + 8,
          translations: [],
        ),
    ];

/// The sample feed with a transcript in the newest one, so its page offers Ask Omi.
List<ServerConversation> _talkedConversations() {
  final [first, ...rest] = _longConversations();
  return [
    ServerConversation(
      id: first.id,
      createdAt: first.createdAt,
      startedAt: first.startedAt,
      finishedAt: first.finishedAt,
      structured: first.structured,
      transcriptSegments: _dinnerLines(),
      status: first.status,
    ),
    ...rest,
  ];
}

List<ServerMessage> _dinnerChat() => [
      ServerMessage('m1', DateTime(2026, 12, 24, 11, 17), 'What did we decide about dinner?', MessageSender.human,
          MessageType.text, null, false, [], [], []),
      ServerMessage(
          'm2',
          DateTime(2026, 12, 24, 11, 18),
          'Dinner is at seven, if the table for six is confirmed by noon.\n\nIf it is not, you go to the noodle '
              'place next to the station.',
          MessageSender.ai,
          MessageType.text,
          null,
          false,
          [],
          [],
          []),
    ];

/// A long title and summary, so a page that ran under the clock would show it.
List<ServerConversation> _longConversations() {
  final [first, ...rest] = sampleHomeConversations();
  return [
    ServerConversation(
      id: first.id,
      createdAt: first.createdAt,
      startedAt: first.startedAt,
      finishedAt: first.finishedAt,
      structured: Structured(
        'Dinner, a Mall Walk, and Everything We Still Have to Decide About the Trip Tomorrow',
        'The group settled the morning and left the evening open. The walk starts at nine from the north '
            'entrance, and everyone brings their own water. Dinner depends on whether the table for six is '
            'confirmed by noon; if it is not, the second choice is the noodle place next to the station.',
        emoji: '🍽️',
        category: 'work',
      ),
      status: ConversationStatus.completed,
    ),
    ...rest,
  ];
}

/// Stands in for what iOS draws over the app: island, clock and signal ring, at the places measured
/// on an iPhone Duo. Only there to be looked at in the renders.
class _SystemColumn extends CustomPainter {
  const _SystemColumn(this.padding, this.color);

  final EdgeInsets padding;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    if (padding.horizontal == 0) return;
    final x = padding.right > 0 ? size.width - 48.5 : 48.5;
    // The closed screen has only a camera above its clock.
    final up = size.width < 480 ? 92.0 : 0.0;
    canvas.drawRRect(
      RRect.fromRectAndRadius(
          Rect.fromCenter(center: Offset(x, up > 0 ? 44 : 86), width: 37, height: up > 0 ? 37 : 122),
          const Radius.circular(19)),
      Paint()..color = const Color(0xFF3A3A3C),
    );
    final clock = TextPainter(
      textDirection: TextDirection.ltr,
      text: TextSpan(
          text: '11:18',
          style: TextStyle(fontFamily: 'SF Pro Display', fontSize: 17, fontWeight: FontWeight.w600, color: color)),
    )..layout();
    clock.paint(canvas, Offset(x - clock.width / 2, 170 - up));
    canvas.drawCircle(
        Offset(x, 222 - up),
        20,
        Paint()
          ..color = color
          ..style = PaintingStyle.stroke
          ..strokeWidth = 3);
    clock.dispose();
  }

  @override
  bool shouldRepaint(_SystemColumn oldDelegate) => oldDelegate.padding != padding || oldDelegate.color != color;
}

/// The page starts right at the top safe area, with no empty bar above it.
void _expectNoBarOnTop(WidgetTester tester, Finder page) {
  final tops = [for (final rect in _painted(tester, page)) rect.top];
  expect(tops, isNotEmpty);
  expect(tops.reduce(math.min), inInclusiveRange(MediaQuery.paddingOf(tester.element(page)).top, 50));
}

/// All text, icons and fields on screen are inside [clear].
void _expectClear(WidgetTester tester, Rect clear) {
  final painted = _painted(tester, find.byType(MaterialApp));
  expect(painted.length, greaterThan(5));
  for (final rect in painted) {
    expect(rect.left, greaterThanOrEqualTo(clear.left), reason: '$rect');
    expect(rect.right, lessThanOrEqualTo(clear.right), reason: '$rect');
  }
}

/// Where the text (icons are text) under [root] is on the screen.
List<Rect> _painted(WidgetTester tester, Finder root) => [
      for (final element in find.descendant(of: root, matching: find.byType(RichText)).evaluate())
        if (element.renderObject case final RenderBox box when box.hasSize && !box.size.isEmpty)
          MatrixUtils.transformRect(box.getTransformTo(null), Offset.zero & box.size),
    ];

const _surveyTitle = 'Why did you stop wearing your pendant?';
final _surveyPendant = BtDevice(id: 'survey-pendant', name: 'Omi', type: DeviceType.omi, rssi: -55);

void _seedSurveyGap(String uid) {
  SharedPreferencesUtil().btDevice = _surveyPendant;
  PendantAbsence(now: () => DateTime.now().subtract(const Duration(days: 4, hours: 2))).observeAbsence(uid);
}

Future<_SurveyAnalytics> _mountHomeForSurvey(WidgetTester tester) async {
  PromptQueue.instance.reset();
  AnalyticsManager.resetForTesting();
  addTearDown(PromptQueue.instance.reset);
  addTearDown(AnalyticsManager.resetForTesting);
  tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  PackageInfo.setMockInitialValues(
    appName: 'Omi Test',
    packageName: 'com.omi.test',
    version: '1.0.0',
    buildNumber: '1',
    buildSignature: '',
  );
  await _pumpHomePage(tester);
  final analytics = _SurveyAnalytics();
  AnalyticsManager.configure(analytics);
  await AnalyticsManager.init();
  return analytics;
}

Future<void> _runHomeStartupPrompts(WidgetTester tester) async {
  await tester.pump(const Duration(seconds: 2));
  await tester.pumpAndSettle();
}

UserSubscriptionResponse _surveySubscription(PlanType plan, {MonthlyMove? move}) => UserSubscriptionResponse(
      monthlyMove: move,
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
    );

class _SurveyAnalytics implements AnalyticsAdapter {
  final answers = <Map<String, Object>>[];

  @override
  bool get isInitialized => true;

  @override
  Future<void> init() async {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    if (eventName == 'Pendant Stop Question Answered' && properties != null) answers.add(Map.of(properties));
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

Future<void> _disposeHomePage(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 900));
}

Future<void> _pumpHomePage(WidgetTester tester) async {
  _stubPlugins();
  await installCrashlyticsRecorder();
  await tester.runAsync(() async {
    await JourneyHermeticBoot.start(
      extraPrefs: {'onboardingCompleted': true, 'aiConsentGiven': true},
    );
    try {
      await ServiceManager.init();
    } catch (_) {}
  });
  addTearDown(JourneyHermeticBoot.stop);

  await JourneyHermeticBoot.pumpPage(tester, page: const HomePage(), providers: _homeProviders());
}

List<SingleChildWidget> _homeProviders() {
  return [
    ChangeNotifierProvider(create: (_) => AuthenticationProvider(initializeListeners: false)),
    ChangeNotifierProvider(create: (_) => CaptureProvider(localSegmentStore: LocalSegmentStore.disabled())),
    ChangeNotifierProvider(create: (_) => LocalRecordingsProvider(initialize: false)),
    ChangeNotifierProvider(
      create: (_) => DeviceProvider(
        bleDiagnosticsLoader: (_) async => throw StateError('fixture: BLE diagnostics unused'),
        findDeviceRunner: (_) async => false,
      ),
    ),
    ChangeNotifierProvider(create: (_) => AnnouncementProvider()),
    ChangeNotifierProvider(create: (_) => ActionItemsProvider()),
    ChangeNotifierProvider(create: (_) => SyncProvider(startBackgroundSync: false)),
    ChangeNotifierProvider(create: (_) => TaskIntegrationProvider()),
    ChangeNotifierProvider(create: (_) => PhoneCallProvider.forTesting()),
    ChangeNotifierProvider(create: (_) => GoalsProvider()),
    ChangeNotifierProxyProvider<AppProvider, AddAppProvider>(
      create: (_) => AddAppProvider(),
      update: (_, app, previous) => (previous?..setAppProvider(app)) ?? (AddAppProvider()..setAppProvider(app)),
    ),
    ChangeNotifierProvider(
      create: (_) =>
          UserProvider(privateCloudSyncFetcher: () async => false, privateCloudSyncSetter: (_) async => true),
    ),
    ChangeNotifierProvider(create: (_) => MemoriesProvider()),
    ChangeNotifierProvider(create: (_) => PeopleProvider()),
    ChangeNotifierProvider(create: (_) => LocaleProvider()),
    // Home embeds the conversation list; its speaker-tag card fetches through this seam, so no I/O.
    ChangeNotifierProvider(
      create: (_) => SpeakerTagPromptsProvider(
        fetchPrompts: () async => const ApiSuccess(GeneratedSpeakerTagPromptsResponse()),
      ),
    ),
  ];
}

void _stubPlugins() {
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const channels = [
    'flutter_foreground_task/methods',
    'flutter.baseflow.com/geolocator',
    'flutter.baseflow.com/permissions/methods',
    'dev.fluttercommunity.plus/connectivity',
    'dev.fluttercommunity.plus/connectivity_status',
    'xyz.luan/audioplayers',
    'plugins.flutter.io/path_provider',
    'plugins.flutter.io/shared_preferences',
    'plugins.flutter.io/firebase_messaging',
    'com.omi/phone_calls',
    'com.omi/phone_calls/events',
  ];
  for (final name in channels) {
    messenger.setMockMethodCallHandler(MethodChannel(name), (call) async {
      switch (call.method) {
        case 'check':
          return ['wifi'];
        case 'checkPermission':
        case 'checkServiceStatus':
          return 1;
        case 'checkPermissionStatus':
          return 0;
        case 'getAll':
          return <String, Object>{};
        case 'getApplicationDocumentsDirectory':
        case 'getTemporaryDirectory':
        case 'getApplicationSupportDirectory':
          return '/tmp/omi-home-announcement-timer';
        default:
          return null;
      }
    });
  }
  messenger.setMockStreamHandler(
    const EventChannel('com.omi/phone_calls/events'),
    MockStreamHandler.inline(onListen: (args, sink) {}, onCancel: (args) {}),
  );
}

class _NudgeUser extends Fake implements User {
  @override
  String get uid => 'fixture-1';
  @override
  bool get isAnonymous => false;
  @override
  UserMetadata get metadata => UserMetadata(1700000000000, null);
  @override
  String get displayName => 'Taylor';
  @override
  String get email => 'taylor@example.test';
}

class _NudgeAnalytics extends _SurveyAnalytics
    implements AnalyticsFeatureFlagAdapter, AnalyticsBooleanFlagAdapter, AnalyticsDeliveryAdapter {
  final events = <String, Map<String, Object>>{};

  @override
  Future<void> deliver({required String eventName, required Map<String, Object> properties}) async {
    events[eventName] = properties;
  }

  @override
  Future<bool> reloadFeatureFlags() async => true;

  @override
  bool isBooleanFeatureEnabledCached(String key) => key == 'pendant-reconnect-nudge';

  @override
  Future<bool> isBooleanFeatureEnabled(String key) async => isBooleanFeatureEnabledCached(key);

  @override
  Future<bool> isFeatureEnabled(String key) async => false;

  @override
  Future<String?> getFeatureFlagVariant(String key) async => null;

  @override
  Future<Object?> getFeatureFlagPayload(String key) async => null;
}
