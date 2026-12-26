// Every Pro moment on its real screen: the tap opens the offer, and after the reader closes it the
// action they tapped for happens, as it does without the offer. Where that action cannot happen
// (no target, no permission, nothing to work on, a failed save) there is no offer and it is not used up.
// `--dart-define=OMI_RENDER_OUTPUT=<dir>` also writes each screen before and after the tap.
import 'dart:async';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker_platform_interface/image_picker_platform_interface.dart';
import 'package:nested/nested.dart';
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';
import 'package:permission_handler/permission_handler.dart';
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
import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/pages/phone_calls/phone_calls_feature.dart';
import 'package:omi/pages/phone_calls/phone_setup_intro_page.dart';
import 'package:omi/pages/phone_calls/phone_setup_number_page.dart';
import 'package:omi/pages/settings/daily_summary_detail_page.dart';
import 'package:omi/pages/settings/device_calendar_detail_page.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/integrations/apple_reminders_service.dart';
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

/// Photos and the camera: counts how often they open.
class _Photos extends ImagePickerPlatform {
  int opened = 0;
  @override
  Future<List<XFile>> getMedia({required MediaOptions options}) async {
    opened++;
    return [];
  }

  @override
  Future<XFile?> getImageFromSource({
    required ImageSource source,
    ImagePickerOptions options = const ImagePickerOptions(),
  }) async {
    opened++;
    return null;
  }
}

class _Reminders implements AppleRemindersService {
  _Reminders({required this.has, this.grants = false});
  final bool has;
  final bool grants;
  @override
  bool get isAvailable => true;
  @override
  Future<bool> hasPermission() async => has;
  @override
  Future<bool> requestPermission() async => grants;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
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

ServerConversation _conversation({
  String id = 'c1',
  String? overview,
  List<String>? words,
  String? transcriptionWait,
  bool locked = false,
  ConversationStatus status = ConversationStatus.completed,
}) =>
    ServerConversation(
      id: id,
      isLocked: locked,
      createdAt: DateTime(2026, 12, 21, 9, 30),
      startedAt: DateTime(2026, 12, 21, 9, 30),
      finishedAt: DateTime(2026, 12, 21, 9, 54),
      structured: Structured(
        'Planning the spring workshop',
        overview ??
            'The workshop moves to the second week of April, in the larger room. Invitations go out on '
                'Friday, once the agenda is final.',
        emoji: '🗓️',
        category: 'work',
      ),
      status: status,
      transcriptionWait: transcriptionWait,
      transcriptSegments: [
        for (final (i, text) in (words ?? const <String>[]).indexed) _line('w$i', 1, text, i * 6),
        if (words == null) ...[
          _line('a', 1, 'Can we move the workshop to the second week of April?', 0),
          _line('b', 2, 'Yes, the larger room is free then.', 6),
          _line('c', 1, 'Great. I will finish the agenda and send the invitations on Friday.', 12),
        ],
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

DailySummary _recap({String? overview}) => DailySummary.fromJson({
      'id': 's1',
      'date': '2026-12-21',
      'created_at': '2026-12-22T03:00:00Z',
      'headline': 'The workshop has a date',
      'overview': overview ??
          'The spring workshop moves to the second week of April, in the larger room. '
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
  late FakeProMomentConnection connection;
  late PermissionStatus permission;
  late List<int> permissionReads;
  late String? arm;
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const share = MethodChannel('dev.fluttercommunity.plus/share');
  const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');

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
    connection = FakeProMomentConnection();
    permission = PermissionStatus.denied;
    permissionReads = [];
    arm = 'test';
    messenger.setMockMethodCallHandler(share, (call) async {
      shares.add(call);
      return 'dev.fluttercommunity.plus/share/success';
    });
    messenger.setMockMethodCallHandler(permissions, (call) async {
      if (call.method != 'checkPermissionStatus') return null;
      permissionReads.add(call.arguments as int);
      return permission.index;
    });
    temp = Directory.systemTemp.createTempSync('pro-moment-');
    final paths = PathProviderPlatform.instance;
    PathProviderPlatform.instance = _Temp(temp.path);
    addTearDown(() {
      PathProviderPlatform.instance = paths;
      messenger.setMockMethodCallHandler(share, null);
      messenger.setMockMethodCallHandler(permissions, null);
      ValueMomentPaywall.phoneCallsVisible = PhoneCallsFeature.visible;
      temp.deleteSync(recursive: true);
      PromptQueue.instance.reset();
    });
  });

  Future<void> pump(WidgetTester tester, Widget page, {List<SingleChildWidget> providers = const []}) async {
    await tester.runAsync(() => assignProMoments(arm));
    await pumpRenderApp(tester, page, brightness: Brightness.light, platform: defaultTargetPlatform, providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ChangeNotifierProvider<CaptureProvider>(create: (_) => _IdleCapture()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => _IdleDevice()),
      ChangeNotifierProvider<ConnectivityProvider>.value(value: connection),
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

  /// The tap did what it does today: no offer, and the moment is still there for another time.
  Future<void> notOffered(WidgetTester tester, {String? reason}) async {
    await settleRenderFrames(tester, frames: 14);
    expect(find.byType(TrialPaywallPage), findsNothing, reason: reason);
    expect(SharedPreferencesUtil().getStringList('proMomentsShown:reader'), isEmpty, reason: reason);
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

  Future<void> openConversation(WidgetTester tester,
      {ConversationTab? tab, ServerConversation? conversation, bool speakerSaves = true, Future<void>? saving}) async {
    final item = conversation ?? _conversation();
    final apps = AppProvider();
    final conversations = ConversationProvider(isSignedIn: () => false)
      ..conversations = [item]
      ..conversationDetailsFetcherOverride = (_) async => item;
    final detail = ConversationDetailProvider(
      assignSpeaker: (_, ids, {isUser, personId, speakerId}) async {
        assigned.add('$personId:${ids.join(',')}');
        await saving;
        return speakerSaves;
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

  testWidgets('speaker_naming: a name that was not saved brings no offer', (tester) async {
    await openConversation(tester, tab: ConversationTab.transcript, speakerSaves: false);
    await tester.tap(find.bySemanticsLabel('Identify speaker').first);
    await settleRenderFrames(tester);
    await tester.tap(find.byKey(const Key('tag_speaker_person_maya')));
    await settleRenderFrames(tester);
    await tester.tap(find.text('Save'));
    await notOffered(tester);
    expect(assigned.single, startsWith('maya:'));
    await end(tester);
  });

  testWidgets('phone_calls: while the feature is hidden the number setup opens at once', (tester) async {
    await pump(tester, const PhoneSetupIntroPage());
    await tester.tap(find.text('Get Started'));
    await notOffered(tester);
    expect(find.byType(PhoneSetupNumberPage), findsOneWidget);
    await end(tester);
  }, variant: phones);

  testWidgets('phone_calls: once the feature is visible the number setup opens after the offer', (tester) async {
    ValueMomentPaywall.phoneCallsVisible = true;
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

  for (final (what, conversation) in [
    ('without a transcript', _conversation(words: const [])),
    ('that is not transcribed yet', _conversation(transcriptionWait: 'overdue')),
    ('that is locked', _conversation(locked: true)),
    ('that is only on this phone', _conversation(id: 'ondevice-1')),
  ]) {
    testWidgets('regenerate_summary: a conversation $what brings no offer and is not counted', (tester) async {
      await openConversation(tester, conversation: conversation);
      for (var i = 0; i < 2; i++) {
        await openMenu(tester);
        await tester.tap(find.text('Reprocess'));
        await notOffered(tester);
      }
      expect(ValueMomentPaywall.regeneratedBefore(), isFalse);
      await end(tester);
    });
  }

  testWidgets('regenerate_summary: while a name is still being saved there is no offer and no count', (tester) async {
    final saving = Completer<void>();
    await openConversation(tester, tab: ConversationTab.transcript, saving: saving.future);
    await tester.tap(find.bySemanticsLabel('Identify speaker').first);
    await settleRenderFrames(tester);
    await tester.tap(find.byKey(const Key('tag_speaker_person_maya')));
    await settleRenderFrames(tester);
    await tester.tap(find.text('Save'));
    await settleRenderFrames(tester);
    for (var i = 0; i < 2; i++) {
      await openMenu(tester);
      await tester.tap(find.text('Reprocess'));
      await notOffered(tester);
    }
    expect(regenerations, 0);
    expect(ValueMomentPaywall.regeneratedBefore(), isFalse);
    saving.complete();
    await end(tester);
  });

  /// Writing the transcript file needs real time.
  Future<void> waitFor(WidgetTester tester, bool Function() done) => tester.runAsync(() async {
        for (var i = 0; i < 500 && !done(); i++) {
          await Future<void>.delayed(const Duration(milliseconds: 20));
          await tester.pump(const Duration(milliseconds: 50));
        }
      });

  testWidgets('export: a transcript without words is shared without an offer', (tester) async {
    await openConversation(tester, conversation: _conversation(words: const [' ']));
    await openMenu(tester);
    await tester.tap(find.text('Export Transcript'));
    await waitFor(tester, () => shares.isNotEmpty);
    expect(shares, hasLength(1));
    await notOffered(tester);
    await end(tester);
  });

  testWidgets('export: a file that cannot be written says so, without an offer', (tester) async {
    // A file where the folder would go.
    PathProviderPlatform.instance = _Temp((File('${temp.path}/taken')..createSync()).path);
    await openConversation(tester);
    await openMenu(tester);
    await tester.tap(find.text('Export Transcript'));
    final failed = find.text('Export failed. Please try again.');
    await waitFor(tester, () => failed.evaluate().isNotEmpty);
    expect(failed, findsOneWidget);
    await notOffered(tester);
    expect(shares, isEmpty);
    await end(tester);
  });

  testWidgets('export: the share sheet gets the transcript file', (tester) async {
    await openConversation(tester);
    await openMenu(tester);
    await shot(tester, '05-export-1-before');
    await tester.tap(find.text('Export Transcript'));
    await waitFor(tester, () => find.byType(TrialPaywallPage).evaluate().isNotEmpty);
    await offered(tester, '05-export');
    expect(shares, isEmpty);
    await close(tester);
    await waitFor(tester, () => shares.isNotEmpty);
    expect(shares, hasLength(1));
    expect(shares.single.arguments.toString(), contains('Planning the spring workshop.txt'));
    await end(tester);
  }, variant: phones);

  Future<void> openAttachments(WidgetTester tester) async {
    await pump(tester, const Scaffold(body: SizedBox.expand()));
    openChatSheet(tester.element(find.byType(Scaffold).first), const ChatPage(isPivotBottom: false)).ignore();
    await settleRenderFrames(tester);
    await tester.tap(find.bySemanticsLabel('Add attachment'));
    await settleRenderFrames(tester);
  }

  _Photos photoPicker() {
    final photos = _Photos();
    final real = ImagePickerPlatform.instance;
    ImagePickerPlatform.instance = photos;
    addTearDown(() => ImagePickerPlatform.instance = real);
    return photos;
  }

  testWidgets('chat_attachment: outside the experiment the phone is asked nothing and the camera opens',
      (tester) async {
    final photos = photoPicker();
    arm = null;
    await openAttachments(tester);
    await tester.tap(find.text('Take Photo'));
    await tester.pump();
    expect(permissionReads, isEmpty);
    await notOffered(tester);
    expect(photos.opened, 1);
    await end(tester);
  }, variant: phones);

  for (final label in const ['Photo Library', 'Take Photo']) {
    testWidgets('chat_attachment: $label when the phone refuses access', (tester) async {
      final photos = photoPicker();
      permission = PermissionStatus.permanentlyDenied;
      await openAttachments(tester);
      await tester.tap(find.text(label));
      if (label == 'Take Photo' && defaultTargetPlatform == TargetPlatform.iOS) {
        await notOffered(tester);
        expect(permissionReads, [Permission.camera.value]);
      } else {
        // The photo picker of both systems and Android's camera ask for nothing.
        await offered(tester, 'chat_attachment-$label');
        expect(photos.opened, 0);
        await close(tester);
        expect(permissionReads, isEmpty);
      }
      expect(photos.opened, 1);
      await end(tester);
    }, variant: phones);
  }

  testWidgets('chat_attachment: the file picker opens', (tester) async {
    final files = _Files();
    FilePicker.platform = files;
    await openAttachments(tester);
    await shot(tester, '06-chat_attachment-1-before');
    await tester.tap(find.text('Choose File'));
    await offered(tester, '06-chat_attachment');
    expect(files.picks, 0);
    await close(tester);
    expect(files.picks, 1);
    await end(tester);
  }, variant: phones);

  /// The task list with one task selected; [writes] gets what is exported.
  Future<ActionItemsProvider> openTasks(
    WidgetTester tester,
    List<TaskIntegrationApp> writes, {
    required Future<TaskIntegrationsResponse?> Function() status,
    bool exported = false,
  }) async {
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
          ActionItemsResponse(actionItems: [
        ActionItemWithMetadata(
            id: 't1', description: 'Finish the workshop agenda', completed: false, exported: exported),
        const ActionItemWithMetadata(id: 't2', description: 'Book the larger room', completed: false),
        const ActionItemWithMetadata(id: 't3', description: 'Send the invitations on Friday', completed: false),
      ]),
      exportActionItem: (item, app) async {
        writes.add(app);
        return ExportResult.success;
      },
    );
    await tasks.ensureLoaded();
    tasks.startSelectionWithItem('t1');
    final apps = TaskIntegrationProvider(
      supportsAppleReminders: false,
      fetchStatus: status,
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
    return tasks;
  }

  Future<TaskIntegrationsResponse?> todoist() async => TaskIntegrationsResponse(defaultApp: 'todoist', integrations: {
        'todoist': {'connected': true},
      });

  testWidgets('task_integration: the selected task is exported, once', (tester) async {
    final writes = <TaskIntegrationApp>[];
    await openTasks(tester, writes, status: todoist);
    await shot(tester, '07-task_integration-1-before');
    await tester.tap(find.text('Export · 1'));
    await offered(tester, '07-task_integration');
    expect(writes, isEmpty);
    await close(tester);
    expect(writes, [TaskIntegrationApp.todoist]);
    await end(tester);
  }, variant: phones);

  for (final (what, status, exported, message) in [
    (
      'no task app is connected',
      () async => TaskIntegrationsResponse(integrations: {}),
      false,
      'Connect a task app in Settings to export'
    ),
    ('the task app cannot be read', () async => null, false, 'Something went wrong! Please try again later.'),
    ('everything selected is exported already', todoist, true, 'All selected tasks already exported'),
  ]) {
    testWidgets('task_integration: no offer when $what', (tester) async {
      final writes = <TaskIntegrationApp>[];
      await openTasks(tester, writes, status: status, exported: exported);
      await tester.tap(find.text('Export · 1'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.textContaining(message), findsOneWidget);
      await notOffered(tester);
      expect(writes, isEmpty);
      await end(tester);
    });
  }

  testWidgets('task_integration: nothing is exported when the selection changed behind the offer', (tester) async {
    final writes = <TaskIntegrationApp>[];
    final tasks = await openTasks(tester, writes, status: todoist);
    await tester.tap(find.text('Export · 1'));
    await offered(tester, 'task_integration-changed');
    tasks.toggleItemSelection('t2');
    await close(tester);
    expect(writes, isEmpty);
    expect(tasks.selectedCount, 2);
    await end(tester);
  });

  /// The task apps in Settings, with Apple Reminders tapped; the result gets the app that is then chosen.
  Future<List<String>> openTaskApps(WidgetTester tester, _Reminders reminders) async {
    final chosen = <String>[];
    final apps = TaskIntegrationProvider(
      supportsAppleReminders: true,
      readApplePermission: () async => false,
      setDefaultTaskIntegrationFn: (key) async {
        chosen.add(key);
        return true;
      },
      fetchStatus: () async => TaskIntegrationsResponse(integrations: {}),
    );
    await pump(tester, TaskIntegrationsPage(reminders: reminders), providers: [
      ChangeNotifierProvider<TaskIntegrationProvider>.value(value: apps),
    ]);
    await tester.tap(find.text('Apple Reminders'));
    return chosen;
  }

  testWidgets('task_integration: Apple Reminders without access brings no offer', (tester) async {
    final chosen = await openTaskApps(tester, _Reminders(has: false));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('Open Settings'), findsOneWidget);
    await notOffered(tester);
    expect(chosen, isEmpty);
    await end(tester);
  });

  for (final has in [true, false]) {
    testWidgets('task_integration: Apple Reminders ${has ? 'with access' : 'just allowed'} connects after the offer',
        (tester) async {
      final chosen = await openTaskApps(tester, _Reminders(has: has, grants: true));
      await offered(tester, 'task_integration-reminders');
      expect(chosen, isEmpty);
      await close(tester);
      expect(chosen, ['apple_reminders']);
      await end(tester);
    });
  }

  Future<void> openCalendar(WidgetTester tester) async {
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
  }

  testWidgets('calendar: a phone that refuses calendar access opens the page without an offer', (tester) async {
    permission = PermissionStatus.permanentlyDenied;
    await openCalendar(tester);
    await notOffered(tester);
    expect(find.byType(DeviceCalendarDetailPage), findsOneWidget);
    await end(tester);
  }, variant: phones);

  testWidgets('calendar: outside the experiment the phone is asked nothing and the page opens', (tester) async {
    arm = null;
    await openCalendar(tester);
    await notOffered(tester);
    expect(find.byType(DeviceCalendarDetailPage), findsOneWidget);
    expect(permissionReads, isEmpty);
    await end(tester);
  }, variant: phones);

  testWidgets('calendar: the calendar page opens', (tester) async {
    await openCalendar(tester);
    await offered(tester, '08-calendar');
    expect(find.byType(DeviceCalendarDetailPage, skipOffstage: false), findsNothing);
    await close(tester);
    expect(find.byType(DeviceCalendarDetailPage), findsOneWidget);
    await end(tester);
  }, variant: phones);

  Future<void> readRecap(WidgetTester tester, {String? overview}) async {
    await pump(tester, const HomeRenderShell(requestInitialLoad: false), providers: [
      ChangeNotifierProvider<ConversationProvider>.value(value: seededHomeConversationProvider()),
    ]);
    globalNavigatorKey.currentState!.push(MaterialPageRoute<void>(
      builder: (_) => DailySummaryDetailPage(
        summaryId: 's1',
        summary: _recap(overview: overview),
        loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
      ),
    ));
    await settleRenderFrames(tester, frames: 14);
    await shot(tester, '09-daily_recap-1-before');
    await globalNavigatorKey.currentState!.maybePop();
  }

  testWidgets('daily_recap: leaving an empty recap brings no offer', (tester) async {
    await readRecap(tester, overview: ' ');
    await notOffered(tester);
    expect(find.byType(HomeRenderShell), findsOneWidget);
    await end(tester);
  });

  testWidgets('daily_recap: leaving the recap goes back first, and the offer comes on the page behind', (tester) async {
    await readRecap(tester);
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

  testWidgets('transcript_tab: an empty summary brings no offer', (tester) async {
    await openConversation(tester, tab: ConversationTab.transcript, conversation: _conversation(overview: ''));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 3100)));
    await tester.tap(find.text('Summary').first);
    await notOffered(tester);
    expect(tester.state<ConversationDetailPageState>(find.byType(ConversationDetailPage)).selectedTab,
        ConversationTab.summary);
    await end(tester);
  });

  for (final (what, conversation) in [
    ('a locked', _conversation(locked: true)),
    ('an unfinished', _conversation(status: ConversationStatus.processing)),
  ]) {
    testWidgets('transcript_tab: $what summary brings no offer', (tester) async {
      await openConversation(tester, tab: ConversationTab.transcript, conversation: conversation);
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 3100)));
      await tester.tap(find.text('Summary').first);
      await notOffered(tester);
      expect(tester.state<ConversationDetailPageState>(find.byType(ConversationDetailPage)).selectedTab,
          ConversationTab.summary);
      await end(tester);
    });
  }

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
