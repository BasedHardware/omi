import 'dart:async';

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
    this.saveCloudAudio,
  });

  /// Whether the owner's voice profile was read from the server (false: the startup read failed).
  final bool ownVoiceRead;

  final bool ownVoice;
  bool cloudAudio;
  bool rememberVoices;
  final bool loaded;
  int cloudWrites = 0;
  final Future<bool> Function(bool value)? saveCloudAudio;

  late final user = UserProvider(
    privateCloudSyncFetcher: () async => loaded ? cloudAudio : null,
    privateCloudSyncSetter: (value) async {
      cloudWrites++;
      if (saveCloudAudio != null && !await saveCloudAudio!(value)) return false;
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

    test("no profile recording never replaces the server's advice for a person", () {
      // An owner taught by labeling has a voiceprint but no profile recording.
      const noRecording = VoiceReadiness(ownVoice: false, cloudAudio: true, rememberVoices: true, known: true);
      expect(noRecording.blockerFor('needs_more_speech'), isNull);
      expect(noRecording.blockerFor('unknown'), isNull);
      expect(noRecording.blockerFor('disabled'), VoiceBlocker.labelAgain);
      expect(noRecording.isDone(VoiceSetupStep.ownVoice), isFalse, reason: 'still offered as a setup step');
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
    testWidgets('retires cloud audio confirmation when its account is cleared', (tester) async {
      final settings = _Settings(cloudAudio: false);
      await _pump(tester, settings, VoiceSetupCard(people: [_person('Peter')]));

      await tester.tap(find.byKey(const Key('voice_setup_fix_cloudAudio')));
      await tester.pumpAndSettle();
      expect(find.text('Enable'), findsOneWidget);

      settings.user.clearUserData();
      await tester.tap(find.text('Enable'));
      await tester.pumpAndSettle();

      expect(settings.cloudWrites, 0);
    });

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

  for (final entryPoint in ['setup card', 'blocker line']) {
    testWidgets('$entryPoint shows a competing cloud save and allows retry after it fails', (tester) async {
      final save = Completer<bool>();
      var attempts = 0;
      final settings = _Settings(
        cloudAudio: false,
        saveCloudAudio: (_) => ++attempts == 1 ? save.future : Future.value(true),
      );
      final isCard = entryPoint == 'setup card';
      await _pump(
        tester,
        settings,
        isCard
            ? VoiceSetupCard(people: [_person('Peter')])
            : const VoiceBlockerLine(blocker: VoiceBlocker.cloudAudioOff, name: 'Peter'),
      );
      final button = find.byKey(Key(isCard ? 'voice_setup_fix_cloudAudio' : 'voice_blocker_fix_cloudAudioOff'));

      // A save started on another page remains owned by the shared provider after navigating here.
      final failedSave = expectLater(settings.user.setPrivateCloudSync(true), throwsException);
      await tester.pump();
      expect(tester.widget<OmiButton>(button).isLoading, isTrue);
      expect(tester.widget<OmiButton>(button).onPressed, isNull);
      await tester.tap(button);
      await tester.tap(button);
      await tester.pump();
      expect(settings.cloudWrites, 1);
      expect(find.byType(OmiAlertDialog), findsNothing);

      save.complete(false);
      await failedSave;
      await tester.pumpAndSettle();
      expect(settings.user.privateCloudSyncEnabled, isFalse);
      expect(tester.widget<OmiButton>(button).isLoading, isFalse);
      expect(tester.widget<OmiButton>(button).onPressed, isNotNull);

      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(settings.cloudWrites, 1, reason: 'the new attempt still requires consent');
      await tester.tap(find.text('Enable'));
      await tester.pumpAndSettle();
      expect(settings.cloudWrites, 2);
      expect(settings.user.privateCloudSyncEnabled, isTrue);
    });
  }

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

    testWidgets('without a profile recording, too little speech still says how much more', (tester) async {
      await _pump(
        tester,
        _Settings(ownVoice: false),
        SpeakerTagOutcomeCard(outcome: settled('needs_more_speech'), onClose: () {}),
      );
      expect(find.byKey(const Key('speaker_tag_outcome_voice_needs_more_speech')), findsOneWidget);
      expect(find.text('Teach Omi'), findsNothing);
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

  test('a fresher read brings the voice and the confidence it decides, and keeps the samples', () {
    final shown = Person(
      id: 'p1',
      name: 'Maya',
      createdAt: DateTime(2026, 11, 1),
      updatedAt: DateTime(2026, 11, 1),
      speechSamples: const ['a.wav'],
      voiceLearningState: 'pending',
      confidence: 'likely',
      labelsToConfirm: 1,
    );
    final read = Person(
      id: 'p1',
      name: 'Maya',
      createdAt: DateTime(2026, 11, 1),
      updatedAt: DateTime(2026, 11, 1),
      voiceLearningState: 'learned',
      voiceReadiness: 'ready',
      confidence: 'confirmed',
    );
    final merged = shown.withVoiceOf(read);
    expect(merged.voiceLearningState, 'learned');
    expect(merged.voiceReadiness, 'ready');
    expect(merged.confidence, 'confirmed');
    expect(merged.labelsToConfirm, isNull);
    expect(merged.speechSamples, ['a.wav']);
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

    group('while the voice is learning', () {
      setUp(() {
        PersonVoiceStatus.pollInterval = const Duration(milliseconds: 50);
        PersonVoiceStatus.maxPolls = 3;
      });
      tearDown(() {
        PersonVoiceStatus.pollInterval = const Duration(seconds: 3);
        PersonVoiceStatus.maxPolls = 20;
      });

      testWidgets('reads the person again and shows the finished state', (tester) async {
        var reads = 0;
        await tester.pumpWidget(_Settings().app(PersonVoiceStatus(
          person: _person('Maya', state: 'pending'),
          fetchPerson: (id) async {
            reads++;
            return ApiSuccess(_person('Maya', state: reads < 2 ? 'pending' : 'learned'));
          },
        )));
        expect(find.byKey(const Key('person_voice_pending')), findsOneWidget);
        await tester.pumpAndSettle();
        expect(reads, 2);
        expect(find.text("Omi recognizes Maya's voice"), findsOneWidget);
      });

      testWidgets('stops spinning after a bounded wait and offers Try Again', (tester) async {
        var reads = 0;
        await tester.pumpWidget(_Settings().app(PersonVoiceStatus(
          person: _person('Maya', state: 'pending'),
          fetchPerson: (id) async {
            reads++;
            return reads == 1
                ? const ApiFailure(ApiProblem(ApiProblemKind.transport))
                : ApiSuccess(_person('Maya', state: 'pending'));
          },
        )));
        await tester.pumpAndSettle();
        expect(reads, 3, reason: 'a failed read counts toward the bound');
        expect(find.byKey(const Key('person_voice_pending_stalled')), findsOneWidget);
        expect(find.byType(OmiSpinner), findsNothing);

        await tester.tap(find.byKey(const Key('person_voice_pending_retry')));
        await tester.pumpAndSettle();
        expect(reads, greaterThan(3), reason: 'Try Again reads again');
        expect(find.byKey(const Key('person_voice_pending_stalled')), findsOneWidget);
      });
    });

    testWidgets('a person never labeled with everything on is invited to label them', (tester) async {
      await _pump(tester, _Settings(), PersonVoiceStatus(person: _person('Inês')));
      expect(find.byKey(const Key('person_voice_no_sample')), findsOneWidget);
    });
  });
}
