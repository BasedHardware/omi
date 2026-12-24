import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/onboarding_notification_request.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

void main() {
  late List<RegisteredEvent> events;
  late bool enabled;
  late Completer<bool> permission;
  late int calls;

  setUp(() {
    events = [];
    enabled = true;
    permission = Completer<bool>();
    calls = 0;
  });

  Future<bool> request() => observeOnboardingNotificationRequest(() {
        calls++;
        return permission.future;
      }, enabled: () => enabled, emit: events.add);

  for (final allowed in [true, false]) {
    test('the request precedes the result $allowed', () async {
      final result = request();
      expect(events.single.wireName, 'Onboarding Notification Request');
      expect(events.single.properties, {'stage': 'requested'});
      permission.complete(allowed);
      expect(await result, allowed);
      expect(calls, 1);
      expect(events, hasLength(2));
      expect(events.last.properties, {'stage': allowed ? 'allowed' : 'not_allowed'});
    });
  }

  test('plugin errors pass through without error content in telemetry', () async {
    final result = request();
    final failure = StateError('sensitive');
    permission.completeError(failure);
    await expectLater(result, throwsA(same(failure)));
    expect(events.last.properties, {'stage': 'error'});
    expect(calls, 1);
  });

  test('off at request time produces neither stage', () async {
    enabled = false;
    final result = request();
    enabled = true;
    permission.complete(true);
    expect(await result, isTrue);
    expect(events, isEmpty);
    expect(calls, 1);
  });

  test('consent, session or flag withdrawn during the ask drops the result', () async {
    final result = request();
    enabled = false;
    permission.complete(true);
    expect(await result, isTrue);
    expect(events.single.properties, {'stage': 'requested'});
  });

  test('a replaced identity cannot receive the result', () async {
    final result = request();
    AnalyticsManager.resetForTesting();
    permission.complete(false);
    expect(await result, isFalse);
    expect(events.single.properties, {'stage': 'requested'});
  });

  test('a telemetry failure cannot prevent the permission request', () async {
    expect(
        await observeOnboardingNotificationRequest(() async => true,
            enabled: () => true, emit: (_) => throw StateError('offline')),
        isTrue);
  });
}
