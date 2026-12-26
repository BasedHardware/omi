import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/conversations.dart';

// A malformed 200 list body must read as a failed fetch (null), never throw:
// getConversationsResult turns null into `ok: false`, which keeps the cached list.
void main() {
  Uint8List bytes(String body) => Uint8List.fromList(utf8.encode(body));

  tearDown(() => conversationListBackgroundParseBytes = 64 * 1024);

  for (final (name, body) in [
    ('truncated JSON', '[{"id": "c1"'),
    ('an object instead of a list', '{"items": []}'),
    ('a non-object row', '[42]'),
    ('a row with a wrong field type', '[{"id": 5, "created_at": true}]'),
  ]) {
    test('$name returns null inline', () async {
      expect(await decodeConversationListPage(bytes(body)), isNull);
    });

    test('$name returns null off the UI isolate', () async {
      conversationListBackgroundParseBytes = 0;
      expect(await decodeConversationListPage(bytes(body)), isNull);
    });
  }

  test('invalid UTF-8 returns null', () async {
    expect(await decodeConversationListPage(Uint8List.fromList([0xff, 0xfe, 0x5b])), isNull);
  });

  test('a valid empty page still decodes', () async {
    expect(await decodeConversationListPage(bytes('[]')), isEmpty);
  });
}
