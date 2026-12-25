// Every Pro moment on its real screen: the tap opens the offer, and after the reader closes it the
// action they tapped for happens, as it does without the offer.
// `--dart-define=OMI_RENDER_OUTPUT=<dir>` also writes each screen before and after the tap.
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nested/nested.dart';
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/http/api/task_integrations.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/action_items/action_items_page.dart';
import 'package:omi/pages/action_items/services/action_item_export_service.dart';
import 'package:omi/pages/action_items/widgets/task_selection_action_bar.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/apps/widgets/capability_apps_page.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_tabs.dart';
import 'package:omi/pages/conversation_detail/widgets/create_template_bottom_sheet.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/phone_calls/phone_setup_intro_page.dart';
import 'package:omi/pages/phone_calls/phone_setup_number_page.dart';
import 'package:omi/pages/settings/daily_summary_detail_page.dart';
import 'package:omi/pages/settings/device_calendar_detail_page.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/prompts/prompt_queue.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart' show ConversationTab;

import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../../integration_test/visual_audit/scenarios/capture.dart' show AuditCaptureProvider, AuditLive;
import '../helpers/home_fixture_env.dart';
import '../helpers/render_shells.dart';
import '../helpers/reprocess_fakes.dart';
import '../support/pro_moment_fixture.dart';

class _Temp extends PathProviderPlatform {
  _Temp(this.path);
  final String path;
  @override
  Future<String> getTemporaryPath() async => path;
}

class _Files extends FilePicker {
  int picks = 0;
  @override
  Future<FilePickerResult?> pickFiles({
    String? dialogTitle,
    String? initialDirectory,
    FileType type = FileType.any,
    List<String>? allowedExtensions,
    Function(FilePickerStatus)? onFileLoading,
    bool allowCompression = true,
    int compressionQuality = 30,
    bool allowMultiple = false,
    bool withData = false,
    bool withReadStream = false,
    bool lockParentWindow = false,
    bool readSequential = false,
  }) async {
    picks++;
    return null;
  }
}

class _InertAddApp extends AddAppProvider {
  @override
  Future init({bool presetForConversationAnalysis = false, bool presetExternalIntegration = false}) async {}
}

class _NoChatApps extends MessagingChannelsProvider {
  _NoChatApps() : super(readLocalFlag: (_) => false);
  @override
  Future<void> load() async {}
}

class _IdleDevice extends AuditDeviceProvider {
  @override
  bool get isFirmwareUpdateInProgress => false;
}

class _IdleCapture extends AuditCaptureProvider {
  _IdleCapture() : super(AuditLive.idle);
  @override
  bool get pendantResumedByHand => false;
}

final _maya = Person(id: 'maya', name: 'Maya', createdAt: DateTime(2026), updatedAt: DateTime(2026));

TranscriptSegment _line(String id, int speaker, String text, double start) => TranscriptSegment(
      id: id,
      text: text,
      speaker: 'SPEAKER_0$speaker',
      speakerId: speaker,
      isUser: false,
      personId: null,
      start: start,
      end: start + 5,
      translations: const [],
    );

ServerConversation _conversation() => ServerConversation(
      id: 'c1',
      createdAt: DateTime(2026, 12, 21, 9, 30),
      startedAt: DateTime(2026, 12, 21, 9, 30),
      finishedAt: DateTime(2026, 12, 21, 9, 54),
      structured: Structured(
        'Planning the spring workshop',
        'The workshop moves to the second week of April, in the larger room. Invitations go out on '
            'Friday, once the agenda is final.',
        emoji: '🗓️',
        category: 'work',
      ),
      status: ConversationStatus.completed,
      transcriptSegments: [
        _line('a', 1, 'Can we move the workshop to the second week of April?', 0),
        _line('b', 2, 'Yes, the larger room is free then.', 6),
        _line('c', 1, 'Great. I will finish the agenda and send the invitations on Friday.', 12),
      ],
    );

/// Text that names no font is drawn in the system font on a phone and as boxes by the test engine.
void _nameFont(RenderObject object, TargetPlatform platform) {
  if (object is RenderParagraph && object.text is TextSpan) {
    final span = object.text as TextSpan;
    if (span.style?.fontFamily == null) {
      object.text = TextSpan(
        text: span.text,
        style: (span.style ?? const TextStyle())
            .copyWith(fontFamily: platform == TargetPlatform.iOS ? 'SF Pro Display' : 'Roboto'),
        children: span.children,
        recognizer: span.recognizer,
        semanticsLabel: span.semanticsLabel,
      );
    }
  }
  object.visitChildren((child) => _nameFont(child, platform));
}

final _recap = DailySummary.fromJson({
  'id': 's1',
  'date': '2026-12-21',
  'created_at': '2026-12-22T03:00:00Z',
  'headline': 'The workshop has a date',
  'overview': 'The spring workshop moves to the second week of April, in the larger room. '
      'The agenda comes first, then the invitations.',
  'day_emoji': '',
  'stats': {'total_conversations': 4, 'total_duration_minutes': 96, 'action_items_count': 3},
  'highlights': <Object>[],
  'action_items': <Object>[],
});

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late UsageProvider usage;
  late List<String> assigned;
  late int regenerations;
  late List<MethodCall> shares;
  late Directory temp;
  late String offeredMoment;
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const share = MethodChannel('dev.fluttercommunity.plus/share');

  setUpAll(() async {
    await loadFonts();
    Env.init(HomeFixtureEnv());
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'reader', 'onboardingCompleted': true});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    PaywallPacing.resetSession();
    PaywallRouter.resetProMoments();
    usage = UsageProvider(availablePlansRequest: () async => proMomentPrices)..debugSetSubscription(proMomentReader());
    assigned = [];
    regenerations = 0;
    shares = [];
    messenger.setMockMethodCallHandler(share, (call) async {
      shares.add(call);
      return 'dev.fluttercommunity.plus/share/success';
    });
    temp = Directory.systemTemp.createTempSync('pro-moment-');
    final paths = PathProviderPlatform.instance;
    PathProviderPlatform.instance = _Temp(temp.path);
    addTearDown(() {
      PathProviderPlatform.instance = paths;
      messenger.setMockMethodCallHandler(share, null);
      temp.deleteSync(recursive: true);
      PromptQueue.instance.reset();
    });
  });

  Future<void> pump(WidgetTester tester, Widget page, {List<SingleChildWidget> providers = const []}) async {
    await tester.runAsync(() => assignProMoments('test'));
    await pumpRenderApp(tester, page, brightness: Brightness.light, platform: defaultTargetPlatform, providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ChangeNotifierProvider<CaptureProvider>(create: (_) => _IdleCapture()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => _IdleDevice()),
      ...providers,
    ]);
  }

  Future<void> shot(WidgetTester tester, String name) async {
    if (omiRenderOutput.isNotEmpty) {
      _nameFont(tester.binding.rootElement!.renderObject!, defaultTargetPlatform);
      await tester.pump();
    }
    await captureRenderFrame(tester, '$name-${defaultTargetPlatform.name.toLowerCase()}', pixelRatio: 2);
  }

  /// The offer is on screen and the tapped action has not happened yet; then the reader closes it.
  Future<void> offered(WidgetTester tester, String moment) async {
    await settleRenderFrames(tester, frames: 14);
    expect(find.byType(TrialPaywallPage), findsOneWidget, reason: moment);
    offeredMoment = moment;
    await shot(tester, '$moment-2-after');
  }

  Future<void> close(WidgetTester tester) async {
    Navigator.of(tester.element(find.byType(TrialPaywallPage))).pop(false);
    await settleRenderFrames(tester, frames: 10);
    expect(find.byType(TrialPaywallPage), findsNothing);
    await shot(tester, '$offeredMoment-3-closed');
  }

  Future<void> end(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  }

  Future<void> openConversation(WidgetTester tester, {ConversationTab? tab}) async {
    final item = _conversation();
    final apps = AppProvider();
    final conversations = ConversationProvider(isSignedIn: () => false)
      ..conversations = [item]
      ..conversationDetailsFetcherOverride = (_) async => item;
    final detail = ConversationDetailProvider(
      assignSpeaker: (_, ids, {isUser, personId, speakerId}) async {
        assigned.add('$personId:${ids.join(',')}');
        return true;
      },
      reprocess: conversationReprocess((id, {appId, requireSpeakerReceipt = false}) async {
        regenerations++;
        return item;
      }),
      fetchConversation: (_) async => item,
      fetchEnabledSummaryApps: () async => [],
      fetchSuggestedSummaryApps: (_) async => [],
    )..setProviders(apps, conversations);
    detail.setCachedConversation(item);
    await pump(tester, ConversationDetailPage(conversation: item, initialTab: tab), providers: [
      ChangeNotifierProvider<AppProvider>.value(value: apps),
      ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
      ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
      ChangeNotifierProvider<PeopleProvider>.value(
        value: PeopleProvider(loadPeople: () async => PeopleListResponse(people: [_maya]))..people = [_maya],
      ),
    ]);
  }

  Future<void> openMenu(WidgetTester tester) async {
    await tester.tap(find.byKey(const Key('conversation_more')));
    await settleRenderFrames(tester);
  }

  const phones = TargetPlatformVariant({TargetPlatform.iOS, TargetPlatform.android});

  testWidgets('speaker_naming: the name is saved, and the offer comes after it', (tester) async {
    await openConversation(tester, tab: ConversationTab.transcript);
    await tester.tap(find.bySemanticsLabel('Identify speaker').first);
    await settleRenderFrames(tester);
    await tester.tap(find.byKey(const Key('tag_speaker_person_maya')));
    await settleRenderFrames(tester);
    await shot(tester, '01-speaker_naming-1-before');
    await tester.tap(find.text('Save'));
    await offered(tester, '01-speaker_naming');
    expect(assigned.single, startsWith('maya:'));
    final saved = find.textContaining('Renamed 1 line');
    expect(saved, findsNothing, reason: 'the message of the save does not cover the offer');
    await close(tester);
    expect(saved, findsOneWidget);
    expect(find.text('Maya'), findsWidgets);
    await end(tester);
  }, variant: phones);

  testWidgets('phone_calls: the number setup opens', (tester) async {
    await pump(tester, const PhoneSetupIntroPage());
    await shot(tester, '02-phone_calls-1-before');
    await tester.tap(find.text('Get Started'));
    await offered(tester, '02-phone_calls');
    expect(find.byType(PhoneSetupNumberPage, skipOffstage: false), findsNothing);
    await close(tester);
    expect(find.byType(PhoneSetupNumberPage), findsOneWidget);
    await end(tester);
  }, variant: phones);

  for (final (label, page) in [
    ('All Templates', CapabilityAppsPage),
    ('Create Custom Template', CreateTemplateBottomSheet)
  ]) {
    testWidgets('summary_template: $label opens', (tester) async {
      await openConversation(tester);
      await openMenu(tester);
      await tester.tap(find.text('Summary Template'));
      await settleRenderFrames(tester, frames: 10);
      if (page == CapabilityAppsPage) await shot(tester, '03-summary_template-1-before');
      await tester.tap(find.text(label));
      await offered(tester, page == CapabilityAppsPage ? '03-summary_template' : '03-summary_template-create');
      expect(find.byType(page, skipOffstage: false), findsNothing);
      await close(tester);
      expect(find.byType(page), findsOneWidget);
      await end(tester);
    }, variant: phones);
  }

  testWidgets('regenerate_summary: the first time without the offer, then it runs after the offer', (tester) async {
    await openConversation(tester);
    await openMenu(tester);
    await tester.tap(find.text('Reprocess'));
    await settleRenderFrames(tester, frames: 14);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(regenerations, 1);
    await openMenu(tester);
    await shot(tester, '04-regenerate_summary-1-before');
    await tester.tap(find.text('Reprocess'));
    await offered(tester, '04-regenerate_summary');
    expect(regenerations, 1);
    await close(tester);
    expect(regenerations, 2);
    await end(tester);
  }, variant: phones);

  testWidgets('export: the share sheet gets the transcript file', (tester) async {
    await openConversation(tester);
    await openMenu(tester);
    await shot(tester, '05-export-1-before');
    await tester.tap(find.text('Export Transcript'));
    await offered(tester, '05-export');
    expect(shares, isEmpty);
    await tester.runAsync(() async {
      Navigator.of(tester.element(find.byType(TrialPaywallPage))).pop(false);
      // Writing the file needs real time.
      for (var i = 0; i < 500 && shares.isEmpty; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 20));
        await tester.pump(const Duration(milliseconds: 50));
      }
    });
    expect(shares, hasLength(1));
    expect(shares.single.arguments.toString(), contains('Planning the spring workshop.txt'));
    await end(tester);
  }, variant: phones);

  testWidgets('chat_attachment: the file picker opens', (tester) async {
    final files = _Files();
    FilePicker.platform = files;
    await pump(tester, const Scaffold(body: SizedBox.expand()));
    openChatSheet(tester.element(find.byType(Scaffold).first), const ChatPage(isPivotBottom: false)).ignore();
    await settleRenderFrames(tester);
    await tester.tap(find.bySemanticsLabel('Add attachment'));
    await settleRenderFrames(tester);
    await shot(tester, '06-chat_attachment-1-before');
    await tester.tap(find.text('Choose File'));
    await offered(tester, '06-chat_attachment');
    expect(files.picks, 0);
    await close(tester);
    expect(files.picks, 1);
    await end(tester);
  }, variant: phones);

  testWidgets('task_integration: the selected task is exported', (tester) async {
    final writes = <TaskIntegrationApp>[];
    final tasks = ActionItemsProvider(
      getActionItems: ({
        int limit = 50,
        int offset = 0,
        bool? completed,
        String? conversationId,
        DateTime? startDate,
        DateTime? endDate,
        DateTime? dueStartDate,
        DateTime? dueEndDate,
      }) async =>
          const ActionItemsResponse(actionItems: [
        ActionItemWithMetadata(id: 't1', description: 'Finish the workshop agenda', completed: false),
        ActionItemWithMetadata(id: 't2', description: 'Book the larger room', completed: false),
        ActionItemWithMetadata(id: 't3', description: 'Send the invitations on Friday', completed: false),
      ]),
      exportActionItem: (item, app) async {
        writes.add(app);
        return ExportResult.success;
      },
    );
    await tasks.ensureLoaded();
    tasks.startSelectionWithItem('t1');
    final apps = TaskIntegrationProvider(
      supportsAppleReminders: true,
      readApplePermission: () async => true,
      fetchStatus: () async => TaskIntegrationsResponse(defaultApp: 'todoist', integrations: {
        'todoist': {'connected': true},
      }),
    );
    await apps.loadFromBackend();
    await pump(
      tester,
      const Stack(children: [
        HomeRenderShell(tasks: ActionItemsPage(), requestInitialLoad: false),
        Positioned(
          left: 0,
          right: 0,
          bottom: 0,
          child: Material(type: MaterialType.transparency, child: TaskSelectionActionBar()),
        ),
      ]),
      providers: [
        ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks),
        ChangeNotifierProvider<TaskIntegrationProvider>.value(value: apps),
        ChangeNotifierProvider<HomeProvider>(create: (_) => HomeProvider()..setIndex(HomeProvider.tasksTab)),
      ],
    );
    await shot(tester, '07-task_integration-1-before');
    await tester.tap(find.text('Export · 1'));
    await offered(tester, '07-task_integration');
    expect(writes, isEmpty);
    await close(tester);
    expect(writes, [TaskIntegrationApp.todoist]);
    await end(tester);
  }, variant: phones);

  testWidgets('calendar: the calendar page opens', (tester) async {
    await pump(tester, const IntegrationsPage(), providers: [
      ChangeNotifierProvider<IntegrationProvider>.value(
        value: IntegrationProvider(
          fetchStatus: (key) async => IntegrationResponse(appKey: key, connected: false),
          persistPref: (_, __) async {},
        ),
      ),
      ChangeNotifierProvider<AddAppProvider>(create: (_) => _InertAddApp()),
      ChangeNotifierProvider<MessagingChannelsProvider>(create: (_) => _NoChatApps()),
    ]);
    await settleRenderFrames(tester, frames: 20);
    await shot(tester, '08-calendar-1-before');
    await tester
        .tap(find.text(defaultTargetPlatform == TargetPlatform.iOS ? 'Apple Calendar' : 'Device Calendar').first);
    await offered(tester, '08-calendar');
    expect(find.byType(DeviceCalendarDetailPage, skipOffstage: false), findsNothing);
    await close(tester);
    expect(find.byType(DeviceCalendarDetailPage), findsOneWidget);
    await end(tester);
  }, variant: phones);

  testWidgets('daily_recap: leaving the recap goes back first, and the offer comes on the page behind', (tester) async {
    await pump(tester, const HomeRenderShell(requestInitialLoad: false), providers: [
      ChangeNotifierProvider<ConversationProvider>.value(value: seededHomeConversationProvider()),
    ]);
    globalNavigatorKey.currentState!.push(MaterialPageRoute<void>(
      builder: (_) => DailySummaryDetailPage(
        summaryId: 's1',
        summary: _recap,
        loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
      ),
    ));
    await settleRenderFrames(tester, frames: 14);
    await shot(tester, '09-daily_recap-1-before');
    await globalNavigatorKey.currentState!.maybePop();
    await offered(tester, '09-daily_recap');
    expect(find.byType(DailySummaryDetailPage, skipOffstage: false), findsNothing);
    await close(tester);
    expect(find.byType(HomeRenderShell), findsOneWidget);
    await end(tester);
  }, variant: phones);

  testWidgets('transcript_tab: a summary the page opens by itself brings no offer', (tester) async {
    await openConversation(tester, tab: ConversationTab.transcript);
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 3100)));
    final tabs = tester.widget<ConversationDetailTabs>(find.byType(ConversationDetailTabs));
    tabs.controller.animateTo(ConversationTab.values.length - 1 - tabs.controller.index);
    await settleRenderFrames(tester, frames: 14);
    expect(tester.state<ConversationDetailPageState>(find.byType(ConversationDetailPage)).selectedTab,
        ConversationTab.summary);
    expect(find.byType(TrialPaywallPage), findsNothing);
    await end(tester);
  });

  testWidgets('transcript_tab: the summary is shown, and the offer comes over it', (tester) async {
    await openConversation(tester, tab: ConversationTab.transcript);
    // Reading for three seconds is measured on the real clock.
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 3100)));
    await shot(tester, '10-transcript_tab-1-before');
    await tester.tap(find.text('Summary').first);
    await offered(tester, '10-transcript_tab');
    await close(tester);
    expect(tester.state<ConversationDetailPageState>(find.byType(ConversationDetailPage)).selectedTab,
        ConversationTab.summary);
    expect(find.textContaining('second week of April, in the larger room', findRichText: true), findsWidgets);
    await end(tester);
  }, variant: phones);
}
