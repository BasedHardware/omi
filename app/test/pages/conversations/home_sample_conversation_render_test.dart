import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_presentation.dart';
import 'package:omi/backend/http/conversation_api_contract.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/conversations/home/home_sample_conversation.dart';
import 'package:omi/pages/conversations/widgets/date_list_item.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/experiments/home_empty_listening_hint.dart';
import 'package:omi/services/experiments/home_sample_conversation_gate.dart';

import '../../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../../../integration_test/visual_audit/scenarios/capture.dart' show AuditCaptureProvider, AuditLive;
import '../../helpers/render_shells.dart';

/// Home's sample conversation in the real Home shell (header, device pill, prompt slot, Ask Omi
/// bar), light and dark: alone, under the Listening row, its page, Home after a dismissal, and
/// under a prompt row with Today's heading.
/// With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
    HomeSampleConversation.resetSession();
    HomeSampleConversationGate.debugSetFlag(true);
    HomeSampleConversation.track = (_) {};
  });
  tearDown(HomeSampleConversationGate.debugReset);

  final row = find.byKey(const ValueKey('home_sample_conversation_row'));

  /// Home with an empty list that has been read.
  Future<void> pumpEmptyHome(WidgetTester tester,
      {required Brightness brightness, AuditLive? live, bool prompt = false}) async {
    final provider = composeTypedConversationProvider(
      ConversationApi(baseUrl: 'http://fixture.invalid/', send: (_) async => http.Response('[]', 200)),
    );
    addTearDown(provider.dispose);
    await tester.runAsync(provider.forceRefreshConversations);
    expect(provider.apiViewState.phase, ApiViewPhase.empty);
    await pumpHomeShell(
      tester,
      brightness: brightness,
      conversations: const [],
      device: live == null && !prompt ? AuditDeviceProvider(device: sampleRenderPendant) : null,
      capture: live == null ? null : AuditCaptureProvider(live),
      providers: [
        ChangeNotifierProvider<ConversationProvider>.value(value: provider),
        // A new owner's Omi is connected and the voice is not set up yet: Teach Omi your voice.
        if (prompt)
          ChangeNotifierProvider<HomeProvider>(
              create: (_) => HomeProvider()
                ..hasSpeakerProfile = false
                ..speakerProfileKnown = true),
      ],
    );
    await settleRenderFrames(tester);
  }

  for (final brightness in Brightness.values) {
    final theme = brightness.name;

    testWidgets('Home with the sample ($theme)', (tester) async {
      await pumpEmptyHome(tester, brightness: brightness);
      expect(row, findsOneWidget);
      expect(find.text('Your first day with Omi'), findsOneWidget);
      expect(find.text('Sample'), findsOneWidget);
      await captureRenderFrame(tester, '00${brightness.index * 4 + 1}-mobile-ios-home-sample-$theme');
    });

    testWidgets('Listening row first, the sample below it ($theme)', (tester) async {
      await pumpEmptyHome(tester, brightness: brightness, live: AuditLive.pendant);
      expect(find.text('Listening'), findsWidgets);
      expect(row, findsOneWidget);
      expect(tester.getRect(row).top, greaterThan(tester.getRect(find.text('Listening').first).bottom));
      await captureRenderFrame(tester, '00${brightness.index * 4 + 2}-mobile-ios-home-listening-sample-$theme');
    });

    testWidgets('Listening row, the hint line under it, then the sample ($theme)', (tester) async {
      HomeEmptyListeningHint.debugSetFlag(true);
      addTearDown(HomeEmptyListeningHint.debugReset);
      await pumpEmptyHome(tester, brightness: brightness, live: AuditLive.pendant);
      final hint = find.byKey(const Key('home_empty_listening_hint'));
      expect(hint, findsOneWidget);
      expect(row, findsOneWidget);
      expect(tester.getRect(hint).top, greaterThan(tester.getRect(find.text('Listening').first).bottom));
      expect(tester.getRect(row).top, greaterThanOrEqualTo(tester.getRect(hint).bottom));
      await captureRenderFrame(
          tester, '${(brightness.index + 12).toString().padLeft(3, '0')}-mobile-ios-home-listening-hint-sample-$theme');
    });

    // Review round 1: with a prompt under Today, the hint stays under the Listening row, above the prompt.
    for (final withSample in [true, false]) {
      testWidgets('Listening, hint, then the prompt${withSample ? ', then the sample' : ''} ($theme)', (tester) async {
        HomeEmptyListeningHint.debugSetFlag(true);
        addTearDown(HomeEmptyListeningHint.debugReset);
        if (!withSample) HomeSampleConversationGate.debugSetFlag(false);
        await pumpEmptyHome(tester, brightness: brightness, live: AuditLive.pendant, prompt: true);
        final hint = find.byKey(const Key('home_empty_listening_hint'));
        final prompt = find.byKey(const ValueKey('home-voice-setup'));
        final listening = find.ancestor(of: find.text('Listening').first, matching: find.byType(HomeRowShell)).first;
        expect(hint, findsOneWidget);
        expect(prompt, findsOneWidget);
        expect(tester.getRect(hint).top - tester.getRect(listening).bottom, inInclusiveRange(0, 16));
        expect(tester.getRect(prompt).top, greaterThanOrEqualTo(tester.getRect(hint).bottom));
        if (withSample) {
          expect(tester.getRect(row).top, greaterThanOrEqualTo(tester.getRect(prompt).bottom));
          await captureRenderFrame(tester,
              '${(brightness.index + 14).toString().padLeft(3, '0')}-mobile-ios-home-listening-hint-prompt-sample-$theme');
        } else {
          expect(row, findsNothing);
        }
      });
    }

    testWidgets('the sample page ($theme)', (tester) async {
      await pumpEmptyHome(tester, brightness: brightness);
      await tester.tap(row);
      await settleRenderFrames(tester, frames: 12);
      expect(find.byType(SampleConversationPage), findsOneWidget);
      expect(find.text('Call the dental office by Wednesday to confirm Friday at 10'), findsOneWidget);
      await captureRenderFrame(tester, '00${brightness.index * 4 + 3}-mobile-ios-sample-detail-$theme');
    });

    testWidgets('a prompt row under Today, the sample below it ($theme)', (tester) async {
      await pumpEmptyHome(tester, brightness: brightness, prompt: true);
      final prompt = find.byKey(const ValueKey('home-voice-setup'));
      expect(prompt, findsOneWidget);
      expect(find.byType(DateListItem), findsOneWidget, reason: "Today's heading, over the prompt");
      expect(row, findsOneWidget);
      expect(tester.getRect(find.byType(DateListItem)).bottom, lessThanOrEqualTo(tester.getRect(row).top));
      expect(tester.getRect(row).top, greaterThanOrEqualTo(tester.getRect(prompt).bottom));
      await captureRenderFrame(
          tester, '${(brightness.index + 9).toString().padLeft(3, '0')}-mobile-ios-home-prompt-sample-$theme');
    });

    testWidgets('Home after the sample is dismissed ($theme)', (tester) async {
      await pumpEmptyHome(tester, brightness: brightness);
      await tester.drag(row, const Offset(-500, 0));
      await settleRenderFrames(tester, frames: 12);
      expect(row, findsNothing);
      expect(find.text('No conversations yet'), findsOneWidget);
      await captureRenderFrame(tester, '00${brightness.index * 4 + 4}-mobile-ios-home-after-dismiss-$theme');
    });
  }

  // At the largest iOS text size the whole title reads and the emoji fits its tile.
  testWidgets('largest text: the full title, the emoji inside its tile', (tester) async {
    tester.platformDispatcher.textScaleFactorTestValue = 3.2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await pumpEmptyHome(tester, brightness: Brightness.light);
    expect(tester.takeException(), isNull);
    final title = tester.renderObject<RenderParagraph>(find.text('Your first day with Omi'));
    expect(title.didExceedMaxLines, isFalse, reason: 'no "Your first ..." cut');
    final tile = find.descendant(of: row, matching: find.byType(HomeRowTile));
    final emoji = find.descendant(of: tile, matching: find.text(HomeSampleConversation.emoji));
    final tileRect = tester.getRect(tile);
    final emojiRect = tester.getRect(emoji);
    expect(tileRect.size, const Size.square(HomeRowShell.tileExtent), reason: 'the tile keeps its size');
    expect(tileRect.contains(emojiRect.topLeft) && tileRect.contains(emojiRect.bottomRight - const Offset(0.01, 0.01)),
        isTrue,
        reason: 'emoji $emojiRect inside tile $tileRect');
    await captureRenderFrame(tester, '002-mobile-ios-home-sample-english-largest-text');
  });

  testWidgets('largest text: the full Tagalog sample title', (tester) async {
    tester.platformDispatcher.localesTestValue = const [Locale('tl')];
    addTearDown(tester.platformDispatcher.clearLocalesTestValue);
    tester.platformDispatcher.textScaleFactorTestValue = 3.2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await pumpEmptyHome(tester, brightness: Brightness.light);

    final title = find.descendant(of: row, matching: find.text('Ang unang araw mo kasama ang Omi'));
    expect(tester.renderObject<RenderParagraph>(title).didExceedMaxLines, isFalse);
    final tile = find.descendant(of: row, matching: find.byType(HomeRowTile));
    expect(tester.getTopLeft(tile).dy, tester.getTopLeft(title).dy);
    await captureRenderFrame(tester, '003-mobile-ios-home-sample-tagalog-largest-text');
  });

  testWidgets('largest text: the default row centres its tile against a multiline title', (tester) async {
    tester.platformDispatcher.textScaleFactorTestValue = 3.2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    const title = 'First line\nSecond line';
    await pumpRenderApp(
      tester,
      const HomeRowShell(
        title: title,
        titleMaxLines: 2,
        tile: HomeRowTile(child: Icon(Icons.info_outline)),
      ),
    );

    final tile = find.byType(HomeRowTile);
    final titleFinder = find.text(title);
    expect(tester.getRect(titleFinder).height, greaterThan(HomeRowShell.contentExtent));
    expect(tester.getCenter(tile).dy, closeTo(tester.getCenter(titleFinder).dy, 0.01));
  });

  testWidgets('default text: the sample row title stays one line', (tester) async {
    await pumpEmptyHome(tester, brightness: Brightness.light);
    final title = tester.getRect(find.text('Your first day with Omi'));
    final style = tester.widget<Text>(find.text('Your first day with Omi')).style ?? const TextStyle();
    expect(title.height, lessThan((style.fontSize ?? 16) * 2), reason: 'one line at default size');
  });
}
