// Fetches the signed token that identifies this person to support chat.
// Chat opens without one, so every failure here is an ordinary result.
import 'dart:convert';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';

class SupportChatToken {
  const SupportChatToken(this.value, this.lifetime);
  final String value;
  final Duration lifetime;
}

/// The signed token support chat needs to identify [uid]. A server without the route and one
/// without a signing key both answer 404.
///
/// A refused session here must not sign the person out: chat opens without the token instead.
Future<ApiResult<SupportChatToken>> fetchSupportChatToken(
  String uid, {
  bool Function()? canSend,
  ApiExecutionSeams? execution,
}) =>
    executeApi(
      request: ApiRequest(url: '${Env.apiBaseUrl}v1/users/support-chat-token', method: 'POST'),
      decode: (body) => decodeSupportChatToken(body, uid),
      canSend: canSend,
      send: (request) => sendUncaughtApiCall(
        url: request.url,
        headers: request.headers,
        body: request.body,
        method: request.method,
        timeout: const Duration(seconds: 10),
        retries: 0,
        signOutOn401: false,
        canSend: canSend,
        execution: execution,
      ),
    );

/// A token signed for any account but [uid] is an error, never a login.
SupportChatToken decodeSupportChatToken(String body, String uid) {
  final data = jsonDecode(body);
  if (data case {'token': final String token, 'user_id': final String owner, 'expires_in': final int seconds}
      when token.isNotEmpty && owner == uid && seconds > 0) {
    return SupportChatToken(token, Duration(seconds: seconds));
  }
  throw const FormatException('Not a support chat token for this account');
}
