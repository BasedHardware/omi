import 'package:flutter/rendering.dart' show ScrollCacheExtent;
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/conversations/home/home_row_render_observer.dart';

void main() {
  testWidgets('a cached sliver row only counts after it scrolls into the viewport', (tester) async {
    var seen = false;
    final scroll = ScrollController();
    await tester.pumpWidget(Directionality(
      textDirection: TextDirection.ltr,
      child: ListView(
        controller: scroll,
        scrollCacheExtent: const ScrollCacheExtent.pixels(300),
        children: [
          const SizedBox(height: 650),
          HomeRowRenderObserver(
            shouldObserve: () => !seen,
            onComposited: () => seen = true,
            child: const SizedBox(height: 100),
          ),
        ],
      ),
    ));

    expect(find.byType(HomeRowRenderObserver, skipOffstage: false), findsOneWidget);
    expect(seen, isFalse);
    scroll.jumpTo(100);
    await tester.pump();
    expect(seen, isTrue);
    await tester.pumpWidget(const SizedBox.shrink());
    scroll.dispose();
  });

  testWidgets('a row in an inactive IndexedStack tab only counts when the tab shows', (tester) async {
    var seen = false;
    final row = HomeRowRenderObserver(
      shouldObserve: () => !seen,
      onComposited: () => seen = true,
      child: const SizedBox(width: 50, height: 50),
    );
    Widget tabs(int current) => Directionality(
          textDirection: TextDirection.ltr,
          child: IndexedStack(index: current, children: [const SizedBox.shrink(), row]),
        );

    await tester.pumpWidget(tabs(0));
    expect(seen, isFalse);
    await tester.pumpWidget(tabs(1));
    expect(seen, isTrue);
  });
}
