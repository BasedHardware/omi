// Recheck access to a recording after its owner opts back into cloud sync.
// Send only its metadata and keep the local copy held on any ambiguous reply.
import 'dart:convert';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';

/// A permission check, never a receipt. Only the normal upload can transfer custody.
Future<bool> checkSyncPrivacy(String conversation, String session, bool Function() current, {ApiSend? send}) async {
  const deadline = Duration(seconds: 5);
  final elapsed = Stopwatch()..start();
  bool valid() => elapsed.elapsed < deadline && current();
  var status = 0;
  final result = await executeApi<bool>(
    request: ApiRequest(
      url: '${Env.apiBaseUrl}v2/sync-local-files/privacy-check',
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'conversation_id': conversation, 'recording_session_id': session}),
    ),
    canSend: valid,
    send: (request) async {
      final response = await (send != null
          ? send(request)
          : sendUncaughtApiCall(
              url: request.url,
              method: request.method,
              headers: request.headers,
              body: request.body,
              timeout: deadline,
              canSend: valid,
              retries: 0,
              retryServerErrors: false,
            ));
      status = response.statusCode;
      return response;
    },
    // jsonDecode alone collapses duplicate keys. Accept only the unambiguous
    // one-field response, including JSON whitespace.
    decode: (body) =>
        RegExp(r'^[ \t\n\r]*\{[ \t\n\r]*"allowed"[ \t\n\r]*:[ \t\n\r]*true[ \t\n\r]*\}[ \t\n\r]*$').hasMatch(body),
  ).timeout(deadline, onTimeout: () => const ApiFailure(ApiProblem(ApiProblemKind.transport)));
  return valid() && status == 200 && result is ApiSuccess<bool> && result.data;
}
