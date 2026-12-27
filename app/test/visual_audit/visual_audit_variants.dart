// Draws every registered visual audit scenario as other people's phones show it, and fails on what
// they would call broken: text or rows that do not fit, words cut by the box around them, text nearly
// the colour of its background. A screen added to the registry is covered without touching this file.
//
// To look at the pictures from both batches of each variant:
//   VISUAL_AUDIT_OUT=/tmp/audit flutter test test/visual_audit/
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../integration_test/visual_audit/harness.dart';
import '../../integration_test/visual_audit/image_precache.dart';
import '../../integration_test/visual_audit/layout_checks.dart';
import '../../integration_test/visual_audit/registry.dart';
import 'visual_audit_batches.dart';

/// The smallest phone the app supports.
const smallPhone = Size(320, 568);

const largeText = AuditVariant('large-text', size: smallPhone, textScale: 3.1);
const lightRtl = AuditVariant('light-rtl', size: smallPhone, light: true, rtl: true);

void drawScreensAs(AuditVariant variant, AuditBatch batch) {
  final out = Platform.environment['VISUAL_AUDIT_OUT'];

  setUpAll(() async {
    HttpOverrides.global = LoopbackOnly();
    await loadAuditFonts();
  });

  for (final scenario in batch.scenarios) {
    testWidgets(scenario.id, (tester) async {
      final result = await runAuditVariant(tester, auditSuite, scenario, variant, inspect: (step, surface) async {
        if (out != null) await precacheRenderImages(tester);
        final contrast = await tester.runAsync(() async {
          final image = await surface.toImage();
          final problems = textContrastProblems(surface, (await image.toByteData())!, image.width);
          if (out != null) {
            final png = (await image.toByteData(format: ui.ImageByteFormat.png))!;
            File('$out/${variant.name}/$step.png')
              ..createSync(recursive: true)
              ..writeAsBytesSync(png.buffer.asUint8List());
          }
          image.dispose();
          return problems;
        });
        return [...textLayoutProblems(surface), ...contrast!];
      });

      expect(result.problems, isEmpty, reason: '${scenario.page} in ${variant.name}');
      expect(result.steps, isNotEmpty, reason: 'nothing was drawn: ${result.stopped}');
    });
  }
}
