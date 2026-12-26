import 'dart:async';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/env/env.dart';
import 'package:omi/services/services.dart';
import 'package:omi/startup/boot_recovery_app.dart';
import 'package:omi/startup/single_start.dart';
import 'package:omi/startup_failure_app.dart';

class _EnvFields implements EnvFields {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _FailsOnce extends ConnectivityPlatform {
  int reads = 0;

  @override
  Future<List<ConnectivityResult>> checkConnectivity() async {
    if (++reads == 1) throw PlatformException(code: 'unavailable');
    return [ConnectivityResult.none];
  }

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

const _tryAgain = Key('startup_failure_try_again');
const _recoveryRetry = Key('boot_recovery_retry');

void main() {
  testWidgets('Try Again starts the app after a first and a second failed start', (tester) async {
    final singleStart = SingleStart();
    var attempts = 0;
    // The shape of main.dart's start: configuration first, then a step that needs the network.
    Future<void> start() => singleStart.run(() async {
          try {
            try {
              Env.init(_EnvFields());
            } catch (error) {
              throw StartupConfigurationError(error);
            }
            if (++attempts < 3) throw Exception('no connection');
          } catch (error) {
            runApp(StartupFailureApp(error: error, onRetry: start));
            return;
          }
          runApp(const MaterialApp(home: Text('started')));
        });

    await start();
    await tester.pump();
    for (var failed = 1; failed <= 2; failed++) {
      expect(attempts, failed);
      expect(find.textContaining('Check your connection'), findsOneWidget);
      await tester.tap(find.byKey(_tryAgain));
      await tester.pumpAndSettle();
    }
    expect(attempts, 3);
    expect(find.text('started'), findsOneWidget);
  });

  test('a second start joins the one already running, and a later one runs again', () async {
    final singleStart = SingleStart();
    final firstDone = Completer<void>();
    var starts = 0;
    Future<void> start() {
      starts++;
      return firstDone.future;
    }

    final first = singleStart.run(start);
    final second = singleStart.run(start);
    expect(starts, 1);
    firstDone.complete();
    await Future.wait([first, second]);
    await singleStart.run(start);
    expect(starts, 2);
  });

  testWidgets('the recovery button shows progress and ignores taps while the app starts', (tester) async {
    final starting = Completer<void>();
    var retries = 0;
    await tester.pumpWidget(BootRecoveryApp(onRetry: () {
      retries++;
      return starting.future;
    }));

    await tester.tap(find.byKey(_recoveryRetry));
    await tester.pump();
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    await tester.tap(find.byKey(_recoveryRetry));
    await tester.pump();
    expect(retries, 1);

    starting.complete();
    await tester.pump();
    expect(find.byType(CircularProgressIndicator), findsNothing);
    await tester.tap(find.byKey(_recoveryRetry));
    expect(retries, 2);
  });

  test('the service manager finishes on a second try, with the same instance', () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    Env.init(_EnvFields());
    ConnectivityPlatform.instance = _FailsOnce();

    await expectLater(ServiceManager.init(), throwsA(isA<PlatformException>()));
    final created = ServiceManager.instance();
    await ServiceManager.init();
    expect(ServiceManager.instance(), same(created));
  });
}
