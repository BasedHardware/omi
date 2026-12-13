import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/episodes/live_preview_transcript.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/ui/ui.dart';

// Experimental design: live words are drawn as lines of the saved transcript (the time in the small
// tertiary label, the words at the transcript's 1.5 line). They stay grey however settled the recogniser
// is: only the stored transcript is drawn in the saved line's ink.

Future<void> _pump(WidgetTester tester, LivePreviewLine line) => tester.pumpWidget(MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: LiveWordsSavedLine(line: line)),
    ));

void main() {
  testWidgets('a settled live line has the saved line layout (time label, then the words) but stays grey',
      (tester) async {
    final startedAt = DateTime(2026, 11, 28, 11, 54, 28);
    await _pump(
        tester, LivePreviewLine(id: 'a', text: 'We could host it in New York.', isFinal: true, startedAt: startedAt));

    final words = tester.widget<RichText>(find.text('We could host it in New York.', findRichText: true));
    expect(words.text.style!.height, 1.5);
    expect(words.text.style!.fontSize, OmiType.body.fontSize);
    // Settled by the recogniser is not stored: still grey, never the saved line's ink.
    expect(words.text.style!.color, OmiColors.textTertiary);
    expect(words.text.style!.color, isNot(OmiColors.textPrimary.withValues(alpha: 0.8)));
    // Like the saved line's words, not scaled with the system text size.
    expect(words.textScaler, TextScaler.noScaling);

    final context = tester.element(find.byType(LiveWordsSavedLine));
    final label = tester.widget<Text>(find.text(OmiDateFormat.of(context).time(startedAt)));
    expect(label.style!.fontSize, OmiType.footnote.fontSize);
    expect(label.style!.color, OmiColors.textTertiary);
    expect(tester.getTopLeft(find.byWidget(label)).dy, lessThan(tester.getTopLeft(find.byWidget(words)).dy));
  });

  testWidgets('words still being revised are the same grey, and a line with no time has no label', (tester) async {
    await _pump(tester, const LivePreviewLine(id: 'b', text: 'maybe San', isFinal: false));

    final words = tester.widget<RichText>(find.text('maybe San', findRichText: true));
    expect(words.text.style!.color, OmiColors.textTertiary);
    expect(find.byType(Text), findsNothing);
  });

  test('the time shows where the clock minute changes, as a saved line labels only the start of a turn', () {
    LivePreviewLine at(int minute, int second) => LivePreviewLine(
        id: '$minute$second', text: 'x', isFinal: true, startedAt: DateTime(2026, 11, 28, 13, minute, second));

    expect(LiveWordsSavedLine.startsMinute(at(1, 5), null), isTrue);
    expect(LiveWordsSavedLine.startsMinute(at(1, 40), at(1, 5)), isFalse);
    expect(LiveWordsSavedLine.startsMinute(at(2, 1), at(1, 59)), isTrue);
    expect(
        LiveWordsSavedLine.startsMinute(const LivePreviewLine(id: 'n', text: 'x', isFinal: true), at(1, 5)), isFalse);
  });
}
