import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/ui/components/omi_button.dart';
import 'package:omi/ui/components/omi_filter_chip.dart';

class _Capture implements ActivationCapture {
  _Capture({this.result = ActivationStart.listening});

  final ActivationStart result;
  final ValueNotifier<String> live = ValueNotifier('');
  final ValueNotifier<double> audio = ValueNotifier(0);
  int starts = 0;
  int finishes = 0;
  int cancels = 0;

  @override
  bool get usesDevice => true;
  @override
  ValueListenable<String> get liveText => live;
  @override
  ValueListenable<String> get heardText => live;
  @override
  ValueListenable<double> get level => audio;
  @override
  Future<ActivationStart> start() async {
    starts++;
    return result;
  }

  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async {
    finishes++;
    return ActivationResult(transcript: live.value);
  }

  @override
  Future<void> cancel() async {
    cancels++;
  }
}

Widget _app(Widget child) => MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: Scaffold(body: child),
    );

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('Not Now leaves without starting capture', (tester) async {
    final capture = _Capture();
    var outcome = true;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) => outcome = made,
    )));
    final context = tester.element(find.byType(GuidedFirstMemoryStep));
    await tester.tap(find.text(AppLocalizations.of(context).notNow));
    await tester.pump();
    expect(outcome, isFalse);
    expect(capture.starts, 0);
  });

  testWidgets('one capture starts once and Q1 shows only words heard after it opens', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    capture.live.value = 'earlier words';
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    expect(capture.starts, 1);
    expect(find.textContaining('earlier words'), findsNothing);
    capture.live.value = 'earlier words my new name';
    await tester.pump();
    expect(find.textContaining('my new name'), findsOneWidget);
    expect(find.textContaining('earlier words'), findsNothing);
    expect(tester.widget<OmiButton>(find.byType(OmiButton).first).onPressed, isNotNull);
  });

  testWidgets('help chips multi-select in order and first choice chooses Q3', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    var l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    capture.live.value = 'Alex';
    await tester.pump();
    await tester.tap(find.text(l10n.nextButton));
    await tester.pump();
    l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryChipPlans));
    await tester.tap(find.text(l10n.tasks));
    await tester.pump();
    expect(find.byType(OmiFilterChip), findsNWidgets(4));
    await tester.tap(find.text(l10n.nextButton));
    await tester.pump();
    expect(find.text(l10n.guidedFirstMemoryPlansQuestion), findsOneWidget);
    expect(capture.starts, 1);
  });

  testWidgets('skip on Q3 shows food backup once; answers are reported and recording stays open', (tester) async {
    final capture = _Capture();
    GuidedAnswers? answers;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
      onAnswered: (value) => answers = value,
    )));
    var l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    capture.live.value = 'My name';
    await tester.pump();
    await tester.tap(find.text(l10n.nextButton));
    await tester.pump();
    l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.tasks));
    await tester.pump();
    await tester.tap(find.text(l10n.nextButton));
    await tester.pump();
    l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.skip));
    await tester.pump();
    expect(find.text(l10n.guidedFirstMemoryFoodQuestion), findsOneWidget);
    expect(find.textContaining(l10n.guidedFirstMemoryAnythingSmall), findsNothing);
    capture.live.value = 'My name. I love pasta.';
    await tester.pump();
    await tester.tap(find.text(l10n.done));
    await tester.pump();
    expect(answers, isNotNull);
    expect(answers!.help, [GuidedHelp.tasks]);
    expect(answers!.answered, containsAll([GuidedQuestion.name, GuidedQuestion.help, GuidedQuestion.food]));
    expect(answers!.skipped, contains(GuidedQuestion.oneThing));
    expect(answers!.heardAnything, isTrue);
    expect(capture.finishes, 0);
    expect(capture.cancels, 0);
    expect(capture.starts, 1);
  });

  testWidgets('non-listening start falls back to FirstMemoryStep with the same capture', (tester) async {
    final capture = _Capture(result: ActivationStart.failed);
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    await tester.pump();
    expect(find.byType(FirstMemoryStep), findsOneWidget);
    expect(capture.starts, 2); // FirstMemoryStep applies today's retry/permission handling.
  });

  testWidgets('dispose cancels an unfinished recording', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    await tester.pumpWidget(_app(const SizedBox()));
    await tester.pump();
    expect(capture.cancels, 1);
  });

  testWidgets('default completion finishes when any words were heard and cancels when none were heard', (tester) async {
    final capture = _Capture();
    bool? outcome;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) => outcome = made,
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    capture.live.value = 'my name';
    await tester.pump();
    await tester.tap(find.text(l10n.skip));
    await tester.pump();
    await tester.tap(find.text(l10n.skip));
    await tester.pump();
    await tester.tap(find.text(l10n.skip));
    await tester.pump();
    // The food backup has no new words yet, so Done waits; Skip moves on.
    expect(tester.widget<OmiButton>(find.widgetWithText(OmiButton, l10n.done)).onPressed, isNull);
    await tester.tap(find.text(l10n.skip));
    await tester.pump();
    expect(outcome, isTrue);
    expect(capture.finishes, 1);
    expect(capture.cancels, 0);
  });

  testWidgets('skipping everything with no words heard cancels and reports nothing made', (tester) async {
    final capture = _Capture();
    bool? outcome;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) => outcome = made,
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    for (var i = 0; i < 4; i++) {
      await tester.tap(find.text(l10n.skip));
      await tester.pump();
    }
    expect(outcome, isFalse);
    expect(capture.cancels, 1);
    expect(capture.finishes, 0);
  });

  testWidgets('no chip picked asks about this week, with two examples', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    await tester.tap(find.text(l10n.skip)); // name
    await tester.pump();
    // Next waits for a chip.
    expect(tester.widget<OmiButton>(find.widgetWithText(OmiButton, l10n.nextButton)).onPressed, isNull);
    await tester.tap(find.text(l10n.skip)); // help
    await tester.pump();
    expect(find.text(l10n.guidedFirstMemoryWeekQuestion), findsOneWidget);
    expect(find.text(l10n.guidedFirstMemoryWeekExamples), findsOneWidget);
    expect(l10n.guidedFirstMemoryWeekExamples.split('\n'), hasLength(2));
    expect(find.text(l10n.guidedFirstMemoryAnythingSmall), findsOneWidget);
  });

  testWidgets('a chip tapped twice turns off, and back goes one question at a time', (tester) async {
    final capture = _Capture();
    final key = GlobalKey<GuidedFirstMemoryStepState>();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      key: key,
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    expect(key.currentState!.goBack(), isFalse);
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    await tester.tap(find.text(l10n.skip));
    await tester.pump();
    await tester.tap(find.text(l10n.goals));
    await tester.pump();
    await tester.tap(find.text(l10n.goals));
    await tester.pump();
    expect(tester.widget<OmiFilterChip>(find.widgetWithText(OmiFilterChip, l10n.goals)).selected, isFalse);
    expect(key.currentState!.goBack(), isTrue);
    await tester.pump();
    expect(find.text(l10n.guidedFirstMemoryNameQuestion), findsWidgets);
    expect(capture.starts, 1);
  });

  testWidgets('no live words: 1 s of voice turns Next on and keeps the recording', (tester) async {
    final capture = _Capture();
    bool? outcome;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) => outcome = made,
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    OmiButton next() => tester.widget<OmiButton>(find.byKey(const Key('guided_first_memory_next')));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    capture.audio.value = 0.6;
    await tester.pump(const Duration(milliseconds: 500));
    expect(next().onPressed, isNull, reason: 'half a second (a lone word) is not yet an answer');
    await tester.pump(const Duration(milliseconds: 600));
    expect(next().onPressed, isNotNull);
    await tester.tap(find.byKey(const Key('guided_first_memory_next')));
    await tester.pump();
    // Each question starts again from zero.
    await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
    await tester.pump();
    capture.audio.value = 0;
    await tester.pump(const Duration(seconds: 3));
    expect(next().onPressed, isNull, reason: 'silence never counts');
    await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
    await tester.pump();
    expect(outcome, isTrue, reason: 'voice was heard, so the recording is finished, not thrown away');
    expect(capture.finishes, 1);
    expect(capture.cancels, 0);
  });

  testWidgets('room noise below speaking level never counts as an answer', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    for (var i = 0; i < 10; i++) {
      capture.audio.value = 0.1; // room noise, below speaking level
      await tester.pump(const Duration(milliseconds: 500));
    }
    expect(tester.widget<OmiButton>(find.byKey(const Key('guided_first_memory_next'))).onPressed, isNull);
  });

  testWidgets('skip, go back, then answer: only the latest choice counts', (tester) async {
    final capture = _Capture();
    final key = GlobalKey<GuidedFirstMemoryStepState>();
    GuidedAnswers? answers;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      key: key,
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
      onAnswered: (value) => answers = value,
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
    await tester.pump();
    key.currentState!.goBack();
    await tester.pump();
    capture.live.value = 'Sam';
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_next')));
    await tester.pump();
    for (var i = 0; i < 3; i++) {
      await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
      await tester.pump();
    }
    expect(answers!.answered, contains(GuidedQuestion.name));
    expect(answers!.skipped, isNot(contains(GuidedQuestion.name)));
  });

  testWidgets('Q1 shows a sentence to say: the account name, or a blank', (tester) async {
    for (final name in ['Sam', '']) {
      SharedPreferencesUtil().givenName = name;
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        key: UniqueKey(),
        deviceConnected: true,
        capture: _Capture(),
        onDone: ({required bool made}) {},
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      expect(find.text(l10n.guidedFirstMemoryNameExample(name.isEmpty ? '___' : name)), findsOneWidget);
      expect(find.text(l10n.guidedFirstMemoryNameHint), findsOneWidget);
    }
  });

  testWidgets('a chip picked then Skip counts as no pick', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_help_tasks')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
    await tester.pump();
    expect(find.text(l10n.guidedFirstMemoryWeekQuestion), findsOneWidget);
  });
}
