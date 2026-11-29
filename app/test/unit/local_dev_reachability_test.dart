import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/env/environment_profile.dart';
import 'package:omi/startup/local_dev_reachability.dart';

/// A fresh local_dev install on an iPhone makes its first request to the Mac while iOS is still
/// showing the Local Network prompt, and that request fails. The startup gate waits, retries and
/// carries on by itself once the stack answers; every other build never reaches it.
void main() {
  final endpoints = localDevStackEndpoints(
    apiBaseUrl: 'http://192.168.1.20:8000/',
    authEmulatorHost: '192.168.1.20',
    authEmulatorPort: 9099,
  );

  group('build gate', () {
    test('a build without the local_dev define never waits (the hermetic suite is such a build)', () {
      // test.sh runs without --dart-define=OMI_APP_PROFILE=local_dev, like production, mobile_beta
      // and real-server dev builds, so main.dart's `if (kLocalDevProfileBuild …)` skips the gate.
      expect(kLocalDevProfileBuild, isFalse);
    });
  });

  group('localDevStackEndpoints', () {
    test('checks the backend health route, then the Auth emulator', () {
      expect(
          endpoints.map((e) => e.uri.toString()), ['http://192.168.1.20:8000/v1/health', 'http://192.168.1.20:9099/']);
      expect(endpoints.map((e) => e.requireOk), [true, false]);
      expect(endpoints.first.hostPort, '192.168.1.20:8000');
    });

    test('a base URL without a trailing slash keeps its path', () {
      final list = localDevStackEndpoints(apiBaseUrl: 'http://10.0.0.5:8080/api');
      expect(list.single.uri.toString(), 'http://10.0.0.5:8080/api/v1/health');
    });
  });

  group('waitForLocalDevStack', () {
    testWidgets('a stack that answers at once shows nothing', (tester) async {
      Widget? shown;
      await waitForLocalDevStack(endpoints: endpoints, show: (app) => shown = app, probe: (_) async => true);
      expect(shown, isNull);
    });

    testWidgets('retries every 2 s while unreachable, then proceeds on its own', (tester) async {
      var available = false;
      final probed = <String>[];
      Widget? shown;
      var proceeded = false;
      waitForLocalDevStack(
        endpoints: endpoints,
        show: (app) => shown = app,
        probe: (endpoint) async {
          probed.add(endpoint.hostPort);
          return available;
        },
      ).then((_) => proceeded = true);

      await tester.pump();
      expect(shown, isNotNull, reason: 'an unreachable stack must say so, not sit on the splash screen');
      await tester.pumpWidget(shown!);
      expect(find.byKey(const Key('local_dev_reachability')), findsOneWidget);
      expect(
        find.text(
          "Can't reach the local dev stack at 192.168.1.20:8000. Allow Local Network access if iOS asked; "
          'this retries automatically.',
        ),
        findsOneWidget,
      );
      expect(find.byKey(const Key('local_dev_reachability_retry')), findsOneWidget);
      expect(probed, ['192.168.1.20:8000']);

      await tester.pump(const Duration(seconds: 2));
      await tester.pump(const Duration(seconds: 2));
      expect(probed, hasLength(3), reason: 'one silent check, then one every 2 s');
      expect(proceeded, isFalse);

      available = true;
      await tester.pump(const Duration(seconds: 2));
      await tester.pump();
      expect(proceeded, isTrue);
      expect(probed.sublist(3), ['192.168.1.20:8000', '192.168.1.20:9099'],
          reason: 'the Auth emulator is checked once the backend answers');
    });

    testWidgets('names the Auth emulator when only it is unreachable', (tester) async {
      Widget? shown;
      waitForLocalDevStack(
        endpoints: endpoints,
        show: (app) => shown = app,
        probe: (endpoint) async => endpoint.uri.port == 8000,
      );
      await tester.pump();
      await tester.pumpWidget(shown!);
      final message = tester.widget<Text>(find.byKey(const Key('local_dev_reachability_message')));
      expect(message.data, contains('192.168.1.20:9099'));
      await tester.pump(const Duration(minutes: 2));
    });
  });

  group('LocalDevReachability', () {
    testWidgets('stops after 60 s of automatic retries and keeps a working Retry', (tester) async {
      var available = false;
      var probes = 0;
      final reachability = LocalDevReachability(
        endpoints: [endpoints.first],
        probe: (_) async {
          probes++;
          return available;
        },
      );
      var proceeded = false;
      reachability.reachable.then((_) => proceeded = true);

      expect(await reachability.check(), isFalse);
      await tester.pumpWidget(LocalDevReachabilityApp(reachability: reachability));
      reachability.startAutoRetry();
      for (var i = 0; i < 30; i++) {
        await tester.pump(const Duration(seconds: 2));
      }
      expect(probes, 31, reason: 'one silent check plus every 2 s for 60 s');
      expect(reachability.phase, LocalDevReachabilityPhase.stopped);

      await tester.pump(const Duration(seconds: 30));
      expect(probes, 31, reason: 'no automatic retries once the window is over');
      expect(find.textContaining('then tap Retry'), findsOneWidget);

      available = true;
      await tester.tap(find.byKey(const Key('local_dev_reachability_retry')));
      await tester.pump();
      expect(probes, 32);
      expect(proceeded, isTrue);
      expect(reachability.phase, LocalDevReachabilityPhase.reachable);
    });

    testWidgets('a failed Retry starts a new automatic window', (tester) async {
      var probes = 0;
      final reachability = LocalDevReachability(
        endpoints: [endpoints.first],
        retryInterval: const Duration(seconds: 2),
        autoRetryWindow: const Duration(seconds: 4),
        probe: (_) async {
          probes++;
          return false;
        },
      );
      await reachability.check();
      reachability.startAutoRetry();
      await tester.pump(const Duration(seconds: 2));
      await tester.pump(const Duration(seconds: 2));
      expect(reachability.phase, LocalDevReachabilityPhase.stopped);
      expect(probes, 3);

      await reachability.retry();
      expect(probes, 4);
      expect(reachability.phase, LocalDevReachabilityPhase.retrying);
      await tester.pump(const Duration(seconds: 2));
      await tester.pump(const Duration(seconds: 2));
      expect(probes, 6);
      expect(reachability.phase, LocalDevReachabilityPhase.stopped);
    });
  });
}
