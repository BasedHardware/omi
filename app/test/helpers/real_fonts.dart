import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';

import 'sfpro_font_fixtures.dart';

Future<void>? _loaded;

/// Loads the app's bundled fonts, SF Pro (the fixture) under every family name iOS and Cupertino
/// widgets ask for, the pinned Flutter Roboto, and macOS Courier New for monospace code blocks
/// when present. Safe to call repeatedly in one test isolate.
Future<void> loadFonts() => _loaded ??= _loadFontsOnce();

Future<void> _loadFontsOnce() async {
  final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List;
  for (final family in manifest) {
    final loader = FontLoader(family['family'] as String);
    for (final font in family['fonts'] as List) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in [
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'SF Pro Display',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    'FlutterTest',
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
  Directory? fonts;
  var directory = File(Platform.resolvedExecutable).parent;
  for (var i = 0; i < 8; i++) {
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

  const courier = '/System/Library/Fonts/Supplemental/Courier New.ttf';
  if (File(courier).existsSync()) {
    final bytes = File(courier).readAsBytesSync();
    for (final family in ['monospace', 'Menlo']) {
      final mono = FontLoader(family)..addFont(Future.value(ByteData.sublistView(bytes)));
      await mono.load();
    }
  }
}
