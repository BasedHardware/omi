// The pages drawn in the omi.me look (sign-in, consent and connect-first onboarding): what each must
// still do, and that all of them fit the narrowest phone at twice the text size.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/providers/usage_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/about_you/about_you_step.dart';
import 'package:omi/pages/onboarding/ai_consent_widget.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/auth.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart';
import 'package:omi/pages/onboarding/device_gate/device_waiting_room.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/power_cycle_step.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_intro_screen.dart';
import 'package:omi/pages/onboarding/name/name_widget.dart';
import 'package:omi/pages/onboarding/permissions/fresh_permissions_step.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/onboarding/primary_language/primary_language_widget.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider, AuditVoiceCapture;
import '../helpers/render_shells.dart';
import 'onboarding_polish_test.dart' show PairingHomeProvider, PairingProvider;

class _Auth extends AuthenticationProvider {
  _Auth() : super(initializeListeners: false);
  @override
  bool get isLocalDevProfile => false;
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  bool get isPaused => false;
  @override
  Future<void> suspendBatchModeForOnboarding() async {}
  @override
  Future<void> restoreBatchModeAfterOnboarding() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Permissions implements OnboardingPermissionsSource {
  _Permissions(this.now, {this.after});
  OmiPermissionStatus now;

  /// What the reader answers the system's question with.
  final OmiPermissionStatus? after;
  final asked = <OnboardingPermission>[];

  @override
  List<OnboardingPermission> get permissions => OnboardingPermission.values;
  @override
  Future<OmiPermissionStatus> status(OnboardingPermission permission) async =>
      asked.contains(permission) ? after ?? now : now;
  @override
  Future<void> request(OnboardingPermission permission) async => asked.add(permission);
}

Future<void> _pump(
  WidgetTester tester,
  Widget page, {
  Size size = const Size(390, 844),
  double textScale = 1,
  Locale locale = const Locale('en'),
}) async {
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  await pumpRenderApp(
    tester,
    Builder(
      builder: (context) => Localizations.override(
        context: context,
        locale: locale,
        delegates: AppLocalizations.localizationsDelegates,
        child: OmiFreshScope(
          child: OmiFreshChrome(
            progress: 0.5,
            onBack: () {},
            trailing: DeviceGateMenu(onUseDifferentAccount: () async {}),
            child: page,
          ),
        ),
      ),
    ),
    brightness: Brightness.light,
    fresh: true,
    viewport: size,
    includeDefaultProviders: false,
    providers: [
      ChangeNotifierProvider<AuthenticationProvider>(create: (_) => _Auth()),
      ChangeNotifierProvider<OnboardingProvider>(create: (_) => PairingProvider()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => AuditDeviceProvider()),
      ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
      ChangeNotifierProvider<MessageProvider>(create: (_) => MessageProvider()),
      ChangeNotifierProvider<HomeProvider>(create: (_) => PairingHomeProvider()),
    ],
  );
  await settleRenderFrames(tester);
}

Future<void> _tap(WidgetTester tester, String key) async {
  final button = find.byKey(Key(key));
  await tester.ensureVisible(button);
  await tester.tap(button);
  await settleRenderFrames(tester);
}

/// The tour on its lesson [step], after what [before] did to it.
Future<DeviceOnboardingProvider> _tour(WidgetTester tester) async {
  tester.widget<OnboardingIntroScreen>(find.byType(OnboardingIntroScreen)).onStart();
  await settleRenderFrames(tester);
  return Provider.of<DeviceOnboardingProvider>(tester.element(find.byType(AnimatedSwitcher).first), listen: false);
}

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('about you', () {
    final events = <RegisteredEvent>[];
    var next = 0;
    Future<void> open(WidgetTester tester) async {
      events.clear();
      next = 0;
      await _pump(tester, AboutYouStep(goNext: () => next++, emit: events.add));
    }

    testWidgets('Continue waits for an answer, then goes on once with it', (tester) async {
      await open(tester);
      await _tap(tester, 'about_you_continue');
      expect(next, 0);
      await _tap(tester, 'about_you_sales');
      await _tap(tester, 'about_you_meetings');
      await _tap(tester, 'about_you_tasks');
      await _tap(tester, 'about_you_tasks'); // changed their mind
      await _tap(tester, 'about_you_continue');
      await _tap(tester, 'about_you_continue');
      expect(next, 1);
      expect(events.single.properties,
          {'work': 'sales', 'meetings': true, 'memory': false, 'tasks': false, 'studying': false});
    });

    testWidgets('a reason alone is an answer', (tester) async {
      await open(tester);
      await _tap(tester, 'about_you_memory');
      await _tap(tester, 'about_you_continue');
      expect(next, 1);
      expect(events.single.properties['work'], 'unanswered');
    });

    testWidgets('Skip goes on and reports nothing', (tester) async {
      await open(tester);
      await _tap(tester, 'about_you_founder');
      await _tap(tester, 'about_you_skip');
      expect(next, 1);
      expect(events, isEmpty);
    });
  });

  testWidgets('the tour: switching the Omi on opens what its lights mean, which waits for Continue', (tester) async {
    var done = 0;
    final tour = DeviceOnboardingProvider()
      ..startOnboarding()
      ..goToStep(DeviceOnboardingProvider.powerCycleStep);
    addTearDown(tour.dispose);
    await _pump(
      tester,
      ChangeNotifierProvider.value(value: tour, child: PowerCycleStep(onComplete: () => done++)),
    );
    final lights = find.byKey(const Key('device_onboarding_lights'));
    tour.onDeviceDisconnected();
    await tester.pump(const Duration(seconds: 2));
    expect(lights, findsNothing);
    tour.onDeviceReconnected();
    await settleRenderFrames(tester);
    expect(lights, findsOneWidget);
    await tester.pump(const Duration(minutes: 5));
    expect(lights, findsOneWidget);
    expect(done, 0);
    await tester.tap(find.byType(OmiButton));
    expect(done, 1);
  });

  group('permissions', () {
    testWidgets('allowing both goes on; Continue asks for each once', (tester) async {
      var next = 0;
      final source = _Permissions(OmiPermissionStatus.askable, after: OmiPermissionStatus.granted);
      await _pump(tester, FreshPermissionsStep(goNext: () => next++, source: source));
      await _tap(tester, 'onboarding_permissions_continue');
      expect(source.asked, [OnboardingPermission.notifications, OnboardingPermission.location]);
      expect(next, 1);
    });

    testWidgets('a reader on a trial is told the reminder comes here, others are not', (tester) async {
      const line = "We'll remind you before your trial ends.";
      Widget page() => FreshPermissionsStep(goNext: () {}, source: _Permissions(OmiPermissionStatus.askable));
      await _pump(tester, page());
      expect(find.text(line), findsNothing);

      final usage = UsageProvider();
      addTearDown(usage.dispose);
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      usage.debugSetSubscription(UserSubscriptionResponse(
        trialEligible: false,
        subscription: Subscription(
          plan: PlanType.unlimited,
          status: SubscriptionStatus.active,
          trialStart: now,
          trialEnd: now + const Duration(days: 7).inSeconds,
          stripeSubscriptionId: 'sub_1',
        ),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 0,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        showSubscriptionUi: true,
      ));
      await _pump(tester, ChangeNotifierProvider<UsageProvider>.value(value: usage, child: page()));
      expect(find.text(line), findsOneWidget);
    });

    testWidgets('refused for good before: the way to Settings and the way on, and nothing is asked', (tester) async {
      var next = 0, settings = 0;
      final source = _Permissions(OmiPermissionStatus.blocked);
      await _pump(
        tester,
        FreshPermissionsStep(goNext: () => next++, source: source, openSettings: () async => ++settings > 0),
      );
      await _tap(tester, 'onboarding_permissions_settings');
      expect((settings, next), (1, 0));
      await _tap(tester, 'onboarding_permissions_without');
      expect(next, 1);
      expect(source.asked, isEmpty);

      // On in Settings: back in the app they go on by themselves.
      await _pump(tester, FreshPermissionsStep(key: UniqueKey(), goNext: () => next++, source: source));
      source.now = OmiPermissionStatus.granted;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await settleRenderFrames(tester);
      expect(next, 2);
    });
  });

  testWidgets('sign-in offers a way to an Omi to a reader without one', (tester) async {
    await _pump(tester, AuthComponent(onSignIn: () {}, debugShowAppleSignIn: true));
    final button = find.byKey(const Key('sign_in_get_omi'));
    expect(button.hitTestable(), findsOneWidget);
    expect(tester.widget<TextButton>(button).onPressed, isNotNull);
    expect(tester.getSize(button).height, greaterThanOrEqualTo(44));
  });

  testWidgets('consent: Agree goes on; Use a Different Account asks before it signs out', (tester) async {
    var agreed = 0, other = 0;
    await _pump(tester, AiConsentWidget(onAgree: () => agreed++, onUseDifferentAccount: () => other++));
    await _tap(tester, 'ai_consent_agree');
    expect((agreed, other), (1, 0));
    await _tap(tester, 'ai_consent_use_different_account');
    expect(other, 0);
    await tester.tap(find.text('Sign Out').last);
    await settleRenderFrames(tester);
    expect((agreed, other), (1, 1));
  });

  group('320 pt wide at twice the text size', () {
    const small = Size(320, 568);
    DeviceGate gate() => DeviceGate(exitLabel: 'Don’t have your Omi yet?', onExit: () {});
    Widget room({required bool ordered}) => DeviceWaitingRoom(
          ordered: ordered,
          onGetOmi: () async {},
          onOrderedChanged: (_) {},
          onTrackOrder: () {},
          onHaveOmi: () {},
          onUseMac: () {},
          onSkip: () {},
        );
    final pages = <String, Widget Function()>{
      'sign-in': () => AuthComponent(onSignIn: () {}, debugShowAppleSignIn: true),
      'consent': () => AiConsentWidget(onAgree: () {}, onUseDifferentAccount: () {}),
      'permissions': () => FreshPermissionsStep(goNext: () {}, source: _Permissions(OmiPermissionStatus.askable)),
      'permissions off': () => FreshPermissionsStep(goNext: () {}, source: _Permissions(OmiPermissionStatus.blocked)),
      'background': () => PermissionPrimingStep(
            permission: OnboardingPermission.background,
            goNext: () {},
            source: _Permissions(OmiPermissionStatus.askable),
          ),
      'language': () => PrimaryLanguageWidget(goNext: () {}),
      'turn on Omi': () => PocketWakeStep(onNext: () {}, gate: gate()),
      'hold Omi close': () =>
          AccessoryPairingStep(onConnected: () {}, gate: gate(), pick: () => Completer<AccessoryPick>().future),
      'no Omi found': () => AccessoryPairingStep(
            onConnected: () {},
            gate: gate(),
            pick: () async =>
                const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
          ),
      'connected': () => const OmiFreshConnected(title: 'Your Omi is ready'),
      'Android list': () => ConnectDevicePage(onConnected: () {}, gate: gate()),
      'waiting room': () => room(ordered: false),
      'Omi on its way': () => room(ordered: true),
      'first conversation': () => FirstMemoryStep(
            deviceConnected: true,
            onDone: ({required bool made}) {},
            capture: AuditVoiceCapture(device: true)..say('This week I am fixing our onboarding.', voice: 0.6),
          ),
      'name': () => NameWidget(goNext: () {}),
      'about you': () => AboutYouStep(goNext: () {}),
      'found Omi': () => FoundOmiWidget(goNext: () {}),
      'AI tools': () => AiToolsStep(goNext: () {}),
    };
    for (final language in ['en', 'de']) {
      for (final MapEntry(key: name, value: page) in pages.entries) {
        testWidgets('$name fits ($language)', (tester) async {
          await _pump(tester, page(), size: small, textScale: 2, locale: Locale(language));
          expect(tester.takeException(), isNull);
          await captureRenderFrame(tester, 'small-${name.replaceAll(' ', '-')}-$language');
        });
      }

      testWidgets('every page of the tour fits ($language)', (tester) async {
        await _pump(tester, const InteractiveDeviceOnboardingWrapper(fresh: true),
            size: small, textScale: 2, locale: Locale(language));
        expect(tester.takeException(), isNull, reason: 'intro');
        final tour = await _tour(tester);
        Future<void> shows(String page) async {
          await settleRenderFrames(tester);
          expect(tester.takeException(), isNull, reason: page);
          await captureRenderFrame(tester, 'small-tour-$page-$language');
        }

        await shows('ask');
        tour.onButtonEvent(1);
        await shows('listening');
        tour.onButtonEvent(1);
        await shows('processing');
        tour.onVoiceResponseReceived('A design review at 2 pm.', question: 'What is on my calendar today?');
        await shows('answer');
        tour.goToStep(DeviceOnboardingProvider.voiceReplyStep);
        await shows('voice-reply');
        tour.goToStep(DeviceOnboardingProvider.powerCycleStep);
        await shows('turn-off');
        tour.onDeviceDisconnected();
        await tester.pump(const Duration(seconds: 2));
        await shows('turn-on');
        tour.onDeviceReconnected();
        await shows('lights');
        tour.goToStep(DeviceOnboardingProvider.doublePressStep);
        await shows('double-tap');
        tour.onButtonEvent(2);
        await shows('double-tap-tried');
        tour.goToStep(DeviceOnboardingProvider.allSetStep);
        await shows('all-set');
      });
    }
  });
}
