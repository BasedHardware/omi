// Opening one conversation by id for a link or a citation; owns telling "gone", "locked" and
// "unreachable" apart, which `getConversationByIdResult` folds into one null (ux-contract §17).

import 'dart:convert';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';

/// What reading a conversation for a link or citation ended in. An unavailable transcript has a retry
/// page of its own. An offline read is never "deleted".
sealed class ConversationOpen {
  const ConversationOpen();
}

final class ConversationOpenFound extends ConversationOpen {
  const ConversationOpenFound(this.conversation);
  final ServerConversation conversation;
}

/// The server answered 404: the conversation is gone.
final class ConversationOpenGone extends ConversationOpen {
  const ConversationOpenGone();
}

/// The server answered 402: the conversation exists but needs a plan to open.
final class ConversationOpenLocked extends ConversationOpen {
  const ConversationOpenLocked();
}

/// The server answered 402 because the note is older than the free plan shows. It still exists.
final class ConversationOpenOlderThanPlan extends ConversationOpen {
  const ConversationOpenOlderThanPlan();
}

/// The detail exists but the server could not verify its transcript.
final class ConversationOpenTranscriptUnavailable extends ConversationOpen {
  const ConversationOpenTranscriptUnavailable([this.preview]);

  /// For this route only. Never a successful detail read or a cache entry.
  final ServerConversation? preview;
}

/// No answer, or one that could not be read: offline, a timeout or a server error. Try Again helps.
final class ConversationOpenUnreachable extends ConversationOpen {
  const ConversationOpenUnreachable();
}

/// Reads through the typed boundary (`ConversationApi.byId`) and keeps its classification: 404 is
/// gone, 402 is locked, 503 transcript_unavailable is retryable in place, and every other failure (transport, server, decode, auth) is unreachable.
Future<ConversationOpen> openConversationById(String conversationId, {ConversationApi? api}) async {
  String? unavailableBody;
  final result = await (api ?? ConversationApi(baseUrl: Env.apiBaseUrl ?? '')).byId(
    conversationId,
    onTranscriptPreview: (body) => unavailableBody = body,
  );
  final opened = conversationOpenFrom(result);
  final body = unavailableBody;
  if (opened is! ConversationOpenTranscriptUnavailable || body == null) return opened;
  return ConversationOpenTranscriptUnavailable(
      await ConversationApi.decodeOffUi(body, (text) => _readPreview(text, conversationId)));
}

ServerConversation? _readPreview(String body, String id) {
  // A malformed or older failure body still offers the full-screen retry.
  try {
    final row = jsonDecode(body)['conversation'];
    if (row is! Map<String, dynamic> ||
        row['id'] != id ||
        row['transcript_unavailable'] != true ||
        row.containsKey('transcript_segments') ||
        row.containsKey('transcript_segments_compressed') ||
        row['is_locked'] == true ||
        row['deleted'] == true) {
      return null;
    }
    return ServerConversation.fromJson(row);
  } on FormatException {
    return null;
  } on TypeError {
    return null;
  }
}

ConversationOpen conversationOpenFrom(ApiResult<ServerConversation> result) => switch (result) {
      ApiSuccess(:final data) => ConversationOpenFound(data),
      ApiFailure(:final problem) when problem.kind == ApiProblemKind.notFound => const ConversationOpenGone(),
      ApiFailure(:final problem)
          when problem.kind == ApiProblemKind.paymentRequired && problem.detail == lockedByHistoryDetail =>
        const ConversationOpenOlderThanPlan(),
      ApiFailure(:final problem) when problem.kind == ApiProblemKind.paymentRequired => const ConversationOpenLocked(),
      ApiFailure(:final problem) when problem.statusCode == 503 && problem.detail == transcriptUnavailableDetail =>
        const ConversationOpenTranscriptUnavailable(),
      ApiFailure() => const ConversationOpenUnreachable(),
    };
