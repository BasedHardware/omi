import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/conversation_detail/widgets/summary_selection_handles.dart';

/// The Summary tab's shape: a selectable list inside a tab view that swipes sideways. A drag that
/// starts in a handle's grab area, off its painted strip, must move the handle.
void main() {
  Future<({String? before, String? after, double tabOffset, double scrolled})> dragEndHandle(
    WidgetTester tester, {
    required TextSelectionControls? controls,
    required Offset by,
  }) async {
    final scroll = ScrollController();
    addTearDown(scroll.dispose);
    String? selected;
    late TabController tabs;
    final text = List.generate(60, (i) => 'alpha bravo charlie delta echo foxtrot golf hotel $i').join('\n');
    await tester.pumpWidget(MaterialApp(
      home: DefaultTabController(
        length: 2,
        child: Builder(builder: (context) {
          tabs = DefaultTabController.of(context);
          return Scaffold(
            body: TabBarView(children: [
              SelectionArea(
                selectionControls: controls,
                onSelectionChanged: (content) => selected = content?.plainText,
                child: CustomScrollView(controller: scroll, slivers: [
                  const SliverToBoxAdapter(child: SizedBox(height: 200)),
                  SliverToBoxAdapter(child: Text(text)),
                ]),
              ),
              const Text('second'),
            ]),
          );
        }),
      ),
    ));
    final hold = await tester.startGesture(tester.getTopLeft(find.byType(Text).first) + const Offset(60, 30));
    for (var i = 0; i < 8; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    await hold.up();
    await tester.pumpAndSettle();
    final before = selected;
    final handles = find.byWidgetPredicate((widget) =>
        widget is RawGestureDetector &&
        widget.gestures.length == 1 &&
        widget.gestures.containsKey(PanGestureRecognizer));
    expect(handles, findsNWidgets(2));
    final grabArea = tester.getRect(handles.last);
    final drag = await tester.startGesture(grabArea.bottomRight - const Offset(5, 5));
    for (var i = 0; i < 12; i++) {
      await drag.moveBy(by / 12);
      await tester.pump(const Duration(milliseconds: 16));
    }
    final result = (before: before, after: selected, tabOffset: tabs.offset, scrolled: scroll.offset);
    await drag.up();
    await tester.pumpAndSettle();
    return result;
  }

  for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
    for (final drag in {'sideways': const Offset(-120, 0), 'down': const Offset(0, 120)}.entries) {
      testWidgets('a ${drag.key} drag on a handle extends the selection on $platform', (tester) async {
        debugDefaultTargetPlatformOverride = platform;
        final result = await dragEndHandle(tester, controls: solidGrabSelectionControls(), by: drag.value);
        debugDefaultTargetPlatformOverride = null;
        expect(result.before, 'alpha');
        expect(result.after, isNot('alpha'));
        expect(result.tabOffset, 0);
        expect(result.scrolled, 0);
      });
    }
  }

  // Why the controls exist: with Flutter's own handles the page takes the same drag.
  testWidgets('the default handles lose a sideways drag to the tab swipe', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    final result = await dragEndHandle(tester, controls: null, by: const Offset(-120, 0));
    debugDefaultTargetPlatformOverride = null;
    expect(result.after, 'alpha');
    expect(result.tabOffset, isNot(0));
  });

  test('no touch handles on desktop', () {
    debugDefaultTargetPlatformOverride = TargetPlatform.macOS;
    expect(solidGrabSelectionControls(), isNull);
    debugDefaultTargetPlatformOverride = null;
  });
}
