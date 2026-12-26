import 'dart:async';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/connectivity_service.dart';
import 'package:omi/services/sockets/listen_reconnect.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  String? report(ListenReconnect watch) {
    final headers = <String, String>{};
    watch.headers(headers);
    return headers['X-Omi-Reconnect'];
  }

  test('missing observations stay unknown, a second retire cannot overwrite the drop', () {
    final watch = ListenReconnect()..connected();
    watch.retire(cause: 'bluetooth');
    watch.retire();
    watch.begin();
    expect(report(watch), startsWith('v=1;c=bluetooth;q=unknown;a=unknown;i=unknown>unknown;h=unknown;'));
  });

  test('only the same known recording can carry a drop', () {
    final pool = ListenReconnectPool();
    for (final id in ['one', 'two', null, '']) {
      final watch = pool.forRecording('owner', id);
      expect(report(watch), isNull);
      watch.connected();
      watch.retire();
      final next = pool.forRecording('owner', id)..begin();
      expect(report(next), id == null || id.isEmpty ? isNull : contains('c=local;'));
    }
    pool.forRecording('owner', 'same')
      ..connected()
      ..retire();
    expect(report(pool.forRecording('other', 'same')), isNull);
  });

  test('source and inbound ages freeze at close across failed dials and network changes', () async {
    var ms = 0;
    final changes = StreamController<List<ConnectivityResult>>(sync: true);
    final network = ConnectivityService.forTesting(
      readInterfaces: () async => [ConnectivityResult.wifi],
      interfaceChanges: changes.stream,
      probeInternet: () async => true,
    );
    await network.init();
    addTearDown(network.dispose);
    addTearDown(changes.close);
    final watch = ListenReconnect(now: () => ms, network: network)..connected();
    watch.frame();
    ms = 990;
    watch.audio();
    changes.add([ConnectivityResult.mobile]);
    ms = 1000;
    watch.retire(cause: 'error');
    changes.add([ConnectivityResult.none]);
    watch.begin();
    report(watch);
    ms += 500;
    watch.failed(dial: true);
    ms += 2500;
    watch.begin();
    ms += 100;
    expect(report(watch),
        matches(RegExp(r'^v=1;c=error;q=1000;a=10;i=wifi>cellular;h=\d+;b=(0|1|unknown);n=1;w=3000;k=100;d=500$')));
    watch.connected();
    expect(report(watch), isNull);
    watch.retire();
    expect(report(watch), contains('q=unknown;a=unknown;i=none>none'));
  });
}
