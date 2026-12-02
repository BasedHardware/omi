// When Home offers the Connect AI page: 12 hours after onboarding, with a conversation, nothing
// connected yet, never on top of the trial sheet, and once per account.

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/agent_connect/connect_ai_prompt.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late DateTime now;
  late bool hasConversation;
  late bool hasConnection;
  late bool failNetwork;
  late int networkChecks;

  ConnectAiPrompt gate() => ConnectAiPrompt(
        now: () => now,
        delay: const Duration(hours: 12),
        hasConversation: () async {
          networkChecks++;
          if (failNetwork) throw Exception('offline');
          return hasConversation;
        },
        hasAnyConnection: () async {
          if (failNetwork) throw Exception('offline');
          return hasConnection;
        },
      );

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'user-1';
    now = DateTime(2026, 11, 30, 9);
    hasConversation = true;
    hasConnection = false;
    failNetwork = false;
    networkChecks = 0;
  });

  test('waits 12 hours after onboarding, then offers it', () async {
    final prompt = gate()..armAfterOnboarding();
    now = now.add(const Duration(hours: 11, minutes: 59));
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
    expect(networkChecks, 0, reason: 'before the delay it does not touch the network');
    now = now.add(const Duration(minutes: 1));
    expect(await prompt.shouldShow(onboardingLaunch: false), isTrue);
  });

  test('with no conversation yet it stays armed, and offers it once one exists', () async {
    final prompt = gate()..armAfterOnboarding();
    now = now.add(const Duration(days: 1));
    hasConversation = false;
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
    expect(prompt.isDone, isFalse);
    hasConversation = true;
    expect(await prompt.shouldShow(onboardingLaunch: false), isTrue);
  });

  test('someone already connected never sees it', () async {
    final prompt = gate()..armAfterOnboarding();
    now = now.add(const Duration(days: 1));
    hasConnection = true;
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
    expect(prompt.isDone, isTrue);
    hasConnection = false;
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
  });

  test('a failed network check stays armed for the next open', () async {
    final prompt = gate()..armAfterOnboarding();
    now = now.add(const Duration(days: 1));
    failNetwork = true;
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
    expect(prompt.isDone, isFalse);
    failNetwork = false;
    expect(await prompt.shouldShow(onboardingLaunch: false), isTrue);
  });

  test('once shown it is done for this account only', () async {
    final prompt = gate();
    prompt.markDone();
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
    SharedPreferencesUtil().uid = 'user-2';
    expect(await prompt.shouldShow(onboardingLaunch: false), isTrue);
  });

  test('an account that onboarded before this shipped is offered it on its next open', () async {
    expect(await gate().shouldShow(onboardingLaunch: false), isTrue);
  });

  test('a launch that signed in without running onboarding starts the clock instead', () async {
    final prompt = gate();
    expect(await prompt.shouldShow(onboardingLaunch: true), isFalse);
    now = now.add(const Duration(hours: 12));
    expect(await prompt.shouldShow(onboardingLaunch: false), isTrue);
  });

  test('never on the same open as the trial sheet', () async {
    final prompt = gate()..armAfterOnboarding();
    now = now.add(const Duration(days: 1));
    SharedPreferencesUtil().homeTrialSheetPending = true;
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
    SharedPreferencesUtil().homeTrialSheetPending = false;
    prompt.holdForThisOpen();
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
    prompt.releaseHold();
    expect(await prompt.shouldShow(onboardingLaunch: false), isTrue);
  });

  test('a trial sheet queued for the next launch does not hold back the onboarding launch', () async {
    // Onboarding finished and queued the trial for the next cold launch; the person stays in this
    // launch (backgrounding and returning) past the delay.
    final prompt = gate()..armAfterOnboarding();
    SharedPreferencesUtil().homeTrialSheetPending = true;
    now = now.add(const Duration(hours: 12));
    expect(await prompt.shouldShow(onboardingLaunch: true), isTrue);
    // A later launch waits for the trial sheet to decide first.
    expect(await prompt.shouldShow(onboardingLaunch: false), isFalse);
  });

  test('without a delay override the prompt waits 12 hours', () {
    // Tests run without OMI_CONNECT_AI_PROMPT_DELAY_SECONDS; release builds ignore it entirely.
    expect(ConnectAiPrompt.defaultDelay, const Duration(hours: 12));
    expect(ConnectAiPrompt.configuredDelay, ConnectAiPrompt.defaultDelay);
  });
}
