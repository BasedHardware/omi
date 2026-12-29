// Wire types for the recordings-and-conversations (v3) reads: the live read and
// the summary stream's events, with their decoders. The HTTP calls live in backend/http/api/conversations_v3.dart.
import 'dart:convert';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/gen/conversation_wire.g.dart' as wire;
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/utils/logger.dart';

/// `GET /v1/conversations/live`. [v3] is the per-user switch; [conversation] is the conversation in
/// progress, or null.
class ConversationsLiveRead {
  const ConversationsLiveRead({required this.v3, this.conversation});
  final bool v3;
  final ServerConversation? conversation;

  /// The live row is checked against the generated compact-row contract before it becomes a
  /// [ServerConversation]. Structured.fromJson preserves the live gist in overview and
  /// defaults it to an empty string on servers that only return a title and emoji.
  static ConversationsLiveRead fromGeneratedWireJson(Map<String, dynamic> json) {
    final v3 = json['v3'] == true;
    final conversation = json['conversation'];
    ServerConversation? live;
    if (v3 && conversation is Map<String, dynamic>) {
      // The switch must resolve even when the live row cannot be read: an unreadable row is no live row,
      // never an unanswered switch (which would hold back both Homes).
      try {
        wire.GeneratedLiveConversation.fromJson(conversation);
        live = ServerConversation.fromJson(conversation);
      } catch (e) {
        Logger.debug('conversations/live: unreadable live row: $e');
      }
    }
    return ConversationsLiveRead(v3: v3, conversation: live);
  }
}

/// One event of the summary stream.
sealed class SummaryStreamEvent {
  const SummaryStreamEvent();

  /// Whether the stream ends with this event.
  bool get isTerminal => false;
}

/// The step the server is on: `reading`, `writing` or `finalizing`.
final class SummaryStage extends SummaryStreamEvent {
  const SummaryStage(this.stage);
  final String stage;
}

/// The conversation's name, sent before the summary is stored.
final class SummaryTitle extends SummaryStreamEvent {
  const SummaryTitle(this.title);
  final String title;
}

/// The next piece of a template's markdown, appended as is: it may start or end mid-word.
final class SummaryChunk extends SummaryStreamEvent {
  const SummaryChunk(this.delta);
  final String delta;
}

/// One summary section, as markdown.
final class SummarySection extends SummaryStreamEvent {
  const SummarySection(this.markdown, {this.conversationId});
  final String? conversationId;
  final String markdown;
}

/// The stored summary. A summary that was already fresh arrives as this event alone.
final class SummaryDone extends SummaryStreamEvent {
  const SummaryDone(this.structured, this.coversThrough, {this.conversationId, this.route});
  final String? conversationId;
  final String? route;
  final Structured structured;
  final DateTime? coversThrough;

  @override
  bool get isTerminal => true;
}

/// A streamed reprocess finished: the stored conversation, as the blocking reprocess returns it.
/// Only [parseReprocessFrame] produces it.
final class ReprocessStreamDone extends SummaryStreamEvent {
  const ReprocessStreamDone(this.conversation);
  final ServerConversation conversation;

  @override
  bool get isTerminal => true;
}

/// Another writer holds the summary: poll the conversation instead.
final class SummaryInProgress extends SummaryStreamEvent {
  const SummaryInProgress();

  @override
  bool get isTerminal => true;
}

final class SummaryFailed extends SummaryStreamEvent {
  const SummaryFailed([this.detail, this.statusCode, this.body]);
  final String? detail;

  /// The HTTP status the blocking reprocess would have answered with, and the error frame's JSON:
  /// a streamed reprocess reports its refusal in the stream.
  final int? statusCode;
  final String? body;

  @override
  bool get isTerminal => true;
}

/// Parses one frame of `POST /v1/conversations/{id}/reprocess/stream`: the summary stream's frames,
/// except that `done:` carries the whole conversation. A conversation still waiting for its
/// transcript is answered at once with the plain JSON body of the blocking route, not a stream.
SummaryStreamEvent? parseReprocessFrame(String frame) {
  final line = frame.trim();
  final plain = line.startsWith('{');
  if (!plain && !line.startsWith('done: ')) return parseSummaryFrame(frame);
  try {
    final json =
        jsonDecode(plain ? line : utf8.decode(base64.decode(line.substring(6).trim()))) as Map<String, dynamic>;
    return ReprocessStreamDone(
      ServerConversation.fromJson(plain ? json : json['conversation'] as Map<String, dynamic>),
    );
  } catch (e) {
    Logger.debug('reprocess stream: unreadable conversation: ${e.runtimeType}');
    return const SummaryFailed('bad_done_frame');
  }
}

/// Parses one frame of the summary stream. Null for keep-alive and comment frames.
SummaryStreamEvent? parseSummaryFrame(String frame) {
  // A chunk's own leading and trailing spaces are text: read it before the frame is trimmed.
  final raw = frame.trimLeft();
  if (raw.startsWith('chunk: ')) {
    return SummaryChunk(raw.substring(7).replaceFirst(RegExp(r'[\r\n]+$'), '').replaceAll('__CRLF__', '\n'));
  }
  final line = frame.trim();
  if (line.isEmpty || line.startsWith(':')) return null;
  if (line.startsWith('stage: ')) return SummaryStage(line.substring(7).trim());
  if (line.startsWith('title: ')) return SummaryTitle(line.substring(7).replaceAll('__CRLF__', '\n'));
  if (line.startsWith('data: ')) return SummarySection(line.substring(6).replaceAll('__CRLF__', '\n'));
  if (line.startsWith('section: ')) {
    try {
      final payload = jsonDecode(line.substring(9));
      if (payload case {'id': String id, 'markdown': String text}) {
        return SummarySection(text, conversationId: id);
      }
    } on FormatException {
      return const SummaryFailed('bad_section_frame');
    }
    return const SummaryFailed('bad_section_frame');
  }
  if (line.startsWith('done: ')) {
    try {
      final json = jsonDecode(utf8.decode(base64.decode(line.substring(6).trim())));
      if (json is! Map<String, dynamic> || json['structured'] is! Map<String, dynamic>) {
        return const SummaryFailed('bad_done_frame');
      }
      final covers = json['summary_covers_through'];
      return SummaryDone(
        Structured.fromJson(json['structured'] as Map<String, dynamic>),
        covers is String ? DateTime.tryParse(covers) : null,
        conversationId: json['conversation_id'] is String ? json['conversation_id'] as String : null,
        route: json['route'] is String ? json['route'] as String : null,
      );
    } on FormatException {
      return const SummaryFailed('bad_done_frame');
    }
  }
  if (line.startsWith('error: ') || line.startsWith('error:')) {
    final payload = line.substring(line.indexOf(':') + 1).trim();
    try {
      final json = jsonDecode(payload);
      if (json is Map) {
        final detail = json['detail'];
        if (detail == 'summary_in_progress') return const SummaryInProgress();
        final status = json['status_code'];
        return SummaryFailed(detail is String ? detail : null, status is int ? status : null, payload);
      }
    } on FormatException {
      // Fall through to an unspecific failure.
    }
    return const SummaryFailed();
  }
  return null;
}
