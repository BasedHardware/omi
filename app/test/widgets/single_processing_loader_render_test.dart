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
import 'package:omi/pages/conversation_detail/widgets/transcript_tab.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart' show ConversationTab;

import '../helpers/sfpro_font_fixtures.dart';
import '../helpers/summary_fixtures.dart';

/// A conversation the server is still processing, rendered with the real header, tab row, activity
/// strip and tab bodies in the dark palette: the Summary tab, and the Transcript tab before any lines
/// arrive, each show one centred loader naming the step; once lines show while the summary is still
/// written, the strip under the tab row shows progress over them.
/// `--dart-define=OMI_PROCESSING_LOADER_EVIDENCE_DIR=<dir>` writes 393×852 @3x PNGs.
const _evidence = String.fromEnvironment('OMI_PROCESSING_LOADER_EVIDENCE_DIR');

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  for (final item in const [
    (file: '001-mobile-ios-summary-tab-single-loader.png', tab: ConversationTab.summary, lines: false),
    (file: '002-mobile-ios-transcript-tab-single-loader.png', tab: ConversationTab.transcript, lines: false),
    (file: '003-mobile-ios-transcript-lines-keep-strip.png', tab: ConversationTab.transcript, lines: true),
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

      final base = summaryConversation(title: '', segments: item.lines ? null : const []);
      final conversation = ServerConversation(
        id: base.id,
        createdAt: DateTime(2026, 12, 16, 12, 19),
        startedAt: DateTime(2026, 12, 16, 12, 19),
        structured: Structured('', '', emoji: ''),
        transcriptSegments: base.transcriptSegments,
        status: ConversationStatus.processing,
        v3: ConversationV3Fields(
            kind: 'conversation',
            tileState: item.lines ? ConversationTileState.writing : ConversationTileState.transcribing),
      );
      final provider = summaryProvider(conversation);
      addTearDown(provider.dispose);
      final folders = FolderProvider(foldersFetcher: () async => []);
      addTearDown(folders.dispose);
      final v3 = ConversationsV3Provider(
          fetchLive: () async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
          uid: () => 'u1',
          cached: 'u1:1');
      final tabs =
          TabController(length: 2, vsync: const TestVSync(), initialIndex: item.tab == ConversationTab.summary ? 0 : 1);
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
              ChangeNotifierProvider<PeopleProvider>(create: (_) => PeopleProvider()),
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
                    ConversationActivityStrip(visibleTab: item.tab),
                    Expanded(
                      child: switch (item.tab) {
                        ConversationTab.summary => const CustomScrollView(
                            slivers: [
                              SliverPadding(
                                padding: EdgeInsets.fromLTRB(OmiSpacing.md, 18, OmiSpacing.md, 0),
                                sliver: GetAppsWidgets(),
                              ),
                            ],
                          ),
                        ConversationTab.transcript => const Padding(
                            padding: EdgeInsets.symmetric(horizontal: OmiSpacing.md),
                            child: TranscriptWidgets(),
                          ),
                      },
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

      if (item.lines) {
        expect(find.byKey(const Key('conversation_activity_strip')), findsOneWidget);
        expect(find.text('Writing summary…'), findsOneWidget);
        expect(find.byType(OmiLoadingState), findsNothing);
      } else {
        expect(
            find.byKey(Key(item.tab == ConversationTab.summary ? 'summary_processing_state' : 'transcript_processing')),
            findsOneWidget);
        expect(find.byType(OmiLoadingState), findsOneWidget);
        expect(find.text('Transcribing…'), findsOneWidget);
        expect(find.byType(LinearProgressIndicator), findsNothing);
      }

      if (_evidence.isNotEmpty) {
        // The transcript's lines are a bare RichText with no family, which the test engine draws as boxes.
        _paintProductFont(tester.renderObject(find.byKey(boundaryKey)));
        await tester.pump();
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
    '.SF Pro Text',
    '.SF Pro Display',
    'FlutterTest',
    'SF Pro Display',
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

/// Repaints every paragraph in the SF Pro fixture, so text styled with no family the test engine
/// knows does not render as boxes in the evidence.
void _paintProductFont(RenderObject object) {
  if (object is RenderParagraph) object.text = _productFont(object.text);
  object.visitChildren(_paintProductFont);
  object.markNeedsPaint();
}

InlineSpan _productFont(InlineSpan span) {
  if (span is! TextSpan) return span;
  final style = span.style ?? const TextStyle();
  final family = style.fontFamily;
  if (family != null && (family.startsWith('packages/') || family.contains('Icons'))) return span;
  return TextSpan(
    text: span.text,
    style: style.copyWith(fontFamily: 'SF Pro Display'),
    children: span.children?.map(_productFont).toList(),
    recognizer: span.recognizer,
    semanticsLabel: span.semanticsLabel,
    locale: span.locale,
  );
}
