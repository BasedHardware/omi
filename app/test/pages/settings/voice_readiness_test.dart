import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/widgets/speaker_tag_outcome.dart';
import 'package:omi/pages/settings/widgets/person_voice_status.dart';
import 'package:omi/pages/settings/widgets/voice_readiness.dart';
import 'package:omi/pages/settings/widgets/voice_setup_card.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';

Person _person(String name, {String readiness = 'unknown', String state = 'unknown', double? needed}) => Person(
      id: 'p-$name',
      name: name,
      createdAt: DateTime(2026, 11, 1),
      updatedAt: DateTime(2026, 11, 1),
      voiceReadiness: readiness,
      voiceLearningState: state,
      voiceNeededSeconds: needed,
    );

/// The three settings, read the way the app reads them (fetched through each provider).
class _Settings {
  _Settings({
    this.ownVoice = true,
    this.cloudAudio = true,
    this.rememberVoices = true,
    this.loaded = true,
    this.ownVoiceRead = true,
  });

  /// Whether the owner's voice profile was read from the server (false: the startup read failed).
  final bool ownVoiceRead;

  final bool ownVoice;
  bool cloudAudio;
  bool rememberVoices;
  final bool loaded;
  int cloudWrites = 0;

  late final user = UserProvider(
    privateCloudSyncFetcher: () async => loaded ? cloudAudio : null,
    privateCloudSyncSetter: (value) async {
      cloudWrites++;
      cloudAudio = value;
      return true;
    },
  );
  late final tags = SpeakerTagPromptsProvider(
    fetchSettings: () async => loaded
        ? ApiSuccess(GeneratedVoiceProfileSettings(saveOtherVoiceProfiles: rememberVoices))
        : const ApiFailure(ApiProblem(ApiProblemKind.transport)),
    updateSettings: ({saveOtherVoiceProfiles, speakerTagPromptsEnabled, required source}) async {
      rememberVoices = saveOtherVoiceProfiles ?? rememberVoices;
      return ApiSuccess(GeneratedVoiceProfileSettings(saveOtherVoiceProfiles: rememberVoices));
    },
    emit: (_) {},
  );
  late final home = HomeProvider()
    ..hasSpeakerProfile = ownVoice
    ..speakerProfileKnown = ownVoiceRead
    // The retry read fails too while [ownVoiceRead] is false.
    ..speakerProfileStatus = () async => ownVoiceRead ? ownVoice : null;

  Widget app(Widget child) => MultiProvider(
        providers: [
          ChangeNotifierProvider<UserProvider>.value(value: user),
          ChangeNotifierProvider<SpeakerTagPromptsProvider>.value(value: tags),
          ChangeNotifierProvider<HomeProvider>.value(value: home),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(body: SingleChildScrollView(child: child)),
        ),
      );
}

Future<void> _pump(WidgetTester tester, _Settings settings, Widget child) async {
  await tester.pumpWidget(settings.app(child));
  // The widgets read whatever is unread after the first frame.
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('VoiceReadiness.blockerFor', () {
    const all = VoiceReadiness(ownVoice: true, cloudAudio: true, rememberVoices: true, known: true);

    test('a learned or learning voice has nothing in the way', () {
      const off = VoiceReadiness(ownVoice: false, cloudAudio: false, rememberVoices: false, known: true);
      expect(off.blockerFor('learned'), isNull);
      expect(off.blockerFor('pending'), isNull);
    });

    test('disabled names the setting that is off, in the order the user can fix it', () {
      const cloudOff = VoiceReadiness(ownVoice: true, cloudAudio: false, rememberVoices: true, known: true);
      const bothOff = VoiceReadiness(ownVoice: true, cloudAudio: false, rememberVoices: false, known: true);
      expect(cloudOff.blockerFor('disabled'), VoiceBlocker.cloudAudioOff);
      expect(bothOff.blockerFor('disabled'), VoiceBlocker.rememberVoicesOff);
    });

    test('disabled with every setting on asks to label the person again', () {
      expect(all.blockerFor('disabled'), VoiceBlocker.labelAgain);
    });

    test('a missing own voice explains a voice that never settled', () {
      const noOwn = VoiceReadiness(ownVoice: false, cloudAudio: true, rememberVoices: true, known: true);
      expect(noOwn.blockerFor('needs_more_speech'), VoiceBlocker.ownVoiceMissing);
      expect(noOwn.blockerFor('unknown'), VoiceBlocker.ownVoiceMissing);
    });

    test('only too little speech is not a blocker', () {
      expect(all.blockerFor('needs_more_speech'), isNull);
      expect(all.blockerFor('unknown'), isNull);
    });

    test('nothing is blamed before the settings are read', () {
      expect(VoiceReadiness.unknown.blockerFor('disabled'), isNull);
      expect(VoiceReadiness.unknown.ready, isFalse);
    });
  });

  group('VoiceSetupCard', () {
    testWidgets('lists the open step with its button and turns cloud audio on after asking', (tester) async {
      final settings = _Settings(cloudAudio: false);
      await _pump(tester, settings, VoiceSetupCard(people: [_person('Peter')]));

      expect(find.byKey(const Key('voice_setup_card')), findsOneWidget);
      expect(find.text('2/3 done'), findsOneWidget);
      expect(find.byKey(const Key('voice_setup_fix_cloudAudio')), findsOneWidget);
      expect(find.byKey(const Key('voice_setup_fix_ownVoice')), findsNothing);
      expect(find.byKey(const Key('voice_setup_fix_rememberVoices')), findsNothing);

      await tester.tap(find.byKey(const Key('voice_setup_fix_cloudAudio')));
      await tester.pumpAndSettle();
      expect(settings.cloudWrites, 0, reason: 'cloud storage asks first, as its own page does');
      await tester.tap(find.text('Enable'));
      await tester.pumpAndSettle();

      expect(settings.cloudWrites, 1);
      expect(find.byKey(const Key('voice_setup_ready')), findsOneWidget);
      expect(find.text('Voices Omi recognizes: 0/1'), findsOneWidget);
    });

    testWidgets('folds to one line that counts recognized voices once setup is done', (tester) async {
      await _pump(
        tester,
        _Settings(),
        VoiceSetupCard(people: [_person('Maya', readiness: 'ready'), _person('Jordan'), _person('Sam')]),
      );
      expect(find.byKey(const Key('voice_setup_ready')), findsOneWidget);
      expect(find.text('Voices Omi recognizes: 1/3'), findsOneWidget);
      expect(find.byKey(const Key('voice_setup_step_cloudAudio')), findsNothing);
    });

    testWidgets('a failed owner-profile read is not taken as the owner voice being set up', (tester) async {
      // HomeProvider keeps hasSpeakerProfile true after a failed read so no banner nags; setup must not
      // read that as done. (The retry read has no server here, so it stays unknown.)
      await _pump(tester, _Settings(ownVoiceRead: false), VoiceSetupCard(people: [_person('Peter')]));
      expect(find.byKey(const Key('voice_setup_ready')), findsNothing);
      expect(find.byKey(const Key('voice_setup_card')), findsNothing);
    });

    testWidgets('shows nothing while the settings cannot be read', (tester) async {
      await _pump(tester, _Settings(loaded: false), VoiceSetupCard(people: [_person('Peter')]));
      expect(find.byKey(const Key('voice_setup_card')), findsNothing);
      expect(find.byKey(const Key('voice_setup_ready')), findsNothing);
    });
  });

  group('SpeakerTagOutcomeCard', () {
    SpeakerTagOutcome settled(String state) =>
        const SpeakerTagOutcome(personId: 'p-Peter', personName: 'Peter Potapov', linesLabeled: 58)
            .copyWith(voiceState: state);

    testWidgets('a disabled voice with cloud audio off says so, not that voice saving is off', (tester) async {
      await _pump(
        tester,
        _Settings(cloudAudio: false),
        SpeakerTagOutcomeCard(outcome: settled('disabled'), onClose: () {}),
      );
      expect(find.byKey(const Key('voice_blocker_cloudAudioOff')), findsOneWidget);
      expect(find.text('Cloud audio is off'), findsOneWidget);
      expect(find.text('Voice saving is off'), findsNothing);
    });

    testWidgets('a disabled voice with every setting on asks to label again and offers no switch', (tester) async {
      await _pump(tester, _Settings(), SpeakerTagOutcomeCard(outcome: settled('disabled'), onClose: () {}));
      expect(find.byKey(const Key('voice_blocker_labelAgain')), findsOneWidget);
      expect(find.text('Voice not learned yet'), findsOneWidget);
      expect(find.text('Voice saving is off'), findsNothing);
      expect(find.textContaining('Turn On'), findsNothing);
    });

    testWidgets('Remember voices off is fixed in place, then asks to label again', (tester) async {
      final settings = _Settings(rememberVoices: false);
      await _pump(tester, settings, SpeakerTagOutcomeCard(outcome: settled('disabled'), onClose: () {}));
      expect(find.text('Voice saving is off'), findsOneWidget);

      await tester.tap(find.byKey(const Key('voice_blocker_fix_rememberVoicesOff')));
      await tester.pumpAndSettle();
      expect(settings.rememberVoices, isTrue);
      // Turning it on does not retry the earlier label: no promise that Omi will now learn the voice.
      expect(find.byKey(const Key('voice_blocker_labelAgain')), findsOneWidget);
      expect(find.text('Voice not learned yet'), findsOneWidget);
    });

    testWidgets('a voice that never settled without the owner voice asks for the owner voice', (tester) async {
      await _pump(
        tester,
        _Settings(ownVoice: false),
        SpeakerTagOutcomeCard(outcome: settled('needs_more_speech'), onClose: () {}),
      );
      expect(find.byKey(const Key('voice_blocker_ownVoiceMissing')), findsOneWidget);
      expect(find.text('Teach Omi'), findsOneWidget);
    });

    testWidgets('without the settings providers the old states still render', (tester) async {
      await tester.pumpWidget(MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(body: SpeakerTagOutcomeCard(outcome: settled('needs_more_speech'), onClose: () {})),
      ));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('speaker_tag_outcome_voice_needs_more_speech')), findsOneWidget);
      expect(find.text('Voice not learned yet'), findsOneWidget);
    });
  });

  group('PersonVoiceStatus', () {
    testWidgets('a recognized voice says so', (tester) async {
      await _pump(tester, _Settings(cloudAudio: false), PersonVoiceStatus(person: _person('Maya', readiness: 'ready')));
      expect(find.text("Omi recognizes Maya's voice"), findsOneWidget);
    });

    testWidgets('a person with no sample and cloud audio off gets the fix', (tester) async {
      await _pump(tester, _Settings(cloudAudio: false), PersonVoiceStatus(person: _person('Peter', state: 'disabled')));
      expect(find.byKey(const Key('voice_blocker_cloudAudioOff')), findsOneWidget);
    });

    testWidgets('a person who needs more speech hears how much', (tester) async {
      await _pump(
        tester,
        _Settings(),
        PersonVoiceStatus(person: _person('Sam', state: 'needs_more_speech', needed: 6.2)),
      );
      expect(find.text('About 7 s more of clear speech from Sam will do it.'), findsOneWidget);
    });

    testWidgets('a disabled voice whose settings cannot be read says so without a spinner', (tester) async {
      await _pump(tester, _Settings(loaded: false), PersonVoiceStatus(person: _person('Peter', state: 'disabled')));
      expect(find.byKey(const Key('person_voice_checking')), findsOneWidget);
      expect(find.byType(OmiSpinner), findsNothing, reason: 'a failed read must not spin forever');
      expect(find.byKey(const Key('voice_readiness_retry')), findsOneWidget);
      expect(find.text('Voice saving is off'), findsNothing, reason: 'no guessed cause');
    });

    testWidgets('a stored sample with no running job says so without a spinner', (tester) async {
      await _pump(
        tester,
        _Settings(),
        PersonVoiceStatus(person: _person('Sam', readiness: 'saved_sample_awaiting_embedding')),
      );
      expect(find.byKey(const Key('person_voice_sample_saved')), findsOneWidget);
      expect(find.byType(OmiSpinner), findsNothing);
    });

    testWidgets('a person never labeled with everything on is invited to label them', (tester) async {
      await _pump(tester, _Settings(), PersonVoiceStatus(person: _person('Inês')));
      expect(find.byKey(const Key('person_voice_no_sample')), findsOneWidget);
    });
  });
}
