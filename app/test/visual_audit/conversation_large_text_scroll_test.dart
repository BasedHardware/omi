// At the largest text size the title and chips fill a small phone. A failed summary can be retried only
// if a drag that starts on them scrolls the page, "Try Again" included.
import 'dart:io';
import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';

import '../../integration_test/visual_audit/harness.dart';
import '../../integration_test/visual_audit/registry.dart';

void main() {
  setUpAll(() async {
    HttpOverrides.global = LoopbackOnly();
    await loadAuditFonts();
  });

  testWidgets('a drag from the title brings a failed summary\'s Try Again into reach', (tester) async {
    var reachable = false;
    await runAuditVariant(
      tester,
      auditSuite,
      auditSuite.scenarios.singleWhere((scenario) => scenario.id == 'states-conversation-failed'),
      const AuditVariant('large-text', size: Size(320, 568), textScale: 3.1),
      inspect: (step, surface) async {
        if (!step.endsWith('-summary')) return const [];
        for (var drags = 0; drags < 6 && !reachable; drags++) {
          await tester.dragFrom(const Offset(120, 110), const Offset(0, -90));
          await tester.pump(const Duration(milliseconds: 400));
          reachable = find.text('Try Again').hitTestable().evaluate().isNotEmpty;
        }
        return const [];
      },
    );
    expect(reachable, isTrue);
  });
}
