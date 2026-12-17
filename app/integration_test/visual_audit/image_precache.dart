// Shared image precaching for headless Flutter renders (visual audit and unit render tests).
// Keeps only Flutter SDK imports so visual_audit/harness.dart stays safe when copied over older
// compat revisions.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// Decodes every [Image] widget and [BoxDecoration.image] (such as onboarding backgrounds)
/// currently mounted in the tree so PNG capture never writes blank image slots.
Future<void> precacheRenderImages(WidgetTester tester) async {
  await tester.runAsync(() async {
    for (final element in find.byType(Image).evaluate()) {
      try {
        await precacheImage((element.widget as Image).image, element);
      } catch (_) {}
    }
    for (final element in find.byType(DecoratedBox).evaluate()) {
      final decoration = (element.widget as DecoratedBox).decoration;
      if (decoration is BoxDecoration && decoration.image != null) {
        try {
          await precacheImage(decoration.image!.image, element);
        } catch (_) {}
      }
    }
  });
  await tester.pump();
}
