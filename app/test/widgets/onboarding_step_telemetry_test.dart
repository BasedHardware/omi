import 'package:flutter_test/flutter_test.dart';
import 'package:omi/pages/onboarding/onboarding_step_telemetry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

void main() {
  test('restored tracker emits no auth exit and records the actual Back reason', () {
    final events = <RegisteredEvent>[];
    final tracker =
        MobileOnboardingStepTelemetry(emit: events.add, platform: () => OnboardingStepCompletedPlatform.ios);
    tracker.seed(9);
    tracker.enter(9);
    expect(events, isEmpty);
    tracker.exitReason = OnboardingStepCompletedExitReason.back;
    tracker.enter(6);
    expect(events.single.properties['step'], 'first_capture');
    expect(events.single.properties['exit_reason'], 'back');
  });

  test('step exits emit once, time every visit, and preserve explicit skips and Back', () {
    var ms = 0;
    final events = <RegisteredEvent>[];
    final tracker = MobileOnboardingStepTelemetry(
        emit: events.add, platform: () => OnboardingStepCompletedPlatform.ios, elapsedMs: () => ms);
    ms = 25;
    tracker.enter(1);
    tracker.enter(1);
    expect(events.length, 1);
    tracker.enter(9);
    ms = 100;
    tracker.skipped = true;
    tracker.exit();
    tracker.exit();
    expect(events.last.properties, {
      'step': 'first_capture',
      'index': 9,
      'elapsed_ms': 75,
      'skipped': true,
      'platform': 'ios',
      'exit_reason': 'skipped'
    });
    tracker.enter(6);
    tracker.enter(9);
    ms = 120;
    tracker.exit();
    expect(events.last.properties['skipped'], isFalse);
    expect(events.last.properties['elapsed_ms'], 20);
  });
}
