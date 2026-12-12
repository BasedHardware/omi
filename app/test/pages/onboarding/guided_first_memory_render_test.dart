import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';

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
      ActivationResult(transcript: live.value);
  @override
  Future<void> cancel() async {}
}

/// Where a frame stops: the question on screen and the words said there.
enum _Stop { welcome, name, nameNoAccount, help, tasks, plans, remember, goals, week, food }

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);

  for (final brightness in [Brightness.dark, Brightness.light]) {
    for (final stop in _Stop.values) {
      testWidgets('guided first memory: ${stop.name} (${brightness.name})', (tester) async {
        SharedPreferences.setMockInitialValues({});
        await SharedPreferencesUtil.init();
        SharedPreferencesUtil().uid = 'render-uid';
        if (stop != _Stop.nameNoAccount) SharedPreferencesUtil().givenName = 'Sam';
        final capture = _Capture();
        await pumpOnboardingShell(
          tester,
          GuidedFirstMemoryStep(deviceConnected: true, onDone: ({required bool made}) {}, capture: capture),
          brightness: brightness,
        );
        Future<void> tap(String key) async {
          await tester.tap(find.byKey(Key(key)));
          await tester.pumpAndSettle();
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
        await captureRenderFrame(tester, 'guided-${stop.name}-${brightness.name}');
      });
    }
  }
}
