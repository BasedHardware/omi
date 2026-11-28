// First-run onboarding steps: AI consent, survey, name, language, permissions, progress dots,
// the device search, pairing (wake, Apple's accessory sheet) and the first conversation.
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/onboarding/ai_consent_widget.dart';
import 'package:omi/pages/onboarding/find_device/page.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/onboarding/permissions/permissions_widget.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/pages/onboarding/variants/yinka/activation/activation_capture.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/pages/onboarding/wrapper.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/ui/ui.dart';

import '../harness.dart';

final onboardingScenarios = <AuditScenario>[
  AuditScenario(
    id: 'onboarding-ai-consent',
    title: 'AI consent step',
    page: 'lib/pages/onboarding/ai_consent_widget.dart (AiConsentWidget)',
    state: 'Signed-in fixture account that has not yet agreed',
    run: (a) async {
      await a.pump(AiConsentWidget(onAgree: () {}, onUseDifferentAccount: () {}));
      await a.shot('AI consent: Agree & Continue and Use a Different Account');
    },
  ),
  AuditScenario(
    id: 'onboarding-found-omi',
    title: '"Where did you hear about Omi" survey',
    page: 'lib/pages/onboarding/found_omi/found_omi_widget.dart (FoundOmiWidget)',
    state: 'No answer chosen yet',
    run: (a) async {
      await a.pump(FoundOmiWidget(goNext: () {}));
      await a.shot('The survey with its Skip affordance');
    },
  ),
  AuditScenario(
    id: 'onboarding-name',
    title: 'Name step',
    page: 'lib/pages/onboarding/name/name_widget.dart (NameWidget)',
    state: 'Signed-in fixture account with no given name',
    run: (a) async {
      await a.pump(NameWidget(goNext: () {}));
      await a.shot('Onboarding name step');
    },
  ),
  AuditScenario(
    id: 'onboarding-language',
    title: 'Primary language step',
    page: 'lib/pages/onboarding/primary_language/primary_language_widget.dart (PrimaryLanguageWidget)',
    state: 'No primary language chosen yet',
    run: (a) async {
      await a.pump(PrimaryLanguageWidget(goNext: () {}));
      await a.shot('Onboarding primary-language step');
    },
  ),
  AuditScenario(
    id: 'onboarding-permissions',
    title: 'Permissions step, one row per permission',
    page: 'lib/pages/onboarding/permissions/permissions_widget.dart (PermissionsWidget)',
    state: 'A permissions source reporting location askable and notifications blocked',
    run: (a) async {
      await a.pump(PermissionsWidget(goNext: () {}, source: _FixedPermissionsSource()));
      await a.shot('Onboarding permissions step');
    },
  ),
  AuditScenario(
    id: 'onboarding-progress-dots',
    title: 'Onboarding progress dots',
    page: 'lib/pages/onboarding/wrapper.dart (OnboardingProgressDots)',
    state: 'Step 2 of 6',
    run: (a) async {
      await a.pump(const Center(child: OnboardingProgressDots(current: 1, total: 6)));
      await a.shot('Progress dots on step 2 of 6');
    },
  ),
  AuditScenario(
    id: 'onboarding-find-devices-none',
    title: 'Find devices: nothing found',
    page: 'lib/pages/onboarding/find_device/page.dart (FindDevicesPage)',
    state:
        'OnboardingProvider with no discovered devices and pairing instructions enabled; BLE scan and speaker-profile check are no-ops',
    run: (a) async {
      await a.pump(FindDevicesPage(goNext: () {}, includeSkip: true, isFromOnboarding: true), providers: [
        ChangeNotifierProvider<OnboardingProvider>.value(value: _NoDevicesOnboardingProvider()),
        ChangeNotifierProvider<HomeProvider>(create: (_) => _NoSpeakerCheckHomeProvider()),
      ]);
      await a.shot("The can't-find-your-device state");
    },
  ),
  AuditScenario(
    id: 'onboarding-priming-notifications',
    title: 'Notifications permission, its own screen',
    page: 'lib/pages/onboarding/permissions/permission_priming_step.dart (PermissionPrimingStep)',
    state: 'Notifications not asked yet',
    run: (a) async {
      await a.pump(PermissionPrimingStep(
        permission: OnboardingPermission.notifications,
        goNext: () {},
        source: _FixedPermissionsSource(all: OmiPermissionStatus.askable),
      ));
      expect(find.byKey(const Key('permission_priming_allow_notifications')), findsOneWidget);
      await a.shot('Notifications priming: mock notification, Allow notifications, Not now');
    },
  ),
  AuditScenario(
    id: 'onboarding-priming-location',
    title: 'Location permission, its own screen',
    page: 'lib/pages/onboarding/permissions/permission_priming_step.dart (PermissionPrimingStep)',
    state: 'Location not asked yet',
    run: (a) async {
      await a.pump(PermissionPrimingStep(
        permission: OnboardingPermission.location,
        goNext: () {},
        source: _FixedPermissionsSource(all: OmiPermissionStatus.askable),
      ));
      await a.shot('Location priming: place chip, Allow location, Not now');
    },
  ),
  AuditScenario(
    id: 'onboarding-priming-blocked',
    title: 'A permission turned off in Settings',
    page: 'lib/pages/onboarding/permissions/permission_priming_step.dart (PermissionPrimingStep)',
    state: 'Notifications blocked',
    run: (a) async {
      await a.pump(PermissionPrimingStep(
        permission: OnboardingPermission.notifications,
        goNext: () {},
        source: _FixedPermissionsSource(all: OmiPermissionStatus.blocked),
      ));
      await a.shot('Blocked: Open Settings instead of the system ask');
    },
  ),
  AuditScenario(
    id: 'onboarding-pairing-wake',
    title: 'Pairing: turn on your Omi',
    page: 'lib/pages/onboarding/variants/pocket/pocket_wake_step.dart (PocketWakeStep)',
    state: 'Before the scan starts',
    run: (a) async {
      await a.pump(PocketWakeStep(onNext: () {}, onSkip: () {}));
      await a.shot('Wake: press loop, Continue, Having trouble?, Not now');
    },
  ),
  AuditScenario(
    id: 'onboarding-pairing-accessory',
    title: "Pairing: Apple's accessory sheet",
    page: 'lib/pages/onboarding/variants/pocket/accessory_pairing_step.dart (AccessoryPairingStep)',
    state: "Apple's sheet is up (the picker stands in and never returns), then closed without a choice",
    run: (a) async {
      final pending = Completer<AccessoryPick>();
      await a.pump(AccessoryPairingStep(
        key: const ValueKey('picking'),
        onConnected: () {},
        onUseList: () {},
        onSkip: () {},
        pick: () => pending.future,
      ));
      await a.shot('Hold close: looking for your Omi while the sheet is up', step: 'picking');
      await a.pump(AccessoryPairingStep(
        key: const ValueKey('cancelled'),
        onConnected: () {},
        onUseList: () {},
        onSkip: () {},
        pick: () async => const AccessoryPick(AccessoryPickOutcome.cancelled),
      ));
      expect(find.byKey(const Key('pairing_accessory_try_again')), findsOneWidget);
      await a.shot('Sheet closed: Try again, Show nearby devices, Not now', step: 'closed');
    },
  ),
  AuditScenario(
    id: 'onboarding-first-memory',
    title: 'Omi is already listening (first conversation)',
    page: 'lib/pages/onboarding/first_memory/first_memory_step.dart (FirstMemoryStep)',
    state: 'An Omi streaming; nothing heard yet, then a few sentences heard and the voice sample 60% in',
    run: (a) async {
      final capture = _AuditCapture(device: true);
      await a.pump(FirstMemoryStep(
        key: const ValueKey('empty'),
        deviceConnected: true,
        onDone: ({required bool made}) {},
        capture: capture,
      ));
      await a.shot('Listening, nothing heard yet: Continue waits for words', step: 'empty');
      capture.say(
        'Hey Omi, so this week I am mostly fixing our onboarding flow, starting with pairing, and on the '
        'weekend I play a lot of Hearthstone Battlegrounds with friends.',
        voice: 0.6,
      );
      await a.settle();
      await a.shot('Live words, voice sample filling, Continue enabled', step: 'talking');
    },
  ),
  AuditScenario(
    id: 'onboarding-first-memory-phone',
    title: 'Omi is listening through the phone (no Omi paired)',
    page: 'lib/pages/onboarding/first_memory/first_memory_step.dart (FirstMemoryStep)',
    state: 'No Omi; phone microphone not allowed yet',
    run: (a) async {
      await a.pump(FirstMemoryStep(
        deviceConnected: false,
        onDone: ({required bool made}) {},
        capture: _AuditCapture(device: false, startResult: ActivationStart.needsMicrophone),
      ));
      await a.shot('Phone path: asks for the microphone first');
    },
  ),
];

/// A first-memory capture that "hears" what the scenario says, with no audio or network.
class _AuditCapture implements ActivationCapture, VoiceSampleProgress {
  _AuditCapture({required this.device, this.startResult = ActivationStart.listening});

  final bool device;
  final ActivationStart startResult;
  final ValueNotifier<String> _live = ValueNotifier('');
  final ValueNotifier<double> _voice = ValueNotifier(0);

  void say(String text, {required double voice}) {
    _live.value = text;
    _voice.value = voice;
  }

  @override
  bool get usesDevice => device && startResult == ActivationStart.listening;
  @override
  ValueListenable<String> get liveText => _live;
  @override
  ValueListenable<double> get level => ValueNotifier(0.4);
  @override
  ValueListenable<double> get voiceProgress => _voice;
  @override
  Future<ActivationStart> start() async => startResult;
  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async =>
      ActivationResult(transcript: _live.value);
  @override
  Future<void> cancel() async {}
}

class _FixedPermissionsSource implements OnboardingPermissionsSource {
  _FixedPermissionsSource({this.all});

  /// Every permission in this state; null keeps the list fixture (location askable, notifications
  /// blocked).
  final OmiPermissionStatus? all;

  @override
  List<OnboardingPermission> get permissions =>
      const [OnboardingPermission.location, OnboardingPermission.notifications];
  @override
  Future<OmiPermissionStatus> status(OnboardingPermission permission) async =>
      all ??
      (permission == OnboardingPermission.notifications ? OmiPermissionStatus.blocked : OmiPermissionStatus.askable);
  @override
  Future<void> request(OnboardingPermission permission) async {}
}

/// deviceList and enableInstructions are plain fields; only the BLE scan needs replacing.
class _NoDevicesOnboardingProvider extends OnboardingProvider {
  _NoDevicesOnboardingProvider() {
    deviceList = [];
    enableInstructions = true;
  }
  @override
  Future<void> scanDevices({required VoidCallback onShowDialog, VoidCallback? onShowLocationDialog}) async {}
}

/// The page asks HomeProvider for the speaker profile, which reports to analytics through an
/// uninitialised Env; the answer does not change this screen.
class _NoSpeakerCheckHomeProvider extends HomeProvider {
  @override
  Future setupHasSpeakerProfile() async {}
}
