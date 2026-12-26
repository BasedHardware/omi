import 'dart:convert';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

/// The server asked the phone to wait; the runner waits for [retryAfter] before trying again.
class OnDeviceUploadRateLimited implements Exception {
  const OnDeviceUploadRateLimited(this.retryAfter);
  final Duration? retryAfter;
}

/// Repeating this request cannot succeed, so only this recording waits. [reason] is a bounded code.
class OnDeviceUploadRefused implements Exception {
  const OnDeviceUploadRefused(this.reason);
  final OnDeviceQueueOutcomeResult reason;
}

const maxOnDeviceSegments = 500;

/// One from-segments request (at most [maxOnDeviceSegments]) under the recording's stable
/// client_session_id, so a retry returns the same conversation. Null means the user deleted that
/// conversation. [isolate] false restores the old handling, where every refusal ends the run.
Future<String?> uploadOnDeviceSegments(
    {required String baseUrl,
    required String sessionId,
    required List<TranscriptSegment> segments,
    required Map<String, dynamic> metadata,
    required bool Function() canSend,
    ApiSend? send,
    bool isolate = false,
    Map<String, dynamic>? projection}) async {
  if (segments.isEmpty || segments.length > maxOnDeviceSegments) {
    throw StateError('Transcript exceeds ingestion limit; audio retained');
  }
  if (!canSend()) throw StateError('Transcript upload cancelled');
  final response = await executeApi<String?>(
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
      decode: (body) {
        final conversation = jsonDecode(body) as Map<String, dynamic>;
        return isolate && conversation['status'] == 'deleted' ? null : conversation['id'] as String;
      });
  final String? resultId;
  switch (response) {
    case ApiSuccess<String?>():
      resultId = response.data;
    case ApiFailure<String?>():
      if (isolate && response.problem.kind == ApiProblemKind.unprocessable) {
        throw const OnDeviceUploadRefused(OnDeviceQueueOutcomeResult.waitingUnprocessable);
      }
      if (response.problem.kind == ApiProblemKind.rateLimited || (isolate && response.problem.retryAfter != null)) {
        throw OnDeviceUploadRateLimited(response.problem.retryAfter);
      }
      throw StateError('Transcript ingestion ${response.problem.kind.name}');
  }
  if (!canSend()) throw StateError('Transcript upload cancelled');
  return resultId;
}
