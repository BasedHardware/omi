import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/voice_profile/live_transcript_box.dart';
import 'package:omi/ui/ui.dart';

void main() {
  test('demo capture includes its fixed conversation id', () async {
    final capture = DemoActivationCapture(
      script: 'hello there',
      result: const ActivationResult(transcript: 'hello there'),
    );

    expect((await capture.finish()).conversationId, 'demo-first-memory');
  });

  Widget app(ValueListenable<String> text) => MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: Scaffold(
          body: LiveTranscriptBox(
            text: text,
            level: ValueNotifier(0.0),
            listening: true,
            source: 'Listening through your Omi',
          ),
        ),
      );

  testWidgets('shows live words', (tester) async {
    await tester.pumpWidget(app(ValueNotifier('I have a meeting tomorrow.')));

    expect(find.text('I have a meeting tomorrow.'), findsOneWidget);
  });

  testWidgets('shows the existing empty placeholder', (tester) async {
    await tester.pumpWidget(app(ValueNotifier('')));

    expect(find.text('Listening through your Omi'), findsOneWidget);
    expect(find.text('Your words show up here as you talk.'), findsOneWidget);
  });
}
