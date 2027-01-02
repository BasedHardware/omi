import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';

/// Declares a [test] whose timers run on a fake clock, so `Future.delayed`, `Timer` and
/// `Future.timeout` keep their exact order and durations without real waiting.
///
/// Only for bodies that wait on timers and microtasks, not on files, sockets or isolates.
/// `package:clock` follows the fake clock; `DateTime.now()` still reads the real one.
void testFakeTime(String description, Future<void> Function() body) {
  test(description, () => runWithFakeTime(body));
}

/// Runs [body] to completion on a fake clock and rethrows whatever it throws.
///
/// Fails, instead of hanging, when [body] waits for something no fake timer delivers.
Future<void> runWithFakeTime(Future<void> Function() body, {Duration limit = const Duration(minutes: 5)}) async {
  final time = FakeAsync();
  var done = false;
  (Object, StackTrace)? failure;
  time.run((_) {
    body().then<void>((_) => done = true, onError: (Object error, StackTrace stack) {
      failure = (error, stack);
      done = true;
    });
  });
  // Some SDK futures, such as the one StreamSubscription.cancel returns, belong to the root zone and answer
  // on the real event loop, so it gets a turn before each step of the fake clock.
  Future<void> settle() async {
    time.flushMicrotasks();
    await Future<void>.delayed(Duration.zero);
    time.flushMicrotasks();
  }

  await settle();
  var idleTurns = 0;
  while (!done) {
    if (time.pendingTimers.isEmpty) {
      if (++idleTurns > 100) fail('The test waits on something other than a timer; fake time cannot run it.');
    } else {
      idleTurns = 0;
      if (time.elapsed > limit) fail('The test did not finish within $limit of fake time.');
      time.elapse(const Duration(milliseconds: 1));
    }
    await settle();
  }
  if (failure case (final error, final stack)) Error.throwWithStackTrace(error, stack);
}
