import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/env/env.dart';

void main() {
  group('End request', () {
    test('carries the tap instant in its own header, beside or without the End time', () async {
      Env.overrideApiBaseUrl('https://finish.test/');
      addTearDown(Env.clearApiBaseUrlOverride);
      final requests = <ApiRequest>[];
      Future<http.Response?> send(ApiRequest request) async {
        requests.add(request);
        return http.Response(jsonEncode({'conversation': null, 'messages': []}), 200);
      }

      final tappedAt = DateTime.utc(2026, 12, 1, 0, 19, 36, 5);
      final endedAt = DateTime.utc(2026, 12, 1, 0, 19, 37, 123);
      expect(endTappedAtHeader, 'X-Omi-End-Tapped-At');
      expect(endTappedAtHeaders(null), isEmpty);
      expect(endTappedAtHeaders(tappedAt), {endTappedAtHeader: '1796084376.005'});
      // A phone in another time zone sends the same instant.
      expect(endTappedAtHeaders(tappedAt.toLocal()), {endTappedAtHeader: '1796084376.005'});

      await processInProgressConversationOutcome(endTappedAt: tappedAt, sendRequest: send);
      await processInProgressConversationOutcome(endTappedAt: tappedAt, endedAt: endedAt, sendRequest: send);
      await processInProgressConversationOutcome(endedAt: endedAt, sendRequest: send);
      // With every experiment off the tap is the only End header, and the body is what it always was.
      expect(requests[0].headers, {endTappedAtHeader: '1796084376.005'});
      expect(requests[0].body, '{}');
      expect(requests[1].body, '{}');
      expect(requests[1].headers, {
        endedAtHeader: '1796084377.123',
        endTappedAtHeader: '1796084376.005',
      });
      expect(requests[2].headers, {endedAtHeader: '1796084377.123'});
    });
  });
}
