// Recheck access to a recording after its owner opts back into cloud sync.
// Send only its metadata and keep the local copy held on any ambiguous reply.
import 'dart:convert';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';

/// True only for an explicit yes. A refusal and an unusable reply both keep the hold.
Future<bool> checkSyncPrivacy(String conversation, String session, bool Function() current, {ApiSend? send}) async =>
    await _ask(conversation, session, current, noStoredReason: false, send: send) == SyncPrivacyAnswer.allowed;

/// [none]: no usable reply, including from a server that does not know the question. Ask again later.
enum SyncPrivacyAnswer { allowed, refused, none }

typedef ParkInterval = ({int startMs, int endMs});

/// Only for a file parked by a build that kept no reason. The server then reads a cloud sync setting the
/// account never chose as on, like an ordinary upload. Never use it for a known privacy refusal.
Future<SyncPrivacyAnswer> askUnexplainedPark(String conversation, String session, bool Function() current,
        {ParkInterval? interval, ApiSend? send}) =>
    _ask(conversation, session, current, noStoredReason: true, interval: interval, send: send);

/// A permission check, never a receipt. Only the normal upload can transfer custody.
Future<SyncPrivacyAnswer> _ask(String conversation, String session, bool Function() current,
    {required bool noStoredReason, ParkInterval? interval, ApiSend? send}) async {
  if (conversation.isEmpty && interval == null) return SyncPrivacyAnswer.none;
  const deadline = Duration(seconds: 5);
  final elapsed = Stopwatch()..start();
  bool valid() => elapsed.elapsed < deadline && current();
  var status = 0;
  final result = await executeApi<SyncPrivacyAnswer>(
    request: ApiRequest(
      url: '${Env.apiBaseUrl}v2/sync-local-files/privacy-check',
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        if (!noStoredReason || conversation.isNotEmpty) 'conversation_id': conversation,
        'recording_session_id': session,
        if (noStoredReason && conversation.isEmpty && interval != null) ...{
          'audio_start_ms': interval.startMs,
          'audio_end_ms': interval.endMs,
        },
        if (noStoredReason) 'no_stored_reason': true
      }),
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
    // jsonDecode alone collapses duplicate keys. Accept only the exact
    // replies, including JSON whitespace.
    decode: (body) => switch (_reply.firstMatch(body.replaceAll(_space, ''))?.group(1)) {
      '"allowed":true' => SyncPrivacyAnswer.allowed,
      '"allowed":false' => SyncPrivacyAnswer.refused,
      _ => SyncPrivacyAnswer.none,
    },
  ).timeout(deadline, onTimeout: () => const ApiFailure(ApiProblem(ApiProblemKind.transport)));
  return valid() && status == 200 && result is ApiSuccess<SyncPrivacyAnswer> ? result.data : SyncPrivacyAnswer.none;
}

final _space = RegExp(r'[ \t\n\r]');
final _reply = RegExp(r'^\{(.*)\}$');
