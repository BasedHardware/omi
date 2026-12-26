import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/widgets/footer_glass.dart';

/// A page's frosted controls share one read of the page when the page puts them in one group.
void main() {
  Widget page() => const Column(
        children: [
          FooterGlassSurface(height: 40, circle: true, child: Icon(Icons.settings)),
          Spacer(),
          Row(
            children: [
              FooterGlassSurface(height: 56, circle: true, child: Icon(Icons.pause)),
              Expanded(child: FooterGlassSurface(height: 56, child: Text('Ask'))),
            ],
          ),
        ],
      );

  Future<Set<BackdropKey?>> keys(WidgetTester tester, Widget child) async {
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: child)));
    return tester
        .renderObjectList<RenderBackdropFilter>(find.byType(BackdropFilter))
        .map((filter) => filter.backdropKey)
        .toSet();
  }

  testWidgets('one group serves a top bar and a footer together', (tester) async {
    final shared = await keys(tester, FooterGlassGroup(child: page()));
    expect(find.byType(BackdropFilter), findsNWidgets(3));
    expect(shared, hasLength(1));
    expect(shared.single, isNotNull);
  });

  testWidgets('controls outside a group each read the page for themselves', (tester) async {
    final alone = await keys(tester, page());
    expect(find.byType(BackdropFilter), findsNWidgets(3));
    expect(alone, {null});
  });
}
