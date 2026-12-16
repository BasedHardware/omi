import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_activity_strip.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_header.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_tabs.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/sfpro_font_fixtures.dart';
import '../helpers/summary_fixtures.dart';

/// A conversation the server is still processing, rendered with the real header, tab row, activity
/// strip and Summary tab in the dark palette: the Summary tab shows one centred loader naming the
/// step; off it, the strip under the tab row still shows progress.
/// `--dart-define=OMI_PROCESSING_LOADER_EVIDENCE_DIR=<dir>` writes 393×852 @3x PNGs.
const _evidence = String.fromEnvironment('OMI_PROCESSING_LOADER_EVIDENCE_DIR');

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  for (final item in const [
    (file: '001-mobile-ios-summary-tab-single-loader.png', summaryTab: true),
    (file: '002-mobile-ios-transcript-tab-keeps-strip.png', summaryTab: false),
  ]) {
    testWidgets('processing conversation renders ${item.file}', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      tester.view.physicalSize = const Size(393 * 3, 852 * 3);
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final previousPalette = OmiColors.active;
      OmiColors.active = OmiPalette.dark;
      addTearDown(() => OmiColors.active = previousPalette);
      if (_evidence.isNotEmpty) await tester.runAsync(_loadEvidenceFonts);

      final base = summaryConversation(title: '', segments: const []);
      final conversation = ServerConversation(
        id: base.id,
        createdAt: DateTime(2026, 12, 16, 12, 19),
        startedAt: DateTime(2026, 12, 16, 12, 19),
        structured: Structured('', '', emoji: ''),
        status: ConversationStatus.processing,
        v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.transcribing),
      );
      final provider = summaryProvider(conversation);
      addTearDown(provider.dispose);
      final folders = FolderProvider(foldersFetcher: () async => []);
      addTearDown(folders.dispose);
      final v3 = ConversationsV3Provider(
          fetchLive: () async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
          uid: () => 'u1',
          cached: 'u1:1');
      final tabs = TabController(length: 2, vsync: const TestVSync(), initialIndex: item.summaryTab ? 0 : 1);
      addTearDown(tabs.dispose);

      const boundaryKey = ValueKey('processing-loader-evidence');
      await tester.pumpWidget(
        RepaintBoundary(
          key: boundaryKey,
          child: MultiProvider(
            providers: [
              ChangeNotifierProvider<ConversationDetailProvider>.value(value: provider),
              ChangeNotifierProvider<FolderProvider>.value(value: folders),
              ChangeNotifierProvider<ConversationsV3Provider>.value(value: v3),
            ],
            child: MaterialApp(
              locale: const Locale('en'),
              theme: buildOmiTheme(brightness: Brightness.dark).copyWith(platform: TargetPlatform.iOS),
              debugShowCheckedModeBanner: false,
              localizationsDelegates: AppLocalizations.localizationsDelegates,
              supportedLocales: AppLocalizations.supportedLocales,
              home: Scaffold(
                backgroundColor: OmiPalette.dark.surface0,
                appBar: AppBar(
                  automaticallyImplyLeading: false,
                  leading: const Center(child: OmiBackButton.circled()),
                ),
                body: Column(
                  children: [
                    ConversationDetailHeader(onOpenRecordings: (_) {}),
                    ConversationDetailTabs(controller: tabs, onTap: (_) {}),
                    ConversationActivityStrip(summaryTabVisible: item.summaryTab),
                    Expanded(
                      child: item.summaryTab
                          ? const CustomScrollView(
                              slivers: [
                                SliverPadding(
                                  padding: EdgeInsets.fromLTRB(OmiSpacing.md, 18, OmiSpacing.md, 0),
                                  sliver: GetAppsWidgets(),
                                ),
                              ],
                            )
                          : const SizedBox.expand(),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      );
      for (var i = 0; i < 3; i++) {
        await tester.pump(const Duration(milliseconds: 300));
      }
      expect(tester.takeException(), isNull);

      if (item.summaryTab) {
        expect(find.byKey(const Key('summary_processing_state')), findsOneWidget);
        expect(find.text('Transcribing…'), findsOneWidget);
        expect(find.byType(LinearProgressIndicator), findsNothing);
      } else {
        expect(find.byKey(const Key('conversation_activity_strip')), findsOneWidget);
        expect(find.text('Transcribing…'), findsOneWidget);
      }

      if (_evidence.isNotEmpty) {
        await tester.runAsync(() async {
          final boundary = tester.renderObject<RenderRepaintBoundary>(find.byKey(boundaryKey));
          final image = await boundary.toImage(pixelRatio: 3);
          final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
          final dir = await Directory(_evidence).create(recursive: true);
          await File('${dir.path}/${item.file}').writeAsBytes(bytes!.buffer.asUint8List());
          image.dispose();
        });
      }
      // Stop the strip's poll timer before the test ends.
      await tester.pumpWidget(const SizedBox());
      debugDefaultTargetPlatformOverride = null;
    });
  }
}

Future<void> _loadEvidenceFonts() async {
  final fonts = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List<dynamic>;
  for (final entry in fonts) {
    final loader = FontLoader(entry['family'] as String);
    for (final font in entry['fonts'] as List<dynamic>) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in const [
    'Roboto',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    '.SF UI Text',
    '.SF UI Display',
    'FlutterTest',
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}
