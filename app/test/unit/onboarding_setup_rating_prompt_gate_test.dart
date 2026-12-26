import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/experiments/onboarding_setup_rating_prompt.dart';

// The in-app review prompt is fail-closed.

void main() {
  test('flag key is the registered PostHog key', () {
    expect(OnboardingSetupRatingPromptGate.enabledFlag, 'onboarding-setup-rating-prompt');
  });

  test('no debug override in an ordinary test build', () {
    expect(OnboardingSetupRatingPromptGate.debugOverrideActive, isFalse);
  });

  test('flag off -> disabled', () async {
    final keys = <String>[];
    final enabled = await OnboardingSetupRatingPromptGate.isEnabled(readFlag: (key) async {
      keys.add(key);
      return false;
    });
    expect(enabled, isFalse);
    expect(keys, ['onboarding-setup-rating-prompt']);
  });

  test('flag on -> enabled', () async {
    expect(await OnboardingSetupRatingPromptGate.isEnabled(readFlag: (_) async => true), isTrue);
  });

  test('flag read error -> disabled (fail closed)', () async {
    expect(
      await OnboardingSetupRatingPromptGate.isEnabled(readFlag: (_) => Future.error(StateError('no sdk'))),
      isFalse,
    );
  });
}
