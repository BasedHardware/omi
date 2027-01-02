import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api/action_items.dart';
import 'package:omi/env/env.dart';

class _TestEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  setUpAll(() => Env.init(_TestEnv()));

  group('acceptSharedActionItems', () {
    test('200 returns the count', () async {
      final result = await acceptSharedActionItems(
        'token',
        send: (_, __) async => http.Response('{"created":["a"],"count":1}', 200),
      );
      expect(result.statusCode, 200);
      expect(result.data?['count'], 1);
    });

    for (final status in [400, 402, 404, 409, 503]) {
      test('$status keeps its status', () async {
        final result = await acceptSharedActionItems('token', send: (_, __) async => http.Response('{}', status));
        expect(result.statusCode, status);
        expect(result.data, isNull);
      });
    }

    test('no response has no status', () async {
      final result = await acceptSharedActionItems('token', send: (_, __) async => null);
      expect(result.statusCode, isNull);
      expect(result.data, isNull);
    });
  });

  group('getSharedActionItems', () {
    test('200 returns the share', () async {
      final result = await getSharedActionItems(
        'token',
        send: (_) async => http.Response('{"sender_name":"Sam","tasks":[{"description":"a"}],"count":1}', 200),
      );
      expect(result.data?['sender_name'], 'Sam');
      expect(result.data?['tasks'], hasLength(1));
    });

    for (final status in [402, 404]) {
      test('$status is an answer, not a failed read', () async {
        final result = await getSharedActionItems('token', send: (_) async => http.Response('{}', status));
        expect(result.statusCode, status);
        expect(result.data, isNull);
      });
    }

    test('500 throws', () {
      expect(getSharedActionItems('token', send: (_) async => http.Response('{}', 500)), throwsException);
    });
  });
}
