import 'dart:async';

import 'package:clock/clock.dart';
import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/connectivity_service.dart';

void main() {
  test('concurrent initialization and rechecks share a pending probe', () {
    _exercise((h) {
      final first = h.service.init();
      expect(h.service.init(), same(first));
      h.time.flushMicrotasks();
      expect(h.reads, 1);
      expect(h.probes, hasLength(1));
      final recheck = h.service.recheck();
      expect(h.service.recheck(), same(recheck));
      h.answer(true);
      h.service.init();
      expect(h.reads, 1);
      expect(h.probes, hasLength(1));
    });
  });

  test('launch does not wait for the probe, and hears a dead network from it later', () {
    _exercise((h) {
      var launched = false;
      h.service.init(awaitProbe: false).then((_) => launched = true);
      h.time.flushMicrotasks();
      expect(launched, isTrue);
      expect(h.service.observedInterface, isNot('unknown'));
      expect(h.service.isConnected, isTrue);
      h.answer(false);
      h.time.flushMicrotasks();
      expect(h.service.isConnected, isFalse);
      expect(h.changes, [false]);
    });
  });

  test('steady online and healthy resume perform no periodic probes', () {
    _exercise((h) {
      h.boot();
      h.legacyTicks.add(null);
      h.service.didChangeAppLifecycleState(AppLifecycleState.inactive);
      h.service.didChangeAppLifecycleState(AppLifecycleState.resumed);
      h.time.elapse(const Duration(hours: 2));
      expect(h.legacyTicks.hasListener, isFalse);
      expect(h.reads, 1);
      expect(h.probes, hasLength(1));
      expect(h.time.pendingTimers, isEmpty);
    });
  });

  test('startup handover wins over an older interface snapshot', () {
    _exercise((h) {
      final snapshot = Completer<List<ConnectivityResult>>();
      h.read = () => snapshot.future;
      h.service.init();
      h.emit(ConnectivityResult.mobile);
      h.answer(true);
      snapshot.complete([ConnectivityResult.none]);
      h.time.flushMicrotasks();
      expect(h.service.observedInterface, 'cellular');
      expect(h.service.isConnected, isTrue);
      expect(h.probes, hasLength(1));
      expect(h.changes, isEmpty);
    });
  });

  test('stale Wi-Fi failure cannot override a cellular probe', () {
    _exercise((h) {
      h.boot();
      h.time.elapse(const Duration(seconds: 3));
      h.service.recheck();
      final wifi = h.probes.last;
      h.emit(ConnectivityResult.mobile);
      h.answer(true);
      wifi.complete(false);
      h.time.flushMicrotasks();
      expect(h.service.isConnected, isTrue);
      expect(h.networkChanges, 1);
      expect(h.changes, isEmpty);
      expect(h.time.pendingTimers, isEmpty);
    });
  });

  test('interface loss invalidates pending success and suppresses all probes while absent', () {
    _exercise((h) {
      h.boot();
      h.emit(ConnectivityResult.mobile);
      final pending = h.probes.last;
      h.emit(ConnectivityResult.none);
      h.service.recheck();
      pending.complete(true);
      h.time.elapse(const Duration(minutes: 10));
      expect(h.service.observedInterface, 'offline');
      expect(h.service.isConnected, isFalse);
      expect(h.probes, hasLength(2));
      expect(h.changes, [false]);
      expect(h.networkChanges, 1);

      h.emit(ConnectivityResult.wifi);
      h.answer(true);
      expect(h.networkChanges, 2);
      expect(h.changes, [false, true]);
    });
  });

  test('a same-interface OS event rechecks once without reporting a network switch', () {
    _exercise((h) {
      expect(h.service.observedInterface, 'unknown');
      h.boot();
      expect(h.service.observedInterface, 'wifi');
      h.interfaces.add([ConnectivityResult.vpn, ConnectivityResult.wifi]);
      h.answer(true);
      for (var i = 0; i < 5; i++) {
        h.interfaces.add([ConnectivityResult.wifi, ConnectivityResult.vpn]);
      }
      expect(h.service.observedInterface, 'mixed');
      expect(h.networkChanges, 1);
      expect(h.probes, hasLength(2));
      expect(h.time.pendingTimers, hasLength(1));
      h.time.elapse(const Duration(seconds: 3));
      expect(h.probes, hasLength(3));
      h.answer(true);
      expect(h.networkChanges, 1);
      expect(h.time.pendingTimers, isEmpty);
    });
  });

  test('a transport recheck within the debounce window detects same-interface outage and recovery', () {
    _exercise((h) {
      h.boot();
      bool? reached;
      final pending = h.service.recheck();
      expect(h.service.recheck(), same(pending));
      pending.then((value) => reached = value);
      h.time.elapse(const Duration(milliseconds: 2999));
      expect(reached, isNull, reason: 'the only failure signal must get a fresh probe');
      expect(h.probes, hasLength(1));

      h.time.elapse(const Duration(milliseconds: 1));
      h.answer(false);
      expect(reached, isFalse);
      expect(h.service.isConnected, isFalse);
      expect(h.service.observedInterface, 'wifi');
      expect(h.changes, [false]);
      expect(h.time.pendingTimers, hasLength(1));
      h.time.elapse(const Duration(seconds: 14));
      expect(h.probes, hasLength(2));
      h.time.elapse(const Duration(seconds: 1));
      expect(h.probes, hasLength(3));
      h.answer(true);
      expect(h.changes, [false, true]);
      expect(h.networkChanges, 0);
      expect(h.time.pendingTimers, isEmpty);
      h.time.elapse(const Duration(hours: 1));
      expect(h.probes, hasLength(3));
    });
  });

  test('interface loss cancels a deferred recheck', () {
    _exercise((h) {
      h.boot();
      bool? reached;
      h.service.recheck().then((value) => reached = value);
      h.emit(ConnectivityResult.none);
      h.time.elapse(const Duration(seconds: 3));
      expect(reached, isFalse);
      expect(h.probes, hasLength(1));
      expect(h.time.pendingTimers, isEmpty);
    });
  });

  test('offline backoff increases to five minutes and stops immediately on success', () {
    _exercise((h) {
      h.boot(online: false);
      var expectedProbes = 1;
      for (final seconds in [15, 30, 60, 120, 300, 300]) {
        h.time.elapse(Duration(seconds: seconds - 1));
        expect(h.probes, hasLength(expectedProbes));
        h.time.elapse(const Duration(seconds: 1));
        expect(h.probes, hasLength(++expectedProbes));
        h.answer(false);
      }
      h.time.elapse(const Duration(seconds: 300));
      h.answer(true);
      expect(h.changes, [false, true]);
      expect(h.time.pendingTimers, isEmpty);
      h.time.elapse(const Duration(hours: 1));
      expect(h.probes, hasLength(expectedProbes + 1));
    });
  });

  test('dropping the interface cancels the retry and a new interface gets a fresh backoff', () {
    _exercise((h) {
      h.boot(online: false);
      h.time.elapse(const Duration(seconds: 15));
      h.answer(false);
      h.emit(ConnectivityResult.none);
      expect(h.time.pendingTimers, isEmpty);
      h.time.elapse(const Duration(minutes: 5));
      expect(h.probes, hasLength(2));
      h.emit(ConnectivityResult.mobile);
      h.answer(false);
      h.time.elapse(const Duration(seconds: 15));
      expect(h.probes, hasLength(4));
    });
  });

  test('offline resume immediately checks for a missed OS transition and cancels the retry', () {
    _exercise((h) {
      h.boot(online: false);
      h.read = () async => [ConnectivityResult.mobile];
      final resume = h.service.onAppResumed();
      expect(h.service.onAppResumed(), same(resume));
      h.time.flushMicrotasks();
      expect(h.reads, 2);
      expect(h.probes, hasLength(2));
      h.answer(true);
      expect(h.service.observedInterface, 'cellular');
      expect(h.changes, [false, true]);
      expect(h.time.pendingTimers, isEmpty);
    });
  });

  test('pause makes an online interface stale even when the resumed transport type is unchanged', () {
    _exercise((h) {
      h.boot();
      h.service.didChangeAppLifecycleState(AppLifecycleState.paused);
      h.service.didChangeAppLifecycleState(AppLifecycleState.resumed);
      h.time.flushMicrotasks();
      expect(h.reads, 2);
      expect(h.probes, hasLength(2));
      h.answer(true);
      expect(h.networkChanges, 0);
      expect(h.time.pendingTimers, isEmpty);
    });
  });

  test('stale resume replaces an in-flight probe from before the pause', () {
    _exercise((h) {
      h.boot();
      h.time.elapse(const Duration(seconds: 3));
      h.service.recheck();
      final beforePause = h.probes.last;
      h.service.didChangeAppLifecycleState(AppLifecycleState.paused);
      h.service.onAppResumed();
      h.time.flushMicrotasks();
      expect(h.probes, hasLength(3));
      h.answer(true);
      beforePause.complete(false);
      h.time.flushMicrotasks();
      expect(h.changes, isEmpty);
      expect(h.time.pendingTimers, isEmpty);
    });
  });

  test('an event during the resume snapshot wins over its late result', () {
    _exercise((h) {
      h.boot(online: false);
      final snapshot = Completer<List<ConnectivityResult>>();
      h.read = () => snapshot.future;
      h.service.onAppResumed();
      h.time.flushMicrotasks();
      h.emit(ConnectivityResult.mobile);
      h.answer(true);
      snapshot.complete([ConnectivityResult.none]);
      h.time.flushMicrotasks();
      expect(h.service.observedInterface, 'cellular');
      expect(h.service.isConnected, isTrue);
      expect(h.probes, hasLength(2));
    });
  });

  test('a pause during a resume snapshot remains stale for the next resume', () {
    _exercise((h) {
      h.boot();
      final snapshot = Completer<List<ConnectivityResult>>();
      h.read = () => snapshot.future;
      h.service.didChangeAppLifecycleState(AppLifecycleState.paused);
      h.service.onAppResumed();
      h.time.flushMicrotasks();
      h.service.didChangeAppLifecycleState(AppLifecycleState.paused);
      h.service.onAppResumed();
      snapshot.complete([ConnectivityResult.wifi]);
      h.time.flushMicrotasks();
      h.answer(true);
      expect(h.reads, 3);
      expect(h.probes, hasLength(3));
    });
  });

  for (final interface in [ConnectivityResult.vpn, ConnectivityResult.bluetooth, ConnectivityResult.other]) {
    test('$interface requires reachability and can recover', () {
      _exercise((h) {
        h.boot(online: false);
        h.emit(interface);
        h.answer(true);
        expect(h.service.isConnected, isTrue);
        expect(h.changes, [false, true]);
      });
    });
  }

  test('a reachability error enters backoff and a later successful probe restores connectivity', () {
    _exercise((h) {
      h.service.init();
      h.time.flushMicrotasks();
      h.probes.last.completeError(StateError('fixture transport failure'));
      h.time.flushMicrotasks();
      expect(h.service.isConnected, isFalse);
      h.time.elapse(const Duration(seconds: 15));
      h.answer(true);
      expect(h.changes, [false, true]);
    });
  });

  test('failed startup cleans subscriptions and allows retry after stream and snapshot errors', () async {
    final interfaces = StreamController<List<ConnectivityResult>>.broadcast(sync: true);
    final legacyTicks = StreamController<void>.broadcast(sync: true);
    final snapshot = Completer<List<ConnectivityResult>>();
    var read = () => snapshot.future;
    var probes = 0;
    final service = ConnectivityService.forTesting(
      readInterfaces: () => read(),
      interfaceChanges: interfaces.stream,
      refreshTicks: legacyTicks.stream,
      eventDriven: false,
      probeInternet: () async {
        probes++;
        return true;
      },
    );
    addTearDown(() async {
      service.dispose();
      await interfaces.close();
      await legacyTicks.close();
    });

    final failed = expectLater(service.init(), throwsStateError);
    interfaces.addError(StateError('fixture event channel unavailable'));
    snapshot.completeError(StateError('fixture snapshot unavailable'));
    await failed;
    expect(interfaces.hasListener, isFalse);
    expect(legacyTicks.hasListener, isFalse);
    read = () async => [ConnectivityResult.wifi];
    await service.init();
    expect(probes, 1);
  });

  test('dispose cancels a recovery timer and ignores in-flight probe completion', () {
    _exercise((h) {
      h.boot(online: false);
      h.time.elapse(const Duration(seconds: 4));
      h.service.recheck();
      h.service.dispose();
      h.answer(true);
      h.time.elapse(const Duration(hours: 1));
      expect(h.changes, [false]);
      expect(h.probes, hasLength(2));
      expect(h.time.pendingTimers, isEmpty);
      expect(h.interfaces.hasListener, isFalse);
    });
  });

  test('kill switch keeps legacy ticks and fences older probes on the same interface', () {
    _exercise((h) {
      h.boot();
      expect(h.legacyTicks.hasListener, isTrue);
      h.legacyTicks.add(null);
      final old = h.probes.last;
      h.legacyTicks.add(null);
      h.answer(false);
      old.complete(true);
      h.time.flushMicrotasks();
      expect(h.probes, hasLength(3));
      expect(h.changes, [false]);
      expect(h.time.pendingTimers, isEmpty, reason: 'legacy path schedules no event-driven retry');
    }, eventDriven: false);
  });
}

void _exercise(void Function(_Harness) run, {bool eventDriven = true}) {
  fakeAsync((time) {
    final harness = _Harness(time, eventDriven: eventDriven);
    try {
      run(harness);
    } finally {
      harness.close();
      expect(time.pendingTimers, isEmpty);
    }
  });
}

class _Harness {
  _Harness(this.time, {required bool eventDriven}) {
    service = ConnectivityService.forTesting(
      readInterfaces: () {
        reads++;
        return read();
      },
      interfaceChanges: interfaces.stream,
      refreshTicks: legacyTicks.stream,
      eventDriven: eventDriven,
      newStopwatch: clock.stopwatch,
      probeInternet: () {
        final probe = Completer<bool>();
        probes.add(probe);
        return probe.future;
      },
    );
    service.onConnectionChange.listen(changes.add);
    service.onNetworkChange.listen((_) => networkChanges++);
  }

  final FakeAsync time;
  final interfaces = StreamController<List<ConnectivityResult>>.broadcast(sync: true);
  final legacyTicks = StreamController<void>.broadcast(sync: true);
  final probes = <Completer<bool>>[];
  final changes = <bool>[];
  late final ConnectivityService service;
  Future<List<ConnectivityResult>> Function() read = () async => [ConnectivityResult.wifi];
  int reads = 0;
  int networkChanges = 0;

  void boot({bool online = true}) {
    service.init();
    time.flushMicrotasks();
    answer(online);
  }

  void emit(ConnectivityResult interface) => interfaces.add([interface]);

  void answer(bool online) {
    probes.last.complete(online);
    time.flushMicrotasks();
  }

  void close() {
    service.dispose();
    for (final probe in probes) {
      if (!probe.isCompleted) probe.complete(false);
    }
    interfaces.close();
    legacyTicks.close();
    time.flushMicrotasks();
  }
}
