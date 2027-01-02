import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/settings/integration_row.dart';
import 'package:omi/ui/ui.dart';

void main() {
  tearDown(() => OmiColors.active = OmiPalette.light);

  Future<void> pump(WidgetTester tester, OmiPalette palette, Widget child) {
    OmiColors.active = palette;
    return tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: Center(child: child)),
      ),
    );
  }

  testWidgets('a disabled button in the omi.me look hides the page behind it', (tester) async {
    await pump(tester, OmiPalette.fresh, const OmiButton(label: 'Submit App', onPressed: null));
    final style = tester.widget<TextButton>(find.byType(TextButton)).style!;
    expect(style.backgroundColor!.resolve({})!.a, 1);
  });

  testWidgets('the Connect label in Integrations is a pill in the omi.me look only', (tester) async {
    BorderRadiusGeometry? radius() {
      final box = tester.widget<Container>(
        find.ancestor(of: find.text('Connect'), matching: find.byType(Container)).first,
      );
      return (box.decoration as BoxDecoration).borderRadius;
    }

    await pump(tester, OmiPalette.fresh, const IntegrationRow(title: 'ChatGPT', action: 'Connect'));
    expect(radius(), OmiRadius.pillAll);
    await pump(tester, OmiPalette.dark, IntegrationRow(key: UniqueKey(), title: 'ChatGPT', action: 'Connect'));
    expect(radius(), OmiRadius.mdAll);
  });

  test('cards lose their outline in the omi.me look only', () {
    OmiColors.active = OmiPalette.fresh;
    expect(OmiColors.cardOutline, isNull);
    for (final palette in [OmiPalette.light, OmiPalette.dark]) {
      OmiColors.active = palette;
      expect(OmiColors.cardOutline, isNotNull);
    }
  });
}
