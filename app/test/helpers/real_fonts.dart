import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';

import 'sfpro_font_fixtures.dart';

/// Loads the app's bundled fonts, SF Pro (the fixture) under the names iOS uses, and the pinned
/// Flutter Roboto, so a render test lays text out with the metrics a phone uses instead of square
/// test glyphs.
Future<void> loadFonts() async {
  final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List;
  for (final family in manifest) {
    final loader = FontLoader(family['family'] as String);
    for (final font in family['fonts'] as List) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in ['.SF UI Text', '.SF UI Display', 'SF Pro Display']) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
  Directory? fonts;
  var directory = File(Platform.resolvedExecutable).parent;
  for (var i = 0; i < 7; i++) {
    final candidate = Directory('${directory.path}/material_fonts');
    if (candidate.existsSync()) {
      fonts = candidate;
      break;
    }
    directory = directory.parent;
  }
  if (fonts == null) throw StateError('Pinned Flutter material fonts are required for render evidence');
  final roboto = FontLoader('Roboto');
  for (final weight in ['Regular', 'Medium', 'Bold']) {
    roboto.addFont(Future.value(ByteData.sublistView(File('${fonts.path}/Roboto-$weight.ttf').readAsBytesSync())));
  }
  await roboto.load();
}
