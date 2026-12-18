// Renders the production playback failure controls at phone width.
// The optional golden capture uses the dark app palette and the SDK fonts.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/backend/http/api/audio.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import '../helpers/conversation_audio_bar_fixture.dart';

void main() {
  setUp(PlatformManager.initializeForLocalHarness);
  testWidgets('dark playback retry surface', (tester) async {
    final previous = OmiColors.active;
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    addTearDown(() => OmiColors.active = previous);
    if (const bool.fromEnvironment('RENDER_UI_EVIDENCE')) {
      const fontPath = String.fromEnvironment('EVIDENCE_FONT');
      final bytes = File(fontPath).readAsBytesSync();
      final loader = FontLoader('Roboto')..addFont(Future.value(ByteData.sublistView(bytes)));
      await loader.load();
      final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List<dynamic>;
      for (final entry in manifest) {
        final family = FontLoader(entry['family'] as String);
        for (final font in entry['fonts']) {
          family.addFont(rootBundle.load(font['asset'] as String));
        }
        await family.load();
      }
      await tester.binding.setSurfaceSize(const Size(390, 180));
      addTearDown(() => tester.binding.setSurfaceSize(null));
    }
    final theme = buildOmiTheme(brightness: Brightness.dark).copyWith(platform: TargetPlatform.iOS);
    await pumpPlaybackBar(tester, (_) async => ApiSuccess(AudioUrlsResponse(files: [])), theme: theme);
    await tester.tap(find.bySemanticsLabel('Play'));
    await tester.pumpAndSettle();
    expect(find.text('Try Again'), findsOneWidget);
    if (const bool.fromEnvironment('RENDER_UI_EVIDENCE')) {
      await expectLater(
          find.byType(Scaffold),
          matchesGoldenFile(
            '../../../.agent-artifacts/ui-evidence/convo-detail/001-mobile-ios-playback-retry.png',
          ));
    }
  });
}
