import 'dart:convert';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';

/// Pure worker input/output, the writer's twin of [decodeConversationCacheSnapshot]: no preferences,
/// plugins, logging or account state.
///
/// Home draws a row without its transcript, and so does the cache: with full transcripts a long
/// history cost more to decode at every cold start than the first page costs to fetch. One row keeps
/// its segments: when the only record that the phone transcribed it is a segment's provider stamp
/// ([OnDeviceProvenance.needsTranscriptForProvenance]), which startup reads back.
/// Omitted segments let a cached row use any compact transcript evidence it carries.
List<String> encodeConversationCacheSnapshot(List<ServerConversation> rows) => [
      for (final row in rows) jsonEncode(_withoutTranscript(row)),
    ];

Map<String, dynamic> _withoutTranscript(ServerConversation row) {
  final json = row.toJson();
  // A held row the server lists as completed must still be known as held on the next start.
  if (row.status == ConversationStatus.completed && row.isTranscriptionAllowanceHeld) {
    json['transcription_admission'] = row.transcriptionAdmission;
  }
  if (!OnDeviceProvenance.needsTranscriptForProvenance(row)) json.remove('transcript_segments');
  return json;
}
