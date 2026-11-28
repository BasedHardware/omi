import 'package:flutter_test/flutter_test.dart';

import 'package:omi/utils/firmware_prompt_first_session.dart';

void main() {
  tearDown(FirmwarePromptFirstSession.reset);

  test('a launch that starts before onboarding is done defers the prompt', () {
    FirmwarePromptFirstSession.captureAtLaunch(onboardingCompleted: false);
    expect(FirmwarePromptFirstSession.deferred, isTrue);
  });

  test('finishing onboarding mid-launch keeps the prompt deferred until the next launch', () {
    FirmwarePromptFirstSession.captureAtLaunch(onboardingCompleted: false);
    FirmwarePromptFirstSession.captureAtLaunch(onboardingCompleted: true);
    expect(FirmwarePromptFirstSession.deferred, isTrue);
  });

  test('a launch after onboarding prompts as usual', () {
    FirmwarePromptFirstSession.captureAtLaunch(onboardingCompleted: true);
    expect(FirmwarePromptFirstSession.deferred, isFalse);
  });

  test('nothing captured (tests, tools) never defers', () {
    expect(FirmwarePromptFirstSession.deferred, isFalse);
  });
}
