import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/telemetry/foreground_poll.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  tearDown(() {
    TestWidgetsFlutterBinding.instance.handleAppLifecycleStateChanged(
      AppLifecycleState.resumed,
    );
  });

  testWidgets('a paused lifecycle does not tick and resume arms one tick', (
    tester,
  ) async {
    var ticks = 0;
    final poll = ForegroundPoll(
      const Duration(seconds: 30),
      () => ticks++,
      tickOnArm: true,
    );
    addTearDown(poll.stop);

    poll.start();
    expect(poll.active, isTrue);
    expect(poll.isTicking, isTrue);
    expect(ticks, 1);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    poll.onLifecycle(AppLifecycleState.paused);
    expect(poll.active, isTrue);
    expect(poll.isTicking, isFalse);
    await tester.pump(const Duration(seconds: 31));
    expect(ticks, 1);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    poll.onLifecycle(AppLifecycleState.resumed);
    expect(poll.isTicking, isTrue);
    expect(ticks, 2);

    poll.stop();
    expect(poll.active, isFalse);
    expect(poll.isTicking, isFalse);
    await tester.pump(const Duration(seconds: 31));
    expect(ticks, 2);
  });

  test('stop before start leaves the poll idle', () {
    final poll = ForegroundPoll(const Duration(seconds: 1), () {});
    poll.stop();
    expect(poll.active, isFalse);
    expect(poll.isTicking, isFalse);
    expect(ForegroundPoll.suppressed(null), isFalse);
    expect(ForegroundPoll.suppressed(AppLifecycleState.paused), isTrue);
    expect(ForegroundPoll.suppressed(AppLifecycleState.resumed), isFalse);
  });
}
