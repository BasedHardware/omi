import 'dart:convert';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/transcript_segment.dart';

/// The from-segments budget is spent; the runner waits for [retryAfter] before trying again.
class OnDeviceUploadRateLimited implements Exception {
  const OnDeviceUploadRateLimited(this.retryAfter);
  final Duration? retryAfter;
}

/// One from-segments request (at most 500 segments) under the recording's stable
/// client_session_id, so a retry returns the same conversation.
Future<String> uploadOnDeviceSegments(
    {required String baseUrl,
    required String sessionId,
    required List<TranscriptSegment> segments,
    required Map<String, dynamic> metadata,
    required bool Function() canSend,
    ApiSend? send,
    Map<String, dynamic>? projection}) async {
  if (segments.isEmpty || segments.length > 500) {
    throw StateError('Transcript exceeds ingestion limit; audio retained');
  }
  if (!canSend()) throw StateError('Transcript upload cancelled');
  final response = await executeApi<String>(
      send: send,
      canSend: canSend,
      request: ApiRequest(
          url: '${baseUrl}v1/conversations/from-segments',
          method: 'POST',
          body: jsonEncode({
            ...metadata,
            'client_session_id': sessionId,
            'transcript_segments': segments.map((s) => s.toJson()).toList(),
            if (projection != null) 'client_processing': projection,
          })),
      decode: (body) => (jsonDecode(body) as Map<String, dynamic>)['id'] as String);
  final String resultId;
  switch (response) {
    case ApiSuccess<String>():
      resultId = response.data;
    case ApiFailure<String>():
      if (response.problem.kind == ApiProblemKind.rateLimited) {
        throw OnDeviceUploadRateLimited(response.problem.retryAfter);
      }
      throw StateError('Transcript ingestion ${response.problem.kind.name}');
  }
  if (!canSend()) throw StateError('Transcript upload cancelled');
  return resultId;
}
