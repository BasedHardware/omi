import 'dart:async';

/// For real async unit tests whose background work exposes state but no future.
Future<void> waitForCondition(bool Function() ready, String description) async {
  const timeout = Duration(seconds: 5);
  final elapsed = Stopwatch()..start();
  while (!ready()) {
    if (elapsed.elapsed >= timeout) {
      throw TimeoutException('Waiting for $description', timeout);
    }
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
}
