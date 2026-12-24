import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/pendant_journal/runtime.dart';

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  tearDown(binding.resetInternalState);

  void lifecycle(List<AppLifecycleState> states) => states.forEach(binding.handleAppLifecycleStateChanged);

  test('drains every 2 s in front; locked, packets start one drain per 150 s and no timer runs', () {
    fakeAsync((async) {
      var drains = 0;
      final cadence = JournalDrainCadence(() => drains++, now: () => DateTime.utc(2026).add(async.elapsed));
      cadence.start();
      expect(drains, 1);
      async.elapse(const Duration(seconds: 10));
      expect(drains, 6);
      cadence.onPacket();
      expect(drains, 6, reason: 'the timer owns the foreground');

      lifecycle([AppLifecycleState.inactive]);
      expect(async.periodicTimerCount, 1, reason: 'still on screen');
      lifecycle([AppLifecycleState.hidden, AppLifecycleState.paused]);
      expect(async.pendingTimers, isEmpty);
      expect(drains, 7, reason: 'once on the way out');

      // Ten locked minutes of 50 packets a second.
      for (var i = 0; i < 600; i++) {
        async.elapse(const Duration(seconds: 1));
        for (var packet = 0; packet < 50; packet++) {
          cadence.onPacket();
        }
      }
      expect(drains, 7 + 4);
      async.elapse(const Duration(hours: 1));
      expect(drains, 7 + 4, reason: 'a silent pendant wakes nothing');

      lifecycle([AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]);
      expect(drains, 7 + 5);
      async.elapse(const Duration(seconds: 2));
      expect(drains, 7 + 6);
      cadence.stop();
      expect(async.pendingTimers, isEmpty);
      lifecycle([AppLifecycleState.inactive, AppLifecycleState.hidden]);
      expect(drains, 7 + 6, reason: 'a stopped cadence ignores the lifecycle');
    });
  });
}
