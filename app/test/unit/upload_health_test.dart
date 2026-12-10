import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/wals/upload_health.dart';

void main() {
  late DateTime now;
  late UploadHealth health;

  setUp(() {
    now = DateTime.utc(2026, 11, 29, 12);
    health = UploadHealth(clock: () => now);
  });

  test('one short outage never reads as failing', () {
    health.recordFailure(UploadFailureKind.server);
    health.recordFailure(UploadFailureKind.server);
    health.recordFailure(UploadFailureKind.server);
    expect(health.failing(), isFalse, reason: 'three failures inside a minute');
  });

  test('three failures spanning ten minutes read as failing', () {
    health.recordFailure(UploadFailureKind.server);
    now = now.add(const Duration(minutes: 4));
    health.recordFailure(UploadFailureKind.server);
    now = now.add(const Duration(minutes: 6));
    health.recordFailure(UploadFailureKind.network);
    expect(health.failing(), isTrue);
    expect(health.lastFailure, UploadFailureKind.network);
  });

  test('an account refusal is failing at once', () {
    health.recordFailure(UploadFailureKind.auth);
    expect(health.failing(), isTrue);
  });

  test('any accepted upload clears it and tells listeners', () {
    var notified = 0;
    health.addListener(() => notified++);
    health.recordFailure(UploadFailureKind.auth);
    expect(notified, 1);
    health.recordAccepted();
    expect(health.failing(), isFalse);
    expect(health.consecutiveFailures, 0);
    expect(health.lastAcceptedAt, now);
    expect(notified, 2);
  });

  test('failures that are already failing do not notify again', () {
    var notified = 0;
    health.addListener(() => notified++);
    health.recordFailure(UploadFailureKind.auth);
    health.recordFailure(UploadFailureKind.auth);
    expect(notified, 1);
  });
}
