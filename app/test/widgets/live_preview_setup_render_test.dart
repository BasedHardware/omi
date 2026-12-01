import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/episodes/live_preview_setup_row.dart';
import 'package:omi/services/live_preview/live_preview_setup.dart';
import 'package:omi/ui/ui.dart';

import '../support/surface_render.dart';

/// Review renders: `--dart-define=SURFACE_RENDER_THEME=light` draws the light palette.
const _renderLight = String.fromEnvironment('SURFACE_RENDER_THEME') == 'light';

const _channel = MethodChannel('com.omi/live_preview_setup');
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
      if (call.method == 'installAsset') return 'complete';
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
    expect(calls, contains('installAsset'));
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
