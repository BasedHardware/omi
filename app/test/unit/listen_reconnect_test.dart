import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/sockets/listen_reconnect.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('missing, disabled and unsafe settings leave socket alone', () {
    for (final value in [
      null,
      {},
      {'enabled': false, 'seconds': 24},
      {'enabled': true, 'seconds': 23}
    ]) {
      expect(ListenReconnect.fromPayload(value, 'test'), isNull);
    }
    final config = {'enabled': true, 'seconds': 24};
    expect(ListenReconnect.fromPayload(config, ''), isNull);
    expect(ListenReconnect.fromPayload(config, 'other'), isNull);
    expect(ListenReconnect.fromPayload(config, 'control')!.limit, isNull);
    expect(ListenReconnect.fromPayload(config, 'test')!.limit, const Duration(seconds: 24));
  });

  for (final lateBy in [8, 12, 25]) {
    test('outgoing audio does not count when heartbeat is $lateBy seconds late', () {
      fakeAsync((clock) {
        final watch = ListenReconnect(const Duration(seconds: 24), now: () => clock.elapsed.inMilliseconds);
        Duration? closed;
        watch.connected(() {
          closed = clock.elapsed;
          watch.retire(cause: 'silence');
        });
        for (var i = 0; i < 10 + lateBy; i++) {
          clock.elapse(const Duration(seconds: 1));
        }
        if (closed == null) watch.frame();
        expect(closed, lateBy == 25 ? const Duration(seconds: 24) : null);
        watch.retire();
      });
    });
  }

  test('paused with normal heartbeats stays up, resume grants full deadline', () {
    fakeAsync((clock) {
      final watch = ListenReconnect(const Duration(seconds: 24), now: () => clock.elapsed.inMilliseconds);
      var closes = 0;
      watch.connected(() {
        closes++;
        watch.retire(cause: 'silence');
      });
      watch.didChangeAppLifecycleState(AppLifecycleState.paused);
      for (var i = 0; i < 60; i++) {
        clock.elapse(const Duration(seconds: 10));
        watch.frame();
      }
      clock.elapse(const Duration(seconds: 23));
      watch.didChangeAppLifecycleState(AppLifecycleState.resumed);
      clock.elapse(const Duration(seconds: 23));
      expect(closes, 0);
      clock.elapse(const Duration(seconds: 1));
      expect(closes, 1);
      watch.begin();
      watch.headers({});
      clock.elapse(const Duration(milliseconds: 500));
      watch.failed(dial: true);
      clock.elapse(const Duration(milliseconds: 2500));
      watch.begin();
      clock.elapse(const Duration(milliseconds: 100));
      final h = <String, String>{};
      watch.headers(h);
      expect(h['X-Omi-Reconnect'], 'v=1;g=1;c=silence;q=47000;b=0;n=1;w=3000;k=100;d=500');
      watch.connected(() => fail('retired'));
      watch.retire();
      h.clear();
      watch.headers(h);
      expect(h, isEmpty);
    });
  });

  test('control never arms', () {
    fakeAsync((clock) {
      final watch = ListenReconnect(null, now: () => clock.elapsed.inMilliseconds);
      watch.connected(() => fail('control closed'));
      clock.elapse(const Duration(minutes: 1));
      watch.retire();
    });
  });
}
