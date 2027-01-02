import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/main.dart' show awaitStartupOnboardingRestore;
import 'package:omi/mobile/mobile_app.dart';
import 'package:omi/services/auth_service.dart';

void main() {
  testWidgets('late completion uncovers Home above the signed-in landing after startup times out', (tester) async {
    SharedPreferences.setMockInitialValues({'aiConsentGiven': true});
    await SharedPreferencesUtil.init();
    final pending = Completer<bool>();
    var started = false;
    final startup = awaitStartupOnboardingRestore(() async {
      started = true;
      final completed = await pending.future;
      if (completed) AuthService.applyRestoredOnboardingCompletion();
      return completed;
    }, timeout: const Duration(milliseconds: 50));
    await tester.pump(const Duration(milliseconds: 51));
    await startup;
    expect(started, isTrue);
    expect(MobileApp.opensHome(), isFalse);
    await tester.pumpWidget(const MaterialApp(
      home: SignedInLanding(home: Text('Home'), onboarding: Text('Onboarding')),
    ));
    final navigator = Navigator.of(tester.element(find.text('Onboarding')));
    unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => const Text('Connect'))));
    await tester.pumpAndSettle();
    expect(find.text('Connect'), findsOneWidget);
    final version = AuthService.onboardingStateVersion.value;
    pending.complete(true);
    await tester.pumpAndSettle();
    expect(AuthService.onboardingStateVersion.value, version + 1);
    expect(MobileApp.opensHome(), isTrue);
    expect(find.text('Home'), findsOneWidget);
    expect(navigator.canPop(), isFalse);
  });

  testWidgets('restored completion still requires consent and only signals once', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    await tester.pumpWidget(const MaterialApp(
      home: SignedInLanding(home: Text('Home'), onboarding: Text('Consent')),
    ));
    final version = AuthService.onboardingStateVersion.value;
    AuthService.applyRestoredOnboardingCompletion();
    AuthService.applyRestoredOnboardingCompletion();
    await tester.pump();
    expect(AuthService.onboardingStateVersion.value, version + 1);
    expect(MobileApp.opensHome(), isFalse);
    expect(find.text('Consent'), findsOneWidget);
  });

  test('a stalled restore stops holding startup and can still finish', () async {
    final pending = Completer<bool>();
    var started = false;
    await awaitStartupOnboardingRestore(() {
      started = true;
      return pending.future;
    }, timeout: const Duration(milliseconds: 50))
        .timeout(const Duration(seconds: 1));
    expect(started, isTrue);
    expect(pending.isCompleted, isFalse);
    pending.complete(true);
    expect(await pending.future, isTrue);
  });

  test('startup waits for a fast restore', () async {
    var restored = false;
    await awaitStartupOnboardingRestore(() async {
      await Future<void>.delayed(Duration.zero);
      restored = true;
      return true;
    }, timeout: const Duration(seconds: 1));
    expect(restored, isTrue);
  });

  for (final budget in [Duration.zero, const Duration(milliseconds: -1)]) {
    test('startup does not wait with a budget of $budget', () async {
      final pending = Completer<bool>();
      var started = false;
      await awaitStartupOnboardingRestore(() {
        started = true;
        return pending.future;
      }, timeout: budget)
          .timeout(const Duration(milliseconds: 100));
      expect(started, isTrue);
      pending.complete(true);
    });
  }
}
