import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_source.dart';
import 'package:omi/pages/onboarding/permissions/permission_priming_step.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/ui/components/omi_permission_row.dart';

import 'package:shared_preferences/shared_preferences.dart';

class _Source implements OnboardingPermissionsSource {
  _Source(this.state, {this.fails = false});

  OmiPermissionStatus state;
  final bool fails;
  final List<OnboardingPermission> requested = [];

  @override
  Future<OmiPermissionStatus> status(OnboardingPermission permission) async => state;
  @override
  Future<void> request(OnboardingPermission permission) async {
    requested.add(permission);
    if (fails) throw Exception('platform error');
    state = OmiPermissionStatus.granted;
  }
}

class _Capture implements ActivationCapture, VoiceSampleProgress {
  _Capture({this.startResult = ActivationStart.listening});

  final ActivationStart startResult;
  final ValueNotifier<String> live = ValueNotifier('');
  final ValueNotifier<double> voice = ValueNotifier(0);
  int finished = 0;
  int cancelled = 0;

  @override
  bool get usesDevice => true;
  @override
  ValueListenable<String> get liveText => live;
  @override
  ValueListenable<String> get heardText => live;
  @override
  ValueListenable<double> get level => ValueNotifier(0);
  @override
  ValueListenable<double> get voiceProgress => voice;
  @override
  Future<ActivationStart> start() async => startResult;
  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async {
    finished++;
    return ActivationResult(transcript: live.value);
  }

  @override
  Future<void> cancel() async => cancelled++;
}

Widget _app(Widget child) => MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: Scaffold(body: child),
    );

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('PermissionPrimingStep', () {
    testWidgets('an allowed permission passes straight through without showing', (tester) async {
      var next = 0;
      final source = _Source(OmiPermissionStatus.granted);
      await tester.pumpWidget(_app(PermissionPrimingStep(
        permission: OnboardingPermission.notifications,
        goNext: () => next++,
        source: source,
      )));
      await tester.pumpAndSettle();
      expect(next, 1);
      expect(source.requested, isEmpty);
      expect(find.byKey(const Key('permission_priming_allow_notifications')), findsNothing);
    });

    testWidgets('Allow asks the system once and moves on, even when the ask fails', (tester) async {
      var next = 0;
      final source = _Source(OmiPermissionStatus.askable, fails: true);
      await tester.pumpWidget(_app(PermissionPrimingStep(
        permission: OnboardingPermission.notifications,
        goNext: () => next++,
        source: source,
      )));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('permission_priming_allow_notifications')));
      // The button keeps its loading spinner until the flow swaps the screen, so no settle here.
      await tester.pump();
      await tester.pump();
      expect(source.requested, [OnboardingPermission.notifications]);
      expect(next, 1);
    });

    testWidgets("Location switched off opens the phone's Location settings and stays until it is on", (tester) async {
      const geolocator = MethodChannel('flutter.baseflow.com/geolocator');
      final calls = <String>[];
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(geolocator, (call) async {
        calls.add(call.method);
        return true;
      });
      addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(geolocator, null));
      var next = 0;
      final source = _Source(OmiPermissionStatus.serviceOff);
      await tester.pumpWidget(_app(PermissionPrimingStep(
        permission: OnboardingPermission.location,
        source: source,
        goNext: () => next++,
      )));
      await tester.pump();

      await tester.tap(find.byKey(const Key('permission_priming_allow_location')));
      await tester.pump();
      expect(calls, ['openLocationSettings']);
      expect(source.requested, isEmpty);
      expect(next, 0);

      source.state = OmiPermissionStatus.granted;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect(next, 1);
    });

    testWidgets('Not now moves on without asking', (tester) async {
      var next = 0;
      final source = _Source(OmiPermissionStatus.askable);
      await tester.pumpWidget(_app(PermissionPrimingStep(
        permission: OnboardingPermission.notifications,
        goNext: () => next++,
        source: source,
      )));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('permission_priming_not_now_notifications')));
      await tester.pumpAndSettle();
      expect(source.requested, isEmpty);
      expect(next, 1);
    });

    for (final locale in ['en', 'de', 'ja', 'ar', 'th']) {
      testWidgets('largest text on a narrow phone in $locale: both buttons at full size, each reachable and tappable',
          (tester) async {
        tester.view.physicalSize = const Size(640, 1136);
        tester.view.devicePixelRatio = 2;
        tester.platformDispatcher.textScaleFactorTestValue = 3.1;
        addTearDown(tester.view.reset);
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        for (final next in ['allow', 'not_now']) {
          var left = 0;
          final source = _Source(OmiPermissionStatus.askable);
          await tester.pumpWidget(MaterialApp(
            locale: Locale(locale),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(
              body: PermissionPrimingStep(
                key: UniqueKey(),
                permission: OnboardingPermission.notifications,
                goNext: () => left++,
                source: source,
              ),
            ),
          ));
          await tester.pumpAndSettle();
          expect(tester.takeException(), isNull);

          for (final action in ['allow', 'not_now']) {
            final button = find.byKey(Key('permission_priming_${action}_notifications'));
            await tester.scrollUntilVisible(button, 200, scrollable: find.byType(Scrollable).first);
            await tester.pumpAndSettle();
            final label = find.descendant(of: button, matching: find.byType(Text));
            expect(MediaQuery.textScalerOf(tester.element(label)).scale(10) / 10, closeTo(3.1, 0.001),
                reason: '$action label is not at the reader\'s size');
            expect(tester.getRect(button).height, greaterThanOrEqualTo(tester.getRect(label).height));
          }

          final button = find.byKey(Key('permission_priming_${next}_notifications'));
          await tester.scrollUntilVisible(button, 200, scrollable: find.byType(Scrollable).first);
          await tester.pumpAndSettle();
          await tester.tap(button);
          await tester.pump();
          await tester.pump();
          expect(left, 1);
          expect(source.requested, next == 'allow' ? [OnboardingPermission.notifications] : isEmpty);
        }
      });
    }
  });

  group('FirstMemoryStep', () {
    Future<_Capture> pump(WidgetTester tester, void Function({required bool made}) onDone,
        {ActivationStart start = ActivationStart.listening}) async {
      final capture = _Capture(startResult: start);
      await tester.pumpWidget(_app(FirstMemoryStep(deviceConnected: true, onDone: onDone, capture: capture)));
      await tester.pump();
      return capture;
    }

    testWidgets('Continue waits for the voice bar, then hands the talk over as a conversation', (tester) async {
      bool? result;
      final capture = await pump(tester, ({required bool made}) => result = made);
      final continueButton = find.byKey(const Key('first_memory_continue'));
      await tester.tap(continueButton);
      await tester.pump();
      expect(result, isNull, reason: 'nothing heard yet');

      capture.live.value = 'one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen';
      capture.voice.value = 1;
      await tester.pump();
      await tester.tap(continueButton);
      await tester.pump();
      expect(result, isTrue);
      expect(capture.finished, 1);
      expect(capture.cancelled, 0);
    });

    testWidgets('Skip cancels the recording and reports no conversation', (tester) async {
      bool? result;
      final capture = await pump(tester, ({required bool made}) => result = made);
      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await tester.pump();
      expect(result, isFalse);
      expect(capture.cancelled, 1);
      expect(capture.finished, 0);
    });

    testWidgets('no microphone yet: asks for it instead of Continue', (tester) async {
      await pump(tester, ({required bool made}) {}, start: ActivationStart.needsMicrophone);
      expect(find.byKey(const Key('first_memory_allow_microphone')), findsOneWidget);
      expect(find.byKey(const Key('first_memory_continue')), findsNothing);
    });
  });
}
