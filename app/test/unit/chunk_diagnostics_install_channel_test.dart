import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/env/env.dart';

void main() {
  setUp(() => Env.overrideApiBaseUrl('https://flags.test.invalid/'));
  tearDown(() {
    Env.isTestFlight = false;
    Env.clearApiBaseUrlOverrideForTesting();
  });

  for (final isTestFlight in [false, true]) {
    test('feature flag request identifies a TestFlight install only when detected: $isTestFlight', () async {
      Env.isTestFlight = isTestFlight;
      final api = OmiFlagsApi(send: (request) async {
        expect(request.headers['X-Omi-Install-Channel'], isTestFlight ? 'testflight' : isNull);
        return http.Response('{"version":1,"flags":[]}', 200);
      });
      expect(await api.getClientFlags(), isA<ApiSuccess>());
    });
  }
}
