import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/settings/widgets/usage/usage_stat_tile.dart';

void main() {
  testWidgets('a usage tile names its figure in full at the largest text size', (tester) async {
    await tester.pumpWidget(const MaterialApp(
      home: MediaQuery(
        data: MediaQueryData(size: Size(320, 568), textScaler: TextScaler.linear(3.1)),
        child: Center(
          child: SizedBox(
            width: 136,
            height: 200,
            child: UsageStatTile(label: 'Listening', value: '40m', exactValue: '40 minutes', color: Colors.blue),
          ),
        ),
      ),
    ));
    expect(tester.renderObject<RenderParagraph>(find.text('Listening')).didExceedMaxLines, isFalse);
    expect(tester.takeException(), isNull);
  });
}
