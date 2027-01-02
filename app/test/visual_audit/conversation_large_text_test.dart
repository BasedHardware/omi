// At the largest text size the title and chips fill a small phone. A failed summary can be retried only
// if a drag that starts on them scrolls the page, "Try Again" included.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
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
        final tabs = tester.getRect(find.byKey(const Key('conversation_tab_summary')));
        final fade = tester.getRect(find.byKey(const ValueKey('detail_bar_backdrop')));
        expect(tabs.bottom, lessThanOrEqualTo(fade.top), reason: 'the tabs open above the footer fade');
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

  for (final id in ['conversation-detail-partial-audio', 'conversation-detail-local-audio-missing']) {
    testWidgets('$id: what the player says fits the player', (tester) async {
      final labels = <double>[];
      await runAuditVariant(
        tester,
        auditSuite,
        auditSuite.scenarios.singleWhere((scenario) => scenario.id == id),
        const AuditVariant('large-text', size: Size(320, 568), textScale: 3.1),
        inspect: (step, surface) async {
          final row = find.ancestor(of: find.byKey(const Key('detail_audio_waveform')), matching: find.byType(Row));
          final texts = find.descendant(of: row.first, matching: find.byType(RichText));
          labels.addAll(tester.renderObjectList<RenderParagraph>(texts).map((text) => text.size.height));
          return const [];
        },
      );
      expect(labels, isNotEmpty);
      expect(labels, everyElement(lessThanOrEqualTo(48)), reason: 'the player is 56 high');
    });
  }
}
