import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/pages/onboarding/guided_first_memory/first_memory_results.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/providers/memories_provider.dart';

import '../../helpers/render_shells.dart';

/// A pendant capture that is listening; [say] adds words as the server would.
class _Capture implements ActivationCapture {
  final ValueNotifier<String> live = ValueNotifier('');

  void say(String words) => live.value = '${live.value} $words'.trim();

  @override
  bool get usesDevice => true;
  @override
  ValueListenable<String> get liveText => live;
  @override
  ValueListenable<String> get heardText => live;
  @override
  ValueListenable<double> get level => ValueNotifier(0.4);
  @override
  Future<ActivationStart> start() async => ActivationStart.listening;
  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async =>
      ActivationResult(transcript: live.value, conversationId: 'conv-1');
  @override
  Future<void> cancel() async {}
}

/// The memories the server returns: none yet, two, or a failed load.
class _Source implements GuidedMemorySource {
  _Source(this.lookup);

  final GuidedMemoryLookup lookup;

  @override
  Future<GuidedMemoryLookup> memoriesFor({required DateTime since, String? conversationId}) async => lookup;
}

Memory _memory(String id, String content) => Memory(
      id: id,
      uid: 'render-uid',
      content: content,
      category: MemoryCategory.interesting,
      createdAt: DateTime.utc(2026, 12, 12, 9),
      updatedAt: DateTime.utc(2026, 12, 12, 9),
      conversationId: 'conv-1',
      visibility: MemoryVisibility.private,
    );

/// Where a frame stops: the question on screen and the words said there, or the screen after them.
enum _Stop {
  welcome,
  name,
  nameNoAccount,
  help,
  tasks,
  plans,
  remember,
  goals,
  week,
  food,
  saving,
  saved,
  stillWriting,
  couldntLoad,
  nothingSaved,
}

const _afterQuestions = {_Stop.saving, _Stop.saved, _Stop.stillWriting, _Stop.couldntLoad, _Stop.nothingSaved};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);

  // Dark and light at the default phone; then the save screens at the largest text on the smallest
  // phone (iPhone SE, 2x text), where nothing may overflow.
  final runs = [
    for (final brightness in [Brightness.dark, Brightness.light])
      for (final stop in _Stop.values) (brightness, stop, false),
    for (final stop in _afterQuestions) (Brightness.dark, stop, true),
  ];
  for (final (brightness, stop, large) in runs) {
    {
      final name = 'guided-${stop.name}-${large ? 'large-text' : brightness.name}';
      testWidgets('guided first memory: $name', (tester) async {
        SharedPreferences.setMockInitialValues({});
        await SharedPreferencesUtil.init();
        SharedPreferencesUtil().uid = 'render-uid';
        if (stop != _Stop.nameNoAccount) SharedPreferencesUtil().givenName = 'Sam';
        final capture = _Capture();
        final memories = MemoriesProvider();
        addTearDown(memories.dispose);
        final source = _Source(switch (stop) {
          _Stop.saved => GuidedMemoryLookup(ok: true, memories: [
              _memory('m1', 'You like to be called Sam'),
              _memory('m2', 'You need to send Maya the plan by Friday'),
            ]),
          _Stop.couldntLoad => const GuidedMemoryLookup(ok: false),
          _ => const GuidedMemoryLookup(ok: true),
        });
        final step = GuidedFirstMemoryStep(
          deviceConnected: true,
          onDone: ({required bool made}) {},
          capture: capture,
          memorySource: source,
        );
        await pumpOnboardingShell(
          tester,
          large
              ? Builder(
                  builder: (context) => MediaQuery(
                    data: MediaQuery.of(context).copyWith(textScaler: const TextScaler.linear(2)),
                    child: step,
                  ),
                )
              : step,
          brightness: brightness,
          viewport: large ? const Size(375, 667) : defaultRenderViewport,
          providers: [ChangeNotifierProvider<MemoriesProvider>.value(value: memories)],
        );
        Future<void> tap(String key) async {
          await tester.tap(find.byKey(Key(key)));
          await tester.pumpAndSettle();
        }

        if (_afterQuestions.contains(stop)) {
          Future<void> step(String key) async {
            await tester.tap(find.byKey(Key(key)));
            await tester.pump();
            await tester.pump(const Duration(milliseconds: 400));
          }

          await step('guided_first_memory_start');
          if (stop != _Stop.nothingSaved) capture.say('You can call me Sam.');
          await tester.pump();
          await step(stop == _Stop.nothingSaved ? 'guided_first_memory_skip' : 'guided_first_memory_next');
          await step('guided_first_memory_help_tasks');
          await step('guided_first_memory_next');
          if (stop != _Stop.nothingSaved) capture.say('I need to send Maya the plan by Friday.');
          await tester.pump();
          await step(stop == _Stop.nothingSaved ? 'guided_first_memory_skip' : 'guided_first_memory_next');
          if (stop == _Stop.nothingSaved) await step('guided_first_memory_skip');
          // Saving shows a spinner: step time forward instead of settling.
          await tester.pump();
          await tester.pump(switch (stop) {
            _Stop.saving => GuidedFirstMemoryStep.continueAfter,
            _Stop.stillWriting || _Stop.couldntLoad => GuidedFirstMemoryStep.saveWindow,
            _ => const Duration(milliseconds: 100),
          });
          await tester.pump(const Duration(milliseconds: 400));
          await captureRenderFrame(tester, name);
          await tester.pumpWidget(const SizedBox());
          return;
        }
        if (stop != _Stop.welcome) {
          await tap('guided_first_memory_start');
          if (stop == _Stop.name || stop == _Stop.nameNoAccount) {
            capture.say('You can call me Sam.');
          } else {
            capture.say('Sam');
            await tester.pump();
            await tap('guided_first_memory_next');
            final chip = switch (stop) {
              _Stop.plans => 'plans',
              _Stop.remember => 'remember',
              _Stop.goals => 'goals',
              _Stop.week => null,
              _ => 'tasks',
            };
            if (chip != null) await tap('guided_first_memory_help_$chip');
            if (stop == _Stop.help) await tap('guided_first_memory_help_plans');
            if (stop != _Stop.help) {
              await tap(chip == null ? 'guided_first_memory_skip' : 'guided_first_memory_next');
              if (stop == _Stop.food) await tap('guided_first_memory_skip');
              capture.say(switch (stop) {
                _Stop.plans => 'I’m having dinner with Maya on Saturday.',
                _Stop.remember => 'Don’t forget to call Mom on Sunday.',
                _Stop.goals => 'I want to read one book a month.',
                _Stop.week => 'I’m visiting my sister on Saturday.',
                _Stop.food => 'I love tacos.',
                _ => 'I need to send Maya the plan by Friday.',
              });
            }
          }
        }
        await tester.pumpAndSettle();
        await captureRenderFrame(tester, name);
      });
    }
  }
}
