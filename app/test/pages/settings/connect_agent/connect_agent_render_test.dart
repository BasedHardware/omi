import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/home/widgets/home_agent_card.dart';
import 'package:omi/pages/home/widgets/recap_notification_sheet.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/settings_gear_hint.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/notifications/recap_notification_ask.dart';
import 'package:omi/ui/ui.dart';

import '../../../helpers/daily_summary_fixtures.dart';
import '../../../helpers/sfpro_font_fixtures.dart';
import 'connect_agent_fixture.dart';

/// Renders every Connect an Agent state on an iPhone-sized screen with the app's real fonts and
/// asserts each lays out without overflow. With
/// `--dart-define=CONNECT_AGENT_RENDER_OUTPUT=<dir>` it also writes the PNGs used as PR evidence.
Future<void> _loadFonts() async {
  final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List;
  for (final family in manifest) {
    final loader = FontLoader(family['family'] as String);
    for (final font in family['fonts'] as List) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in [
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'SF Pro Display',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    'FlutterTest',
    'Roboto'
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
  // The prompt preview asks for `monospace`, then Menlo, which iOS provides. Use a local monospace
  // face for the evidence when the machine has one; the layout assertions do not depend on it.
  const courier = '/System/Library/Fonts/Supplemental/Courier New.ttf';
  if (File(courier).existsSync()) {
    for (final family in ['monospace', 'Menlo']) {
      final mono = FontLoader(family)..addFont(Future.value(ByteData.sublistView(File(courier).readAsBytesSync())));
      await mono.load();
    }
  }
}

/// On a phone, text with no family (the app bar title) uses the system font; the test engine's
/// default is a placeholder face, so the evidence theme names SF Pro for it.
ThemeData _evidenceTheme([Brightness brightness = Brightness.dark]) {
  final theme = buildOmiTheme(brightness: brightness);
  return theme.copyWith(
    appBarTheme: theme.appBarTheme.copyWith(
      titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
    ),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(_loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
  });
  const output = String.fromEnvironment('CONNECT_AGENT_RENDER_OUTPUT');
  final boundary = GlobalKey();

  Future<void> writeFrame(WidgetTester tester, String name) async {
    if (output.isEmpty) return;
    // Logo PNGs decode off the fake clock: let them land before the frame is captured.
    await tester.runAsync(() async {
      for (final element in find.byType(Image).evaluate()) {
        await precacheImage((element.widget as Image).image, element);
      }
    });
    await tester.pump();
    await tester.runAsync(() async {
      final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
      final image = await render.toImage(pixelRatio: 3);
      final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
      await Directory(output).create(recursive: true);
      await File('$output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
    });
  }

  /// Checks the frame, writes it when an output directory is set, and clears the platform
  /// override before the test ends (the binding asserts it is unset).
  Future<void> shoot(WidgetTester tester, String name) async {
    expect(tester.takeException(), isNull, reason: '$name rendered with an exception');
    await writeFrame(tester, name);
    debugDefaultTargetPlatformOverride = null;
  }

  Future<FakeAgentBackend> pump(
    WidgetTester tester,
    FakeAgentBackend backend, {
    Widget? home,
    Brightness brightness = Brightness.dark,
  }) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(brightness);
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: _evidenceTheme(brightness),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: home ?? ConnectAgentPage(service: backend.service()),
      ),
    ));
    await settle(tester);
    return backend;
  }

  /// Home's agent card on a Home-like page, with the gear the dismiss hint points at.
  Widget homeWithCard(GlobalKey gear, {Set<AiTool>? tools}) {
    final gate = AgentCardGate(hasAnyConnection: () async => false);
    if (tools != null) gate.saveAiTools(tools);
    SettingsGearAnchor.current = gear;
    addTearDown(() => SettingsGearAnchor.current = null);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Home'),
        actions: [
          IconButton(key: gear, icon: Icon(Icons.settings, color: OmiColors.textSecondary), onPressed: () {}),
        ],
      ),
      body: ListView(
        children: [
          HomeAgentCard(
            fallback: const SizedBox.shrink(),
            gate: gate,
            hasConversation: true,
            openConnect: (_) async {},
          ),
        ],
      ),
    );
  }

  testWidgets('H1 Home agent card', (tester) async {
    await pump(tester, FakeAgentBackend(), home: homeWithCard(GlobalKey()));
    expect(find.byKey(const ValueKey('home_agent_card')), findsOneWidget);
    await shoot(tester, 'h1-home-agent-card');
  });

  // Audit renders: the agent card as a Callout, and every Home prompt drawn on the two templates.
  Widget tileIcon(IconData icon, {Color? color}) =>
      HomeRowTile(child: Icon(icon, size: 20, color: color ?? OmiColors.textPrimary));

  Widget agentCallout() => HomeCalloutCard(
        tile: AgentAppsTile(logos: homeAgentCardLogos(null)),
        title: 'Connect the AI tools you already use to Omi',
        actions: [
          OmiButton.secondary(label: 'Connect', size: OmiButtonSize.compact, pill: true, onPressed: () {}),
        ],
        onDismiss: () {},
        onTap: () {},
      );

  Widget templateGallery() => Scaffold(
        appBar: AppBar(title: const Text('Home rows')),
        body: ListView(
          padding: const EdgeInsets.only(bottom: 24),
          children: [
            HomeRowShell(
              tile: tileIcon(Icons.credit_card_off_outlined, color: OmiColors.danger),
              title: 'Your card was declined',
              subtitle: 'Update it, or get Pro back for \$19 a month',
              subtitleMaxLines: 2,
              trailing: HomeRowShell.chevron(),
              onTap: () {},
            ),
            HomeRowShell(
              tile: tileIcon(Icons.upload),
              title: 'Update Omi firmware',
              trailing: HomeRowShell.chevron(),
              onTap: () {},
            ),
            HomeRowShell(
              tile: tileIcon(Icons.multitrack_audio),
              title: 'Teach Omi your voice',
              trailing: HomeRowShell.chevron(),
              onTap: () {},
            ),
            HomeRowShell(
              tile: tileIcon(Icons.record_voice_over_outlined),
              title: 'Questions for you',
              trailing: HomeRowShell.chevron(),
              onTap: () {},
            ),
            HomeRowShell(
              tile: tileIcon(Icons.sensors_off_outlined),
              title: 'No recordings in 5 days',
              subtitle: 'Check your Omi.',
              trailing: HomeRowShell.chevron(),
              onTap: () {},
            ),
            HomeRowShell(
              tile: AgentAppsTile(logos: homeAgentCardLogos(null), size: HomeRowShell.contentExtent),
              title: 'Connect the AI tools you already use to Omi',
              titleMaxLines: 2,
              trailing: HomeRowShell.chevron(),
              onTap: () {},
              onDismiss: () {},
            ),
          ],
        ),
      );

  Widget label(String text) => Padding(
        padding: const EdgeInsets.fromLTRB(20, 18, 20, 0),
        child: Text(text, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
      );

  Widget gift() => const HomeRowTile(child: Text('🎁', style: TextStyle(fontSize: 20)));

  /// The same geometry as a row with the colors turned over: the one prompt that is an offer.
  Widget invertedRow({required Widget tile, required String title, required String subtitle}) => Padding(
        padding: HomeRowShell.homeMargin,
        child: Material(
          color: OmiColors.accent,
          shape: const RoundedRectangleBorder(borderRadius: OmiRadius.xlAll),
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: 44),
              child: Row(children: [
                tile,
                const SizedBox(width: 12),
                Expanded(
                  child:
                      Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
                    Text(title, style: OmiType.callout.copyWith(color: OmiColors.onAccent)),
                    const SizedBox(height: 3),
                    Text(subtitle, style: OmiType.subhead.copyWith(color: OmiColors.onAccent.withValues(alpha: 0.6))),
                  ]),
                ),
                Icon(Icons.chevron_right_rounded, color: OmiColors.onAccent.withValues(alpha: 0.5)),
              ]),
            ),
          ),
        ),
      );

  Widget valueChip(String text) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(color: OmiColors.surface3, borderRadius: OmiRadius.pillAll),
        child: Text(text, style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600)),
      );

  Widget minutesBar(double used, String resets) => Row(children: [
        Expanded(
          child: ClipRRect(
            borderRadius: OmiRadius.pillAll,
            child: LinearProgressIndicator(
              value: used,
              minHeight: 4,
              backgroundColor: OmiColors.surface3,
              color: OmiColors.textPrimary,
            ),
          ),
        ),
        const SizedBox(width: 8),
        Text(resets, style: HomeRowShell.subtitleStyle),
      ]);

  Widget calloutOptions() => Scaffold(
        appBar: AppBar(title: const Text('Callout options')),
        body: ListView(
          padding: const EdgeInsets.only(bottom: 24),
          children: [
            label('A · Plain row: like every other row; swipe to dismiss'),
            HomeRowShell(
              tile: gift(),
              title: 'Last day for your new-owner price',
              subtitle: "Pro's first year for \$99 ends today",
              trailing: HomeRowShell.chevron(),
              onTap: () {},
            ),
            HomeRowShell(
              tile: tileIcon(Icons.timelapse_rounded),
              title: '250 of 300 free minutes used',
              subtitle: 'Resets Jan 1',
              trailing: HomeRowShell.chevron(),
              onTap: () {},
            ),
            label('B · Inverted row: same shape, colors turned over'),
            invertedRow(
              tile: Container(
                width: 36,
                height: 36,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: OmiColors.onAccent.withValues(alpha: 0.08),
                  borderRadius: OmiRadius.mdAll,
                ),
                child: const Text('🎁', style: TextStyle(fontSize: 20)),
              ),
              title: 'Last day for your new-owner price',
              subtitle: "Pro's first year for \$99 ends today",
            ),
            label('C · Value chip: the offer itself where the chevron goes'),
            HomeRowShell(
              tile: gift(),
              title: 'Pro for your first year',
              subtitle: 'New-owner price ends today',
              trailing: valueChip('\$99'),
              onTap: () {},
            ),
            HomeRowShell(
              tile: tileIcon(Icons.timelapse_rounded),
              title: '50 free minutes left',
              subtitle: 'Resets Jan 1',
              trailing: valueChip('Upgrade'),
              onTap: () {},
            ),
            label('D · Progress row: the number as a bar'),
            HomeRowShell(
              tile: tileIcon(Icons.timelapse_rounded),
              title: '250 of 300 free minutes used',
              subtitleWidget: minutesBar(250 / 300, 'Resets Jan 1'),
              trailing: HomeRowShell.chevron(),
              onTap: () {},
            ),
          ],
        ),
      );

  testWidgets('T2 callout options', (tester) async {
    await pump(tester, FakeAgentBackend(), home: Builder(builder: (_) => calloutOptions()));
    tester.view.physicalSize = const Size(390, 900);
    await settle(tester);
    await shoot(tester, 't2-callout-options');
  });

  testWidgets('T2L callout options, light', (tester) async {
    await pump(tester, FakeAgentBackend(),
        home: Builder(builder: (_) => calloutOptions()), brightness: Brightness.light);
    tester.view.physicalSize = const Size(390, 900);
    await settle(tester);
    await shoot(tester, 't2l-callout-options-light');
  });

  testWidgets('X1 agent card as a callout', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(),
      home: Scaffold(appBar: AppBar(title: const Text('Home')), body: ListView(children: [agentCallout()])),
    );
    await shoot(tester, 'x1-agent-card-callout');
  });

  testWidgets('T1 Home card templates', (tester) async {
    await pump(tester, FakeAgentBackend(), home: templateGallery());
    tester.view.physicalSize = const Size(390, 640);
    await settle(tester);
    await shoot(tester, 't1-home-card-templates');
  });

  testWidgets('T1L Home card templates, light', (tester) async {
    await pump(tester, FakeAgentBackend(),
        home: Builder(builder: (_) => templateGallery()), brightness: Brightness.light);
    tester.view.physicalSize = const Size(390, 640);
    await settle(tester);
    await shoot(tester, 't1l-home-card-templates-light');
  });

  testWidgets('H1L Home agent card, light, after answering Claude', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(),
      home: homeWithCard(GlobalKey(), tools: {AiTool.claude}),
      brightness: Brightness.light,
    );
    await shoot(tester, 'h1l-home-agent-card-light');
  });

  testWidgets('H2 gear callout after dismissing the card, light', (tester) async {
    await pump(tester, FakeAgentBackend(), home: homeWithCard(GlobalKey()), brightness: Brightness.light);
    await tester.drag(find.byKey(const ValueKey('home_agent_card')), const Offset(-500, 0));
    await settle(tester);
    expect(find.byKey(const ValueKey('home_agent_card')), findsNothing);
    await shoot(tester, 'h2-gear-callout-light');
    await tester.tap(find.byKey(const ValueKey('settings_gear_hint_got_it')));
    await settle(tester);
  });

  testWidgets('O1 onboarding: which AI do you use', (tester) async {
    await pump(tester, FakeAgentBackend(),
        home: Scaffold(body: AiToolsStep(goNext: () {}, openConnect: (_, __) async {})));
    await shoot(tester, 'o1-onboarding-ai-tools');
  });

  testWidgets('O1L onboarding: which AI do you use, light', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(),
      home: Scaffold(body: AiToolsStep(goNext: () {}, openConnect: (_, __) async {})),
      brightness: Brightness.light,
    );
    await shoot(tester, 'o1l-onboarding-ai-tools-light');
  });

  testWidgets('P3L Claude sheet, light', (tester) async {
    await pump(tester, FakeAgentBackend(), brightness: Brightness.light);
    await tester.tap(find.byKey(const ValueKey('connect_agent_claude')));
    await settle(tester);
    await shoot(tester, 'p3l-claude-connect-sheet-light');
  });

  testWidgets('R1 recap notification ask, light', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(),
      brightness: Brightness.light,
      home: Builder(
        builder: (context) => Scaffold(
          body: Center(
            child: TextButton(
              onPressed: () => showRecapNotificationSheet(
                context,
                check: RecapNotificationCheck(recap: sampleRecap(), status: OmiPermissionStatus.askable),
                track: (_, __) {},
                request: () async => true,
                openSettings: () async => true,
              ),
              child: const Text('ask'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('ask'));
    await settle(tester);
    await shoot(tester, 'r1-recap-notification-ask-light');
  });

  testWidgets('P3 Claude sheet', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_claude')));
    await settle(tester);
    await shoot(tester, 'p3-claude-connect-sheet');
  });

  testWidgets('1 hub', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(
        chatGptConnected: true,
        museConnected: true,
        keys: {'Instinct': DateTime.now().subtract(const Duration(hours: 2))},
      ),
    );
    await shoot(tester, '1-connect-an-agent');
  });

  testWidgets('1b hub scrolled to other agents', (tester) async {
    await pump(
      tester,
      FakeAgentBackend(keys: {'Codex': DateTime.now().subtract(const Duration(hours: 5)), 'My Assistant': null}),
    );
    await tester.drag(find.byType(ListView), const Offset(0, -600));
    await settle(tester);
    expect(find.text('Codex'), findsOneWidget);
    await shoot(tester, '1b-connect-an-agent-other-agents');
  });

  testWidgets('9 add an agent', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.drag(find.byType(ListView), const Offset(0, -600));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_agent_add')));
    await settle(tester);
    await tester.enterText(find.byKey(const ValueKey('add_agent_name')), 'Codex');
    await settle(tester);
    await shoot(tester, '9-add-an-agent');
  });

  testWidgets('10 Muse sign-in sheet', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_muse')));
    await settle(tester);
    await shoot(tester, '10-muse-sign-in-sheet');
  });

  testWidgets('2 ChatGPT one-tap sheet', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_chatgpt')));
    await settle(tester);
    await shoot(tester, '2-chatgpt-connect-sheet');
  });

  testWidgets('3 ChatGPT connected', (tester) async {
    await pump(tester, FakeAgentBackend(chatGptConnected: true));
    await tester.tap(find.byKey(const ValueKey('connect_agent_chatgpt')));
    await settle(tester);
    await shoot(tester, '3-chatgpt-connected');
  });

  testWidgets('3b partial ChatGPT grant: reconnect sheet offers Disconnect', (tester) async {
    await pump(tester, FakeAgentBackend(chatGptConnected: true, chatGptScopes: ['memories.read']));
    await tester.tap(find.text('Reconnect'));
    await settle(tester);
    expect(find.byKey(const ValueKey('connect_chatgpt_disconnect')), findsOneWidget);
    await shoot(tester, '3b-chatgpt-reconnect-sheet-disconnect');
  });

  testWidgets('4 agent prompt before copy', (tester) async {
    await pump(tester, FakeAgentBackend());
    await tester.scrollUntilVisible(find.byKey(const ValueKey('connect_agent_instinct')), 200);
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await shoot(tester, '4-agent-prompt');
  });

  testWidgets('5 agent prompt after copy', (tester) async {
    captureClipboard(tester);
    await pump(tester, FakeAgentBackend());
    await tester.scrollUntilVisible(find.byKey(const ValueKey('connect_agent_instinct')), 200);
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await settle(tester);
    await shoot(tester, '5-agent-prompt-copied');
  });

  testWidgets('6 active agent', (tester) async {
    await pump(tester, FakeAgentBackend(keys: {'Instinct': DateTime.now().subtract(const Duration(hours: 2))}));
    await tester.scrollUntilVisible(find.byKey(const ValueKey('connect_agent_instinct')), 200);
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await shoot(tester, '6-active-agent');
  });
}
