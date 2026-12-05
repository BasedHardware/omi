// Shared realistic screen shells and PNG capture helpers for headless Flutter render tests and
// visual audits. Pump Home, Onboarding, and sheets inside the real app chrome with sample data
// rather than bare Scaffolds.
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:nested/nested.dart';
import 'package:provider/provider.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/activity/activity_bell_button.dart';
import 'package:omi/pages/activity/activity_seen.dart';
import 'package:omi/pages/home/home_content.dart';
import 'package:omi/pages/home/widgets/battery_info_widget.dart';
import 'package:omi/pages/home/widgets/home_tab_switcher.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/pages/settings/connect_agent/settings_gear_hint.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/header_circle_button.dart';
import 'package:omi/widgets/home_bottom_bar.dart';

import '../../integration_test/visual_audit/fakes.dart';

export 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart'
    show OnboardingBackdrop, OnboardingBackground, OnboardingStepShell;
export 'real_fonts.dart' show loadFonts;

/// Default output folder for render-test PNGs (`--dart-define=OMI_RENDER_OUTPUT=<dir>`).
/// Empty (the default in CI) runs every layout assertion without writing files.
const omiRenderOutput = String.fromEnvironment('OMI_RENDER_OUTPUT');

/// Default iPhone logical viewport used for headless PR evidence.
const defaultRenderViewport = Size(390, 844);

const _defaultRenderBoundaryKey = ValueKey('omi_render_boundary');

/// Sample Omi pendant for realistic Home header captures.
final sampleRenderPendant = BtDevice(id: 'render-d1', name: 'Omi Device', type: DeviceType.omi, rssi: -40);

/// On a phone, text without an explicit family (such as AppBar titles) uses the system font.
/// Naming SF Pro / Roboto here prevents flutter_test from drawing placeholder glyphs.
ThemeData renderEvidenceTheme({
  Brightness brightness = Brightness.dark,
  TargetPlatform platform = TargetPlatform.iOS,
}) {
  final theme = buildOmiTheme(brightness: brightness);
  final systemFont = platform == TargetPlatform.iOS ? 'SF Pro Display' : 'Roboto';
  return theme.copyWith(
    platform: platform,
    textTheme: theme.textTheme.apply(fontFamily: systemFont),
    appBarTheme: theme.appBarTheme.copyWith(
      titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: systemFont),
    ),
  );
}

/// Decodes every [Image] widget and [BoxDecoration.image] (such as onboarding backgrounds)
/// currently mounted in the tree so [captureRenderFrame] never writes blank image slots.
Future<void> precacheRenderImages(WidgetTester tester) async {
  await tester.runAsync(() async {
    for (final element in find.byType(Image).evaluate()) {
      try {
        await precacheImage((element.widget as Image).image, element);
      } catch (_) {}
    }
    for (final element in find.byType(DecoratedBox).evaluate()) {
      final decoration = (element.widget as DecoratedBox).decoration;
      if (decoration is BoxDecoration && decoration.image != null) {
        try {
          await precacheImage(decoration.image!.image, element);
        } catch (_) {}
      }
    }
  });
  await tester.pump();
}

/// Advances fake frames without hanging on infinite animations (shimmers, spinners, waveforms).
Future<void> settleRenderFrames(WidgetTester tester,
    {int frames = 6, Duration step = const Duration(milliseconds: 80)}) async {
  for (var i = 0; i < frames; i++) {
    await tester.pump(step);
  }
}

/// Asserts no uncaught Flutter errors and, when an output directory is set (via [outputDir] or
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>`), writes `<name>.png` at [pixelRatio]×.
Future<void> captureRenderFrame(
  WidgetTester tester,
  String name, {
  String? outputDir,
  double pixelRatio = 3,
  Key boundaryKey = _defaultRenderBoundaryKey,
}) async {
  expect(tester.takeException(), isNull, reason: '$name rendered with an exception');
  final dir = (outputDir != null && outputDir.isNotEmpty) ? outputDir : omiRenderOutput;
  if (dir.isEmpty) return;
  await precacheRenderImages(tester);
  await tester.runAsync(() async {
    final boundary = tester.renderObject<RenderRepaintBoundary>(find.byKey(boundaryKey));
    final image = await boundary.toImage(pixelRatio: pixelRatio);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    image.dispose();
    await Directory(dir).create(recursive: true);
    await File('$dir/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
  });
}

/// Five realistic dated conversations (Today, Yesterday, Last Week) so Home renders look like a
/// populated user feed instead of an empty scaffold.
List<ServerConversation> sampleHomeConversations([DateTime? now]) {
  final anchor = now ?? DateTime.now();
  final today = DateTime(anchor.year, anchor.month, anchor.day);
  ServerConversation convo(String id, String title, String emoji, DateTime at, int minutes) => ServerConversation(
        id: id,
        createdAt: at,
        startedAt: at,
        finishedAt: at.add(Duration(minutes: minutes)),
        structured: Structured(title, 'Overview', emoji: emoji, category: 'work'),
        status: ConversationStatus.completed,
      );
  return [
    convo('h1', 'Device Connection Troubleshooting', '🔧', today.add(const Duration(hours: 9, minutes: 12)), 2),
    convo('h2', 'Trying to Identify a Place', '📍', today.subtract(const Duration(hours: 1, minutes: 42)), 3),
    convo('h3', 'Dinner, a Mall Walk, and Plans for Tomorrow', '🍽️',
        today.subtract(const Duration(hours: 2, minutes: 50)), 49),
    convo('h4', 'Omi Reliability Talk on Stage', '🎤', today.subtract(const Duration(hours: 9)), 31),
    convo('h5', 'Weekly Sync', '📅', today.subtract(const Duration(days: 6, hours: 7)), 32),
  ];
}

/// A [ConversationProvider] pre-populated and date-grouped with [items] (defaults to
/// [sampleHomeConversations]).
ConversationProvider seededHomeConversationProvider({List<ServerConversation>? items}) {
  final list = items ?? sampleHomeConversations();
  return ConversationProvider(
    conversationListFetcher: () async => (items: list, ok: true),
    isSignedIn: () => true,
  )
    ..conversations = list
    ..groupConversationsByDate();
}

/// Home as HomePage lays it out: header (device chip, calendar, search, bell, Settings gear),
/// Home | Tasks switcher, real [HomeContentPage] (including [HomePromptSlot] and the conversation
/// list), and the floating Ask Omi bar.
class HomeRenderShell extends StatefulWidget {
  const HomeRenderShell({
    super.key,
    this.tasks,
    this.activitySeen,
    this.requestInitialLoad = true,
  });

  /// The Tasks page to show instead of Home (no Ask Omi bar there).
  final Widget? tasks;

  /// The activity bell's seen state; null uses the app's default.
  final ActivitySeen? activitySeen;

  /// Mirrors [HomeContentPage.requestInitialLoad]. [pumpHomeShell] passes false because it seeds
  /// [ConversationProvider] directly; visual audit scenarios backed by the loopback fixture server
  /// keep the default true.
  final bool requestInitialLoad;

  @override
  State<HomeRenderShell> createState() => _HomeRenderShellState();
}

class _HomeRenderShellState extends State<HomeRenderShell> {
  final GlobalKey _settingsGearKey = GlobalKey();

  @override
  void initState() {
    super.initState();
    SettingsGearAnchor.current = _settingsGearKey;
  }

  @override
  void dispose() {
    if (identical(SettingsGearAnchor.current, _settingsGearKey)) {
      SettingsGearAnchor.current = null;
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: AppBar(
        automaticallyImplyLeading: false,
        backgroundColor: Theme.of(context).colorScheme.surface,
        titleSpacing: NavigationToolbar.kMiddleSpacing - (kMinTapTarget - kHeaderCircleDiameter) / 2,
        title: Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
          const Flexible(
            child: Padding(
              padding: EdgeInsets.only(left: (kMinTapTarget - kHeaderCircleDiameter) / 2),
              child: BatteryInfoWidget(),
            ),
          ),
          Row(children: [
            HeaderCircleButton(
              semanticLabel: 'Filter by date',
              onTap: () {},
              icon: FaIcon(FontAwesomeIcons.calendar, size: 16, color: OmiColors.textSecondary),
            ),
            HeaderCircleButton(
              semanticLabel: 'Search',
              onTap: () {},
              icon: Icon(Icons.search, size: 20, color: OmiColors.textSecondary),
            ),
            ActivityBellButton(seen: widget.activitySeen),
            HeaderCircleButton(
              key: _settingsGearKey,
              semanticLabel: 'Settings',
              onTap: () {},
              icon: FaIcon(FontAwesomeIcons.gear, size: 16, color: OmiColors.textSecondary),
            ),
          ]),
        ]),
      ),
      body: Stack(children: [
        Column(children: [
          HomeTabSwitcher(onTabTap: (_, __) {}),
          Expanded(child: widget.tasks ?? HomeContentPage(requestInitialLoad: widget.requestInitialLoad)),
        ]),
        if (widget.tasks == null) const HomeChatBarBackdrop(),
        if (widget.tasks == null)
          Positioned(
            left: 16,
            right: 16,
            bottom: homeChatBarOffset(context),
            child: const HomeAskOmiButton(),
          ),
      ]),
    );
  }
}

/// Pumps [home] inside the production theme, localizations, [defaultAuditProviders], iPhone
/// viewport, and a [RepaintBoundary] ready for [captureRenderFrame]. Automatically resets viewport
/// and [OmiColors.active] on teardown.
Future<void> pumpRenderApp(
  WidgetTester tester,
  Widget home, {
  Brightness brightness = Brightness.dark,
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
  OmiColors.active = OmiColors.forBrightness(brightness);
  addTearDown(() => OmiColors.active = previousPalette);

  final app = RepaintBoundary(
    key: boundaryKey,
    child: MaterialApp(
      debugShowCheckedModeBanner: false,
      navigatorKey: globalNavigatorKey,
      theme: renderEvidenceTheme(brightness: brightness, platform: platform),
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
  Widget? tasks,
  ActivitySeen? activitySeen,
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
    HomeRenderShell(tasks: tasks, activitySeen: activitySeen, requestInitialLoad: false),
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
  String? backgroundAsset,
  Brightness brightness = Brightness.dark,
  TargetPlatform platform = TargetPlatform.iOS,
  Size viewport = defaultRenderViewport,
  List<SingleChildWidget> providers = const [],
  int settleFrames = 6,
}) async {
  await pumpRenderApp(
    tester,
    OnboardingStepShell(backdrop: backdrop, backgroundAsset: backgroundAsset, child: step),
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
