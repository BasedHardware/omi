import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/all_set_step.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/recording_choice_step.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_step_scaffold.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/render_shells.dart';

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'doubleTapAction': 2});
    await SharedPreferencesUtil.init();
  });

  DeviceOnboardingProvider startChoice() {
    final tour = DeviceOnboardingProvider()
      ..startOnboarding()
      ..recordingChoiceDeviceId = 'cv1'
      ..goToStep(DeviceOnboardingProvider.doublePressStep);
    addTearDown(tour.dispose);
    return tour;
  }

  Future<void> show(
    WidgetTester tester,
    Future<bool> Function(bool) confirm, {
    bool paused = false,
    Brightness brightness = Brightness.dark,
    Size size = defaultRenderViewport,
  }) async {
    await pumpRenderApp(
        tester,
        Scaffold(
            body: Builder(
                builder: (context) => Container(
                    decoration: BoxDecoration(
                        gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            colors: [OmiColors.surface1, OmiColors.surface0])),
                    padding: const EdgeInsets.only(top: 48, bottom: 32),
                    child: Column(children: [
                      const SizedBox(
                          height: 48,
                          child: Row(children: [
                            SizedBox(width: OmiSpacing.lg),
                            OmiLiveDot(live: true, size: 8),
                            SizedBox(width: OmiSpacing.xs),
                            Text('Connected'),
                            Spacer(),
                            OmiCloseButton(),
                          ])),
                      const OnboardingProgressDots(currentStep: DeviceOnboardingProvider.doublePressStep),
                      Expanded(child: RecordingChoiceStep(paused: paused, onConfirm: confirm)),
                    ])))),
        brightness: brightness,
        viewport: size,
        includeDefaultProviders: false);
  }

  testWidgets('automatic is the default and continues to the existing gesture lesson', (tester) async {
    final tour = startChoice();
    await show(tester, (manual) async {
      expect(manual, isFalse);
      tour.recordingChoiceConfirmed(manual: manual);
      return true;
    });
    await captureRenderFrame(tester, 'always-on');
    await tester.tap(find.text('Continue'));
    await tester.pump();
    expect(tour.choosingRecording, isFalse);
    expect(tour.currentStep, DeviceOnboardingProvider.doublePressStep);
    expect(SharedPreferencesUtil().doubleTapAction, 2);
    tour
      ..selectDoubleTapAction(0)
      ..onButtonEvent(2);
    expect(SharedPreferencesUtil().doubleTapAction, 0);
  });

  testWidgets('on demand waits for confirmation, skips customization and reviews the choice', (tester) async {
    final tour = startChoice();
    final result = Completer<bool>();
    var calls = 0;
    await show(tester, (manual) async {
      calls++;
      expect(manual, isTrue);
      if (!await result.future) return false;
      tour.recordingChoiceConfirmed(manual: manual);
      return true;
    });
    await tester.tap(find.text('On demand'));
    await settleRenderFrames(tester);
    tour
      ..onButtonEvent(1)
      ..onButtonEvent(2);
    expect(tour.showSingleTapHint, isFalse);
    expect(tour.doublePressCount, 0);
    expect(SharedPreferencesUtil().doubleTapAction, 2);
    expect(calls, 0);
    await captureRenderFrame(tester, 'on-demand');
    await tester.tap(find.text('Pause Recording'));
    await tester.pump();
    await tester.tap(find.byKey(const Key('record_confirm')), warnIfMissed: false);
    expect(calls, 1);
    expect(tour.choosingRecording, isTrue);
    result.complete(true);
    await tester.pump();
    expect(tour.currentStep, DeviceOnboardingProvider.allSetStep);
    expect(tour.selectedDoubleTapAction, 1);
    await pumpRenderApp(
        tester, Scaffold(body: ChangeNotifierProvider.value(value: tour, child: AllSetStep(onComplete: () {}))),
        includeDefaultProviders: false, viewport: const Size(320, 485));
    expect(find.text('Recording paused'), findsOneWidget);
    expect(find.text('After setup, double tap Omi to start recording.'), findsOneWidget);
    expect(find.byKey(const Key('all_set_finish')).hitTestable(), findsOneWidget);
    final row = find.byKey(const Key('all_set_double_tap'));
    await tester.ensureVisible(row);
    await tester.pump();
    await tester.tap(row);
    expect(tour.choosingRecording, isTrue);
    expect(tour.reviewingFromSummary, isTrue);
  });

  testWidgets('failed pause stays retryable on a small light screen', (tester) async {
    var calls = 0;
    await show(tester, (manual) async {
      calls++;
      return false;
    }, brightness: Brightness.light, size: const Size(320, 568));
    await tester.ensureVisible(find.text('On demand'));
    await tester.tap(find.text('On demand'));
    await tester.pump();
    await tester.tap(find.text('Pause Recording'));
    await settleRenderFrames(tester);
    expect(find.textContaining('Check your connection'), findsOneWidget);
    await captureRenderFrame(tester, 'pause-failed');
    await tester.tap(find.text('Pause Recording'));
    expect(calls, 2);
    expect(SharedPreferencesUtil().doubleTapAction, 2);
  });

  testWidgets('a paused pendant requires an explicit resume', (tester) async {
    final choices = <bool>[];
    await show(tester, (manual) async {
      choices.add(manual);
      return true;
    }, paused: true);
    expect(find.text('Continue'), findsOneWidget);
    await tester.tap(find.text('Always on'));
    await tester.pump();
    expect(choices, isEmpty);
    await tester.tap(find.text('Resume Recording'));
    expect(choices, [false]);
  });
}
