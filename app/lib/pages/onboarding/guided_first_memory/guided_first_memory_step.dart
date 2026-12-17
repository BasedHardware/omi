import 'dart:async';

import 'package:clock/clock.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/guided_first_memory/first_memory_results.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_events.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_save_views.dart';
import 'package:omi/pages/onboarding/guided_first_memory/whole_word_text.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/voice_profile/live_transcript_box.dart';
import 'package:omi/pages/voice_profile/voice_progress_bar.dart';
import 'package:omi/pages/voice_profile/teach_voice_view.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// What the reader can ask Omi to help with on the second question. The first one picked chooses the
/// third question.
enum GuidedHelp { tasks, plans, remember, goals }

/// The questions of the guided first memory.
enum GuidedQuestion { name, help, oneThing, food }

/// How the reader went through the questions.
@immutable
class GuidedAnswers {
  const GuidedAnswers({required this.help, required this.answered, required this.skipped, required this.heardAnything});

  /// The chips picked, in the order they were picked.
  final List<GuidedHelp> help;
  final Set<GuidedQuestion> answered;
  final Set<GuidedQuestion> skipped;

  /// Omi heard words, or steady voice on a question, at any point of the recording.
  final bool heardAnything;
}

/// Onboarding's first-memory step as a guided first recording: a welcome, then three short questions
/// (two spoken, one tapped) over ONE recording, the same [ActivationCapture] [FirstMemoryStep] uses,
/// then what Omi saved from it, with Edit ([GuidedSaveCard]).
/// Pendant only; the flow decides when to show it ([GuidedFirstMemoryGate]).
class GuidedFirstMemoryStep extends StatefulWidget {
  const GuidedFirstMemoryStep({
    super.key,
    required this.deviceConnected,
    required this.onDone,
    this.capture,
    this.memorySource,
  });

  /// An Omi is paired and should be streaming.
  final bool deviceConnected;

  /// [made] is true when the reader's talk was handed over to become a conversation.
  final void Function({required bool made}) onDone;

  /// Tests and the visual audit pass a fake; otherwise the app's capture pipeline.
  final ActivationCapture? capture;

  /// Where the saved memories are read from; tests pass a fake. Defaults to Omi's server (or the
  /// demo's samples).
  final GuidedMemorySource? memorySource;

  /// Steady voice on a spoken question that counts as an answer when no live words come back.
  static const voiceToGo = Duration(seconds: 1);

  /// [voiceToGo] must fall inside this much of the latest sound, so short noises spread over a
  /// long wait never add up to an answer.
  static const voiceWindow = Duration(seconds: 2);

  /// How often the sound meter is sampled while a spoken question is open.
  static const voiceTick = Duration(milliseconds: 100);

  /// Meter level (0–1) that counts as speaking rather than room noise.
  static const speechLevel = 0.15;

  /// How long Saving waits for memories before it says "still writing" (or "couldn't load").
  static const saveWindow = Duration(seconds: 45);

  /// How long Saving waits for the recording's notes when a long quiet already closed the part with the
  /// answers and nothing was said since: no notes may come, and the memories are asked for by time.
  static const closedPartWait = Duration(seconds: 5);

  /// The quiet after which the server closes a conversation. A recording at least this long may have
  /// an earlier part with memories of its own, also when no live words came to show the close.
  static const quietCloses = Duration(minutes: 2);

  /// How long with no live audio at all since listening began before the box says Omi can't hear
  /// yet (the Omi is off, far away, or still sending older recordings).
  static const noAudioAfter = Duration(seconds: 15);

  /// Once audio has flowed, silence is normal (an Omi sends nothing in silence); the box says Omi
  /// can't hear only after it has stopped recording through this phone (disconnected or paused)
  /// for this long, so a short Bluetooth blip never shows it.
  static const lostAfter = Duration(seconds: 5);

  /// Meter samples count as voice only while new audio keeps arriving within this long: an Omi
  /// stops sending in silence, and a capture's meter can hold the last loud level until it notices.
  static const audioFresh = Duration(milliseconds: 300);

  /// When Saving also offers Continue, so nobody is stuck watching it.
  static const continueAfter = Duration(seconds: 15);

  @override
  State<GuidedFirstMemoryStep> createState() => GuidedFirstMemoryStepState();
}

enum _Screen { welcome, name, help, oneThing, save }

class GuidedFirstMemoryStepState extends State<GuidedFirstMemoryStep> {
  late final ActivationCapture _capture = widget.capture ?? TeachVoiceView.createDefaultCapture(context);

  _Screen _screen = _Screen.welcome;

  /// The third question was skipped once: the favorite-food question stands in for it.
  bool _food = false;
  bool _starting = false;

  /// The recording could not start (busy, microphone, failed): today's step handles that.
  bool _fallBack = false;

  /// The capture was handed on (finished, cancelled or given to the caller or today's step).
  bool _left = false;

  final List<GuidedHelp> _help = [];
  final Set<GuidedQuestion> _answered = {};
  final Set<GuidedQuestion> _skipped = {};

  /// Where the live words stood when the current question opened: each question shows only its own.
  int _questionStart = 0;

  /// True after [GuidedFirstMemoryStep.noAudioAfter] with no live audio since listening began, or
  /// after [GuidedFirstMemoryStep.lostAfter] with the Omi no longer recording: the box says Omi can't
  /// hear yet instead of "Listening". Silence after audio has flowed never shows it.
  final ValueNotifier<bool> _noAudio = ValueNotifier(false);
  Timer? _audioWatch;

  /// How far the voice sample for the reader's voice profile is (the capture keeps it across both
  /// spoken answers), shown so short answers turn into full sentences. Null when the reader already
  /// has a voice profile or the capture cannot say.
  ValueListenable<double>? _voiceGoal;

  /// Where the live words stood when the open question appeared: its words are the ones said after
  /// it (see [LiveTextMark]).
  LiveTextMark? _questionMark;
  final ValueNotifier<String> _questionWords = ValueNotifier('');

  /// Each spoken question's last answer, so coming back to it shows that answer (and Next) until the
  /// reader speaks again; new words then replace it, never mix with it.
  final Map<GuidedQuestion, String> _lastAnswer = {};
  String _shownBefore = '';

  /// True while the box shows [_shownBefore] (grey), false once new words arrive.
  final ValueNotifier<bool> _showingEarlier = ValueNotifier(false);

  /// Batch-only sessions send no live words (#27555), so steady voice on a question also lets it move on.
  final ValueNotifier<bool> _questionVoice = ValueNotifier(false);
  Timer? _voiceTimer;

  /// The latest [GuidedFirstMemoryStep.voiceWindow] of meter samples, oldest first: true at speaking level.
  final List<bool> _recentTicks = [];

  /// Any question heard [GuidedFirstMemoryStep.voiceToGo] of voice, so the recording is worth keeping.
  bool _heardVoice = false;

  /// The server's words went from some to none: a long quiet closed their conversation. True until the
  /// next one brings words. (The phone's own words can stay on the live text, so only the server's say.)
  bool _partClosed = false;
  bool _hadServerWords = false;

  /// [_partClosed] happened at least once: an earlier part of the talk was heard, and makes memories of
  /// its own.
  bool _hasClosedPart = false;

  late final String _accountName = _readAccountName();

  GuidedAnswers? _answers;

  /// How the questions went, once they are done (for the step's events).
  GuidedAnswers? get answers => _answers;

  /// Null on the save screen when nothing was heard: nothing to save.
  GuidedSaveWatcher? _saveWatcher;

  /// When Let's Go started listening; the saved screen finds the memories made after it.
  DateTime? _listeningSince;
  Timer? _continueTimer;
  bool _showContinue = false;
  bool _done = false;

  // For the step's events: when the questions ended, save results already reported, edits opened.
  DateTime? _finishedAt;
  final Set<OnboardingGuidedFirstMemorySaveShownResult> _reported = {};
  int _editsOpened = 0;

  @override
  void initState() {
    super.initState();
    // First, so a close is known before the live text it empties is read.
    _capture.heardText.addListener(_onHeard);
    _capture.liveText.addListener(_onWords);
  }

  @override
  void dispose() {
    _capture.heardText.removeListener(_onHeard);
    _capture.liveText.removeListener(_onWords);
    _voiceTimer?.cancel();
    _audioWatch?.cancel();
    _continueTimer?.cancel();
    _saveWatcher?.removeListener(_onSaveState);
    _saveWatcher?.dispose();
    _questionWords.dispose();
    _showingEarlier.dispose();
    _questionVoice.dispose();
    _noAudio.dispose();
    // System back or a relaunch mid-step: never leave a recording behind.
    if (!_left) unawaited(_capture.cancel());
    super.dispose();
  }

  /// The saved given name, else the first word of the account's display name (as the name step reads it).
  static String _readAccountName() {
    final given = SharedPreferencesUtil().givenName.trim();
    if (given.isNotEmpty) return given;
    try {
      final display = FirebaseAuth.instance.currentUser?.displayName?.trim() ?? '';
      return display.isEmpty ? '' : display.split(RegExp(r'\s+')).first;
    } catch (_) {
      return ''; // Firebase not set up (tests).
    }
  }

  /// This question's words: by when they were spoken where the capture can say
  /// ([TimedLiveText]), since the live text is rewritten as the server's words replace the phone's;
  /// otherwise by length, from where the text stood when the question opened.
  void _onWords() {
    if (_left) return;
    final capture = _capture;
    final mark = _questionMark;
    final String fresh;
    if (capture is TimedLiveText && mark != null) {
      fresh = (capture as TimedLiveText).liveTextSince(mark).trim();
    } else {
      final text = capture.liveText.value;
      fresh = text.length <= _questionStart ? '' : text.substring(_questionStart).trimLeft();
    }
    // New words replace the earlier answer for good: it never comes back, even while words are rewritten.
    if (fresh.isNotEmpty) {
      _shownBefore = '';
    } else if (_partClosed && _questionWords.value.isNotEmpty) {
      // What was said is saved with the closed part, so it stays on screen as the earlier answer until
      // new words come.
      _shownBefore = _questionWords.value;
    }
    _questionWords.value = fresh.isEmpty ? _shownBefore : fresh;
    _showingEarlier.value = fresh.isEmpty && _shownBefore.isNotEmpty;
  }

  /// Notices the server closing a part of the talk: its words go from some to none.
  void _onHeard() {
    if (_left) return;
    final has = _capture.heardText.value.trim().isNotEmpty;
    if (has == _hadServerWords) return;
    _hadServerWords = has;
    _partClosed = !has;
    if (_partClosed) _hasClosedPart = true;
    _onWords();
  }

  void _openQuestion(_Screen screen, {bool food = false}) {
    final leaving = _questionWords.value.trim();
    if (leaving.isNotEmpty && _screen != _Screen.welcome) _lastAnswer[_current] = leaving;
    _questionStart = _capture.liveText.value.length;
    final capture = _capture;
    _questionMark = capture is TimedLiveText ? (capture as TimedLiveText).markLiveText() : null;
    final next = switch (screen) {
      _Screen.name => GuidedQuestion.name,
      _Screen.help => GuidedQuestion.help,
      _ => food ? GuidedQuestion.food : GuidedQuestion.oneThing,
    };
    _shownBefore = screen == _Screen.name || screen == _Screen.oneThing ? _lastAnswer[next] ?? '' : '';
    _questionWords.value = _shownBefore;
    _showingEarlier.value = _shownBefore.isNotEmpty;
    _listenForVoice(screen != _Screen.help);
    setState(() {
      _screen = screen;
      _food = food;
    });
  }

  /// Watches the sound meter: [GuidedFirstMemoryStep.voiceToGo] at speaking level inside the latest
  /// [GuidedFirstMemoryStep.voiceWindow] is an answer. Each question starts again from zero.
  void _listenForVoice(bool spoken) {
    _voiceTimer?.cancel();
    _voiceTimer = null;
    _recentTicks.clear();
    _questionVoice.value = false;
    if (!spoken) return;
    const tick = GuidedFirstMemoryStep.voiceTick;
    final windowTicks = GuidedFirstMemoryStep.voiceWindow.inMilliseconds ~/ tick.inMilliseconds;
    final neededTicks = GuidedFirstMemoryStep.voiceToGo.inMilliseconds ~/ tick.inMilliseconds;
    final capture = _capture;
    final counter = capture is CountsAudioArrival ? capture as CountsAudioArrival : null;
    final freshTicks = GuidedFirstMemoryStep.audioFresh.inMilliseconds ~/ tick.inMilliseconds;
    var arrivals = counter?.audioArrivals ?? 0;
    var sinceAudio = freshTicks + 1;
    _voiceTimer = Timer.periodic(tick, (timer) {
      // A meter can hold the last loud level once an Omi stops sending in silence: only a tick with
      // audio arriving lately can be voice.
      if (counter != null) {
        final now = counter.audioArrivals;
        sinceAudio = now == arrivals ? sinceAudio + 1 : 0;
        arrivals = now;
      }
      final audioLately = counter == null || sinceAudio <= freshTicks;
      _recentTicks.add(audioLately && _capture.level.value >= GuidedFirstMemoryStep.speechLevel);
      if (_recentTicks.length > windowTicks) _recentTicks.removeAt(0);
      if (_recentTicks.where((voiced) => voiced).length < neededTicks) return;
      timer.cancel();
      _heardVoice = true;
      _questionVoice.value = true;
    });
  }

  GuidedQuestion get _current => switch (_screen) {
        _Screen.name => GuidedQuestion.name,
        _Screen.help => GuidedQuestion.help,
        _ => _food ? GuidedQuestion.food : GuidedQuestion.oneThing,
      };

  /// One screen back. False on the welcome and the first question, where the flow's own back applies;
  /// true (and nothing moves) once saving has begun.
  bool goBack() {
    // Saving has begun: the answers are handed over, so Back stays here.
    if (_screen == _Screen.save) return true;
    if (_left || _screen == _Screen.welcome) return false;
    switch (_screen) {
      case _Screen.oneThing when _food:
        _openQuestion(_Screen.oneThing);
      case _Screen.oneThing:
        _openQuestion(_Screen.help);
      case _Screen.help:
        _openQuestion(_Screen.name);
      case _Screen.name:
      case _Screen.welcome:
      case _Screen.save:
        return false;
    }
    return true;
  }

  void _notNow() {
    if (_left) return;
    _left = true;
    OmiHaptics.selection();
    GuidedFirstMemoryEvents.current.emit(const OnboardingGuidedFirstMemoryLeft(
      exit: OnboardingGuidedFirstMemoryLeftExit.notNow,
      screen: OnboardingGuidedFirstMemoryLeftScreen.welcome,
      memoriesShown: 0,
      memoriesKept: 0,
      editsOpened: 0,
      seconds: 0,
    ));
    GuidedFirstMemoryEvents.current.firstMemorySkipped(phase: 'starting');
    widget.onDone(made: false);
  }

  Future<void> _start() async {
    if (_starting || _left) return;
    OmiHaptics.selection();
    setState(() => _starting = true);
    final result = await _capture.start();
    if (!mounted || _left) return;
    if (result != ActivationStart.listening) {
      // Today's step owns this same capture from here and explains what is wrong.
      _left = true;
      _voiceTimer?.cancel();
      setState(() => _fallBack = true);
      return;
    }
    _starting = false;
    _listeningSince = clock.now();
    final capture = _capture;
    if (capture is VoiceSampleProgress && !SharedPreferencesUtil().hasSpeakerProfile) {
      // The bar follows the rule that saves the voice (loud speech or enough words), so two full
      // sentences fill it; a capture that cannot say so shows the loud-speech part only.
      _voiceGoal = capture is VoiceEnrollProgress
          ? (capture as VoiceEnrollProgress).enrollProgress
          : (capture as VoiceSampleProgress).voiceProgress;
    }
    _watchAudio();
    // Only once listening began: a fallback to today's step sends today's own Started.
    GuidedFirstMemoryEvents.current.firstMemoryStarted();
    _openQuestion(_Screen.name);
  }

  void _next() {
    OmiHaptics.selection();
    // Back then a new choice: only the latest choice for a question counts.
    _skipped.remove(_current);
    _answered.add(_current);
    _advance();
  }

  void _skip() {
    OmiHaptics.selection();
    _answered.remove(_current);
    _skipped.add(_current);
    // Skip means no pick: the third question then asks about the week.
    if (_screen == _Screen.help) _help.clear();
    if (_screen == _Screen.oneThing && !_food) return _openQuestion(_Screen.oneThing, food: true);
    _advance();
  }

  void _advance() {
    switch (_screen) {
      case _Screen.name:
        _openQuestion(_Screen.help);
      case _Screen.help:
        _openQuestion(_Screen.oneThing);
      case _Screen.oneThing:
        _complete();
      case _Screen.welcome:
      case _Screen.save:
        break;
    }
  }

  /// Checks once a second whether Omi can hear; only a capture that counts its audio
  /// ([CountsAudioArrival]) can tell, so any other keeps saying "Listening". Before any live audio,
  /// [GuidedFirstMemoryStep.noAudioAfter] of nothing means the Omi is off, far away or still sending
  /// older recordings. After it, silence is normal (an Omi sends nothing in silence): only the Omi no
  /// longer recording for [GuidedFirstMemoryStep.lostAfter] says so.
  void _watchAudio() {
    final capture = _capture;
    if (capture is! CountsAudioArrival) return;
    final counter = capture as CountsAudioArrival;
    var waiting = Duration.zero;
    var lost = Duration.zero;
    const every = Duration(seconds: 1);
    _audioWatch?.cancel();
    _audioWatch = Timer.periodic(every, (_) {
      // Any live audio since the capture started counts, also what came while it was starting.
      final flowed = counter.audioArrivals > 0;
      waiting = flowed ? Duration.zero : waiting + every;
      lost = flowed && !counter.streaming ? lost + every : Duration.zero;
      _noAudio.value = waiting >= GuidedFirstMemoryStep.noAudioAfter || lost >= GuidedFirstMemoryStep.lostAfter;
    });
  }

  void _complete() {
    if (_left) return;
    _left = true;
    _voiceTimer?.cancel();
    _audioWatch?.cancel();
    final heard = _heardVoice ||
        _hasClosedPart ||
        _capture.heardText.value.trim().isNotEmpty ||
        _capture.liveText.value.trim().isNotEmpty;
    _answers = GuidedAnswers(
      help: List.unmodifiable(_help),
      answered: Set.unmodifiable(_answered),
      skipped: Set.unmodifiable(_skipped),
      heardAnything: heard,
    );
    _finishedAt = clock.now();
    if (heard) {
      final said = _capture.heardText.value.trim();
      GuidedFirstMemoryEvents.current.firstMemoryCompleted(words: said.isEmpty ? 0 : said.split(RegExp(r'\s+')).length);
    } else {
      GuidedFirstMemoryEvents.current.firstMemorySkipped(phase: 'listening');
    }
    GuidedFirstMemoryEvents.current.emit(OnboardingGuidedFirstMemoryQuestionsFinished(
      answeredCount: _answered.length,
      skippedCount: _skipped.length,
      helpTasks: _help.contains(GuidedHelp.tasks),
      helpPlans: _help.contains(GuidedHelp.plans),
      helpRemember: _help.contains(GuidedHelp.remember),
      helpGoals: _help.contains(GuidedHelp.goals),
      heardAnything: heard,
    ));
    if (heard) {
      final watcher = GuidedSaveWatcher(
        source: widget.memorySource ?? defaultGuidedMemorySource(),
        window: GuidedFirstMemoryStep.saveWindow,
      );
      // Closes the recording now so it is summarized, as today's step does; the watcher then asks for
      // its memories.
      watcher.addListener(_onSaveState);
      final since = _listeningSince ?? clock.now();
      // With no live words from the server, a long enough recording is the only sign of a close.
      final mayHaveClosed =
          _capture.heardText.value.trim().isEmpty && clock.now().difference(since) >= GuidedFirstMemoryStep.quietCloses;
      watcher.start(
          _capture.finish(
              timeout: _partClosed || mayHaveClosed
                  ? GuidedFirstMemoryStep.closedPartWait
                  : GuidedFirstMemoryStep.saveWindow),
          since: since,
          hasEarlierPart: _hasClosedPart || mayHaveClosed);
      _saveWatcher = watcher;
      _continueTimer = Timer(GuidedFirstMemoryStep.continueAfter, () {
        if (mounted) setState(() => _showContinue = true);
      });
    } else {
      unawaited(_capture.cancel());
      _reportSave(OnboardingGuidedFirstMemorySaveShownResult.nothingHeard, 0);
    }
    setState(() => _screen = _Screen.save);
  }

  /// Each save result once, as the reader first sees it (a late arrival after "still writing" too).
  void _onSaveState() {
    final watcher = _saveWatcher;
    if (watcher == null) return;
    final result = switch (watcher.state) {
      GuidedSaveState.saving => null,
      GuidedSaveState.found => OnboardingGuidedFirstMemorySaveShownResult.found,
      GuidedSaveState.stillWriting => OnboardingGuidedFirstMemorySaveShownResult.stillWriting,
      GuidedSaveState.failed => OnboardingGuidedFirstMemorySaveShownResult.couldntLoad,
      GuidedSaveState.nothingSaved => OnboardingGuidedFirstMemorySaveShownResult.nothingKept,
    };
    if (result != null) _reportSave(result, watcher.memories.length);
  }

  void _reportSave(OnboardingGuidedFirstMemorySaveShownResult result, int count) {
    if (_done || !_reported.add(result)) return;
    GuidedFirstMemoryEvents.current.emit(
        OnboardingGuidedFirstMemorySaveShown(result: result, memoryCount: count, seconds: _secondsSinceQuestions()));
  }

  int _secondsSinceQuestions() {
    final at = _finishedAt;
    return at == null ? 0 : clock.now().difference(at).inSeconds;
  }

  void _finish({required bool made}) {
    if (_done) return;
    final watcher = _saveWatcher;
    final screen = switch (watcher?.state) {
      null => OnboardingGuidedFirstMemoryLeftScreen.nothingHeard,
      GuidedSaveState.saving => OnboardingGuidedFirstMemoryLeftScreen.saving,
      GuidedSaveState.found => OnboardingGuidedFirstMemoryLeftScreen.found,
      GuidedSaveState.stillWriting => OnboardingGuidedFirstMemoryLeftScreen.stillWriting,
      GuidedSaveState.failed => OnboardingGuidedFirstMemoryLeftScreen.couldntLoad,
      GuidedSaveState.nothingSaved => OnboardingGuidedFirstMemoryLeftScreen.nothingKept,
    };
    final shown = watcher?.memories ?? const [];
    final memories = context.read<MemoriesProvider>();
    GuidedFirstMemoryEvents.current.emit(OnboardingGuidedFirstMemoryLeft(
      exit: screen == OnboardingGuidedFirstMemoryLeftScreen.found
          ? OnboardingGuidedFirstMemoryLeftExit.done
          : OnboardingGuidedFirstMemoryLeftExit.continued,
      screen: screen,
      memoriesShown: shown.length,
      memoriesKept: shown.where((m) => memories.isMemoryVisible(m.id)).length,
      editsOpened: _editsOpened,
      seconds: _secondsSinceQuestions(),
    ));
    _done = true;
    _continueTimer?.cancel();
    OmiHaptics.selection();
    widget.onDone(made: made);
  }

  @override
  Widget build(BuildContext context) {
    if (_fallBack) {
      return FirstMemoryStep(deviceConnected: widget.deviceConnected, onDone: widget.onDone, capture: _capture);
    }
    if (_screen == _Screen.save) {
      return GuidedSaveCard(
        watcher: _saveWatcher,
        accountName: _accountName,
        heard: _capture.heardText.value.trim(),
        helpLabels: [for (final help in _answers?.help ?? const <GuidedHelp>[]) _helpLabel(context.l10n, help)],
        showContinue: _showContinue,
        onEditOpened: () => _editsOpened++,
        onDone: _finish,
      );
    }
    final (content, footer) = switch (_screen) {
      _Screen.welcome => _welcome(context),
      _Screen.name => _spoken(
          context,
          step: 1,
          title: context.l10n.guidedFirstMemoryNameQuestion,
          hint: [
            // A whole sentence to say, not a single word: it is easier to start, makes a clearer memory,
            // and is long enough to count as voice when no live words come back.
            _hint(context.l10n.guidedFirstMemorySayItLike),
            _example(
              context.l10n.guidedFirstMemoryNameExample(_accountName.isEmpty ? '___' : _accountName),
              // A screen reader would spell out the blank; a pause reads better.
              semanticsLabel: _accountName.isEmpty ? context.l10n.guidedFirstMemoryNameExample('…') : null,
            ),
            _hint(context.l10n.guidedFirstMemoryNameHint),
          ],
          primary: context.l10n.nextButton,
        ),
      _Screen.help => _helpChips(context),
      _Screen.oneThing => _oneThing(context),
      _Screen.save => throw StateError('the save screen is built above'),
    };
    final step = OnboardingStep(
      card: OnboardingCard(
        key: ValueKey('guided_first_memory_${_screen.name}${_food ? '_food' : ''}'),
        crossAxisAlignment: CrossAxisAlignment.start,
        content: content,
        footer: footer,
      ),
    );
    // A visible Back on questions 2 and 3, so a Next tapped by mistake can be undone (iPhones have no
    // back key). The recording keeps going; going back only reopens the question.
    final canStepBack = _screen == _Screen.help || _screen == _Screen.oneThing;
    return OnboardingStepLayout(reserveHeader: false, onBack: canStepBack ? goBack : null, child: step);
  }

  (List<Widget>, List<Widget>) _welcome(BuildContext context) {
    final l10n = context.l10n;
    return (
      [
        Text(l10n.guidedFirstMemoryAboutMinute, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
        const SizedBox(height: OmiSpacing.xs),
        Semantics(header: true, child: WholeWordText(l10n.guidedFirstMemoryWelcomeTitle, style: OmiType.title1)),
        const SizedBox(height: OmiSpacing.xs),
        const SizedBox(height: OmiSpacing.md),
        _ListItem(number: 1, text: l10n.guidedFirstMemoryNameQuestion, tag: l10n.guidedFirstMemoryTagSay),
        _ListItem(number: 2, text: l10n.guidedFirstMemoryListHelp, tag: l10n.guidedFirstMemoryTagTap),
        _ListItem(number: 3, text: l10n.guidedFirstMemoryListRemember, tag: l10n.guidedFirstMemoryTagSay),
        // Said right above Let's Go, where the reader decides: tapping it starts the recording. In the
        // scrolling part, so at the largest text sizes the footer stays just the two buttons.
        const SizedBox(height: OmiSpacing.md),
        Text(
          l10n.guidedFirstMemoryStartsListening,
          style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
        ),
      ],
      [
        const SizedBox(height: OmiSpacing.md),
        OmiButton(
          key: const Key('guided_first_memory_start'),
          label: l10n.guidedFirstMemoryLetsGo,
          expand: true,
          isLoading: _starting,
          onPressed: _starting ? null : _start,
        ),
        const SizedBox(height: OmiSpacing.xxs),
        OmiButton.tertiary(
          key: const Key('guided_first_memory_not_now'),
          label: l10n.notNow,
          expand: true,
          onPressed: _starting ? null : _notNow,
        ),
      ],
    );
  }

  (List<Widget>, List<Widget>) _helpChips(BuildContext context) {
    final l10n = context.l10n;
    Widget chip(GuidedHelp help) => OmiFilterChip(
          key: Key('guided_first_memory_help_${help.name}'),
          label: _helpLabel(l10n, help),
          selected: _help.contains(help),
          multiSelect: true,
          onSelected: () => setState(() => _help.contains(help) ? _help.remove(help) : _help.add(help)),
        );
    return (
      [
        _stepCount(2),
        Semantics(header: true, child: WholeWordText(l10n.guidedFirstMemoryHelpQuestion, style: OmiType.title1)),
        const SizedBox(height: OmiSpacing.xs),
        _hint(l10n.guidedFirstMemoryPickHint),
        const SizedBox(height: OmiSpacing.md),
        Wrap(spacing: OmiSpacing.sm, children: [
          chip(GuidedHelp.tasks),
          chip(GuidedHelp.plans),
        ]),
        Wrap(spacing: OmiSpacing.sm, children: [
          chip(GuidedHelp.remember),
          chip(GuidedHelp.goals),
        ]),
      ],
      _buttons(context, primary: l10n.nextButton, canGo: _help.isNotEmpty),
    );
  }

  (List<Widget>, List<Widget>) _oneThing(BuildContext context) {
    final l10n = context.l10n;
    final (title, examples) = _food
        ? (l10n.guidedFirstMemoryFoodQuestion, l10n.guidedFirstMemoryFoodExamples)
        : switch (_help.firstOrNull) {
            GuidedHelp.tasks => (l10n.guidedFirstMemoryTasksQuestion, l10n.guidedFirstMemoryTasksExamples),
            GuidedHelp.plans => (l10n.guidedFirstMemoryPlansQuestion, l10n.guidedFirstMemoryPlansExamples),
            GuidedHelp.remember => (l10n.guidedFirstMemoryRememberQuestion, l10n.guidedFirstMemoryRememberExamples),
            GuidedHelp.goals => (l10n.guidedFirstMemoryGoalsQuestion, l10n.guidedFirstMemoryGoalsExamples),
            null => (l10n.guidedFirstMemoryWeekQuestion, l10n.guidedFirstMemoryWeekExamples),
          };
    return _spoken(
      context,
      step: 3,
      title: title,
      hint: [
        _hint(l10n.guidedFirstMemorySayItLike),
        _example(examples),
        // With the voice bar's "Answer in a full sentence." below, this would read as the opposite.
        if (!_food && _voiceGoal == null) _hint(l10n.guidedFirstMemoryAnythingSmall),
      ],
      primary: l10n.done,
    );
  }

  /// The voice bar just above the live words: why it is there while it fills, then only "Got your voice".
  /// It never holds up Next or Done.
  Widget _voiceBar(ValueListenable<double> goal) => ValueListenableBuilder<double>(
        valueListenable: goal,
        builder: (context, value, bar) => Column(
          key: const Key('guided_first_memory_voice'),
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Slides shut when the bar is full, so the box below never jumps.
            AnimatedSize(
              duration: const Duration(milliseconds: 250),
              curve: Curves.easeOut,
              alignment: Alignment.topCenter,
              child: value < 1
                  ? Padding(
                      padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
                      child: Text(
                        context.l10n.guidedFirstMemoryLearningVoice,
                        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                      ),
                    )
                  : const SizedBox(width: double.infinity),
            ),
            bar!,
            const SizedBox(height: OmiSpacing.md),
          ],
        ),
        child: VoiceProgressBar(progress: goal, halfwayLabel: context.l10n.guidedFirstMemoryAlmost),
      );

  /// Example answers stand out a little from the hints: they show the shape of an answer.
  Widget _example(String text, {String? semanticsLabel}) => Text(
        text,
        semanticsLabel: semanticsLabel,
        style: OmiType.subhead.copyWith(fontWeight: FontWeight.w500, color: OmiColors.textPrimary, height: 1.45),
      );

  /// A spoken question: its words appear live below it, and the primary button waits for them (or for voice).
  (List<Widget>, List<Widget>) _spoken(
    BuildContext context, {
    required int step,
    required String title,
    required List<Widget> hint,
    required String primary,
  }) {
    return (
      [
        _stepCount(step),
        Semantics(header: true, child: WholeWordText(title, style: OmiType.title1)),
        const SizedBox(height: OmiSpacing.xs),
        ...hint,
        const SizedBox(height: OmiSpacing.lg),
        // Above the live words: read before speaking, and still in view while the words come in.
        if (_voiceGoal case final goal?) _voiceBar(goal),
        ValueListenableBuilder<bool>(
          valueListenable: _noAudio,
          builder: (context, noAudio, _) => Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Screen readers hear the change too, once, when it starts.
              if (noAudio)
                Semantics(
                    liveRegion: true, label: context.l10n.onboardingActNoAudioOmi, child: const SizedBox.shrink()),
              LiveTranscriptBox(
                key: const Key('guided_first_memory_live_words'),
                text: _questionWords,
                earlier: _showingEarlier,
                level: _capture.level,
                listening: !noAudio,
                source: noAudio ? context.l10n.onboardingActNoAudioOmi : context.l10n.guidedFirstMemoryListening,
              ),
            ],
          ),
        ),
      ],
      [
        ListenableBuilder(
          listenable: Listenable.merge([_questionWords, _questionVoice]),
          builder: (context, _) => Column(
            children: _buttons(
              context,
              primary: primary,
              canGo: _questionWords.value.trim().isNotEmpty || _questionVoice.value,
            ),
          ),
        ),
      ],
    );
  }

  List<Widget> _buttons(BuildContext context, {required String primary, required bool canGo}) => [
        const SizedBox(height: OmiSpacing.md),
        OmiButton(
          key: const Key('guided_first_memory_next'),
          label: primary,
          expand: true,
          onPressed: canGo ? _next : null,
        ),
        const SizedBox(height: OmiSpacing.xxs),
        OmiButton.tertiary(
          key: const Key('guided_first_memory_skip'),
          label: context.l10n.skip,
          expand: true,
          onPressed: _skip,
        ),
      ];

  Widget _stepCount(int step) => Padding(
        padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
        child: Text(
          context.l10n.guidedFirstMemoryStepCount(step, 3),
          style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
        ),
      );

  static String _helpLabel(AppLocalizations l10n, GuidedHelp help) => switch (help) {
        GuidedHelp.tasks => l10n.tasks,
        GuidedHelp.plans => l10n.guidedFirstMemoryChipPlans,
        GuidedHelp.remember => l10n.guidedFirstMemoryChipRemember,
        GuidedHelp.goals => l10n.goals,
      };

  static Widget _hint(String text) =>
      Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45));
}

/// One row of the welcome's list: number, question, and how it is answered.
class _ListItem extends StatelessWidget {
  const _ListItem({required this.number, required this.text, required this.tag});

  final int number;
  final String text;
  final String tag;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
      child: Row(
        children: [
          ExcludeSemantics(
            child: Container(
              width: 24,
              height: 24,
              alignment: Alignment.center,
              decoration: BoxDecoration(color: OmiColors.chipSurface, shape: BoxShape.circle),
              child: Text('$number', style: OmiType.footnote),
            ),
          ),
          const SizedBox(width: OmiSpacing.sm),
          Expanded(child: WholeWordText(text, style: OmiType.subhead)),
          const SizedBox(width: OmiSpacing.sm),
          Text(tag, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
        ],
      ),
    );
  }
}
