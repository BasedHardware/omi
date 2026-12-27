import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/billing/checkout_failure.dart';

class _Auth implements AuthService {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  final failures = <CheckoutFailure>[];
  final requests = <ApiRequest>[];
  setUp(() {
    failures.clear();
    requests.clear();
    Env.overrideApiBaseUrl('https://example.test/');
    addTearDown(Env.clearApiBaseUrlOverride);
  });

  Future<Map<String, dynamic>?> checkout(Object answer, {bool superwall = true}) => createCheckoutSession(
        priceId: 'private_price',
        promotionCode: 'private_code',
        trialDays: 7,
        superwallPaywall: superwall,
        execution: ApiExecutionSeams(
          auth: _Auth(),
          headers: (_) async {
            if (answer is AuthTokenUnavailableException) throw answer;
            return {};
          },
          transport: (request) async {
            requests.add(request);
            if (answer is http.Response) return answer;
            throw answer;
          },
        ),
        onFailure: failures.add,
      );

  for (final (cause, code) in <(Object, CheckoutFailureCode)>[
    (AuthTokenUnavailableException(const AuthTokenMissingUser()), CheckoutFailureCode.authUnavailable),
    (TimeoutException('private_secret'), CheckoutFailureCode.timeout),
    (const SocketException('private_secret'), CheckoutFailureCode.connection),
    (http.ClientException('private_secret', Uri.parse('https://private.test/')), CheckoutFailureCode.connection),
    (StateError('private_secret'), CheckoutFailureCode.requestFailed),
  ]) {
    test('no response reports ${code.name} only once without requesting another session', () async {
      expect(await checkout(cause), isNull);
      expect(requests.length, cause is AuthTokenUnavailableException ? 0 : 1);
      expect(failures.single.toString(),
          'Checkout session failed stage=request code=${code.name} superwall=true http=none');
    });
  }

  test('a refusal keeps the caller message but never copies it or a free code to diagnostics', () async {
    final result =
        await checkout(http.Response('{"detail":"private text","code":"private_code"}', 409), superwall: false);
    expect(result, {'error': true, 'status_code': 409, 'code': 'private_code', 'detail': 'private text'});
    expect(
        failures.single.toString(), 'Checkout session failed stage=response code=httpError superwall=false http=409');
  });

  test('coded trial refusal and uncoded service outage preserve distinct return shapes', () async {
    final result = await checkout(http.Response('{"detail":"trial_unavailable"}', 400));
    expect(result?['code'], 'trial_unavailable');
    expect(failures.single.code, CheckoutFailureCode.trialUnavailable);
    expect(await checkout(http.Response('private upstream message', 503)), isNull);
    expect(failures.last.status, 503);
    expect(failures.last.code, CheckoutFailureCode.httpError);
    expect(failures.toString(), isNot(contains('private')));
  });

  test('invalid and incomplete data only report the decode stage', () async {
    for (final body in ['private_secret', '[]', '{"url":"private_url"}', '{"status":"reactivated"}']) {
      expect(await checkout(http.Response(body, 200)), isNull);
    }
    expect(failures.map((f) => f.code), [
      CheckoutFailureCode.invalidBody,
      CheckoutFailureCode.invalidBody,
      CheckoutFailureCode.missingSession,
      CheckoutFailureCode.missingReactivation,
    ]);
    expect(failures.toString(), isNot(contains('private')));
  });

  test('both paywalls keep the same request and return contract without a failure on success', () async {
    for (final superwall in [false, true]) {
      final session = {'url': 'https://example.test/private', 'session_id': 'private_session'};
      expect(await checkout(http.Response(jsonEncode(session), 200), superwall: superwall), session);
      expect(jsonDecode(requests.last.body), {
        'superwall_paywall': superwall,
        'trial_days': 7,
        'promotion_code': 'private_code',
        'price_id': 'private_price',
      });
    }
    final reactivated = {'status': 'reactivated', 'message': 'private_message', 'next_billing_date': 1000};
    expect(await checkout(http.Response(jsonEncode(reactivated), 200)), reactivated);
    expect(failures, isEmpty);
  });
}
