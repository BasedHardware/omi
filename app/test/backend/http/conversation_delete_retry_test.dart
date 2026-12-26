import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth_service.dart';

class _AuthStub implements AuthService {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A busy account gate answers DELETE with 409 `account_gate_busy` + Retry-After; the delete waits
/// and retries within its budget instead of failing (a bulk delete used to lose most of its rows).
void main() {
  late DateTime clock;
  late int attempts;
  late List<Duration> waits;

  setUp(() {
    clock = DateTime.utc(2026, 11, 13);
    attempts = 0;
    waits = [];
  });

  Future<bool> delete(http.Response? Function(int attempt) answer) => deleteConversationServer(
        'c1',
        send: () async => answer(++attempts),
        wait: (delay) async {
          waits.add(delay);
          clock = clock.add(delay);
        },
        now: () => clock,
      );

  http.Response busy([String? retryAfter]) => http.Response(
        '{"detail":"account_gate_busy"}',
        409,
        headers: {if (retryAfter != null) 'retry-after': retryAfter},
      );

  test('409 then 204 retries once after Retry-After and succeeds', () async {
    expect(await delete((attempt) => attempt == 1 ? busy('3') : http.Response('', 204)), isTrue);
    expect(attempts, 2);
    expect(waits, [const Duration(seconds: 3)]);
  });

  for (final change in ['switch', 'return', 'provider closed']) {
    test('409 retry stops after a session change ($change)', () async {
      SharedPreferences.setMockInitialValues({'uid': 'A'});
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
      final prefs = SharedPreferencesUtil();
      final sent = <String>[];
      var current = true;
      final result = await deleteConversationServer(
        'c1',
        canSend: () => current,
        send: () async {
          sent.add(prefs.uid);
          return sent.length == 1 ? busy('1') : http.Response('', 204);
        },
        wait: (_) async {
          if (change == 'provider closed') {
            current = false;
          } else {
            await prefs.saveString('uid', 'B');
            if (change == 'return') await prefs.saveString('uid', 'A');
          }
        },
      );
      expect(sent, ['A']);
      expect(result, isFalse);
    });
  }

  test('the HTTP transport blocks a delete if the account changes during header resolution', () async {
    SharedPreferences.setMockInitialValues({'uid': 'A'});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    Env.overrideApiBaseUrl('https://example.test/');
    addTearDown(Env.clearApiBaseUrlOverride);
    var headersBuilt = false;
    final result = await deleteConversationServer('c1',
        execution: ApiExecutionSeams(
          auth: _AuthStub(),
          headers: (_) async {
            headersBuilt = true;
            await SharedPreferencesUtil().saveString('uid', 'B');
            return {};
          },
          transport: (_) async {
            attempts++;
            return http.Response('', 204);
          },
        ));
    expect(headersBuilt, isTrue);
    expect(attempts, 0);
    expect(result, isFalse);
  });

  for (final phase in ['DELETE', 'GET']) {
    test('a session round trip during $phase invalidates lost reply verification', () async {
      SharedPreferences.setMockInitialValues({'uid': 'A'});
      await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
      Env.overrideApiBaseUrl('https://example.test/');
      addTearDown(Env.clearApiBaseUrlOverride);
      final sent = <String>[];
      final result = await deleteConversationServer('c1',
          execution: ApiExecutionSeams(
              auth: _AuthStub(),
              headers: (req) async => req.headers,
              transport: (req) async {
                sent.add(req.method);
                if (req.method == phase) {
                  await SharedPreferencesUtil().saveString('uid', 'B');
                  await SharedPreferencesUtil().saveString('uid', 'A');
                }
                return http.Response('', req.method == 'DELETE' ? 503 : 404);
              }));
      expect(sent, ['DELETE', if (phase == 'GET') 'GET']);
      expect(result, isFalse);
    });
  }

  test('a gate that stays busy gives up at the budget with bounded attempts', () async {
    expect(await delete((_) => busy('2')), isFalse);
    expect(waits, everyElement(const Duration(seconds: 2)));
    expect(waits.fold(Duration.zero, (a, b) => a + b), lessThanOrEqualTo(conversationDeleteRetryBudget));
    expect(attempts, 16); // t = 0, 2, …, 30 s
  });

  test('500 and a missing response fail without retrying', () async {
    expect(await delete((_) => http.Response('', 500)), isFalse);
    expect(attempts, 1);
    attempts = 0;
    expect(await delete((_) => null), isFalse);
    expect(attempts, 1);
    expect(waits, isEmpty);
  });

  test('Retry-After is clamped to 1–10 s and defaults to 2 s', () {
    DateTime now() => clock;
    expect(conversationDeleteRetryDelay(busy('0'), now), const Duration(seconds: 1));
    expect(conversationDeleteRetryDelay(busy('60'), now), const Duration(seconds: 10));
    expect(conversationDeleteRetryDelay(busy(), now), const Duration(seconds: 2));
    expect(conversationDeleteRetryDelay(busy('soon'), now), const Duration(seconds: 2));
  });
}
