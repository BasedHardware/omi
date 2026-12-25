import 'dart:convert';

import 'package:omi/backend/http/error_detail.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/schema/gen/phone_calls_wire.g.dart' as wire;
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/logger.dart';

// ************************************************
// *********** PHONE NUMBER MANAGEMENT ************
// ************************************************

Future<Map<String, dynamic>?> verifyPhoneNumber(String phoneNumber) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/phone/numbers/verify',
    headers: {'Content-Type': 'application/json'},
    method: 'POST',
    body: jsonEncode({'phone_number': phoneNumber}),
  );
  if (response == null) return null;
  Logger.debug('verifyPhoneNumber: ${response.statusCode}');
  if (response.statusCode == 200) {
    // A malformed 200 is a failed request, not an uncaught throw that strands the caller's loading state.
    try {
      final generated = wire.GeneratedVerifyPhoneNumberResponse.fromJson(
        jsonDecode(response.body) as Map<String, dynamic>,
      );
      return generated.toJson();
    } catch (e) {
      Logger.debug('verifyPhoneNumber: malformed response (${e.runtimeType})');
      return null;
    }
  }
  final detail = errorDetailMessage(response.body);
  if (detail != null) {
    return {'error': detail};
  }
  return null;
}

Future<Map<String, dynamic>?> checkPhoneVerification(String phoneNumber) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/phone/numbers/verify/check',
    headers: {'Content-Type': 'application/json'},
    method: 'POST',
    body: jsonEncode({'phone_number': phoneNumber}),
  );
  if (response == null) return null;
  Logger.debug('checkPhoneVerification: ${response.statusCode}');
  if (response.statusCode == 200) {
    try {
      final generated = wire.GeneratedCheckVerificationResponse.fromJson(
        jsonDecode(response.body) as Map<String, dynamic>,
      );
      return generated.toJson();
    } catch (e) {
      Logger.debug('checkPhoneVerification: malformed response (${e.runtimeType})');
      return null;
    }
  }
  return null;
}

/// Null when the server did not answer. A refusal (402, 403) means this account has no numbers to call from.
Future<List<VerifiedPhoneNumber>?> getVerifiedPhoneNumbers() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v1/phone/numbers', headers: {}, method: 'GET', body: '');
  if (response == null) return null;
  if (response.statusCode == 200) {
    final generated = wire.GeneratedPhoneNumbersResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    return generated.numbers.toList();
  }
  return response.statusCode == 402 || response.statusCode == 403 ? [] : null;
}

Future<bool> deleteVerifiedPhoneNumber(String phoneNumberId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/phone/numbers/$phoneNumberId',
    headers: {},
    method: 'DELETE',
    body: '',
  );
  return response?.statusCode == 200;
}

// ************************************************
// ************** TOKEN MANAGEMENT ****************
// ************************************************

/// A call token, or the reason the backend refused to mint one.
class PhoneCallTokenResult {
  final PhoneCallToken? token;
  final String? error;

  const PhoneCallTokenResult({this.token, this.error});
}

Future<PhoneCallTokenResult> getPhoneCallToken() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v1/phone/token', headers: {}, method: 'POST', body: '');
  if (response == null) return const PhoneCallTokenResult();
  // A 200 body is a live call access token; log only the status.
  Logger.debug('getPhoneCallToken: ${response.statusCode}');
  if (response.statusCode == 200) {
    try {
      final generated = wire.GeneratedTokenResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
      return PhoneCallTokenResult(token: PhoneCallToken.fromGenerated(generated));
    } catch (e) {
      // Never log the body: a well-formed one carries a live access token.
      Logger.debug('getPhoneCallToken: malformed response (${e.runtimeType})');
      return const PhoneCallTokenResult();
    }
  }
  return PhoneCallTokenResult(error: errorDetailMessage(response.body));
}

// ************************************************
// *********** WEBSOCKET URL BUILDER **************
// ************************************************

String buildPhoneCallWebSocketUrl({
  required String callId,
  required String uid,
  int sampleRate = 48000,
  String codec = 'pcm',
  String language = 'en',
}) {
  var baseUrl = '${Env.apiBaseUrl}'.replaceFirst('https://', 'wss://').replaceFirst('http://', 'ws://');
  return '${baseUrl}v4/listen?source=phone_call&call_id=$callId&uid=$uid&sample_rate=$sampleRate&codec=$codec&language=$language&channels=2';
}
