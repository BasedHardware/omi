import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/utils/other/string_utils.dart';

void main() {
  group('padBase64', () {
    test('leaves strings whose length is already a multiple of 4 unchanged', () {
      expect(padBase64(''), '');
      expect(padBase64('TWFu'), 'TWFu');
      expect(padBase64('TWE='), 'TWE=');
      expect(padBase64('TQ=='), 'TQ==');
    });

    test('pads unpadded base64 strings with = to a multiple of 4', () {
      expect(padBase64('TQ'), 'TQ==');
      expect(padBase64('TWE'), 'TWE=');
    });
  });

  group('decodeBase64', () {
    test('decodes unpadded base64 payloads of each valid length remainder', () {
      expect(decodeBase64('TQ'), 'M');
      expect(decodeBase64('TWE'), 'Ma');
      expect(decodeBase64('TWFu'), 'Man');
    });

    test('decodes already-padded base64 payloads', () {
      expect(decodeBase64('TQ=='), 'M');
      expect(decodeBase64('TWE='), 'Ma');
    });

    test('decodes unpadded UTF-8 JSON SSE payloads', () {
      final raw = jsonEncode({'text': 'hello café'});
      final unpadded = base64Encode(utf8.encode(raw)).replaceAll('=', '');
      expect(unpadded.length % 4, isNonZero);
      expect(decodeBase64(unpadded), raw);
    });
  });
}
