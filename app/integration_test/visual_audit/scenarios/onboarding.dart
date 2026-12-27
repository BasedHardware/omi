// First-run onboarding steps: AI consent, survey, name, language, permissions, progress dots,
// the device search, pairing (wake, Apple's accessory sheet), the waiting room and the first conversation.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/onboarding/about_you/about_you_step.dart';
import 'package:omi/pages/onboarding/ai_consent_widget.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate.dart';
import 'package:omi/pages/onboarding/device_gate/device_waiting_room.dart';
import 'package:omi/pages/onboarding/find_device/page.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/permissions/fresh_permissions_step.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/ui/ui.dart';

import '../fakes.dart';
import '../harness.dart';

final onboardingScenarios = <AuditScenario>[
  AuditScenario(
    id: 'onboarding-ai-consent',
    title: 'AI consent step',
    page: 'lib/pages/onboarding/ai_consent_widget.dart (AiConsentWidget)',
    state: 'Signed-in fixture account that has not yet agreed',
    run: (a) async {
      await a.pump(
        AiConsentWidget(onAgree: () {}, onUseDifferentAccount: () {}),
        scaffold: false,
      );
      await a.shot('AI consent: Agree & Continue and Use a Different Account');
    },
  ),
  AuditScenario(
    id: 'onboarding-found-omi',
    title: '"Where did you hear about Omi" survey',
    page: 'lib/pages/onboarding/found_omi/found_omi_widget.dart (FoundOmiWidget)',
    state: 'No answer chosen yet',
    run: (a) async {
      await a.pump(
        OnboardingStepShell(child: FoundOmiWidget(goNext: () {})),
        scaffold: false,
      );
      await a.shot('The survey with its Skip affordance');
    },
  ),
  AuditScenario(
    id: 'onboarding-ai-tools',
    title: 'Agent notification examples step',
    page: 'lib/pages/onboarding/ai_tools/ai_tools_step.dart (AiToolsStep)',
    state: 'First-run Pocket onboarding step over the real onboarding backdrop',
    run: (a) async {
      await a.pump(
        OnboardingStepShell(child: AiToolsStep(goNext: () {})),
        scaffold: false,
      );
      await a.shot('Onboarding AI tools step over the real onboarding backdrop');
    },
  ),
  AuditScenario(
    id: 'onboarding-name',
    title: 'Name step',
    page: 'lib/pages/onboarding/name/name_widget.dart (NameWidget)',
    state: 'Signed-in fixture account with no given name',
    run: (a) async {
      await a.pump(
        OnboardingStepShell(child: NameWidget(goNext: () {})),
        scaffold: false,
      );
      await a.shot('Onboarding name step');
    },
  ),
  AuditScenario(
    id: 'onboarding-language',
    title: 'Primary language step',
    page: 'lib/pages/onboarding/primary_language/primary_language_widget.dart (PrimaryLanguageWidget)',
    state: 'No primary language chosen yet',
    run: (a) async {
      await a.pump(
        OnboardingStepShell(
          backdrop: OnboardingBackdrop.language,
          child: PrimaryLanguageWidget(goNext: () {}),
        ),
        scaffold: false,
      );
      await a.shot('Onboarding primary-language step');
    },
  ),
  AuditScenario(
    id: 'onboarding-find-devices-none',
    title: 'Find devices: nothing found',
    page: 'lib/pages/onboarding/find_device/page.dart (FindDevicesPage)',
    state:
        'OnboardingProvider with Nearby devices allowed, no discovered devices and pairing instructions enabled; BLE scan and speaker-profile check are no-ops',
    run: (a) async {
      await a.pump(
        // In the app it is an item of the connect page's list.
        Center(
          child: SingleChildScrollView(
            child: FindDevicesPage(goNext: () {}, isFromOnboarding: true),
          ),
        ),
        scaffold: true,
        providers: [
          ChangeNotifierProvider<OnboardingProvider>.value(value: _NoDevicesOnboardingProvider()),
          ChangeNotifierProvider<HomeProvider>(create: (_) => _NoSpeakerCheckHomeProvider()),
        ],
      );
      _expectPairingBackground(FindDevicesPage);
      await a.shot("The can't-find-your-device state");
    },
  ),
  AuditScenario(
    id: 'onboarding-priming-notifications',
    title: 'Notifications permission, its own screen',
    page: 'lib/pages/onboarding/permissions/permission_priming_step.dart (PermissionPrimingStep)',
    state: 'Notifications not asked yet',
    run: (a) async {
      await a.pump(
        OnboardingStepShell(
          backdrop: OnboardingBackdrop.permissions,
          child: PermissionPrimingStep(
            permission: OnboardingPermission.notifications,
            goNext: () {},
            source: _FixedPermissionsSource(all: OmiPermissionStatus.askable),
          ),
        ),
        scaffold: false,
      );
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
      await a.pump(
        OnboardingStepShell(
          backdrop: OnboardingBackdrop.permissions,
          child: PermissionPrimingStep(
            permission: OnboardingPermission.location,
            goNext: () {},
            source: _FixedPermissionsSource(all: OmiPermissionStatus.askable),
          ),
        ),
        scaffold: false,
      );
      await a.shot('Location priming: place chip, Allow location, Not now');
    },
  ),
  AuditScenario(
    id: 'onboarding-priming-blocked',
    title: 'A permission turned off in Settings',
    page: 'lib/pages/onboarding/permissions/permission_priming_step.dart (PermissionPrimingStep)',
    state: 'Notifications blocked',
    run: (a) async {
      await a.pump(
        OnboardingStepShell(
          backdrop: OnboardingBackdrop.permissions,
          child: PermissionPrimingStep(
            permission: OnboardingPermission.notifications,
            goNext: () {},
            source: _FixedPermissionsSource(all: OmiPermissionStatus.blocked),
          ),
        ),
        scaffold: false,
      );
      await a.shot('Blocked: Open Settings instead of the system ask');
    },
  ),
  AuditScenario(
    id: 'onboarding-pairing-wake',
    title: 'Pairing: turn on your Omi',
    page: 'lib/pages/onboarding/variants/pocket/pocket_wake_step.dart (PocketWakeStep)',
    state: 'Before the scan starts',
    run: (a) async {
      await a.pump(
        PocketWakeStep(onNext: () {}, onSkip: () {}),
        scaffold: true,
      );
      _expectPairingBackground(PocketWakeStep);
      await a.shot("Wake: press loop, Continue, Having trouble?, Not now");
    },
  ),
  AuditScenario(
    id: 'onboarding-pairing-accessory',
    title: "Pairing: Apple's accessory sheet",
    page: 'lib/pages/onboarding/variants/pocket/accessory_pairing_step.dart (AccessoryPairingStep)',
    state: "Apple's sheet is up (the picker stands in and never returns), then closed without a choice",
    run: (a) async {
      final pending = Completer<AccessoryPick>();
      await a.pump(
        AccessoryPairingStep(
          key: const ValueKey('picking'),
          onConnected: () {},
          onSkip: () {},
          pick: () => pending.future,
          connect: (_) async => false,
        ),
        scaffold: true,
      );
      _expectPairingBackground(AccessoryPairingStep);
      await a.shot('Hold close: looking for your Omi while the sheet is up', step: 'picking');
      await a.pump(
        AccessoryPairingStep(
          key: const ValueKey('cancelled'),
          onConnected: () {},
          onSkip: () {},
          pick: () async => const AccessoryPick(AccessoryPickOutcome.cancelled),
          connect: (_) async => false,
        ),
        scaffold: true,
      );
      _expectPairingBackground(AccessoryPairingStep);
      expect(find.byKey(const Key('pairing_accessory_try_again')), findsOneWidget);
      await a.shot("Sheet closed: Try again, Having trouble?, Not now", step: 'closed');
    },
  ),
  AuditScenario(
    id: 'onboarding-connect-first',
    title: 'Connect-first onboarding: permissions, turn on Omi, no Omi found, about you',
    page: 'lib/pages/onboarding/device_gate/device_gate_flow.dart (DeviceGateFlow)',
    state: 'A new account; Apple\'s sheet closed with nothing on it',
    run: (a) async {
      await a.pump(
        _connectFirst(FreshPermissionsStep(
          goNext: () {},
          source: _FixedPermissionsSource(all: OmiPermissionStatus.askable),
        )),
        scaffold: false,
      );
      await a.shot('Notifications and location on one page', step: 'permissions');
      await a.pump(_connectFirst(PocketWakeStep(onNext: () {}, gate: _gate)), scaffold: false);
      await a.shot("Turn on Omi: Continue, Don't have your Omi yet?, Help in the corner", step: 'wake');
      await a.pump(
        _connectFirst(AccessoryPairingStep(
          onConnected: () {},
          gate: _gate,
          pick: () async =>
              const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
          connect: (_) async => false,
        )),
        scaffold: false,
      );
      expect(find.byKey(const Key('pairing_accessory_try_again')), findsOneWidget);
      await a.shot('No Omi found: what to check and Try again', step: 'none-found');
      await a.pump(_connectFirst(AboutYouStep(goNext: () {})), scaffold: false);
      await a.shot('What they do and what they want Omi for; Skip', step: 'about');
    },
  ),
  AuditScenario(
    id: 'onboarding-waiting-room',
    title: 'No Omi yet: the waiting room',
    page: 'lib/pages/onboarding/device_gate/device_waiting_room.dart (DeviceWaitingRoom)',
    state: 'A new account without an Omi, then the same reader after ordering one',
    run: (a) async {
      Widget room({required bool ordered}) => _connectFirst(DeviceWaitingRoom(
            key: ValueKey(ordered),
            ordered: ordered,
            onGetOmi: () async {},
            onOrderedChanged: (_) {},
            onTrackOrder: () {},
            onHaveOmi: () {},
            onUseMac: () {},
          ));
      await a.pump(room(ordered: false), scaffold: false);
      await a.shot("Get Omi Device, I've Ordered Mine, I Have an Omi; no way past", step: 'offer');
      await a.pump(room(ordered: true), scaffold: false);
      await a.shot('Ordered: track the parcel, connect when it arrives', step: 'ordered');
    },
  ),
  AuditScenario(
    id: 'onboarding-first-memory',
    title: 'Omi is already listening (first conversation)',
    page: 'lib/pages/onboarding/first_memory/first_memory_step.dart (FirstMemoryStep)',
    state: 'An Omi streaming; nothing heard yet, then a few sentences heard and the voice sample 60% in',
    run: (a) async {
      final capture = AuditVoiceCapture(device: true);
      await a.pump(
        OnboardingStepShell(
          child: FirstMemoryStep(
            key: const ValueKey('empty'),
            deviceConnected: true,
            onDone: ({required bool made}) {},
            capture: capture,
          ),
        ),
        scaffold: false,
      );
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
    title: 'Offer a first recording by phone (no Omi paired)',
    page: 'lib/pages/onboarding/first_memory/first_memory_step.dart (FirstMemoryStep)',
    state: 'No Omi. Recording requires a tap even with permission.',
    run: (a) async {
      await a.pump(
        OnboardingStepShell(
          child: FirstMemoryStep(
            deviceConnected: false,
            listensThroughPhone: true,
            onDone: ({required bool made}) {},
            capture: AuditVoiceCapture(device: false, startResult: ActivationStart.needsMicrophone),
          ),
        ),
        scaffold: false,
      );
      await a.settle();
      await a.shot('Phone idle before Start Recording');
    },
  ),
];

final _gate = DeviceGate(exitLabel: AppLocalizationsEn().onboardingNoOmiYet, onExit: () {});

/// What connect-first onboarding puts around each of its pages.
Widget _connectFirst(Widget page) => OmiFreshScope(
      child: OmiFreshChrome(
        progress: 0.48,
        onBack: () {},
        trailing: DeviceGateMenu(onUseDifferentAccount: () async {}),
        child: page,
      ),
    );

void _expectPairingBackground(Type pageType) {
  final page = find.byType(pageType).evaluate().single;
  expect(page.findAncestorWidgetOfExactType<OnboardingStepShell>(), isNull);
  final scaffold = page.findAncestorWidgetOfExactType<Scaffold>();
  expect(scaffold, isNotNull);
  expect(scaffold!.backgroundColor ?? Theme.of(page).scaffoldBackgroundColor, OmiColors.surface0);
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
    hasBluetoothPermission = true;
    deviceList = [];
    enableInstructions = true;
  }
  @override
  Future<void> scanDevices({required VoidCallback onShowDialog}) async {}
}

/// The page asks HomeProvider for the speaker profile, which reports to analytics through an
/// uninitialised Env; the answer does not change this screen.
class _NoSpeakerCheckHomeProvider extends HomeProvider {
  @override
  Future setupHasSpeakerProfile() async {}
}
