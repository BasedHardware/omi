// Exercise the production prepaid request and receipt decoder with synthetic transport.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/env/env.dart';

void main() {
  setUp(() => Env.overrideApiBaseUrl('http://127.0.0.1/'));
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  test('prepaid redemption sends only the trimmed code and decodes its confirmed term', () async {
    var calls = 0;
    final result = await redeemPrepaidCode('  OMI-SYNTHETIC  ', send: (request) async {
      calls++;
      expect(request.method, 'POST');
      expect(Uri.parse(request.url).path, '/v1/payments/prepaid-code/redeem');
      expect(jsonDecode(request.body), {'code': 'OMI-SYNTHETIC'});
      return http.Response('{"status":"redeemed","plan":"Omi Pro","ends_at":2000000000,"months":12}', 200);
    });
    expect(calls, 1);
    final receipt = (result as ApiSuccess<PrepaidCodeRedemption>).data;
    expect(receipt.plan, 'Omi Pro');
    expect(receipt.endsAt.millisecondsSinceEpoch, 2000000000000);
    expect(receipt.months, 12);
  });

  for (final body in [
    '{}',
    'null',
    '[]',
    'not json',
    '{"status":"applied","plan":"Omi Pro","ends_at":2000000000,"months":12}',
    '{"status":"redeemed","plan":"Omi Pro","months":12}',
    '{"status":"redeemed","plan":null,"ends_at":2000000000,"months":12}',
  ]) {
    test('prepaid redemption refuses an incomplete or unconfirmed success: $body', () async {
      final result = await redeemPrepaidCode('OMI-SYNTHETIC', send: (_) async => http.Response(body, 200));
      expect((result as ApiFailure<PrepaidCodeRedemption>).problem.kind, ApiProblemKind.decode);
    });
  }

  for (final entry in [(400, 'not_prepaid'), (403, 'not_eligible'), (409, 'has_plan'), (429, 'try_again')]) {
    test('prepaid refusal ${entry.$2} remains a refusal for the UI', () async {
      final result = await redeemPrepaidCode('OMI-SYNTHETIC',
          send: (_) async => http.Response(jsonEncode({'detail': entry.$2}), entry.$1, headers: {'retry-after': '30'}));
      final problem = (result as ApiFailure<PrepaidCodeRedemption>).problem;
      expect(problem.statusCode, entry.$1);
      expect(problem.detail, entry.$2);
      if (entry.$1 == 429) expect(problem.retryAfter, const Duration(seconds: 30));
    });
  }

  test('prepaid transport errors and private error text never become a receipt', () async {
    for (final error in [const SocketException('offline'), TimeoutException('offline')]) {
      final result = await redeemPrepaidCode('OMI-SYNTHETIC', send: (_) async => throw error);
      expect((result as ApiFailure<PrepaidCodeRedemption>).problem.kind, ApiProblemKind.transport);
    }
    final result = await redeemPrepaidCode('OMI-SYNTHETIC',
        send: (_) async => http.Response('{"detail":"private free-form payment data"}', 502));
    expect((result as ApiFailure<PrepaidCodeRedemption>).problem.detail, isNull);
  });

  test('empty or oversized prepaid codes never reach the transport', () async {
    var calls = 0;
    for (final code in ['', '   ', 'x' * 65]) {
      final result = await redeemPrepaidCode(code, send: (_) async {
        calls++;
        return http.Response('{}', 200);
      });
      expect((result as ApiFailure<PrepaidCodeRedemption>).problem.detail, 'invalid_code');
    }
    expect(calls, 0);
  });
}
