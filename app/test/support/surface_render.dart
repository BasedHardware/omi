import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/render_shells.dart';

/// Folder for review PNGs of a widget test's screen; empty (the default) writes nothing and loads no fonts.
/// `flutter test --dart-define=OMI_RENDER_OUTPUT=<dir> <test>` (or legacy `SURFACE_RENDER_OUTPUT=<dir>`).
const _legacySurfaceRenderOutput = String.fromEnvironment('SURFACE_RENDER_OUTPUT');
const surfaceRenderOutput = _legacySurfaceRenderOutput != '' ? _legacySurfaceRenderOutput : omiRenderOutput;

/// Real fonts for readable PNGs; only when [surfaceRenderOutput] is set, so text metrics stay unchanged otherwise.
Future<void> loadSurfaceRenderFonts() async {
  if (surfaceRenderOutput.isEmpty) return;
  await loadFonts();
}

/// Writes the whole test view as `<name>.png` under [surfaceRenderOutput].
Future<void> writeSurfaceRender(WidgetTester tester, String name) async {
  if (surfaceRenderOutput.isEmpty) return;
  await precacheRenderImages(tester);
  await tester.runAsync(() async {
    final boundary = find.byType(RepaintBoundary).evaluate().first.renderObject! as RenderRepaintBoundary;
    final image = await boundary.toImage(pixelRatio: 2);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    image.dispose();
    await Directory(surfaceRenderOutput).create(recursive: true);
    await File('$surfaceRenderOutput/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
  });
}
