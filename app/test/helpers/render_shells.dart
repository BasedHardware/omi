// Shared realistic screen shells and PNG capture helpers for headless Flutter render tests.
// Pump Home, Onboarding, and sheets inside the real app chrome with sample data rather than bare
// Scaffolds.
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nested/nested.dart';
import 'package:provider/provider.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/ui/ui.dart';

import '../../integration_test/visual_audit/fakes.dart';
import '../../integration_test/visual_audit/home_shell.dart';
import '../../integration_test/visual_audit/image_precache.dart';

export 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart'
    show OnboardingBackdrop, OnboardingBackground, OnboardingStepShell;
export '../../integration_test/visual_audit/home_shell.dart'
    show HomeRenderShell, sampleHomeConversations, sampleRenderPendant, seededHomeConversationProvider;
export '../../integration_test/visual_audit/image_precache.dart' show precacheRenderImages;
export 'real_fonts.dart' show loadFonts;

/// Default output folder for render-test PNGs (`--dart-define=OMI_RENDER_OUTPUT=<dir>`).
/// Empty (the default in CI) runs every layout assertion without writing files.
const omiRenderOutput = String.fromEnvironment('OMI_RENDER_OUTPUT');

/// Default iPhone logical viewport used for headless PR evidence.
const defaultRenderViewport = Size(390, 844);

const _defaultRenderBoundaryKey = ValueKey('omi_render_boundary');

/// On a phone, text without an explicit family (such as AppBar titles) uses the system font.
/// Naming SF Pro / Roboto here prevents flutter_test from drawing placeholder glyphs.
ThemeData renderEvidenceTheme({
  Brightness brightness = Brightness.dark,
  TargetPlatform platform = TargetPlatform.iOS,
  bool fresh = false,
}) {
  final theme = buildOmiTheme(brightness: brightness, fresh: fresh);
  final systemFont = platform == TargetPlatform.iOS ? 'SF Pro Display' : 'Roboto';
  return theme.copyWith(
    platform: platform,
    textTheme: theme.textTheme.apply(fontFamily: systemFont),
    appBarTheme: theme.appBarTheme.copyWith(
      titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: systemFont),
    ),
    snackBarTheme: theme.snackBarTheme.copyWith(
      contentTextStyle: theme.snackBarTheme.contentTextStyle?.copyWith(fontFamily: systemFont),
    ),
  );
}

/// Advances fake frames without hanging on infinite animations (shimmers, spinners, waveforms).
Future<void> settleRenderFrames(
  WidgetTester tester, {
  int frames = 6,
  Duration step = const Duration(milliseconds: 80),
}) async {
  for (var i = 0; i < frames; i++) {
    await tester.pump(step);
  }
}

/// Asserts no uncaught Flutter errors and, when an output directory is set (via [outputDir] or
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>`), writes `<name>.png` at [pixelRatio]×. Pass [precache] false
/// for a page with a network image, which never loads in a test.
Future<void> captureRenderFrame(
  WidgetTester tester,
  String name, {
  String? outputDir,
  double pixelRatio = 3,
  Key boundaryKey = _defaultRenderBoundaryKey,
  bool precache = true,
}) async {
  expect(tester.takeException(), isNull, reason: '$name rendered with an exception');
  final dir = (outputDir != null && outputDir.isNotEmpty) ? outputDir : omiRenderOutput;
  if (dir.isEmpty) return;
  if (precache) await precacheRenderImages(tester);
  await tester.runAsync(() async {
    final boundary = tester.renderObject<RenderRepaintBoundary>(find.byKey(boundaryKey));
    final image = await boundary.toImage(pixelRatio: pixelRatio);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    image.dispose();
    await Directory(dir).create(recursive: true);
    await File('$dir/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
  });
}

/// Pumps [home] inside the production theme, localizations, [defaultAuditProviders], iPhone
/// viewport, and a [RepaintBoundary] ready for [captureRenderFrame]. Automatically resets viewport
/// and [OmiColors.active] on teardown. [fresh] is the light theme in the omi.me look.
Future<void> pumpRenderApp(
  WidgetTester tester,
  Widget home, {
  Brightness brightness = Brightness.dark,
  bool fresh = false,
  TargetPlatform platform = TargetPlatform.iOS,
  Size viewport = defaultRenderViewport,
  List<SingleChildWidget> providers = const [],
  bool includeDefaultProviders = true,
  Key boundaryKey = _defaultRenderBoundaryKey,
  int settleFrames = 6,
}) async {
  tester.view.physicalSize = viewport;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final previousVisibilityInterval = VisibilityDetectorController.instance.updateInterval;
  VisibilityDetectorController.instance.updateInterval = Duration.zero;
  addTearDown(() => VisibilityDetectorController.instance.updateInterval = previousVisibilityInterval);
  final previousPalette = OmiColors.active;
  OmiColors.active = OmiColors.forBrightness(brightness, fresh: fresh);
  addTearDown(() => OmiColors.active = previousPalette);

  final app = RepaintBoundary(
    key: boundaryKey,
    child: MaterialApp(
      debugShowCheckedModeBanner: false,
      navigatorKey: globalNavigatorKey,
      theme: renderEvidenceTheme(brightness: brightness, platform: platform, fresh: fresh),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: home,
    ),
  );

  final allProviders = [
    if (includeDefaultProviders) ...defaultAuditProviders(),
    ...providers,
  ];
  await tester.pumpWidget(
    allProviders.isEmpty ? app : MultiProvider(providers: allProviders, child: app),
  );
  await settleRenderFrames(tester, frames: settleFrames);
}

/// Pumps the full populated [HomeRenderShell] with realistic sample conversations, device pill,
/// real [HomePromptSlot], and floating Ask Omi bar.
Future<void> pumpHomeShell(
  WidgetTester tester, {
  Brightness brightness = Brightness.dark,
  TargetPlatform platform = TargetPlatform.iOS,
  Size viewport = defaultRenderViewport,
  List<ServerConversation>? conversations,
  DeviceProvider? device,
  CaptureProvider? capture,
  List<SingleChildWidget> providers = const [],
  bool showAgentCard = false,
  Set<AiTool>? agentCardTools,
  int settleFrames = 6,
}) async {
  final gate = AgentCardGate(hasAnyConnection: () async => !showAgentCard);
  if (agentCardTools != null) gate.saveAiTools(agentCardTools);
  AgentCardGate.resetInstance(gate);
  addTearDown(AgentCardGate.resetInstance);

  await pumpRenderApp(
    tester,
    const HomeRenderShell(requestInitialLoad: false),
    brightness: brightness,
    platform: platform,
    viewport: viewport,
    settleFrames: settleFrames,
    providers: [
      ChangeNotifierProvider<ConversationProvider>.value(
        value: seededHomeConversationProvider(items: conversations),
      ),
      ChangeNotifierProvider<DeviceProvider>.value(
        value: device ?? AuditDeviceProvider(connected: true, battery: 82, device: sampleRenderPendant),
      ),
      if (capture != null) ChangeNotifierProvider<CaptureProvider>.value(value: capture),
      ...providers,
    ],
  );
}

/// Pumps an onboarding step inside the real [OnboardingStepShell] (with its full-bleed background
/// artwork) so onboarding renders match what users see in the app.
Future<void> pumpOnboardingShell(
  WidgetTester tester,
  Widget step, {
  OnboardingBackdrop backdrop = OnboardingBackdrop.general,
  Brightness brightness = Brightness.dark,
  TargetPlatform platform = TargetPlatform.iOS,
  Size viewport = defaultRenderViewport,
  List<SingleChildWidget> providers = const [],
  int settleFrames = 6,
}) async {
  await pumpRenderApp(
    tester,
    OnboardingStepShell(backdrop: backdrop, child: step),
    brightness: brightness,
    platform: platform,
    viewport: viewport,
    providers: providers,
    settleFrames: settleFrames,
  );
  await precacheRenderImages(tester);
}

/// Opens a sheet or dialog over a realistic host screen (defaults to the populated
/// [HomeRenderShell]) instead of a blank page with a test button.
Future<void> pumpSheetOnShell(
  WidgetTester tester,
  void Function(BuildContext context) openSheet, {
  Widget? background,
  Brightness brightness = Brightness.dark,
  TargetPlatform platform = TargetPlatform.iOS,
  Size viewport = defaultRenderViewport,
  List<SingleChildWidget> providers = const [],
  int settleFrames = 6,
}) async {
  if (background == null) {
    await pumpHomeShell(
      tester,
      brightness: brightness,
      platform: platform,
      viewport: viewport,
      providers: providers,
      settleFrames: 3,
    );
  } else {
    await pumpRenderApp(
      tester,
      background,
      brightness: brightness,
      platform: platform,
      viewport: viewport,
      providers: providers,
      settleFrames: 3,
    );
  }
  final context = globalNavigatorKey.currentContext;
  if (context == null) throw StateError('pumpSheetOnShell requires a mounted navigator');
  openSheet(context);
  await settleRenderFrames(tester, frames: settleFrames);
}
