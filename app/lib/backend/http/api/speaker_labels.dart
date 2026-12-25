import 'dart:convert';

import 'package:omi/backend/http/api/conversations.dart' show decodeConversationDetail;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/people_wire.g.dart' as wire;
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';

/// What happens after a speaker label: rejecting a wrong one, reading whether a person's voice was
/// learned, and finding the same voice in earlier conversations. Every call returns a typed
/// [ApiResult]; callers decide what an outage means.

Map<String, dynamic> _object(String body) {
  final decoded = jsonDecode(body);
  if (decoded is! Map<String, dynamic>) throw const FormatException('Expected a JSON object');
  return decoded;
}

/// Why the user rejected a label on a voice.
enum SpeakerRejection {
  notMe('not_me'),
  notPerson('not_person'),
  notAPerson('not_a_person');

  const SpeakerRejection(this.wire);
  final String wire;
}

typedef SpeakerRejectionCall = Future<ApiResult<ServerConversation>>
    Function(String conversationId, int speakerId, SpeakerRejection kind, {String? personId, List<String>? segmentIds});

/// Tells Omi a label on [speakerId] in this conversation is wrong, so it is cleared and that voice
/// is not matched the same way again. [personId] is the rejected person for [SpeakerRejection.notPerson].
Future<ApiResult<ServerConversation>> rejectConversationSpeaker(
  String conversationId,
  int speakerId,
  SpeakerRejection kind, {
  String? personId,
  List<String>? segmentIds,
}) =>
    executeApi<ServerConversation>(
      request: ApiRequest(
        url: '${Env.apiBaseUrl}v1/conversations/${Uri.encodeComponent(conversationId)}/speakers/$speakerId/reject',
        method: 'POST',
        body: jsonEncode({
          'kind': kind.wire,
          if (personId != null) 'person_id': personId,
          if (segmentIds != null) 'segment_ids': segmentIds,
        }),
      ),
      decode: (body) => ServerConversation.fromJson(_object(body)),
    );

typedef SpeakerLineRejectionCall = Future<ApiResult<ServerConversation>> Function(
    String conversationId, TranscriptSegment line, SpeakerRejection kind);

/// [rejectConversationSpeaker] for one line of speech placed with no voice, whose speaker id a real
/// voice can share. The server spreads a rejection to every line with that id unless the request
/// carries a time range, which keeps it on the named lines; the range itself covers everything,
/// because the line's id already picks it out. That request has no "not this person" answer, so
/// [SpeakerRejection.notPerson] clears the name.
Future<ApiResult<ServerConversation>> rejectConversationLine(
    String conversationId, TranscriptSegment line, SpeakerRejection kind,
    {ApiSend? send}) {
  final (type, value) = switch (kind) {
    SpeakerRejection.notMe => ('is_user', 'false'),
    SpeakerRejection.notPerson => ('person_id', null),
    SpeakerRejection.notAPerson => ('not_a_person', null),
  };
  return executeApi<ServerConversation>(
    request: ApiRequest(
      url:
          '${Env.apiBaseUrl}v1/conversations/${Uri.encodeComponent(conversationId)}/assign-speaker/${line.speakerId}?${Uri(queryParameters: {
            'assign_type': type,
            'value': value ?? 'null',
            'use_for_speech_training': 'false',
            'start': '0',
            'end': '1000000000',
          }).query}',
      method: 'PATCH',
      // The server reads the answer from the query but refuses a body without it.
      body: jsonEncode({
        'segment_ids': [line.id],
        'assign_type': type,
        'value': value,
      }),
    ),
    send: send,
    decode: decodeConversationDetail,
  );
}

/// One person, with the server's current voice-learning state.
Future<ApiResult<Person>> getPerson(String personId) => executeApi(
      request: ApiRequest(
        url: '${Env.apiBaseUrl}v1/users/people/${Uri.encodeComponent(personId)}?include_speech_samples=false',
        method: 'GET',
      ),
      decode: (body) => Person.fromJson(_object(body)),
    );

/// An unnamed voice in an earlier conversation that matches a person's learned voice.
typedef PersonVoiceMatch = wire.GeneratedVoiceMatch;

/// Unnamed voices in recent conversations that sound like [personId]. Empty when the person's
/// voice is not learned yet.
Future<ApiResult<List<PersonVoiceMatch>>> getPersonVoiceMatches(String personId) => executeApi(
      request: ApiRequest(
        url: '${Env.apiBaseUrl}v1/users/people/${Uri.encodeComponent(personId)}/voice-matches',
        method: 'GET',
      ),
      decode: (body) => wire.GeneratedVoiceMatchesResponse.fromJson(_object(body)).matches ?? const [],
    );
