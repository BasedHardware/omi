import 'package:flutter_test/flutter_test.dart';

import 'package:omi/utils/first_run_launch.dart';

void main() {
  tearDown(FirstRunLaunch.reset);

  test('a launch that starts before onboarding is done defers the prompt', () {
    FirstRunLaunch.captureAtLaunch(onboardingCompleted: false);
    expect(FirstRunLaunch.deferred, isTrue);
  });

  test('finishing onboarding mid-launch keeps the prompt deferred until the next launch', () {
    FirstRunLaunch.captureAtLaunch(onboardingCompleted: false);
    FirstRunLaunch.captureAtLaunch(onboardingCompleted: true);
    expect(FirstRunLaunch.deferred, isTrue);
  });

  test('a launch after onboarding prompts as usual', () {
    FirstRunLaunch.captureAtLaunch(onboardingCompleted: true);
    expect(FirstRunLaunch.deferred, isFalse);
  });

  test('nothing captured (tests, tools) never defers', () {
    expect(FirstRunLaunch.deferred, isFalse);
  });
}
