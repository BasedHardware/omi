import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/memories/widgets/memory_edit_sheet.dart';
import 'package:omi/pages/onboarding/guided_first_memory/first_memory_results.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_events.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/ui/omi_tokens.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

import '../../helpers/render_shells.dart';
import 'package:omi/ui/components/omi_button.dart';
import 'package:omi/ui/components/omi_filter_chip.dart';
import 'package:omi/ui/components/omi_spinner.dart';

class _Capture implements ActivationCapture {
  _Capture({this.result = ActivationStart.listening, this.conversationId, this.discarded = false});

  final ActivationStart result;
  final String? conversationId;
  final bool discarded;
  final ValueNotifier<String> live = ValueNotifier('');
  final ValueNotifier<double> audio = ValueNotifier(0);
  int starts = 0;
  int finishes = 0;
  Duration? finishTimeout;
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
    finishTimeout = timeout;
    finishes++;
    return ActivationResult(transcript: live.value, conversationId: conversationId, discarded: discarded);
  }

  @override
  Future<void> cancel() async {
    cancels++;
  }
}

/// A capture that times its words, as the real one does: [say] adds words spoken now, [rewrite]
/// replaces the whole text the way the server's words replace the phone's.
class _TimedCapture extends _Capture implements TimedLiveText {
  _TimedCapture() : super(conversationId: 'conv-1');

  final List<(DateTime, String)> _words = [];

  void say(String text) {
    _words.add((DateTime.now(), text));
    live.value = _words.map((w) => w.$2).join(' ');
  }

  /// Keeps each piece's time but changes the text, e.g. a sentence shown twice for a moment.
  void rewrite(List<String> texts) {
    for (var i = 0; i < texts.length && i < _words.length; i++) {
      _words[i] = (_words[i].$1, texts[i]);
    }
    live.value = _words.map((w) => w.$2).join(' ');
  }

  @override
  LiveTextMark markLiveText() => LiveTextMark(at: DateTime.now());

  @override
  String liveTextSince(LiveTextMark mark) => _words.where((w) => !w.$1.isBefore(mark.at)).map((w) => w.$2).join(' ');
}

/// A capture whose server words and shown words differ, as the real one's do: the phone's own recogniser
/// can keep words on the live text after the server closes a conversation and empties its own.
class _PhoneWordsCapture extends _Capture implements TimedLiveText {
  _PhoneWordsCapture({super.discarded}) : super(conversationId: 'conv-2');

  final ValueNotifier<String> server = ValueNotifier('');

  /// What [liveTextSince] answers: the phone's words can be dated before the question and left out.
  String since = '';

  void hear(String text) {
    since = text;
    server.value = text;
    live.value = text;
  }

  /// The server closes the conversation; the phone's words stay on the live text.
  void close() {
    since = '';
    server.value = '';
    live.value = 'need to call the plumber';
  }

  @override
  ValueListenable<String> get heardText => server;
  @override
  LiveTextMark markLiveText() => LiveTextMark(at: DateTime.now());
  @override
  String liveTextSince(LiveTextMark mark) => since;
}

/// A capture that counts its audio, as the real one does: [arrive] is one piece of audio coming in.
class _CountingCapture extends _Capture implements CountsAudioArrival {
  @override
  int audioArrivals = 0;

  /// The Omi is connected and recording; false once it disconnects or is paused.
  @override
  bool streaming = true;

  void arrive() => audioArrivals++;
}

/// A capture that keeps a voice sample, as the real one does: [voice] is how far it is (0–1).
class _VoiceCapture extends _Capture implements VoiceSampleProgress {
  final ValueNotifier<double> voice = ValueNotifier(0);

  @override
  ValueListenable<double> get voiceProgress => voice;
}

/// A capture that also says how close the sample is to being saved (words or loud speech).
class _EnrollCapture extends _VoiceCapture implements VoiceEnrollProgress {
  final ValueNotifier<double> enroll = ValueNotifier(0);

  @override
  ValueListenable<double> get enrollProgress => enroll;
}

/// Keeps what the step reports instead of sending it.
class _Events extends GuidedFirstMemoryEvents {
  final sent = <RegisteredEvent>[];

  @override
  void emit(RegisteredEvent event) => sent.add(event);

  /// Today's first-memory events, by name.
  final firstMemoryEvents = <String, Map<String, Object>>{};

  @override
  void firstMemory(String event, Map<String, Object> properties) =>
      firstMemoryEvents[event] = {...properties, 'guided': true};

  List<String> get names => [for (final e in sent) e.wireName];

  Map<String, Object> only(String name) => sent.singleWhere((e) => e.wireName == name).properties;
}

/// Answers each ask with the next scripted lookup; the last one repeats.
class _Source implements GuidedMemorySource {
  _Source(this.script);

  final List<GuidedMemoryLookup Function()> script;
  int asks = 0;

  @override
  Future<GuidedMemoryLookup> memoriesFor({required DateTime since, String? conversationId}) async {
    final next = script[asks < script.length ? asks : script.length - 1];
    asks++;
    return next();
  }
}

GuidedMemoryLookup _none() => const GuidedMemoryLookup(ok: true);
GuidedMemoryLookup _fail() => const GuidedMemoryLookup(ok: false);

Memory _memory(String id, String content, {int second = 0}) => Memory(
      id: id,
      uid: 'reader',
      content: content,
      category: MemoryCategory.interesting,
      createdAt: DateTime.utc(2026, 12, 12, 9, 0, second),
      updatedAt: DateTime.utc(2026, 12, 12, 9, 0, second),
      conversationId: 'conv-1',
      visibility: MemoryVisibility.private,
    );

final _saved = [_memory('m1', 'You like to be called Sam'), _memory('m2', 'You need to call the plumber', second: 1)];
GuidedMemoryLookup _found() => GuidedMemoryLookup(ok: true, memories: _saved);

MemoriesProvider? _memories;

Widget _app(Widget child) => ChangeNotifierProvider<MemoriesProvider>.value(
      value: _memories!,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: Scaffold(body: child),
      ),
    );

/// Scrolls [finder] into view first, as a reader would at large text sizes, then taps it.
Future<void> _tapVisible(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.tap(finder);
}

/// Answers Q1 and Q3 out loud (tasks chip) and taps Done: the step moves to saving.
Future<void> _answerAll(WidgetTester tester, _Capture capture, {bool pickChip = true}) async {
  final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
  await _tapVisible(tester, find.text(l10n.guidedFirstMemoryLetsGo));
  await tester.pump();
  capture.live.value = 'You can call me Sam.';
  await tester.pump();
  await _tapVisible(tester, find.byKey(const Key('guided_first_memory_next')));
  await tester.pump();
  if (pickChip) {
    await _tapVisible(tester, find.byKey(const Key('guided_first_memory_help_tasks')));
    await tester.pump();
    await _tapVisible(tester, find.byKey(const Key('guided_first_memory_next')));
  } else {
    await _tapVisible(tester, find.byKey(const Key('guided_first_memory_skip')));
  }
  await tester.pump();
  capture.live.value = 'You can call me Sam. I need to call the plumber.';
  await tester.pump();
  await _tapVisible(tester, find.byKey(const Key('guided_first_memory_next')));
  await tester.pump();
}

/// Leaves the step so every timer it started stops.
Future<void> _leave(WidgetTester tester) async {
  await tester.pumpWidget(_app(const SizedBox()));
  await tester.pump();
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'reader';
    _memories = MemoriesProvider(deleteMemoryRequest: (_) async => true);
  });

  tearDown(() => _memories?.dispose());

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

  testWidgets('skip on Q3 shows food backup once; the answers are kept and the recording finishes once',
      (tester) async {
    final capture = _Capture(conversationId: 'conv-1');
    final key = GlobalKey<GuidedFirstMemoryStepState>();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      key: key,
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
      memorySource: _Source([_none]),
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
    final answers = key.currentState!.answers;
    expect(answers, isNotNull);
    expect(answers!.help, [GuidedHelp.tasks]);
    expect(answers.answered, containsAll([GuidedQuestion.name, GuidedQuestion.help, GuidedQuestion.food]));
    expect(answers.skipped, contains(GuidedQuestion.oneThing));
    expect(answers.heardAnything, isTrue);
    expect(capture.finishes, 1);
    expect(capture.cancels, 0);
    expect(capture.starts, 1);
    expect(find.text(l10n.guidedFirstMemorySavingTitle), findsOneWidget);
    await _leave(tester);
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

  testWidgets('words heard: the recording finishes once, and Continue shows on Saving only after 15 s', (tester) async {
    final capture = _Capture(conversationId: 'conv-1');
    bool? outcome;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) => outcome = made,
      memorySource: _Source([_none]),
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
    expect(find.text(l10n.guidedFirstMemorySavingTitle), findsOneWidget);
    expect(capture.finishes, 1);
    expect(capture.cancels, 0);
    expect(find.byKey(const Key('guided_first_memory_primary')), findsNothing);
    await tester.pump(const Duration(seconds: 14));
    expect(find.byKey(const Key('guided_first_memory_primary')), findsNothing);
    await tester.pump(const Duration(seconds: 1));
    expect(find.text(l10n.guidedFirstMemorySavingContinueHint), findsOneWidget);
    await tester.tap(find.byKey(const Key('guided_first_memory_primary')));
    await tester.pump();
    expect(outcome, isTrue);
    expect(find.byKey(const ValueKey('guided_first_memory_saving')), findsOneWidget); // saving goes on behind
    await _leave(tester);
  });

  testWidgets('skipping everything with no words heard cancels and says no problem', (tester) async {
    final capture = _Capture();
    final key = GlobalKey<GuidedFirstMemoryStepState>();
    bool? outcome;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      key: key,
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
    expect(outcome, isNull);
    expect(capture.cancels, 1);
    expect(capture.finishes, 0);
    expect(find.text(l10n.guidedFirstMemoryNoProblem), findsOneWidget); // no blame, never "nothing saved"
    expect(find.text(l10n.guidedFirstMemoryNothingBody), findsOneWidget);
    expect(key.currentState!.goBack(), isTrue); // Back stays: nothing moves
    await tester.pump();
    expect(find.text(l10n.guidedFirstMemoryNothingBody), findsOneWidget);
    await tester.tap(find.byKey(const Key('guided_first_memory_primary')));
    await tester.pump();
    expect(outcome, isFalse);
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

  testWidgets('Back shows the earlier answer with Next on; speaking again replaces it, never mixes', (tester) async {
    final capture = _Capture();
    final key = GlobalKey<GuidedFirstMemoryStepState>();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      key: key,
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    Finder said(String text) => find.textContaining(text, findRichText: true);
    bool nextOn() => tester.widget<OmiButton>(find.byKey(const Key('guided_first_memory_next'))).onPressed != null;
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    capture.live.value = 'You can call me Sam.';
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_next')));
    await tester.pump();
    await tester.tap(find.text(l10n.tasks));
    await tester.pump();

    expect(key.currentState!.goBack(), isTrue);
    await tester.pump();
    expect(said('You can call me Sam.'), findsOneWidget, reason: 'the earlier answer is still there');
    expect(nextOn(), isTrue, reason: 'no need to say it again');
    Color? colorOf(String text) => tester.widget<Text>(find.text(text)).style?.color;
    expect(colorOf('You can call me Sam.'), OmiColors.textSecondary, reason: 'the earlier answer shows in grey');

    capture.live.value = 'You can call me Sam. Call me Sammy.';
    await tester.pump();
    expect(said('Call me Sammy.'), findsOneWidget);
    expect(said('You can call me Sam.'), findsNothing, reason: 'new words replace the old answer');
    expect(colorOf('Call me Sammy.'), isNot(OmiColors.textSecondary), reason: 'new words are in the usual color');
    capture.live.value = 'You can call me Sam.'; // the words are rewritten for a moment
    await tester.pump();
    expect(said('You can call me Sam.'), findsNothing, reason: 'the earlier answer never comes back');
    capture.live.value = 'You can call me Sam. Call me Sammy.';
    await tester.pump();

    await tester.tap(find.byKey(const Key('guided_first_memory_next')));
    await tester.pump();
    expect(tester.widget<OmiFilterChip>(find.widgetWithText(OmiFilterChip, l10n.tasks)).selected, isTrue);
    await tester.tap(find.byKey(const Key('guided_first_memory_next')));
    await tester.pump();
    expect(said('Call me Sammy.'), findsNothing, reason: 'question 3 never shows question 1\'s words');
    expect(nextOn(), isFalse, reason: 'question 3 was not answered yet');
    await _leave(tester);
  });

  group('a long quiet closes the conversation mid-way (the server empties the words)', () {
    Future<(_Capture, AppLocalizations)> open(WidgetTester tester) async {
      final capture = _Capture(conversationId: 'conv-1');
      SharedPreferencesUtil().givenName = 'Sam';
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
        memorySource: _Source([_found]),
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await _tapVisible(tester, find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      capture.live.value = 'You can call me Sam.';
      await tester.pump();
      return (capture, l10n);
    }

    const next = Key('guided_first_memory_next');
    const skip = Key('guided_first_memory_skip');

    testWidgets('the answer stays on screen and Next stays on; new words then replace it', (tester) async {
      final (capture, _) = await open(tester);
      capture.live.value = '';
      await tester.pump();
      expect(find.text('You can call me Sam.'), findsOneWidget);
      expect(tester.widget<OmiButton>(find.byKey(next)).onPressed, isNotNull);
      capture.live.value = 'Call me Sammy.';
      await tester.pump();
      expect(find.text('Call me Sammy.'), findsOneWidget);
      expect(find.text('You can call me Sam.'), findsNothing);
      await _leave(tester);
    });

    testWidgets('then the rest skipped: the name was heard, so the recording finishes and its memory shows',
        (tester) async {
      final (capture, l10n) = await open(tester);
      await _tapVisible(tester, find.byKey(next));
      await tester.pump();
      capture.live.value = '';
      await tester.pump();
      for (var i = 0; i < 3; i++) {
        await _tapVisible(tester, find.byKey(skip));
        await tester.pump();
      }
      await tester.pump();
      expect(capture.cancels, 0);
      expect(capture.finishes, 1);
      expect(find.text(l10n.guidedFirstMemoryGotItName('Sam')), findsOneWidget);
      await _leave(tester);
    });

    /// Q1 and the chips answered, then Q3 answered and the conversation closed by a long quiet.
    Future<_Source> answerThenClose(
        WidgetTester tester, _PhoneWordsCapture capture, List<GuidedMemoryLookup Function()> script) async {
      final source = _Source(script);
      SharedPreferencesUtil().givenName = 'Sam';
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
        memorySource: source,
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await _tapVisible(tester, find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      capture.hear('You can call me Sam.');
      await tester.pump();
      await _tapVisible(tester, find.byKey(next));
      await tester.pump();
      capture.since = '';
      await _tapVisible(tester, find.byKey(skip));
      await tester.pump();
      capture.hear('I need to call the plumber.');
      await tester.pump();
      capture.close();
      await tester.pump();
      return source;
    }

    testWidgets('the phone still holds its own words: the answer stays on screen all the same', (tester) async {
      final capture = _PhoneWordsCapture();
      await answerThenClose(tester, capture, [_found]);
      expect(find.text('I need to call the plumber.'), findsOneWidget);
      expect(tester.widget<OmiButton>(find.byKey(next)).onPressed, isNotNull);
      await _tapVisible(tester, find.byKey(next));
      await tester.pump();
      expect(capture.finishTimeout, GuidedFirstMemoryStep.closedPartWait);
      await _leave(tester);
    });

    testWidgets('the empty part after the answers is not kept: their memories, still being written, show',
        (tester) async {
      final capture = _PhoneWordsCapture(discarded: true);
      await answerThenClose(tester, capture, [_none, _none, _none, _found]);
      await _tapVisible(tester, find.byKey(next));
      await tester.pump();
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      expect(find.text(l10n.guidedFirstMemoryNoProblemName('Sam')), findsNothing, reason: 'something was said');
      for (var i = 0; i < 3; i++) {
        await tester.pump(const Duration(seconds: 3));
      }
      expect(find.text(l10n.guidedFirstMemoryGotItName('Sam')), findsOneWidget);
      await _leave(tester);
    });

    testWidgets('no live words from the server: after two minutes the last part alone never says nothing saved',
        (tester) async {
      // Only the phone's words show, so nothing says the server closed the part with the answers.
      final capture = _PhoneWordsCapture(discarded: true);
      SharedPreferencesUtil().givenName = 'Sam';
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
        memorySource: _Source([_none, _none, _found]),
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await _tapVisible(tester, find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      capture.since = 'You can call me Sam.';
      capture.live.value = 'You can call me Sam.';
      await tester.pump(const Duration(minutes: 2, seconds: 5));
      await _tapVisible(tester, find.byKey(next));
      await tester.pump();
      for (var i = 0; i < 3; i++) {
        await _tapVisible(tester, find.byKey(skip));
        await tester.pump();
      }
      expect(capture.finishes, 1);
      expect(find.text(l10n.guidedFirstMemoryNoProblemName('Sam')), findsNothing);
      for (var i = 0; i < 3; i++) {
        await tester.pump(const Duration(seconds: 3));
      }
      expect(find.text(l10n.guidedFirstMemoryGotItName('Sam')), findsOneWidget);
      await _leave(tester);
    });

    testWidgets('two minutes without a word is still nothing heard', (tester) async {
      final capture = _PhoneWordsCapture();
      SharedPreferencesUtil().givenName = 'Sam';
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
        memorySource: _Source([_found]),
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await _tapVisible(tester, find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump(const Duration(minutes: 3));
      for (var i = 0; i < 4; i++) {
        await _tapVisible(tester, find.byKey(skip));
        await tester.pump();
      }
      expect(capture.finishes, 0);
      expect(capture.cancels, 1);
      await _leave(tester);
    });

    testWidgets('nothing said in the open part: Saving does not wait the whole window for notes', (tester) async {
      final (capture, _) = await open(tester);
      capture.live.value = '';
      await tester.pump();
      await _tapVisible(tester, find.byKey(next));
      await tester.pump();
      for (var i = 0; i < 3; i++) {
        await _tapVisible(tester, find.byKey(skip));
        await tester.pump();
      }
      expect(capture.finishTimeout, GuidedFirstMemoryStep.closedPartWait);
      await _leave(tester);
    });
  });

  testWidgets('a visible Back shows on questions 2 and 3 only, and steps back one question', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    const back = Key('onboarding_back');
    expect(find.byKey(back), findsNothing); // welcome
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    expect(find.byKey(back), findsNothing); // question 1: its back is the flow's
    await tester.tap(find.text(l10n.skip));
    await tester.pump();
    expect(find.byKey(back), findsOneWidget); // question 2
    await tester.tap(find.text(l10n.skip));
    await tester.pump();
    expect(find.byKey(back), findsOneWidget); // question 3
    await tester.tap(find.byKey(back));
    await tester.pump();
    expect(find.text(l10n.guidedFirstMemoryHelpQuestion), findsWidgets);
    await tester.tap(find.byKey(back));
    await tester.pump();
    expect(find.text(l10n.guidedFirstMemoryNameQuestion), findsWidgets);
    expect(capture.starts, 1); // one recording throughout
    expect(capture.cancels, 0);
  });

  testWidgets('no live words: 1 s of voice turns Next on and keeps the recording', (tester) async {
    final capture = _Capture(conversationId: 'conv-1');
    bool? outcome;
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) => outcome = made,
      memorySource: _Source([_none]),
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
    expect(find.text(l10n.guidedFirstMemorySavingTitle), findsOneWidget,
        reason: 'voice was heard, so the recording is saved, not thrown away');
    expect(outcome, isNull);
    expect(capture.finishes, 1);
    expect(capture.cancels, 0);
    await _leave(tester);
  });

  testWidgets('each question shows only its own words, even when the text is rewritten', (tester) async {
    // On a real pendant the box showed a sentence twice for a moment while the server's words
    // replaced the phone's. Cut by length, part of the first answer showed up in the third question.
    final capture = _TimedCapture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    var l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    capture.say('You can call me Sam.');
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_next')));
    await tester.pump();
    l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.tasks));
    await tester.pump();
    await tester.tap(find.byKey(const Key('guided_first_memory_next')));
    await tester.pump();
    // The third question is open; the first answer's text grows as it is rewritten.
    capture.rewrite(['You can call me Sam. Uh, you can call me Sam.']);
    await tester.pump();
    expect(find.textContaining('call me Sam'), findsNothing);
    final done = find.byKey(const Key('guided_first_memory_next'));
    expect(tester.widget<OmiButton>(done).onPressed, isNull, reason: 'old words never turn Done on');
    capture.say('I need to buy milk tonight.');
    await tester.pump();
    expect(find.textContaining('buy milk tonight'), findsOneWidget);
    expect(tester.widget<OmiButton>(done).onPressed, isNotNull);
    await _leave(tester);
  });

  group('voice bar', () {
    Future<_VoiceCapture> listen(WidgetTester tester) async {
      final capture = _VoiceCapture();
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      return capture;
    }

    AppLocalizations l10nOf(WidgetTester tester) =>
        AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    double barValue(WidgetTester tester) =>
        tester.widget<LinearProgressIndicator>(find.byType(LinearProgressIndicator)).value!;
    OmiButton next(WidgetTester tester) => tester.widget<OmiButton>(find.byKey(const Key('guided_first_memory_next')));

    testWidgets('fills across both spoken answers, hides on the chips, and says why while it fills', (tester) async {
      final capture = await listen(tester);
      final bar = find.byKey(const Key('guided_first_memory_voice'));
      expect(bar, findsOneWidget);
      expect(find.text(l10nOf(tester).guidedFirstMemoryLearningVoice), findsOneWidget);
      expect(find.text(l10nOf(tester).firstMemoryKeepTalking), findsOneWidget);
      capture.live.value = 'You can call me Sam.';
      capture.voice.value = 0.4;
      await tester.pump();
      expect(barValue(tester), 0.4);
      expect(find.text(l10nOf(tester).firstMemoryKeepTalking), findsOneWidget);
      final box = find.byKey(const Key('guided_first_memory_live_words'));
      expect(tester.getBottomLeft(bar).dy, lessThanOrEqualTo(tester.getTopLeft(box).dy),
          reason: 'the line and bar sit above the live words, read before speaking');
      capture.voice.value = 0.5;
      await tester.pump();
      expect(find.text(l10nOf(tester).guidedFirstMemoryAlmost), findsOneWidget, reason: 'half full: almost there');
      expect(find.text(l10nOf(tester).firstMemoryKeepTalking), findsNothing);
      capture.voice.value = 0.4;
      await tester.pump();
      await tester.tap(find.byKey(const Key('guided_first_memory_next')));
      await tester.pump();
      expect(bar, findsNothing, reason: 'no talking on the chips question');
      await tester.tap(find.text(l10nOf(tester).tasks));
      await tester.pump();
      await tester.tap(find.byKey(const Key('guided_first_memory_next')));
      await tester.pump();
      expect(bar, findsOneWidget);
      expect(barValue(tester), 0.4, reason: 'the third question carries on from the first');
      expect(find.text(l10nOf(tester).guidedFirstMemoryAnythingSmall), findsNothing,
          reason: 'next to "Answer in a full sentence." it would say the opposite');
      expect(next(tester).onPressed, isNull, reason: 'Done still waits for this answer, not for the bar');
      capture.voice.value = 1;
      await tester.pump();
      expect(find.text(l10nOf(tester).firstMemoryGotYourVoice), findsOneWidget);
      expect(find.text(l10nOf(tester).guidedFirstMemoryLearningVoice), findsNothing);
      await _leave(tester);
    });

    testWidgets('the bar follows how close the voice is to being saved, not loud speech alone', (tester) async {
      final capture = _EnrollCapture();
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
      )));
      await _tapVisible(tester, find.text(l10nOf(tester).guidedFirstMemoryLetsGo));
      await tester.pump();
      capture.voice.value = 0.2; // short loud speech
      capture.enroll.value = 1; // but enough words: the voice will be saved
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.text(l10nOf(tester).firstMemoryGotYourVoice), findsOneWidget);
      expect(find.text(l10nOf(tester).guidedFirstMemoryLearningVoice), findsNothing);
      await _leave(tester);
    });

    testWidgets('largest text on the smallest phone: both spoken questions with the bar never overflow',
        (tester) async {
      const size = Size(375, 667);
      tester.view.physicalSize = size * 3;
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);
      final capture = _VoiceCapture();
      await tester.pumpWidget(_app(MediaQuery(
        data: const MediaQueryData(size: size, textScaler: TextScaler.linear(2)),
        child: GuidedFirstMemoryStep(deviceConnected: true, capture: capture, onDone: ({required bool made}) {}),
      )));
      await _tapVisible(tester, find.text(l10nOf(tester).guidedFirstMemoryLetsGo));
      await tester.pump();
      capture.live.value = 'You can call me Sam.';
      capture.voice.value = 0.4;
      await tester.pump();
      expect(tester.takeException(), isNull);
      await _tapVisible(tester, find.byKey(const Key('guided_first_memory_next')));
      await tester.pump();
      await _tapVisible(tester, find.text(l10nOf(tester).tasks));
      await tester.pump();
      await _tapVisible(tester, find.byKey(const Key('guided_first_memory_next')));
      await tester.pump();
      capture.voice.value = 1; // the line slides shut
      await tester.pump(const Duration(milliseconds: 300));
      expect(tester.takeException(), isNull);
      expect(find.byKey(const Key('guided_first_memory_voice')), findsOneWidget);
      await _leave(tester);
    });

    testWidgets('never holds up Next: a short answer goes on with the bar far from full', (tester) async {
      final capture = await listen(tester);
      capture.live.value = 'Sam.';
      capture.voice.value = 0.05;
      await tester.pump();
      expect(next(tester).onPressed, isNotNull);
      await _leave(tester);
    });

    testWidgets('a reader whose voice Omi already knows sees no bar', (tester) async {
      SharedPreferencesUtil().hasSpeakerProfile = true;
      addTearDown(() => SharedPreferencesUtil().hasSpeakerProfile = false);
      await listen(tester);
      expect(find.byKey(const Key('guided_first_memory_voice')), findsNothing);
      await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
      await tester.pump();
      await tester.tap(find.text(l10nOf(tester).tasks));
      await tester.pump();
      await tester.tap(find.byKey(const Key('guided_first_memory_next')));
      await tester.pump();
      expect(find.text(l10nOf(tester).guidedFirstMemoryAnythingSmall), findsOneWidget,
          reason: 'without the bar, the easy-answer hint stays');
      expect(find.text(l10nOf(tester).guidedFirstMemoryLearningVoice), findsNothing);
      await _leave(tester);
    });
  });

  group('no audio arriving', () {
    Future<_CountingCapture> listen(WidgetTester tester) async {
      final capture = _CountingCapture();
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      return capture;
    }

    String cantHear(WidgetTester tester) =>
        AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep))).onboardingActNoAudioOmi;
    String listening(WidgetTester tester) =>
        AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep))).guidedFirstMemoryListening;

    testWidgets('after 15 s with no audio at all, the box says Omi can\'t hear yet; audio brings Listening back',
        (tester) async {
      // On a real pendant still sending older recordings, the box said "Listening" for over two minutes
      // while nothing said reached it.
      final capture = await listen(tester);
      await tester.pump(const Duration(seconds: 14));
      expect(find.text(listening(tester)), findsOneWidget);
      expect(find.text(cantHear(tester)), findsNothing);
      await tester.pump(const Duration(seconds: 2));
      expect(find.text(cantHear(tester)), findsOneWidget);
      expect(find.text(listening(tester)), findsNothing);
      capture.arrive();
      await tester.pump(const Duration(seconds: 1));
      expect(find.text(listening(tester)), findsOneWidget);
      expect(find.text(cantHear(tester)), findsNothing);
      await _leave(tester);
    });

    testWidgets('a quiet room still sends audio: never "can\'t hear"', (tester) async {
      final capture = await listen(tester);
      for (var i = 0; i < 60; i++) {
        capture.arrive(); // quiet audio: level stays 0, but it arrives
        await tester.pump(const Duration(seconds: 1));
      }
      expect(find.text(cantHear(tester)), findsNothing);
      expect(find.text(listening(tester)), findsOneWidget);
      await _leave(tester);
    });

    testWidgets('audio that arrived while listening was starting counts: a quiet pause after it is normal',
        (tester) async {
      final capture = _CountingCapture()..audioArrivals = 3; // arrived during start, then silence
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      await tester.pump(const Duration(seconds: 30));
      expect(find.text(cantHear(tester)), findsNothing);
      await _leave(tester);
    });

    testWidgets('after audio has flowed, a long quiet pause is normal: never "can\'t hear"', (tester) async {
      // A real Omi sends nothing at all in silence (its microphone sleeps): reading the next question
      // or thinking after Back used to flip the box to "can't hear" after 15 s.
      final capture = await listen(tester);
      capture.arrive();
      await tester.pump(const Duration(seconds: 60));
      expect(find.text(cantHear(tester)), findsNothing);
      expect(find.text(listening(tester)), findsOneWidget);
      await _leave(tester);
    });

    testWidgets('once audio has flowed, an Omi no longer recording for 5 s says it can\'t hear; a blip never does',
        (tester) async {
      final capture = await listen(tester);
      capture.arrive();
      await tester.pump(const Duration(seconds: 1));
      // A short Bluetooth blip.
      capture.streaming = false;
      await tester.pump(const Duration(seconds: 3));
      capture.streaming = true;
      await tester.pump(const Duration(seconds: 3));
      expect(find.text(cantHear(tester)), findsNothing);
      // Disconnected (or paused) for good.
      capture.streaming = false;
      await tester.pump(GuidedFirstMemoryStep.lostAfter + const Duration(seconds: 1));
      expect(find.text(cantHear(tester)), findsOneWidget);
      // Back and recording: Listening again.
      capture.streaming = true;
      await tester.pump(const Duration(seconds: 1));
      expect(find.text(listening(tester)), findsOneWidget);
      expect(find.text(cantHear(tester)), findsNothing);
      await _leave(tester);
    });

    testWidgets('a capture that cannot count its audio keeps saying Listening', (tester) async {
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: _Capture(),
        onDone: ({required bool made}) {},
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      await tester.pump(const Duration(seconds: 30));
      expect(find.text(l10n.onboardingActNoAudioOmi), findsNothing);
      await _leave(tester);
    });
  });

  testWidgets('short loud noises spread over two minutes never add up to an answer', (tester) async {
    // On a real pendant, bumps and clicks reached speaking level for a moment now and then while
    // nobody talked; added up over two minutes they used to turn Done on.
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    OmiButton next() => tester.widget<OmiButton>(find.byKey(const Key('guided_first_memory_next')));
    for (var i = 0; i < 40; i++) {
      capture.audio.value = 0.9; // a bump: loud, but only 0.3 s
      await tester.pump(const Duration(milliseconds: 300));
      capture.audio.value = 0;
      await tester.pump(const Duration(milliseconds: 2700));
    }
    expect(next().onPressed, isNull, reason: '12 s of short noises in 2 minutes is not a person talking');
    // A real sentence still turns Next on.
    capture.audio.value = 0.6;
    await tester.pump(const Duration(milliseconds: 1100));
    expect(next().onPressed, isNotNull);
    await _leave(tester);
  });

  testWidgets('a meter held at a loud level with no new audio never turns Next on', (tester) async {
    // On a real Omi the meter stayed at the last loud packet once the pendant went quiet, and Done
    // turned on in silence before anyone spoke.
    final capture = _CountingCapture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    OmiButton next() => tester.widget<OmiButton>(find.byKey(const Key('guided_first_memory_next')));
    capture.arrive();
    capture.audio.value = 0.6; // the last loud packet, then nothing
    await tester.pump(const Duration(seconds: 3));
    expect(next().onPressed, isNull, reason: 'a held level with no audio arriving is silence, not speech');
    // Real speech: loud, and audio keeps arriving.
    for (var i = 0; i < 12; i++) {
      capture.arrive();
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(next().onPressed, isNotNull);
    await _leave(tester);
  });

  testWidgets('talk with natural pauses still counts', (tester) async {
    final capture = _Capture();
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
    )));
    final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
    await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
    await tester.pump();
    // "You can... call me... Sam": 0.4 s of voice, 0.2 s pause, three times.
    for (var i = 0; i < 3; i++) {
      capture.audio.value = 0.6;
      await tester.pump(const Duration(milliseconds: 400));
      capture.audio.value = 0;
      await tester.pump(const Duration(milliseconds: 200));
    }
    expect(tester.widget<OmiButton>(find.byKey(const Key('guided_first_memory_next'))).onPressed, isNotNull);
    await _leave(tester);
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
    await tester.pumpWidget(_app(GuidedFirstMemoryStep(
      key: key,
      deviceConnected: true,
      capture: capture,
      onDone: ({required bool made}) {},
      memorySource: _Source([_none]),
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
    final answers = key.currentState!.answers!;
    expect(answers.answered, contains(GuidedQuestion.name));
    expect(answers.skipped, isNot(contains(GuidedQuestion.name)));
    await _leave(tester);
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

  group('after the questions', () {
    Future<_Source> pumpStep(WidgetTester tester, List<GuidedMemoryLookup Function()> script,
        {_Capture? capture, GlobalKey<GuidedFirstMemoryStepState>? key, void Function(bool)? done}) async {
      final source = _Source(script);
      final c = capture ?? _Capture(conversationId: 'conv-1');
      SharedPreferencesUtil().givenName = 'Sam';
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        key: key,
        deviceConnected: true,
        capture: c,
        onDone: ({required bool made}) => done?.call(made),
        memorySource: source,
      )));
      await _answerAll(tester, c);
      return source;
    }

    AppLocalizations l10nOf(WidgetTester tester) =>
        AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));

    testWidgets('memories arrive: What Omi saved lists them with Edit and the chips picked', (tester) async {
      bool? outcome;
      final key = GlobalKey<GuidedFirstMemoryStepState>();
      final source = await pumpStep(tester, [_none, _found], key: key, done: (made) => outcome = made);
      final l10n = l10nOf(tester);
      expect(find.text(l10n.guidedFirstMemorySavingTitle), findsOneWidget);
      expect(key.currentState!.goBack(), isTrue); // Back stays: the answers are handed over
      await tester.pump(GuidedFirstMemoryStep.continueAfter ~/ 5); // second ask, 3 s in
      expect(source.asks, 2);
      expect(find.text(l10n.guidedFirstMemoryGotItName('Sam')), findsOneWidget);
      expect(find.text('You like to be called Sam'), findsOneWidget);
      expect(find.text('You need to call the plumber'), findsOneWidget);
      expect(find.byKey(const ValueKey('guided_first_memory_edit_m1')), findsOneWidget);
      expect(find.text(l10n.guidedFirstMemoryHelpWith(l10n.tasks)), findsOneWidget);
      expect(find.bySemanticsLabel(l10n.guidedFirstMemoryEditMemory('You like to be called Sam')), findsOneWidget);
      await tester.pump(const Duration(minutes: 3));
      // Found: it keeps asking for memories still being written (each 3 s for 20 s, then each 10 s), and
      // stops at the 2-minute limit.
      final settled = source.asks;
      await tester.pump(const Duration(minutes: 3));
      expect(source.asks, settled, reason: 'the asks end: nothing asks forever');
      expect(outcome, isNull, reason: 'the saved screen waits for the reader: it never leaves on its own');
      expect(find.text('You like to be called Sam'), findsOneWidget);
      await tester.tap(find.byKey(const Key('guided_first_memory_primary')));
      await tester.pump();
      expect(outcome, isTrue);
      await _leave(tester);
    });

    testWidgets('none by 45 s: still writing, asked quietly, and memories that arrive later still show',
        (tester) async {
      var ready = false;
      final source = await pumpStep(tester, [() => ready ? _found() : _none()]);
      final l10n = l10nOf(tester);
      await tester.pump(GuidedFirstMemoryStep.saveWindow);
      expect(find.text(l10n.guidedFirstMemoryAlmostName('Sam')), findsOneWidget);
      expect(find.text(l10n.guidedFirstMemoryStillNote), findsOneWidget);
      final asksAtWindow = source.asks;
      await tester.pump(const Duration(seconds: 10));
      expect(source.asks, lessThanOrEqualTo(asksAtWindow + 2)); // every 10 s now, not every 3 s
      ready = true;
      await tester.pump(const Duration(seconds: 10));
      expect(find.text('You like to be called Sam'), findsOneWidget);
      await _leave(tester);
    });

    testWidgets('once checking stops, nothing spins: the spinner goes with the "show up here" note', (tester) async {
      await pumpStep(tester, [_none]);
      final l10n = l10nOf(tester);
      await tester.pump(GuidedFirstMemoryStep.saveWindow);
      expect(find.byType(OmiSpinner), findsOneWidget);
      expect(find.text(l10n.guidedFirstMemoryStillNote), findsOneWidget);
      await tester.pump(const Duration(minutes: 3));
      expect(find.byType(OmiSpinner), findsNothing, reason: 'a spinner after checking stopped would spin forever');
      expect(find.text(l10n.guidedFirstMemoryStillNote), findsNothing);
      expect(find.byKey(const Key('guided_first_memory_primary')), findsOneWidget, reason: 'Continue is still there');
      await _leave(tester);
    });

    testWidgets('the phone never learned the talk\'s id: the memories are still found by time and shown',
        (tester) async {
      final source = await pumpStep(tester, [_found], capture: _Capture());
      await tester.pump();
      await tester.pump();
      expect(source.asks, greaterThan(0));
      expect(find.text('You like to be called Sam'), findsOneWidget);
      expect(find.text(l10nOf(tester).guidedFirstMemoryAlmostName('Sam')), findsNothing);
      await _leave(tester);
    });

    testWidgets('asks stop after 2 minutes', (tester) async {
      final source = await pumpStep(tester, [_none]);
      await tester.pump(const Duration(minutes: 2));
      final asks = source.asks;
      await tester.pump(const Duration(minutes: 2));
      expect(source.asks, asks);
      expect(find.text(l10nOf(tester).guidedFirstMemoryAlmostName('Sam')), findsOneWidget);
      expect(find.text(l10nOf(tester).guidedFirstMemoryStillNote), findsNothing); // no longer checking
      await _leave(tester);
    });

    testWidgets('loading fails: couldn’t load (never an empty list), Try Again then finds them', (tester) async {
      var online = false;
      final source = await pumpStep(tester, [() => online ? _found() : _fail()]);
      final l10n = l10nOf(tester);
      await tester.pump(GuidedFirstMemoryStep.saveWindow);
      expect(find.text(l10n.guidedFirstMemoryLoadFailed), findsOneWidget);
      expect(find.text(l10n.guidedFirstMemoryNothingBody), findsNothing);
      final asks = source.asks;
      await tester.pump(const Duration(seconds: 30));
      expect(source.asks, asks); // waits for the reader
      online = true;
      await tester.tap(find.text(l10n.tryAgain));
      await tester.pump();
      await tester.pump();
      expect(find.text('You like to be called Sam'), findsOneWidget);
      await _leave(tester);
    });

    testWidgets('one failed ask in the middle is retried, not shown', (tester) async {
      await pumpStep(tester, [_fail, _none, _found]);
      await tester.pump(const Duration(seconds: 3));
      await tester.pump(const Duration(seconds: 3));
      expect(find.text('You like to be called Sam'), findsOneWidget);
      await _leave(tester);
    });

    testWidgets('Omi kept nothing from the talk: no problem, and no asks', (tester) async {
      bool? outcome;
      final source = await pumpStep(tester, [_found],
          capture: _Capture(conversationId: 'conv-1', discarded: true), done: (made) => outcome = made);
      await tester.pump();
      expect(find.text(l10nOf(tester).guidedFirstMemoryNoProblemName('Sam')), findsOneWidget);
      expect(source.asks, 0);
      await tester.tap(find.byKey(const Key('guided_first_memory_primary')));
      await tester.pump();
      expect(outcome, isTrue); // the talk did become a conversation
      await _leave(tester);
    });

    testWidgets('Edit opens Omi’s own edit sheet for that memory', (tester) async {
      await pumpStep(tester, [_found]);
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('guided_first_memory_edit_m2')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byType(MemoryEditSheet), findsOneWidget);
      expect(tester.widget<MemoryEditSheet>(find.byType(MemoryEditSheet)).memory.id, 'm2');
      await _leave(tester);
    });

    testWidgets('a delete waiting on Undo hides the row; Undo brings it back', (tester) async {
      await pumpStep(tester, [_found]);
      await tester.pump();
      expect(find.text('You like to be called Sam'), findsOneWidget);
      unawaited(_memories!.deleteMemory(_saved.first));
      await tester.pump();
      expect(find.text('You like to be called Sam'), findsNothing);
      expect(find.text('You need to call the plumber'), findsOneWidget);
      await _memories!.restoreLastDeletedMemory(id: 'm1');
      await tester.pump();
      expect(find.text('You like to be called Sam'), findsOneWidget);
      await _leave(tester);
    });
  });

  group('events (counts and choices only, never words)', () {
    late _Events events;
    setUp(() {
      events = _Events();
      GuidedFirstMemoryEvents.debugUse(events);
    });
    tearDown(() => GuidedFirstMemoryEvents.debugUse(null));

    const finished = 'Onboarding Guided First Memory Questions Finished';
    const shown = 'Onboarding Guided First Memory Save Shown';
    const left = 'Onboarding Guided First Memory Left';

    Future<void> pumpStep(WidgetTester tester, List<GuidedMemoryLookup Function()> script, {_Capture? capture}) async {
      final c = capture ?? _Capture(conversationId: 'conv-1');
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: c,
        onDone: ({required bool made}) {},
        memorySource: _Source(script),
      )));
      await _answerAll(tester, c);
    }

    void expectNoWords() {
      for (final e in events.sent) {
        for (final value in e.properties.values) {
          expect(value is String && value.contains(' '), isFalse, reason: '${e.wireName} carried text: $value');
          expect(value.toString().toLowerCase().contains('sam'), isFalse, reason: '${e.wireName}: $value');
          expect(value.toString().contains('plumber'), isFalse, reason: '${e.wireName}: $value');
        }
      }
    }

    testWidgets('memories found: questions finished, found after 3 s, then Done with what was kept', (tester) async {
      await pumpStep(tester, [_none, _found]);
      expect(events.only(finished), {
        'answered_count': 3,
        'skipped_count': 0,
        'help_tasks': true,
        'help_plans': false,
        'help_remember': false,
        'help_goals': false,
        'heard_anything': true,
      });
      await tester.pump(const Duration(seconds: 3));
      expect(events.only(shown), {'result': 'found', 'memory_count': 2, 'seconds': 3});
      await tester.tap(find.byKey(const ValueKey('guided_first_memory_edit_m1')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      Navigator.of(tester.element(find.byType(MemoryEditSheet))).pop();
      await tester.pump(const Duration(milliseconds: 400));
      unawaited(_memories!.deleteMemory(_saved.last));
      await tester.pump();
      await tester.tap(find.byKey(const Key('guided_first_memory_primary')));
      await tester.pump();
      final out = events.only(left);
      expect(out['exit'], 'done');
      expect(out['screen'], 'found');
      expect(out['memories_shown'], 2);
      expect(out['memories_kept'], 1, reason: 'one delete waits on Undo');
      expect(out['edits_opened'], 1);
      expect(events.names, [finished, shown, left]);
      expectNoWords();
      await tester.pump(const Duration(seconds: 10)); // the delete's Undo window ends
      await _leave(tester);
    });

    testWidgets('still writing, then a late arrival: both results, each once', (tester) async {
      var ready = false;
      await pumpStep(tester, [() => ready ? _found() : _none()]);
      await tester.pump(GuidedFirstMemoryStep.saveWindow);
      ready = true;
      await tester.pump(const Duration(seconds: 10));
      final results = [
        for (final e in events.sent)
          if (e.wireName == shown) e.properties['result']
      ];
      expect(results, ['still_writing', 'found']);
      await _leave(tester);
    });

    testWidgets('loading fails: couldnt_load, and Continue leaves from that screen', (tester) async {
      await pumpStep(tester, [_fail]);
      await tester.pump(GuidedFirstMemoryStep.saveWindow);
      expect(events.only(shown)['result'], 'couldnt_load');
      await tester.tap(find.byKey(const Key('guided_first_memory_continue')));
      await tester.pump();
      expect(events.only(left)['exit'], 'continued');
      expect(events.only(left)['screen'], 'couldnt_load');
      await _leave(tester);
    });

    testWidgets('Continue during Saving leaves from saving', (tester) async {
      await pumpStep(tester, [_none]);
      await tester.pump(GuidedFirstMemoryStep.continueAfter);
      await tester.tap(find.byKey(const Key('guided_first_memory_primary')));
      await tester.pump();
      expect(events.only(left), containsPair('screen', 'saving'));
      expect(events.only(left)['seconds'], 15);
      expect(events.names.where((n) => n == shown), isEmpty, reason: 'no result yet');
      await _leave(tester);
    });

    testWidgets('Omi kept nothing: nothing_kept', (tester) async {
      await pumpStep(tester, [_found], capture: _Capture(conversationId: 'conv-1', discarded: true));
      await tester.pump();
      expect(events.only(shown)['result'], 'nothing_kept');
      await _leave(tester);
    });

    testWidgets('nothing heard: heard_anything false, nothing_heard, then Continue', (tester) async {
      final capture = _Capture();
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: capture,
        onDone: ({required bool made}) {},
      )));
      await tester.tap(find.byKey(const Key('guided_first_memory_start')));
      await tester.pump();
      for (var i = 0; i < 4; i++) {
        await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
        await tester.pump();
      }
      expect(events.only(finished)['heard_anything'], isFalse);
      expect(events.only(finished)['skipped_count'], 4);
      expect(events.only(shown), {'result': 'nothing_heard', 'memory_count': 0, 'seconds': 0});
      await tester.tap(find.byKey(const Key('guided_first_memory_primary')));
      await tester.pump();
      expect(events.only(left), containsPair('screen', 'nothing_heard'));
    });

    testWidgets('Not Now on the welcome: one Left event, nothing else', (tester) async {
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: _Capture(),
        onDone: ({required bool made}) {},
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await tester.tap(find.text(l10n.notNow));
      await tester.pump();
      expect(events.names, [left]);
      expect(events.only(left), containsPair('exit', 'not_now'));
      expect(events.only(left), containsPair('screen', 'welcome'));
      expect(events.firstMemoryEvents.keys, ['Onboarding First Memory Skipped']);
      expect(events.firstMemoryEvents['Onboarding First Memory Skipped'], {'phase': 'starting', 'guided': true});
    });

    testWidgets('memory text is decoded as on the other memory screens', (tester) async {
      // The server can send UTF-8 bytes read as Latin-1 ("cafÃ©"); Omi's memory screens decode it.
      await pumpStep(tester, [
        () => GuidedMemoryLookup(ok: true, memories: [_memory('m1', 'You love cafÃ© lattes')])
      ]);
      await tester.pump();
      await tester.pump();
      expect(find.text('You love café lattes'), findsOneWidget);
      expect(find.text('You love cafÃ© lattes'), findsNothing);
      await _leave(tester);
    });

    testWidgets('today\'s first-memory events are sent too, so both groups chart the same way', (tester) async {
      await pumpStep(tester, [_found]);
      expect(events.firstMemoryEvents.keys, ['Onboarding First Memory Started', 'Onboarding First Memory Completed']);
      expect(events.firstMemoryEvents['Onboarding First Memory Started'],
          {'result': 'listening', 'source': 'device', 'guided': true});
      final completed = events.firstMemoryEvents['Onboarding First Memory Completed']!;
      expect(completed['words'], greaterThan(0));
      expect(completed, containsPair('guided', true));
      await _leave(tester);
    });

    testWidgets('nothing heard: Started, then Skipped while listening, never Completed', (tester) async {
      await tester.pumpWidget(_app(GuidedFirstMemoryStep(
        deviceConnected: true,
        capture: _Capture(),
        onDone: ({required bool made}) {},
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      await tester.tap(find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      for (var i = 0; i < 4; i++) {
        await tester.tap(find.byKey(const Key('guided_first_memory_skip')));
        await tester.pump();
      }
      expect(events.firstMemoryEvents.keys, ['Onboarding First Memory Started', 'Onboarding First Memory Skipped']);
      expect(events.firstMemoryEvents['Onboarding First Memory Skipped'], {'phase': 'listening', 'guided': true});
      await _leave(tester);
    });
  });

  group('accessibility', () {
    // Real fonts: the test font's square glyphs are far wider than any real text.
    setUpAll(loadFonts);

    Future<void> pumpSaved(WidgetTester tester,
        {double textScale = 1, Size size = const Size(393, 852), VoidCallback? onDone}) async {
      tester.view.physicalSize = size * 3;
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);
      final c = _Capture(conversationId: 'conv-1');
      SharedPreferencesUtil().givenName = 'Sam';
      await tester.pumpWidget(_app(MediaQuery(
        data: MediaQueryData(size: size, textScaler: TextScaler.linear(textScale)),
        child: GuidedFirstMemoryStep(
          deviceConnected: true,
          capture: c,
          onDone: ({required bool made}) => onDone?.call(),
          memorySource: _Source([_found]),
        ),
      )));
      await _answerAll(tester, c);
      await tester.pump();
    }

    testWidgets('every Edit is a 44pt target and is read with its memory', (tester) async {
      final handle = tester.ensureSemantics();
      await pumpSaved(tester);
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      for (final memory in _saved) {
        final edit = find.byKey(ValueKey('guided_first_memory_edit_${memory.id}'));
        expect(tester.getSize(edit).height, greaterThanOrEqualTo(44));
        expect(tester.getSize(edit).width, greaterThanOrEqualTo(44));
        expect(find.bySemanticsLabel(l10n.guidedFirstMemoryEditMemory(memory.content)), findsOneWidget);
      }
      expect(
        tester.getSemantics(find.text(l10n.guidedFirstMemoryGotItName('Sam'))),
        matchesSemantics(label: l10n.guidedFirstMemoryGotItName('Sam'), isHeader: true),
      );
      handle.dispose();
      await _leave(tester);
    });

    testWidgets('largest text on the smallest phone: nothing overflows and the last Edit scrolls into reach',
        (tester) async {
      await pumpSaved(tester, textScale: 2, size: const Size(375, 667));
      expect(tester.takeException(), isNull);
      final last = find.byKey(ValueKey('guided_first_memory_edit_${_saved.last.id}'));
      await tester.ensureVisible(last);
      await tester.pump();
      await tester.tap(last);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byType(MemoryEditSheet), findsOneWidget);
      await _leave(tester);
    });

    for (final (size, scale) in const [(Size(393, 852), 1.0), (Size(375, 667), 1.0), (Size(375, 667), 2.0)]) {
      testWidgets('the Undo bar sits above Done, which still works (${size.width.toInt()} wide, text x$scale)',
          (tester) async {
        final deleted = <String>[];
        _memories!.dispose();
        _memories = MemoriesProvider(deleteMemoryRequest: (id) async {
          deleted.add(id);
          return true;
        });
        var done = false;
        await pumpSaved(tester, textScale: scale, size: size, onDone: () => done = true);
        await _tapVisible(tester, find.byKey(const ValueKey('guided_first_memory_edit_m1')));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));
        final l10n = AppLocalizations.of(tester.element(find.byType(MemoryEditSheet)));
        await tester.tap(find.bySemanticsLabel(l10n.deleteMemory));
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));
        expect(find.text(l10n.memoryDeleted), findsOneWidget);
        expect(find.text('You like to be called Sam'), findsNothing);

        final bar = find.ancestor(of: find.text(l10n.memoryDeleted), matching: find.byType(Material)).first;
        final button = find.byKey(const Key('guided_first_memory_primary'));
        expect(tester.getRect(bar).bottom, lessThanOrEqualTo(tester.getRect(button).top));
        expect(tester.getRect(bar).top, greaterThan(0));
        await tester.tap(button);
        await tester.pump();
        expect(done, isTrue);

        // Leaving while Undo is still up must not lose the delete.
        expect(deleted, isEmpty);
        await tester.pump(const Duration(seconds: 5));
        await tester.pump(const Duration(seconds: 1));
        await tester.pump();
        expect(deleted, ['m1']);
        await _leave(tester);
      });
    }

    /// Every word of the big texts sits on one line. (A word's boxes have one top each line it is on.)
    void expectWholeWords(WidgetTester tester, String text) {
      final paragraph = tester
          .renderObject<RenderParagraph>(find.descendant(of: find.text(text), matching: find.byType(RichText)).first);
      for (final word in RegExp(r'\S+').allMatches(text)) {
        final boxes = paragraph.getBoxesForSelection(TextSelection(baseOffset: word.start, extentOffset: word.end));
        expect({for (final box in boxes) box.top.round()}, hasLength(1), reason: '"${word[0]}" is split in "$text"');
      }
    }

    testWidgets('largest accessibility text on the smallest phone never splits a word', (tester) async {
      const size = Size(375, 667);
      tester.view.physicalSize = size * 3;
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);
      final c = _Capture(conversationId: 'conv-1');
      SharedPreferencesUtil().givenName = 'Sam';
      await tester.pumpWidget(_app(MediaQuery(
        data: const MediaQueryData(size: size, textScaler: TextScaler.linear(3.12)),
        child: GuidedFirstMemoryStep(
          deviceConnected: true,
          capture: c,
          onDone: ({required bool made}) {},
          memorySource: _Source([_found]),
        ),
      )));
      final l10n = AppLocalizations.of(tester.element(find.byType(GuidedFirstMemoryStep)));
      expectWholeWords(tester, l10n.guidedFirstMemoryWelcomeTitle);
      expectWholeWords(tester, l10n.guidedFirstMemoryNameQuestion);
      expectWholeWords(tester, l10n.guidedFirstMemoryListHelp);
      expectWholeWords(tester, l10n.guidedFirstMemoryListRemember);
      await _tapVisible(tester, find.text(l10n.guidedFirstMemoryLetsGo));
      await tester.pump();
      expectWholeWords(tester, l10n.guidedFirstMemoryNameQuestion);
      c.live.value = 'You can call me Sam.';
      await tester.pump();
      await _tapVisible(tester, find.byKey(const Key('guided_first_memory_next')));
      await tester.pump();
      expectWholeWords(tester, l10n.guidedFirstMemoryHelpQuestion);
      await _tapVisible(tester, find.byKey(const Key('guided_first_memory_help_tasks')));
      await tester.pump();
      await _tapVisible(tester, find.byKey(const Key('guided_first_memory_next')));
      await tester.pump();
      expectWholeWords(tester, l10n.guidedFirstMemoryTasksQuestion);
      c.live.value = 'You can call me Sam. I need to call the plumber.';
      await tester.pump();
      await _tapVisible(tester, find.byKey(const Key('guided_first_memory_next')));
      await tester.pump();
      await tester.pump();
      expectWholeWords(tester, l10n.guidedFirstMemoryGotItName('Sam'));
      for (final memory in _saved) {
        expectWholeWords(tester, memory.content);
      }
      expect(tester.takeException(), isNull);
      await _leave(tester);
    });
  });
}
