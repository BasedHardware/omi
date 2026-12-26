// Recordings-and-conversations (v3) reads: the per-user capability with the live conversation. Audio
// plays from the window-exact conversation artifact through the existing audio routes. Wire types and decoders: backend/schema/conversation_v3_wire.dart; the streamed summary:
// services/conversation_summary_stream.dart.
import 'dart:convert';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/off_ui_isolate.dart';

export 'package:omi/backend/schema/conversation_v3_wire.dart';

Map<String, dynamic> _object(String body) {
  final json = jsonDecode(body);
  if (json is! Map<String, dynamic>) throw const FormatException('Expected a JSON object');
  return json;
}

/// Bodies at or above this size are parsed off the UI isolate. A live transcript grows for the
/// whole recording; decoding it inside the 15s poll callback is main-isolate time.
const int conversationsLiveBackgroundParseBytes = 64 * 1024;

ConversationsLiveRead decodeConversationsLiveBody(String body) =>
    ConversationsLiveRead.fromGeneratedWireJson(_object(body));

/// A 404 means an older server: callers treat it as `v3: false`.
Future<ApiResult<ConversationsLiveRead>> getConversationsLive({ApiSend? send}) async {
  final sent = await executeApi<String>(
    request: ApiRequest(url: '${Env.apiBaseUrl}v1/conversations/live', method: 'GET'),
    send: send,
    decode: (body) => body,
  );
  switch (sent) {
    case ApiFailure<String>(:final problem):
      return ApiFailure(problem);
    case ApiSuccess<String>(:final data, :final truncated):
      try {
        final read = await offUiIsolate(
          () => decodeConversationsLiveBody(data),
          size: data.length,
          threshold: conversationsLiveBackgroundParseBytes,
          debugName: 'conversations_live_parse',
        );
        return ApiSuccess(read, truncated: truncated);
      } on FormatException {
        return const ApiFailure(ApiProblem(ApiProblemKind.decode));
      }
  }
}
