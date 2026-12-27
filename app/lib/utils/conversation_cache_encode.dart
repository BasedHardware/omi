import 'dart:convert';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/utils/off_ui_isolate.dart';

/// Pure worker input/output, the writer's twin of [decodeConversationCacheSnapshot]: no preferences,
/// plugins, logging or account state.
///
/// Home draws a row without its transcript, and so does the cache: with full transcripts a long
/// history cost more to decode at every cold start than the first page costs to fetch. One row keeps
/// its segments: when the only record that the phone transcribed it is a segment's provider stamp
/// ([OnDeviceProvenance.needsTranscriptForProvenance]), which startup reads back.
/// Omitted segments let a cached row use any compact transcript evidence it carries. A row the server
/// sent with its whole transcript gets that evidence here: without it the row's length came from the
/// session's clock, and Home showed 31m until the first page put it back to 25m.
List<String> encodeConversationCacheSnapshot(List<ServerConversation> rows) => [
      for (final row in rows) jsonEncode(_withoutTranscript(row)),
    ];

Future<List<String>> encodeConversationCacheOffUi(List<ServerConversation> rows, {required int threshold}) =>
    offUiIsolate(() => encodeConversationCacheSnapshot(rows),
        size: rows.length, threshold: threshold, debugName: 'conversation_cache_encode');

Map<String, dynamic> _withoutTranscript(ServerConversation row) {
  final json = row.toJson();
  if (OnDeviceProvenance.needsTranscriptForProvenance(row)) return json;
  json.remove('transcript_segments');
  if (row.homeListTranscriptEvidence == null && row.transcriptSegments.isNotEmpty) {
    json['home_list_transcript_evidence'] =
        HomeListTranscriptEvidence(row.hasOwnerSpeech ?? false, row.getDurationInSeconds(), null).toJson();
  }
  return json;
}
