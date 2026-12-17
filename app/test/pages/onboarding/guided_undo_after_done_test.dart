import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/guided_first_memory/first_memory_results.dart';
import 'package:omi/pages/onboarding/guided_first_memory/guided_first_memory_step.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_intro_screen.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_step_scaffold.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/providers/memories_provider.dart';

import '../../helpers/render_shells.dart';

// A memory deleted on the saved screen, then Done at once: "Memory deleted · Undo" is still showing on
// the screens that follow. It must never cover their buttons, and Undo must keep working there.

class _Capture implements ActivationCapture {
  final live = ValueNotifier('');
  final _level = ValueNotifier(0.0);
  @override
  bool get usesDevice => true;
  @override
  ValueListenable<String> get liveText => live;
  @override
  ValueListenable<String> get heardText => live;
  @override
  ValueListenable<double> get level => _level;
  @override
  Future<ActivationStart> start() async => ActivationStart.listening;
  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async =>
      ActivationResult(transcript: live.value, conversationId: 'conv-1');
  @override
  Future<void> cancel() async {}
}

class _Source implements GuidedMemorySource {
  _Source(this.memories);
  final List<Memory> memories;
  @override
  Future<GuidedMemoryLookup> memoriesFor({required DateTime since, String? conversationId}) async =>
      GuidedMemoryLookup(ok: true, memories: memories);
}

Memory _memory(String id, String content) => Memory(
      id: id,
      uid: 'reader',
      content: content,
      category: MemoryCategory.interesting,
      createdAt: DateTime.utc(2026, 12, 12, 9),
      updatedAt: DateTime.utc(2026, 12, 12, 9),
      conversationId: 'conv-1',
      visibility: MemoryVisibility.private,
    );

enum _Next { survey, tools, home }

/// The steps in the order and shell the pocket flow shows them.
class _Flow extends StatefulWidget {
  const _Flow({super.key, required this.capture, required this.memories, required this.tutorial});

  final _Capture capture;
  final List<Memory> memories;
  final bool tutorial;

  @override
  State<_Flow> createState() => _FlowState();
}

class _FlowState extends State<_Flow> {
  _Next? at;

  Future<void> _leaveGuided() async {
    if (widget.tutorial) {
      await Navigator.of(context).push(MaterialPageRoute<void>(
        builder: (context) => Scaffold(
          body: SafeArea(child: OnboardingIntroScreen(onStart: () => Navigator.of(context).pop())),
        ),
      ));
    }
    setState(() => at = _Next.survey);
  }

  @override
  Widget build(BuildContext context) => OnboardingStepShell(
        child: KeyedSubtree(
          key: ValueKey(at),
          child: switch (at) {
            null => GuidedFirstMemoryStep(
                deviceConnected: true,
                capture: widget.capture,
                memorySource: _Source(widget.memories),
                onDone: ({required bool made}) => _leaveGuided(),
              ),
            _Next.survey => FoundOmiWidget(
                goNext: () => setState(() => at = _Next.tools),
                saveSource: (_) async => true,
              ),
            _Next.tools => AiToolsStep(goNext: () => setState(() => at = _Next.home)),
            _ => const SizedBox(),
          },
        ),
      );
}

void main() {
  late MemoriesProvider memories;
  late List<String> deleted;
  var online = true;
  final flow = GlobalKey<_FlowState>();

  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'reader';
    SharedPreferencesUtil().givenName = 'Sam';
    deleted = [];
    online = true;
    memories = MemoriesProvider(deleteMemoryRequest: (id) async {
      if (!online) return false;
      deleted.add(id);
      return true;
    });
  });
  tearDown(() => memories.dispose());

  AppLocalizations l10n(WidgetTester tester) =>
      AppLocalizations.of(tester.element(find.byType(_Flow, skipOffstage: false)));
  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 8; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  Future<void> tap(WidgetTester tester, Finder finder) async {
    await tester.ensureVisible(finder);
    await tester.pump();
    await tester.tap(finder);
    await tester.pump();
  }

  /// Answers the questions, deletes the first memory and taps Done while Undo is showing.
  Future<void> deleteThenDone(
    WidgetTester tester, {
    Size size = const Size(393, 852),
    double scale = 1,
    double homeBar = 0,
    bool onlyOne = false,
    bool tutorial = false,
    bool deleteBoth = false,
    bool quick = false,
    bool stopAfterDelete = false,
  }) async {
    tester.view.physicalSize = size * 3;
    tester.view.devicePixelRatio = 3;
    tester.view.padding = FakeViewPadding(bottom: homeBar * 3);
    tester.view.viewPadding = FakeViewPadding(bottom: homeBar * 3);
    tester.platformDispatcher.textScaleFactorTestValue = scale;
    addTearDown(tester.view.reset);
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    final capture = _Capture();
    await tester.pumpWidget(ChangeNotifierProvider<MemoriesProvider>.value(
      value: memories,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: _Flow(
          key: flow,
          capture: capture,
          tutorial: tutorial,
          memories: [_memory('m1', 'You like to be called Sam'), if (!onlyOne) _memory('m2', 'Call the plumber')],
        ),
      ),
    ));
    await tester.pump();
    await tap(tester, find.text(l10n(tester).guidedFirstMemoryLetsGo));
    capture.live.value = 'You can call me Sam.';
    await tester.pump();
    final next = find.byKey(const Key('guided_first_memory_next'));
    await tap(tester, next);
    await tap(tester, find.byKey(const Key('guided_first_memory_help_tasks')));
    await tap(tester, next);
    capture.live.value = 'You can call me Sam. I need to call the plumber.';
    await tester.pump();
    await tap(tester, next);
    await settle(tester);
    for (final id in ['m1', if (deleteBoth) 'm2']) {
      await tap(tester, find.byKey(ValueKey('guided_first_memory_edit_$id')));
      await settle(tester);
      if (stopAfterDelete) {
        // As on a phone: the sheet's field has the keyboard up.
        tester.view.viewInsets = const FakeViewPadding(bottom: 336 * 3);
        tester.view.padding = FakeViewPadding.zero;
        await settle(tester);
      }
      await tester.tap(find.bySemanticsLabel(l10n(tester).deleteMemory));
      if (!quick) await settle(tester);
    }
    if (quick) {
      // Straight to Done, under the closing sheet.
      await tester.pump(const Duration(milliseconds: 20));
      flow.currentState!._leaveGuided();
      await settle(tester);
      return;
    }
    expect(find.text(l10n(tester).memoryDeleted), findsOneWidget);
    if (stopAfterDelete) return;
    await tester.tap(find.byKey(const Key('guided_first_memory_primary')));
    await settle(tester);
  }

  Rect bar(WidgetTester tester) => tester
      .getRect(find.ancestor(of: find.text(l10n(tester).memoryDeleted).last, matching: find.byType(Material)).first);

  /// The bar is on screen, whole, and clear of [button]: above the whole card where there is room (so
  /// it covers nothing), otherwise just above the buttons.
  void expectBarAbove(WidgetTester tester, Finder button) {
    final rect = bar(tester);
    final top = tester.getRect(button).top;
    expect(rect.bottom, lessThanOrEqualTo(top), reason: 'the bar covers the button');
    expect(rect.top, greaterThanOrEqualTo(0), reason: 'the bar leaves the screen');
    final card = find.ancestor(of: button, matching: find.byType(OnboardingCard));
    final cardTop = card.evaluate().isEmpty ? top : tester.getRect(card).top;
    final gap = rect.bottom <= cardTop ? cardTop - rect.bottom : top - rect.bottom;
    expect(gap, lessThan(48), reason: 'the bar floats far from where it belongs');
  }

  Future<void> outliveUndo(WidgetTester tester) async {
    for (var i = 0; i < 14; i++) {
      await tester.pump(const Duration(milliseconds: 500));
    }
  }

  Future<void> close(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 1));
  }

  final continueButton = find.byKey(const Key('found_omi_continue'));
  final skipButton = find.byKey(const Key('found_omi_skip'));

  for (final (name, size, scale, homeBar) in const [
    ('usual phone', Size(393, 852), 1.0, 0.0),
    ('phone with a home bar', Size(393, 852), 1.0, 34.0),
    ('small phone', Size(375, 667), 1.0, 0.0),
    ('small phone, large text', Size(375, 667), 2.0, 0.0),
    ('Android phone', Size(412, 915), 1.0, 24.0),
  ]) {
    testWidgets('pick an answer, then Continue works while Undo is showing ($name)', (tester) async {
      await deleteThenDone(tester, size: size, scale: scale, homeBar: homeBar);
      expect(flow.currentState!.at, _Next.survey);
      await tap(tester, find.text(l10n(tester).tiktok));
      expect(find.text(l10n(tester).memoryDeleted), findsOneWidget);
      expectBarAbove(tester, continueButton);
      await tester.tapAt(tester.getCenter(continueButton));
      await settle(tester);
      expect(flow.currentState!.at, _Next.tools);
      expect(deleted, isEmpty, reason: 'moving on is not an answer to Undo');
      expectBarAbove(tester, find.byKey(const Key('ai_tools_none')));
      await outliveUndo(tester);
      expect(find.text(l10n(tester).memoryDeleted), findsNothing);
      expect(deleted, ['m1']);
      await close(tester);
    });
  }

  testWidgets('after deleting the last memory too, Skip works while Undo is showing', (tester) async {
    await deleteThenDone(tester, onlyOne: true);
    expectBarAbove(tester, continueButton);
    await tester.tapAt(tester.getCenter(skipButton));
    await settle(tester);
    expect(flow.currentState!.at, _Next.tools);
    await outliveUndo(tester);
    expect(deleted, ['m1']);
    await close(tester);
  });

  testWidgets('Undo on the next screen keeps the memory, and the bar does not come back', (tester) async {
    await deleteThenDone(tester);
    await tester.tap(find.text(l10n(tester).undo));
    await tester.tapAt(tester.getCenter(skipButton)); // at once, while the bar is still leaving
    await settle(tester);
    expect(flow.currentState!.at, _Next.tools);
    expect(find.text(l10n(tester).memoryDeleted), findsNothing);
    await outliveUndo(tester);
    expect(deleted, isEmpty);
    await close(tester);
  });

  testWidgets('moving on never stretches Undo past the moment Omi deletes for good', (tester) async {
    await deleteThenDone(tester); // about 1.6 s of the bar's 5 s
    await tester.pump(const Duration(milliseconds: 2400));
    await tester.tapAt(tester.getCenter(skipButton)); // about 4 s: the bar moves once more
    await settle(tester);
    expect(flow.currentState!.at, _Next.tools);
    for (var i = 0; i < 40; i++) {
      await tester.pump(const Duration(milliseconds: 100));
      final showing = find.text(l10n(tester).memoryDeleted).evaluate().isNotEmpty;
      if (showing) expect(deleted, isEmpty, reason: 'an Undo is offered for a memory already gone');
    }
    expect(find.text(l10n(tester).memoryDeleted), findsNothing, reason: 'the bar outstays its 5 s');
    expect(deleted, ['m1']);
    await close(tester);
  });

  for (final answer in ['Google Search', 'Other']) {
    testWidgets('the last answers are free too: $answer can be picked while Undo is showing', (tester) async {
      await deleteThenDone(tester);
      final tile = find.text(answer);
      expect(bar(tester).overlaps(tester.getRect(tile)), isFalse);
      await tester.tapAt(tester.getCenter(tile));
      await tester.pump();
      final tiles = find.ancestor(
          of: tile, matching: find.byWidgetPredicate((w) => w is Semantics && w.properties.selected == true));
      expect(tiles, findsWidgets);
      expect(find.text(l10n(tester).memoryDeleted), findsOneWidget);
      await outliveUndo(tester);
      await close(tester);
    });
  }

  testWidgets('a delete that fails says so after Undo, never in its place, and clear of the buttons', (tester) async {
    online = false;
    await deleteThenDone(tester, deleteBoth: true);
    // The first delete was sent when the second took its place, and failed at once.
    final failed = find.text(l10n(tester).failedToDeleteItems);
    expect(find.text(l10n(tester).memoryDeleted), findsOneWidget);
    expect(failed, findsNothing);
    await tester.tapAt(tester.getCenter(skipButton));
    await settle(tester);
    expect(find.text(l10n(tester).memoryDeleted), findsOneWidget, reason: 'the Undo still open is the one showing');
    expectBarAbove(tester, find.byKey(const Key('ai_tools_none')));
    var sawFailure = false;
    for (var i = 0; i < 80; i++) {
      await tester.pump(const Duration(milliseconds: 100));
      if (failed.evaluate().isEmpty) continue;
      sawFailure = true;
      expect(find.text(l10n(tester).memoryDeleted), findsNothing);
    }
    expect(sawFailure, isTrue);
    final error = find.ancestor(of: failed, matching: find.byType(Material)).first;
    expect(tester.getRect(error).bottom, lessThanOrEqualTo(tester.getRect(find.byKey(const Key('ai_tools_none'))).top));
    await outliveUndo(tester);
    await outliveUndo(tester);
    await outliveUndo(tester);
    expect(find.text(l10n(tester).memoryDeleted), findsNothing, reason: 'a used-up Undo never comes back');
    await close(tester);
  });

  testWidgets('Done tapped while the bar is still sliding in: it moves once it is in', (tester) async {
    await deleteThenDone(tester, quick: true);
    expectBarAbove(tester, continueButton);
    await outliveUndo(tester);
    expect(find.text(l10n(tester).memoryDeleted), findsNothing);
    expect(deleted, ['m1']);
    await close(tester);
  });

  testWidgets('deleting with the Edit keyboard up: the bar is whole, above Done, and stays put as the keyboard closes',
      (tester) async {
    await deleteThenDone(tester, homeBar: 34, stopAfterDelete: true);
    final done = find.byKey(const Key('guided_first_memory_primary'));
    expect(tester.takeException(), isNull);
    // The keyboard slides away with the sheet.
    for (final height in [240.0, 120.0, 0.0]) {
      tester.view.viewInsets = FakeViewPadding(bottom: height * 3);
      if (height == 0) tester.view.padding = const FakeViewPadding(bottom: 34 * 3);
      await tester.pump(const Duration(milliseconds: 80));
      expect(tester.takeException(), isNull);
    }
    final place = bar(tester);
    expect(place.bottom, lessThanOrEqualTo(tester.getRect(done).top));
    expect(tester.getRect(done).top - place.bottom, lessThan(48));
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 50));
      expect(bar(tester), place, reason: 'the bar blinks or moves on the saved screen');
    }
    await tester.tapAt(tester.getCenter(done));
    await settle(tester);
    expectBarAbove(tester, continueButton);
    await outliveUndo(tester);
    expect(deleted, ['m1']);
    await close(tester);
  });

  testWidgets('the keyboard is up on the survey when the reader skips: the bar stays by the card', (tester) async {
    await deleteThenDone(tester, homeBar: 34);
    await tester.tapAt(tester.getCenter(find.text('Other')));
    await tester.pump();
    tester.view.viewInsets = const FakeViewPadding(bottom: 300 * 3);
    tester.view.padding = FakeViewPadding.zero;
    await settle(tester);
    // Still on the survey: above the buttons, which themselves sit above the keyboard.
    final open = bar(tester);
    final buttons = tester.getRect(continueButton).top;
    expect(open.bottom, lessThanOrEqualTo(buttons));
    expect(buttons - open.bottom, lessThan(48));
    expect(tester.getRect(skipButton).bottom, lessThanOrEqualTo(tester.view.physicalSize.height / 3 - 300));
    await tester.pump();
    await tester.tapAt(tester.getCenter(skipButton));
    await settle(tester);
    expect(flow.currentState!.at, _Next.tools);
    expectBarAbove(tester, find.byKey(const Key('ai_tools_none')));
    await outliveUndo(tester);
    await close(tester);
  });

  testWidgets('Undo tapped after the bar moved up brings the memory back', (tester) async {
    await deleteThenDone(tester);
    expectBarAbove(tester, continueButton);
    expect(memories.memories.where((m) => m.id == 'm1'), isEmpty);
    await tester.tap(find.text(l10n(tester).undo));
    await outliveUndo(tester);
    expect(find.text(l10n(tester).memoryDeleted), findsNothing);
    expect(deleted, isEmpty);
    expect(flow.currentState!.at, _Next.survey, reason: 'Undo does not move the reader');
    await close(tester);
  });

  testWidgets('the Omi button tutorial opens first: Get Started works while Undo is showing', (tester) async {
    await deleteThenDone(tester, tutorial: true, homeBar: 34);
    final start = find.byType(OnboardingContinueButton);
    expectBarAbove(tester, start);
    await tester.tapAt(tester.getCenter(start));
    await settle(tester);
    await settle(tester);
    expect(flow.currentState!.at, _Next.survey);
    expectBarAbove(tester, continueButton);
    await outliveUndo(tester);
    expect(deleted, ['m1']);
    await close(tester);
  });
}
