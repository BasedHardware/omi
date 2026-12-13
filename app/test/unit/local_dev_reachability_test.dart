import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/env/env.dart';
import 'package:omi/env/environment_profile.dart';
import 'package:omi/startup/local_dev_reachability.dart';

/// A fresh local_dev install on an iPhone makes its first request to the Mac while iOS is still
/// showing the Local Network prompt, and that request fails. The startup gate waits, retries and
/// carries on by itself once the stack answers, or when the developer continues without it. A build
/// that is not local_dev, or that talks to loopback, never reaches it.
void main() {
  final endpoints = localDevStackEndpoints(
    apiBaseUrl: 'http://192.168.1.20:8000/',
    authEmulatorHost: '192.168.1.20',
    authEmulatorPort: 9099,
  );

  const waitingCopy = "Can't reach the local dev stack at 192.168.1.20:8000. Allow Local Network access if iOS asked; "
      'this retries automatically.';

  group('localDevEndpointsToAwait (the guard main.dart runs)', () {
    List<String> awaited({
      bool localDevBuild = true,
      bool physicalQualification = false,
      String? apiBaseUrl,
      String? authEmulatorHost,
      int? authEmulatorPort,
    }) =>
        localDevEndpointsToAwait(
          localDevBuild: localDevBuild,
          physicalQualification: physicalQualification,
          apiBaseUrl: apiBaseUrl,
          authEmulatorHost: authEmulatorHost,
          authEmulatorPort: authEmulatorPort,
        ).map((e) => e.hostPort).toList();

    test("CI's Android acceptance APK (local_dev, no API or emulator defines) waits for nothing", () {
      // mobile-app-checks.yml builds `--flavor dev --dart-define=OMI_APP_PROFILE=local_dev` with an
      // empty API_BASE_URL, so the app uses the local_dev default and the default emulator host. It
      // launches in airplane mode and must reach first-run text, not this gate.
      expect(
        awaited(
          apiBaseUrl: AppEnvironmentProfile.localDev.defaultApiBaseUrl,
          authEmulatorHost: Env.firebaseAuthEmulatorHost,
          authEmulatorPort: Env.firebaseAuthEmulatorPort,
        ),
        isEmpty,
      );
      expect(AppEnvironmentProfile.localDev.defaultApiBaseUrl, startsWith('http://127.0.0.1:'));
      expect(Env.firebaseAuthEmulatorHost, '127.0.0.1');
    });

    test('loopback by name or IPv6 waits for nothing', () {
      expect(awaited(apiBaseUrl: 'http://localhost:8000/', authEmulatorHost: 'localhost'), isEmpty);
      expect(awaited(apiBaseUrl: 'http://[::1]:8000/', authEmulatorHost: '::1'), isEmpty);
    });

    test('a phone talking to the Mac over Wi-Fi waits for the backend and the Auth emulator', () {
      expect(
        awaited(apiBaseUrl: 'http://192.168.1.20:8000/', authEmulatorHost: '192.168.1.20', authEmulatorPort: 9099),
        ['192.168.1.20:8000', '192.168.1.20:9099'],
      );
    });

    test('only the non-loopback endpoints are awaited', () {
      expect(awaited(apiBaseUrl: 'http://192.168.1.20:8000/', authEmulatorHost: '127.0.0.1'), ['192.168.1.20:8000']);
    });

    test('a build that is not local_dev, or a physical-qualification run, waits for nothing', () {
      expect(awaited(localDevBuild: false, apiBaseUrl: 'http://192.168.1.20:8000/'), isEmpty);
      expect(awaited(physicalQualification: true, apiBaseUrl: 'http://192.168.1.20:8000/'), isEmpty);
      expect(awaited(apiBaseUrl: null), isEmpty);
      expect(awaited(apiBaseUrl: ''), isEmpty);
    });

    test('isLoopbackHost', () {
      for (final host in ['127.0.0.1', '127.1.2.3', '::1', 'localhost', 'LOCALHOST']) {
        expect(isLoopbackHost(host), isTrue, reason: host);
      }
      for (final host in ['192.168.1.20', '10.0.2.2', '172.16.0.4', 'mac.local', 'api.example.com']) {
        expect(isLoopbackHost(host), isFalse, reason: host);
      }
    });
  });

  group('localDevStackEndpoints', () {
    test('checks the backend health route and the Auth emulator', () {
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

    testWidgets('retries every 2 s while unreachable, proceeds on its own, and then stops saying "Can\'t reach"',
        (tester) async {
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
      expect(find.text(waitingCopy), findsOneWidget);
      expect(find.byKey(const Key('local_dev_reachability_retry')), findsOneWidget);
      expect(find.byKey(const Key('local_dev_reachability_continue')), findsOneWidget);
      expect(probed, ['192.168.1.20:8000', '192.168.1.20:9099'], reason: 'both endpoints, in parallel');

      await tester.pump(const Duration(seconds: 2));
      await tester.pump(const Duration(seconds: 2));
      expect(probed, hasLength(6), reason: 'one silent check, then one every 2 s');
      expect(proceeded, isFalse);

      available = true;
      await tester.pump(const Duration(seconds: 2));
      await tester.pump();
      expect(proceeded, isTrue);

      // The screen stays up while the rest of startup runs. It must now say so.
      expect(find.textContaining("Can't reach"), findsNothing);
      expect(find.text('Starting Omi'), findsWidgets);
      expect(find.text('Connected to the local dev stack at 192.168.1.20:8000.'), findsOneWidget);
      expect(find.byKey(const Key('local_dev_reachability_retry')), findsNothing);
      expect(find.byKey(const Key('local_dev_reachability_continue')), findsNothing);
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

    testWidgets('Continue anyway starts the app with the Mac off, and probing stops', (tester) async {
      var probes = 0;
      Widget? shown;
      var proceeded = false;
      waitForLocalDevStack(
        endpoints: endpoints,
        show: (app) => shown = app,
        probe: (_) async {
          probes++;
          return false;
        },
      ).then((_) => proceeded = true);
      await tester.pump();
      await tester.pumpWidget(shown!);

      await tester.tap(find.byKey(const Key('local_dev_reachability_continue')));
      await tester.pump();
      expect(proceeded, isTrue);
      expect(find.textContaining("Can't reach"), findsNothing);
      expect(find.text('Continuing without the local dev stack. Requests to 192.168.1.20:8000 fail until it answers.'),
          findsOneWidget);

      final after = probes;
      await tester.pump(const Duration(seconds: 20));
      expect(probes, after, reason: 'no retries once the developer has moved on');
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
      reachability.done.then((_) => proceeded = true);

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

    test('Continue anyway wins over a check that finishes after it', () async {
      final probe = Completer<bool>();
      final reachability = LocalDevReachability(endpoints: [endpoints.first], probe: (_) => probe.future);
      final check = reachability.check();
      reachability.continueWithoutStack();
      probe.complete(false);
      expect(await check, isFalse);
      expect(reachability.phase, LocalDevReachabilityPhase.skipped);
    });
  });

  testWidgets('the waiting screen fits the largest iOS text size without overflow', (tester) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    tester.platformDispatcher.textScaleFactorTestValue = 3.1; // AX5
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    final reachability = LocalDevReachability(endpoints: endpoints, probe: (_) async => false);
    await reachability.check();
    for (final phase in [LocalDevReachabilityPhase.retrying, LocalDevReachabilityPhase.stopped]) {
      if (phase == LocalDevReachabilityPhase.stopped) {
        reachability.startAutoRetry();
        await tester.pump(const Duration(minutes: 1, seconds: 2));
      }
      await tester.pumpWidget(LocalDevReachabilityApp(reachability: reachability));
      expect(MediaQuery.textScalerOf(tester.element(find.byKey(const Key('local_dev_reachability')))).scale(10), 31);
      expect(tester.takeException(), isNull, reason: '$phase');
      await tester.ensureVisible(find.byKey(const Key('local_dev_reachability_continue')));
      await tester.pump();
      expect(find.byKey(const Key('local_dev_reachability_continue')).hitTestable(), findsOneWidget, reason: '$phase');
    }
  });
}
