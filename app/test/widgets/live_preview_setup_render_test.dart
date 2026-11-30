import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/episodes/live_preview_setup_row.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/pages/onboarding/permissions/permissions_widget.dart' as base;
import 'package:omi/pages/onboarding/variants/yinka/permissions_widget.dart' as variant;
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/live_preview/live_preview_setup.dart';
import 'package:omi/ui/ui.dart';

import '../support/surface_render.dart';

/// Review renders: `--dart-define=SURFACE_RENDER_THEME=light` draws the light palette.
const _renderLight = String.fromEnvironment('SURFACE_RENDER_THEME') == 'light';

const _channel = MethodChannel('com.omi/live_preview_setup');
const _speech = ValueKey('onboarding_permission_speech');
const _continue = Key('onboarding_permissions_continue');
const _settings = Key('live_preview_turn_on_live_text');

class _IOSSetup extends LivePreviewSetup {
  _IOSSetup({this.available = true, this.killed = false});

  final bool available;
  final bool killed;

  @override
  bool get supported => available;

  @override
  Future<bool> enabled() async => supported && !killed;
}

class _OnboardingProvider extends Fake implements OnboardingProvider {}

class _Permissions implements OnboardingPermissionsSource {
  final requested = <OnboardingPermission>[];

  @override
  final permissions = [OnboardingPermission.speech, OnboardingPermission.location, OnboardingPermission.notifications];

  @override
  Future<OmiPermissionStatus> status(OnboardingPermission permission) async =>
      permission == OnboardingPermission.speech && !requested.contains(permission)
          ? OmiPermissionStatus.askable
          : OmiPermissionStatus.granted;

  @override
  Future<void> request(OnboardingPermission permission) async => requested.add(permission);
}

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = binding.defaultBinaryMessenger;
  setUpAll(loadSurfaceRenderFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });
  tearDown(() => messenger.setMockMethodCallHandler(_channel, null));

  Future<void> show(WidgetTester tester, Widget body) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(393, 852);
    addTearDown(tester.view.reset);
    OmiColors.active = _renderLight ? OmiPalette.light : OmiPalette.dark;
    addTearDown(() => OmiColors.active = OmiPalette.light);
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    try {
      await tester.pumpWidget(RepaintBoundary(
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: buildOmiTheme(brightness: _renderLight ? Brightness.light : Brightness.dark),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(body: body),
        ),
      ));
      await tester.pump();
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  }

  test('only first-run iOS onboarding lists Speech Recognition', () {
    final provider = _OnboardingProvider();
    List<OnboardingPermission> permissions(bool firstRun, bool supported) =>
        PlatformOnboardingPermissionsSource(provider, firstRun: firstRun, speechSetup: _IOSSetup(available: supported))
            .permissions;

    expect(permissions(true, true), contains(OnboardingPermission.speech));
    expect(permissions(false, true), isNot(contains(OnboardingPermission.speech)));
    expect(permissions(true, false), isNot(contains(OnboardingPermission.speech)));
  });

  testWidgets('standard onboarding shows Speech Recognition and Continue skips it', (tester) async {
    final permissions = _Permissions();
    var next = 0;
    await show(tester, base.PermissionsWidget(source: permissions, goNext: () => next++));
    expect(find.byKey(_speech), findsOneWidget);
    expect(find.text('See your words live as you speak. Optional.'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await writeSurfaceRender(tester, '001-mobile-ios-onboarding-speech');
    await tester.tap(find.byKey(_continue));
    await tester.pump();
    expect(next, 1);
    expect(permissions.requested, isEmpty);
  });

  testWidgets('variant onboarding can advance with Speech Recognition unanswered', (tester) async {
    final permissions = _Permissions();
    var next = 0;
    await show(tester, variant.PermissionsWidget(source: permissions, goNext: () => next++));
    expect(find.byKey(_speech), findsOneWidget);
    await tester.tap(find.byKey(_continue));
    await tester.pump();
    expect(next, 1);
    expect(permissions.requested, isEmpty);
  });

  testWidgets('onboarding Allow asks explicitly and shows Allowed on grant', (tester) async {
    final permissions = _Permissions();
    await show(tester, base.PermissionsWidget(source: permissions, goNext: () {}));
    await tester.tap(find.descendant(of: find.byKey(_speech), matching: find.text('Allow')));
    await tester.pumpAndSettle();
    expect(permissions.requested, [OnboardingPermission.speech]);
    expect(find.descendant(of: find.byKey(_speech), matching: find.text('Allowed')), findsOneWidget);
  });

  testWidgets('a dismissed live-page prompt is attempted only once across visits', (tester) async {
    var requests = 0;
    messenger.setMockMethodCallHandler(_channel, (call) async {
      if (call.method == 'requestPermission') requests++;
      return 'notDetermined';
    });
    await show(tester, LivePreviewSetupRow(setup: _IOSSetup(), active: true));
    await tester.pumpAndSettle();
    expect(requests, 1);
    expect(find.byKey(_settings), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());

    await show(tester, LivePreviewSetupRow(setup: _IOSSetup(), active: true));
    await tester.pumpAndSettle();
    expect(requests, 1);
  });

  testWidgets('blocked permission shows one Settings action and never asks again', (tester) async {
    var permissions = 'blocked';
    var opened = 0;
    final calls = <String>[];
    messenger.setMockMethodCallHandler(_channel, (call) async {
      calls.add(call.method);
      if (call.method == 'openSettings') {
        opened++;
        return true;
      }
      return permissions;
    });
    await show(
      tester,
      SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.all(OmiSpacing.md),
              child: Text('Listening', style: OmiType.title1),
            ),
            LivePreviewSetupRow(setup: _IOSSetup(), active: true),
          ],
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(_settings), findsOneWidget);
    expect(tester.takeException(), isNull);
    await writeSurfaceRender(tester, '002-mobile-ios-live-text-settings');
    await tester.tap(
        find.descendant(of: find.byKey(_settings), matching: find.byKey(const Key('omi_permission_open_settings'))));
    await tester.pump();
    expect(opened, 1);
    expect(calls, isNot(contains('requestPermission')));
    permissions = 'authorized';
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpAndSettle();
    expect(find.byKey(_settings), findsNothing);
  });

  testWidgets('ineligible and killed live previews never touch the speech bridge', (tester) async {
    final calls = <String>[];
    messenger.setMockMethodCallHandler(_channel, (call) async => calls.add(call.method));
    await show(tester, LivePreviewSetupRow(setup: _IOSSetup(), active: false));
    await tester.pumpAndSettle();
    await show(tester, LivePreviewSetupRow(setup: _IOSSetup(killed: true), active: true));
    await tester.pumpAndSettle();
    expect(calls, isEmpty);
    expect(find.byKey(_settings), findsNothing);
  });

  test('grant queues the configured locale and a deferred install retries on launch', () async {
    final installs = <String>[];
    var result = 'deferred';
    SharedPreferences.setMockInitialValues({'hasSetPrimaryLanguage': true, 'userPrimaryLanguage': 'fr'});
    await SharedPreferencesUtil.init();
    messenger.setMockMethodCallHandler(_channel, (call) async {
      if (call.method == 'requestPermission') return 'authorized';
      expect(call.method, 'installAsset');
      installs.add(call.arguments['language'] as String);
      return result;
    });
    final setup = _IOSSetup();
    await setup.resumePendingAsset();
    expect(installs, isEmpty);
    expect(await setup.request(), LivePreviewPermission.authorized);
    await setup.prepareAsset(); // Joins the installation already scheduled by the grant.
    expect(installs, ['fr']);

    result = 'complete';
    await _IOSSetup(killed: true).resumePendingAsset();
    expect(installs, ['fr']);
    await _IOSSetup().resumePendingAsset();
    expect(installs, ['fr', 'fr']);
    await _IOSSetup().resumePendingAsset();
    expect(installs, ['fr', 'fr']);
  });
}
