import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/apps/widgets/prompt_text_field.dart';
import 'package:omi/pages/conversation_detail/test_prompts.dart';
import 'package:omi/pages/conversation_detail/widgets/name_speaker_sheet.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/ui/ui.dart';

import '../support/surface_render.dart';

double _contrast(Color text, Color under) {
  final a = Color.alphaBlend(text, under).computeLuminance(), b = under.computeLuminance();
  return ((a > b ? a : b) + 0.05) / ((a > b ? b : a) + 0.05);
}

void main() {
  const themes = {'light': (Brightness.light, OmiPalette.light), 'dark': (Brightness.dark, OmiPalette.dark)};

  setUpAll(loadSurfaceRenderFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  Future<void> pump(WidgetTester tester, Brightness brightness, OmiPalette palette, Widget child) async {
    tester.view.physicalSize = const Size(390, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final before = OmiColors.active;
    OmiColors.active = palette;
    addTearDown(() => OmiColors.active = before);
    final people = PeopleProvider()
      ..people = [
        for (var i = 0; i < 12; i++)
          Person(id: 'p$i', name: 'Person $i', createdAt: DateTime(2026), updatedAt: DateTime(2026)),
      ];
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: people,
      child: MaterialApp(
        theme: buildOmiTheme(brightness: brightness),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: child,
      ),
    ));
    await tester.pumpAndSettle();
  }

  Widget speakerSheet() => Scaffold(
        body: NameSpeakerBottomSheet(
          speakerId: 0,
          segmentId: 'seg0',
          segments: [
            TranscriptSegment(
              id: 'seg0',
              text: 'speech',
              speaker: 'SPEAKER_00',
              isUser: false,
              personId: null,
              translations: [],
              start: 0,
              end: 1,
            ),
          ],
          onSpeakerAssigned: (_, __, ___, ____, _____) async => false,
        ),
      );

  /// What the reader types and what the field says when it is empty, against what is behind them.
  void expectReadable(WidgetTester tester, String hint, Color page) {
    final field = find.ancestor(of: find.text(hint), matching: find.byType(TextField));
    final fill = tester.widget<TextField>(field).decoration!.fillColor ?? page;
    final typed = tester.widget<EditableText>(find.descendant(of: field, matching: find.byType(EditableText)));
    expect(_contrast(typed.style.color!, fill), greaterThan(4.5), reason: 'typed text');
    final label = tester.renderObject<RenderParagraph>(find.text(hint)).text.style!.color!;
    expect(_contrast(label, fill), greaterThan(3), reason: hint);
  }

  for (final MapEntry(key: name, value: (brightness, palette)) in themes.entries) {
    testWidgets('$name: the people search of the speaker sheet is readable', (tester) async {
      await pump(tester, brightness, palette, speakerSheet());
      await writeSurfaceRender(tester, 'search-$name');
      expectReadable(tester, 'Search people', palette.surface0);
    });

    testWidgets('$name: the name field of the speaker sheet is readable', (tester) async {
      await pump(tester, brightness, palette, speakerSheet());
      await tester.tap(find.byKey(const Key('tag_speaker_add_person')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), 'Sam');
      await tester.pump();
      await writeSurfaceRender(tester, 'name-$name');
      await tester.enterText(find.byType(TextField), '');
      await tester.pumpAndSettle();
      expectReadable(tester, "Enter Person's Name", palette.surface0);
    });

    testWidgets('$name: the prompt field of an app is readable', (tester) async {
      await pump(tester, brightness, palette,
          Scaffold(body: PromptTextField(controller: TextEditingController(), label: 'Chat Prompt', hint: 'Hint')));
      expectReadable(tester, 'Chat Prompt', palette.surface1);
      await tester.tap(find.byType(TextField));
      await tester.pumpAndSettle();
      expectReadable(tester, 'Chat Prompt', palette.surface1);
    });

    testWidgets('$name: the test prompt field is readable', (tester) async {
      final conversation = ServerConversation(id: 'c', createdAt: DateTime(2026), structured: Structured('t', 'o'));
      await pump(tester, brightness, palette, TestPromptsPage(conversation: conversation));
      expectReadable(tester, 'Prompt', palette.surface0);
    });
  }
}
