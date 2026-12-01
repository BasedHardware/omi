// Settings subpages reached from the settings group pages: developer, plan and usage, account
// deletion, transcription, language, notifications, integrations, phone calls, people, payments
// and the voice profile page.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/gen/people_wire.g.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/backend/http/api/goals.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/pages/goals/goals_page.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/payments/payments_page.dart';
import 'package:omi/pages/payments/stripe_connect_setup.dart';
import 'package:omi/pages/settings/delete_account.dart';
import 'package:omi/pages/settings/developer.dart';
import 'package:omi/pages/settings/integration_settings_page.dart';
import 'package:omi/pages/settings/language_settings_page.dart';
import 'package:omi/pages/settings/notifications_settings_page.dart';
import 'package:omi/pages/settings/people.dart';
import 'package:omi/pages/settings/person_detail_page.dart';
import 'package:omi/pages/settings/phone_call_settings_page.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/pages/settings/widgets/leave_flow_widgets.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/pages/voice_profile/voice_profile_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/ui/ui.dart';

import '../fakes.dart';
import '../demo_billing.dart';
import '../harness.dart';

const _account = 'Signed-in fixture account; no device connected';

final settingsPagesScenarios = <AuditScenario>[
  AuditScenario(
    id: 'settings-goals',
    title: 'Settings › Goals',
    page: 'lib/pages/goals/goals_page.dart (GoalsPage)',
    state: 'Two goals: one halfway, one just started',
    run: (a) async {
      final goals = GoalsProvider(
        goalsFetcher: () async => [
          Goal.fromJson({'id': 'g1', 'title': 'Read 12 books', 'current_value': 6, 'target_value': 12}),
          Goal.fromJson({'id': 'g2', 'title': 'Run 100 km', 'current_value': 12, 'target_value': 100}),
        ],
      );
      await a.tester.runAsync(goals.init);
      await a.pump(
        const GoalsPage(),
        scaffold: false,
        providers: [ChangeNotifierProvider<GoalsProvider>.value(value: goals)],
      );
      await a.shot('Open Settings › Goals');
    },
  ),
  AuditScenario(
    id: 'settings-developer',
    title: 'Developer settings',
    page: 'lib/pages/settings/developer.dart (DeveloperSettingsPage)',
    state: _account,
    run: (a) async {
      await a.pump(const DeveloperSettingsPage());
      await a.scrollSeries('Open Developer settings');
    },
  ),
  AuditScenario(
    id: 'settings-usage',
    title: 'Plan & Usage before the subscription loads',
    page: 'lib/pages/settings/usage_page.dart (UsagePage)',
    state: 'Signed-in fixture account; the fixture backend serves no subscription or usage',
    run: (a) async {
      await a.pump(const UsagePage());
      await a.shot('Open Plan & Usage');
    },
  ),
  AuditScenario(
    id: 'settings-plans-sheet',
    title: 'Plans sheet when plans fail to load',
    page: 'lib/pages/settings/widgets/plans_sheet.dart (PlansSheet)',
    state: 'Signed-in fixture account; the fixture backend serves no plans; opened on a neutral host',
    run: (a) async {
      await a.pumpHost(
        (context) => showOmiSheet(context: context, padding: EdgeInsets.zero, builder: (_) => _PlansHost()),
      );
      await a.shot('Open the Plans sheet');
    },
  ),
  AuditScenario(
    id: 'settings-plans-ready',
    title: 'Plans sheet on the demo catalog',
    page: 'lib/pages/settings/widgets/plans_sheet.dart (PlansSheet)',
    state: 'Signed-in free account; a local plan catalog, no StoreKit charge and no payment request',
    run: (a) async {
      await a.pumpHost(
        (context) => showOmiSheet(context: context, padding: EdgeInsets.zero, builder: (_) => _PlansHost()),
        providers: [ChangeNotifierProvider<UsageProvider>(create: (_) => DemoBillingUsage())],
      );
      final list = find.descendant(of: find.byType(PlansSheet), matching: find.byType(Scrollable));
      await a.tester.scrollUntilVisible(find.text('Omi Pro'), 280, scrollable: list);
      await a.settle();
      expect(find.text('Unable to load plans'), findsNothing);
      expect(find.byType(OmiErrorState), findsNothing);
      expect(find.text('Upgrade Your Plan'), findsOneWidget);
      expect(find.text('Omi Pro'), findsWidgets);
      await a.shot('Open the plans sheet on the demo catalog');
    },
  ),
  AuditScenario(
    id: 'settings-delete-account',
    title: 'Delete account: reason step and typed confirmation',
    page: 'lib/pages/settings/delete_account.dart (DeleteAccount)',
    state: _account,
    run: (a) async {
      await a.pump(const DeleteAccount());
      await a.shot('Open the delete-account reason step', step: 'reason');
      await a.tap(find.byType(LeaveFlowReasonTile).first);
      await a.tap(find.widgetWithText(OmiButton, 'Continue'));
      await a.tap(find.widgetWithText(OmiButton, 'Continue'));
      await a.shot('Pick a reason, skip feedback, reach the typed confirmation', step: 'confirm');
      await a.tester.enterText(find.byKey(const Key('delete_account_confirm_field')), 'DELETE');
      await a.settle();
      await a.shot('Type DELETE: Delete Account becomes the live action', step: 'typed');
    },
  ),
  AuditScenario(
    id: 'settings-transcription',
    title: 'Transcription settings',
    page: 'lib/pages/settings/transcription_settings_page.dart (TranscriptionSettingsPage)',
    state: _account,
    run: (a) async {
      await a.pump(const TranscriptionSettingsPage());
      await a.scrollSeries('Open Transcription settings');
    },
  ),
  AuditScenario(
    id: 'settings-language',
    title: 'Language settings',
    page: 'lib/pages/settings/language_settings_page.dart (LanguageSettingsPage)',
    state: _account,
    run: (a) async {
      await a.pump(const LanguageSettingsPage());
      await a.shot('Open Language settings');
    },
  ),
  AuditScenario(
    id: 'settings-notification-preferences',
    title: 'Notification preferences',
    page: 'lib/pages/settings/notifications_settings_page.dart (NotificationsSettingsPage)',
    state: 'Signed-in fixture account; the fixture backend has no notification-settings routes, so defaults show',
    run: (a) async {
      await a.pump(const NotificationsSettingsPage());
      await a.shot('Open Notifications settings');
    },
  ),
  AuditScenario(
    id: 'settings-integration',
    title: 'Integration settings page',
    page: 'lib/pages/settings/integration_settings_page.dart (IntegrationSettingsPage)',
    state: 'A connected Asana integration with no extra settings',
    run: (a) async {
      await a.pump(IntegrationSettingsPage(appName: 'Asana', appKey: 'asana', disconnectService: () async {}));
      await a.shot('Open the Asana integration settings page');
    },
  ),
  AuditScenario(
    id: 'settings-phone-calls-empty',
    title: 'Phone call settings with no verified numbers',
    page: 'lib/pages/settings/phone_call_settings_page.dart (PhoneCallSettingsPage)',
    state: 'PhoneCallProvider loaded with no verified numbers; the call event channel is silenced',
    run: (a) async {
      const channel = 'com.omi/phone_calls/events';
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMessageHandler(channel, (_) async => const StandardMethodCodec().encodeSuccessEnvelope(null));
      addTearDown(() => messenger.setMockMessageHandler(channel, null));
      await a.pump(
        const PhoneCallSettingsPage(),
        providers: [ChangeNotifierProvider<PhoneCallProvider>.value(value: _NoNumbersPhoneCallProvider())],
      );
      await a.shot('Open Phone Call settings with no verified numbers');
    },
  ),
  AuditScenario(
    id: 'settings-people',
    title: 'People: pinned group, confidence meters and reasons, filters, Clean Up banner, select',
    page: 'lib/pages/settings/people.dart (UserPeoplePage)',
    state: 'Eleven people: two pinned and Confirmed, Likely people, and six Unverified misheard names',
    run: (a) async {
      final people = _auditPeople();
      await a.pump(const UserPeoplePage(), providers: [ChangeNotifierProvider<PeopleProvider>.value(value: people)]);
      expect(find.text('Recent'), findsOneWidget);
      expect(find.byKey(const Key('people_clean_up_banner')), findsOneWidget);
      await a.shot('Open People');
      await a.tap(find.byKey(const Key('people_select')));
      await a.shot('Tap Select: plain selection or Clean Up', step: 'select-menu');
      await a.tap(find.text('Select People'));
      await a.tap(find.byKey(const Key('people_select_all')));
      await a.shot('Select People, then Select All (pinned people are skipped)', step: 'select');
    },
  ),
  AuditScenario(
    id: 'settings-people-clean-up',
    title: 'Clean Up: review unsure people, untick one, confirm',
    page: 'lib/pages/settings/people_clean_up_page.dart (PeopleCleanUpPage)',
    state: 'Same eleven people; six Unverified and unpinned are preselected',
    run: (a) async {
      final people = _auditPeople();
      await a.pump(const UserPeoplePage(), providers: [ChangeNotifierProvider<PeopleProvider>.value(value: people)]);
      await a.tap(find.byKey(const Key('people_clean_up_review')));
      await a.tap(find.byKey(const Key('people_clean_up_row_p-ines')));
      await a.shot('Review, then untick Inês (real, just not heard yet)');
      await a.tap(find.byKey(const Key('people_clean_up_delete')));
      await a.shot('Tap Delete 5 People', step: 'confirm');
    },
  ),
  AuditScenario(
    id: 'settings-people-why',
    title: 'Why sheet: the evidence behind a person\'s confidence',
    page: 'lib/pages/settings/widgets/person_confidence.dart (showPersonConfidenceSheet)',
    state: 'Sam: picked in two suggestions, one correction, three unchecked automatic matches, voice ready',
    run: (a) async {
      final people = _auditPeople();
      await a.pump(const UserPeoplePage(), providers: [ChangeNotifierProvider<PeopleProvider>.value(value: people)]);
      await a.longPress(find.text('Sam Okafor'));
      await a.shot('Long-press Sam', step: 'row-menu');
      await a.tap(find.text('Why Likely?'));
      await a.shot('Tap Why Likely?');
    },
  ),
  AuditScenario(
    id: 'settings-person-detail',
    title: 'One person: confidence pill, stats, Pin, voice samples, conversations',
    page: 'lib/pages/settings/person_detail_page.dart (PersonDetailPage)',
    state: 'Maya (pinned, Confirmed, voice ready, one sample) with two seeded conversations',
    run: (a) async {
      a.server.conversations
        ..add(auditConversation('pd-1', title: 'Roadmap review').toJson())
        ..add(auditConversation('pd-2', title: 'Coffee catch-up').toJson());
      final people = _auditPeople();
      await people.refresh();
      await a.pump(
        const PersonDetailPage(personId: 'p-maya'),
        providers: [ChangeNotifierProvider<PeopleProvider>.value(value: people)],
      );
      expect(find.text('Roadmap review'), findsOneWidget);
      await a.shot('Open Maya from People');
      await a.tap(find.byTooltip('Delete person'));
      await a.shot('Tap Delete: a pinned person is named in the confirm', step: 'delete-pinned');
    },
  ),
  AuditScenario(
    id: 'settings-people-voice-setup',
    title: 'People: voice setup card with one open step, turned on in place',
    page: 'lib/pages/settings/widgets/voice_setup_card.dart (VoiceSetupCard)',
    state: 'Same eleven people; the owner voice and Remember voices are on, cloud audio is off',
    run: (a) async {
      await a.pump(const UserPeoplePage(), providers: [
        ChangeNotifierProvider<PeopleProvider>.value(value: _auditPeople()),
        ...auditVoiceSettings(cloudAudio: false),
      ]);
      expect(find.byKey(const Key('voice_setup_card')), findsOneWidget);
      await a.shot('Open People with cloud audio off: the card says what is missing and how to turn it on');
      await a.tap(find.byKey(const Key('voice_setup_fix_cloudAudio')));
      await a.shot('Tap Turn On: cloud storage asks first, as its own page does', step: 'confirm');
      await a.tap(find.text('Enable'));
      expect(find.byKey(const Key('voice_setup_ready')), findsOneWidget);
      await a.shot('Enable: the card folds to one line counting the voices Omi knows', step: 'ready');
    },
  ),
  AuditScenario(
    id: 'settings-people-voice-new-account',
    title: 'People: voice setup on an account with nothing set up',
    page: 'lib/pages/settings/widgets/voice_setup_card.dart (VoiceSetupCard)',
    state: 'No people yet; no owner voice, cloud audio off, Remember voices off',
    run: (a) async {
      await a.pump(const UserPeoplePage(), providers: [
        ChangeNotifierProvider<PeopleProvider>.value(
          value: PeopleProvider(loadPeople: () async => const PeopleListResponse(people: [])),
        ),
        ...auditVoiceSettings(ownVoice: false, cloudAudio: false, rememberVoices: false),
      ]);
      expect(find.text('0 of 3 steps done'), findsOneWidget);
      await a.shot('Open People on a new account: three steps, the first one filled');
    },
  ),
  AuditScenario(
    id: 'settings-person-voice-blocked',
    title: 'One person: why Omi does not know their voice, with the fix',
    page: 'lib/pages/settings/widgets/person_voice_status.dart (PersonVoiceStatus)',
    state: 'Theo was labeled while cloud audio was off; the server reports voice learning disabled',
    run: (a) async {
      a.server.conversations.add(auditConversation('pv-1', title: 'Deploy check-in').toJson());
      final people = PeopleProvider(
        loadPeople: () async => PeopleListResponse(people: [
          Person(
            id: 'p-theo',
            name: 'Theo Park',
            createdAt: DateTime.utc(2026, 11, 1),
            updatedAt: DateTime.utc(2026, 11, 1),
            conversationCount: 1,
            lastHeardAt: DateTime.now(),
            talkSeconds: 380,
            confidence: 'likely',
            confidenceReasons: const [GeneratedPersonConfidenceReason(code: 'manual_labels', count: 1)],
            voiceReadiness: 'not_learned',
            voiceLearningState: 'disabled',
          ),
        ]),
      );
      await people.refresh();
      await a.pump(const PersonDetailPage(personId: 'p-theo'), providers: [
        ChangeNotifierProvider<PeopleProvider>.value(value: people),
        ...auditVoiceSettings(cloudAudio: false),
      ]);
      expect(find.byKey(const Key('voice_blocker_cloudAudioOff')), findsOneWidget);
      await a.shot('Open Theo: the Voice section names cloud audio as the reason and turns it on');
    },
  ),
  AuditScenario(
    id: 'settings-payments',
    title: 'Payments with no connected payout method',
    page: 'lib/pages/payments/payments_page.dart (PaymentsPage)',
    state: 'Inert PaymentMethodProvider: nothing connected, no countries loaded',
    run: (a) async {
      await a.pump(const PaymentsPage());
      await a.shot('Open Payments');
    },
  ),
  AuditScenario(
    id: 'settings-stripe-connect',
    title: 'Stripe connect setup and its country picker',
    page: 'lib/pages/payments/stripe_connect_setup.dart (StripeConnectSetup)',
    state: 'Inert PaymentMethodProvider: nothing connected, no countries loaded',
    run: (a) async {
      await a.pump(const StripeConnectSetup());
      await a.shot('Open Stripe connect setup', step: 'setup');
      await a.tap(find.text('Select your country').first);
      await a.shot('Open the titled country picker sheet', step: 'country-picker');
    },
  ),
  AuditScenario(
    id: 'settings-voice-profile',
    title: 'Teach Omi your voice, from Settings (phone microphone)',
    page: 'lib/pages/voice_profile/voice_profile_page.dart (VoiceProfilePage)',
    state: 'No Omi connected; listening through the phone, nothing heard yet, then a few sentences '
        'heard and the voice sample 60% in',
    run: (a) async {
      final capture = AuditVoiceCapture(device: false);
      await a.pump(
        VoiceProfilePage(entry: VoiceProfileEntry.settings, deviceConnected: false, capture: capture),
        scaffold: false,
      );
      await a.shot('Open Voice Profile from Settings: listening, Continue waits for words', step: 'empty');
      capture.say(
        'Hey Omi, this week I am mostly fixing our onboarding flow, and on the weekend I am going '
        'climbing with my sister and cooking a big dinner for friends.',
        voice: 0.6,
      );
      await a.settle();
      await a.shot('Live words, voice sample filling, Continue enabled', step: 'talking');
    },
  ),
  AuditScenario(
    id: 'settings-voice-profile-device',
    title: 'Teach Omi your voice, from the Home card (through the Omi)',
    page: 'lib/pages/voice_profile/voice_profile_page.dart (VoiceProfilePage)',
    state: 'An Omi streaming; a few sentences heard and the voice sample full',
    run: (a) async {
      final capture = AuditVoiceCapture(device: true);
      await a.pump(
        VoiceProfilePage(entry: VoiceProfileEntry.home, deviceConnected: true, capture: capture),
        scaffold: false,
      );
      capture.say(
        'So this week I am mostly fixing our onboarding flow, starting with pairing, and on the '
        'weekend I play a lot of board games with friends.',
        voice: 1,
      );
      await a.settle();
      await a.shot('Listening through the Omi, "Omi knows your voice"');
    },
  ),
  AuditScenario(
    id: 'settings-voice-profile-recording',
    title: 'Teach Omi your voice, another recording already running',
    page: 'lib/pages/voice_profile/voice_profile_page.dart (VoiceProfilePage)',
    state: 'Opened from the Home card while a recording (for example a meeting) is running; the page '
        'does not start',
    run: (a) async {
      await a.pump(
        VoiceProfilePage(
          entry: VoiceProfileEntry.home,
          deviceConnected: true,
          capture: AuditVoiceCapture(device: true, startResult: ActivationStart.busy),
        ),
        scaffold: false,
      );
      await a.shot('Says to finish the running recording first; no Continue, only Skip and back');
    },
  ),
  AuditScenario(
    id: 'settings-voice-profile-microphone',
    title: 'Teach Omi your voice, microphone not allowed',
    page: 'lib/pages/voice_profile/voice_profile_page.dart (VoiceProfilePage)',
    state: 'No Omi; the phone microphone is not allowed yet',
    run: (a) async {
      await a.pump(
        VoiceProfilePage(
          entry: VoiceProfileEntry.settings,
          deviceConnected: false,
          capture: AuditVoiceCapture(device: false, startResult: ActivationStart.needsMicrophone),
        ),
        scaffold: false,
      );
      await a.shot('Asks for the microphone first');
    },
  ),
];

class _NoNumbersPhoneCallProvider extends PhoneCallProvider {
  _NoNumbersPhoneCallProvider() : super.forTesting();
  @override
  bool get numbersLoaded => true;
  @override
  List<VerifiedPhoneNumber> get verifiedNumbers => const [];
  @override
  Future<void> loadVerifiedNumbers() async {}
}

/// PlansSheet borrows its animation controllers from the page that opens it.
class _PlansHost extends StatefulWidget {
  @override
  State<_PlansHost> createState() => _PlansHostState();
}

class _PlansHostState extends State<_PlansHost> with TickerProviderStateMixin {
  late final _wave = AnimationController(vsync: this, duration: const Duration(seconds: 2))..repeat();
  late final _arrow = AnimationController(vsync: this, duration: const Duration(milliseconds: 800))..repeat();
  late final _notes = AnimationController(vsync: this, duration: const Duration(seconds: 3))..repeat();
  late final _arrowAnimation = Tween<double>(
    begin: 0,
    end: 10,
  ).animate(CurvedAnimation(parent: _arrow, curve: Curves.easeInOut));

  @override
  void dispose() {
    _wave.dispose();
    _arrow.dispose();
    _notes.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => PlansSheet(
        waveController: _wave,
        notesController: _notes,
        arrowController: _arrow,
        arrowAnimation: _arrowAnimation,
      );
}

PeopleProvider _auditPeople() {
  final now = DateTime.now();
  Person person(
    String id,
    String name, {
    int? count,
    int? daysAgo,
    String voice = 'not_learned',
    int samples = 0,
    String confidence = 'unverified',
    Map<String, int> reasons = const {'never_confirmed': 1},
    bool pinned = false,
    int? labelsToConfirm,
  }) =>
      Person(
        id: id,
        name: name,
        createdAt: DateTime.utc(2026, 9, 1),
        updatedAt: DateTime.utc(2026, 9, 1),
        voiceReadiness: voice,
        speechSamples: [for (var i = 0; i < samples; i++) 'https://example.invalid/sample-$i.wav'],
        speechSampleTranscripts: [for (var i = 0; i < samples; i++) 'Let us move the review to Thursday'],
        conversationCount: count,
        lastHeardAt: daysAgo == null ? null : now.subtract(Duration(days: daysAgo)),
        talkSeconds: count == null ? null : count * 245.0,
        confidence: confidence,
        confidenceReasons: [
          for (final entry in reasons.entries) GeneratedPersonConfidenceReason(code: entry.key, count: entry.value),
        ],
        pinned: pinned,
        labelsToConfirm: labelsToConfirm,
      );
  const confirmed = 'confirmed';
  const likely = 'likely';
  return PeopleProvider(
    setPinned: (_, __) async => true,
    deletePersonById: (_) async => true,
    loadPeople: () async => PeopleListResponse(
      people: [
        person(
          'p-maya',
          'Maya Chen',
          count: 24,
          daysAgo: 0,
          voice: 'ready',
          samples: 1,
          confidence: confirmed,
          reasons: {'manual_labels': 6, 'voice_ready': 1},
          pinned: true,
        ),
        person(
          'p-jordan',
          'Jordan Lee',
          count: 9,
          daysAgo: 1,
          voice: 'ready',
          samples: 2,
          confidence: confirmed,
          reasons: {'manual_labels': 4, 'voice_ready': 1},
          pinned: true,
        ),
        person('p-because', 'Because', count: 3, daysAgo: 5, reasons: {'auto_unconfirmed': 3, 'never_confirmed': 1}),
        person(
          'p-sam',
          'Sam Okafor',
          count: 5,
          daysAgo: 7,
          voice: 'ready',
          samples: 1,
          confidence: likely,
          reasons: {'card_picks': 2, 'auto_corrected': 1, 'voice_ready': 1, 'auto_unconfirmed': 3},
          labelsToConfirm: 1,
        ),
        person(
          'p-alex',
          'Alex Rivera',
          count: 4,
          daysAgo: 9,
          voice: 'ready',
          confidence: likely,
          reasons: {'manual_labels': 1, 'voice_ready': 1},
          labelsToConfirm: 1,
        ),
        person('p-american', 'American', count: 1, daysAgo: 13, reasons: {'auto_corrected': 1, 'never_confirmed': 1}),
        person('p-cs', 'Cs', count: 2, daysAgo: 18),
        person(
          'p-priya',
          'Priya Natarajan',
          count: 2,
          daysAgo: 31,
          confidence: likely,
          reasons: {'manual_labels': 2, 'needs_voice': 1},
        ),
        person('p-leo', 'Leo', count: 1, daysAgo: 59, reasons: {'auto_unconfirmed': 1, 'never_confirmed': 1}),
        person('p-ines', 'Inês Moreira', count: 0),
        person('p-thanks', 'Thanks', count: 0),
      ],
    ),
  );
}
