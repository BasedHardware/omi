import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/steps/transcription_demo_step.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/ui/ui.dart';

import '../support/surface_render.dart';

/// Review renders: `--dart-define=SURFACE_RENDER_THEME=light` draws the light palette.
const _renderLight = String.fromEnvironment('SURFACE_RENDER_THEME') == 'light';

const _skip = Key('device_onboarding_transcription_skip');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadSurfaceRenderFonts);

  Future<DeviceOnboardingProvider> show(WidgetTester tester, {required VoidCallback onSkip}) async {
    final tutorial = DeviceOnboardingProvider()..startOnboarding();
    addTearDown(tutorial.dispose);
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
          home: Scaffold(
            body: SafeArea(
              child: ChangeNotifierProvider.value(
                value: tutorial,
                child: TranscriptionDemoStep(onComplete: () {}, onSkip: onSkip),
              ),
            ),
          ),
        ),
      ));
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
    return tutorial;
  }

  testWidgets('the speech demo offers a working Skip only after 15 seconds without words', (tester) async {
    var skips = 0;
    await show(tester, onSkip: () => skips++);
    await tester.pump(const Duration(seconds: 14));
    expect(find.byKey(_skip), findsNothing);
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Skip for Now'), findsOneWidget);
    expect(find.text('Turn it on and hold it near your phone.'), findsOneWidget);
    expect(tester.takeException(), isNull);
    if (surfaceRenderOutput.isNotEmpty) {
      // Image.asset decoding runs in real time outside the widget test's clock.
      for (var attempt = 0; attempt < 5; attempt++) {
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 200)));
        await tester.pump();
      }
    }
    await writeSurfaceRender(tester, '005-mobile-ios-pendant-demo-timeout');
    await tester.tap(find.byKey(_skip));
    expect(skips, 1);
  });

  testWidgets('words arriving before the deadline keep the skip hint hidden', (tester) async {
    final tutorial = await show(tester, onSkip: () {});
    await tester.pump(const Duration(seconds: 5));
    tutorial.onTranscriptSegments([
      TranscriptSegment.fromJson({'id': 'demo', 'text': 'Hello Omi', 'start': 0, 'end': 1, 'is_user': true}),
    ]);
    await tester.pump(const Duration(seconds: 10));
    expect(find.text('Hello Omi'), findsOneWidget);
    expect(find.byKey(_skip), findsNothing);
  });

  testWidgets('leaving the step cancels its timeout', (tester) async {
    await show(tester, onSkip: () {});
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 10));
    expect(tester.takeException(), isNull);
  });
}
