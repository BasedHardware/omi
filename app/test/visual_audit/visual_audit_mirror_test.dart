// Right to left, a page is its left-to-right self in a mirror: every text starts as far from its side
// of the screen. A hard-coded left or right inset breaks that and pushes text against its border.
import 'dart:io';
import 'dart:ui';

import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

import '../../integration_test/visual_audit/harness.dart';
import '../../integration_test/visual_audit/registry.dart';

const _scenarios = [
  'settings-people',
  'speaker-labels-scope',
  'speaker-labels-tag-outcome',
  'tasks-indented',
];

/// English drawn right to left puts its closing punctuation first, which moves a line by a character.
const _punctuation = 7.5;

/// How far each text on screen starts from the side reading starts at, by step and words.
Future<Map<String, double>> _startInsets(WidgetTester tester, String id, {required bool rtl}) async {
  final insets = <String, double>{};
  await runAuditVariant(
    tester,
    auditSuite,
    auditSuite.scenarios.singleWhere((scenario) => scenario.id == id),
    AuditVariant(rtl ? 'rtl' : 'ltr', rtl: rtl),
    inspect: (step, surface) async {
      // A page still under the current one has slid aside, in opposite directions.
      bool onTop(RenderParagraph node) => tester
          .hitTestOnBinding(node.localToGlobal(node.size.center(Offset.zero)))
          .path
          .any((entry) => entry.target == node);

      void visit(RenderObject node) {
        if (node is RenderParagraph && node.hasSize && node.attached) {
          final words = node.text.toPlainText(includePlaceholders: false).trim();
          final boxes = node.getBoxesForSelection(TextSelection(baseOffset: 0, extentOffset: words.length));
          if (words.isNotEmpty && boxes.isNotEmpty && onTop(node)) {
            final x = [
              for (final box in boxes)
                for (final edge in [box.left, box.right]) node.localToGlobal(Offset(edge, 0), ancestor: surface).dx,
            ]..sort();
            insets.putIfAbsent('$step: $words', () => rtl ? surface.size.width - x.last : x.first);
          }
        }
        node.visitChildren(visit);
      }

      visit(surface);
      return const [];
    },
  );
  return insets;
}

void main() {
  setUpAll(() async {
    HttpOverrides.global = LoopbackOnly();
    await loadAuditFonts();
  });

  for (final id in _scenarios) {
    testWidgets('$id is mirrored right to left', (tester) async {
      final ltr = await _startInsets(tester, id, rtl: false);
      final rtl = await _startInsets(tester, id, rtl: true);

      final moved = {
        for (final MapEntry(key: text, value: inset) in ltr.entries)
          if (rtl[text] case final mirrored? when (mirrored - inset).abs() > _punctuation)
            text: '$inset, right to left $mirrored',
      };
      expect(rtl, isNotEmpty);
      expect(moved, isEmpty);
    });
  }
}
