import 'dart:convert';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/schema/gen/audio_wire.g.dart' as wire;
import 'package:omi/env/env.dart';
import 'package:omi/utils/audio/audio_timeline_mapper.dart';
import 'package:omi/utils/logger.dart';

/// Audio file info from signed URL endpoint
class AudioFileUrlInfo {
  final String id;
  final String status; // 'cached' | 'pending' | 'unavailable'
  final String? signedUrl;
  final String? contentType;
  final double duration;

  AudioFileUrlInfo({required this.id, required this.status, this.signedUrl, this.contentType, required this.duration});

  factory AudioFileUrlInfo.fromJson(Map<String, dynamic> json) {
    return AudioFileUrlInfo.fromGenerated(wire.GeneratedAudioFileUrlInfo.fromJson(json));
  }

  factory AudioFileUrlInfo.fromGenerated(wire.GeneratedAudioFileUrlInfo generated) {
    return AudioFileUrlInfo(
      id: generated.id,
      status: generated.status,
      signedUrl: generated.signedUrl,
      contentType: generated.contentType,
      duration: generated.duration,
    );
  }

  bool get isCached => status == 'cached' && signedUrl != null;

  String get fileExtension => contentType == 'audio/mpeg' ? 'mp3' : 'wav';
}

/// Conversation-level dense playback artifact from the /urls endpoint: one MP3
/// with inter-part gaps collapsed, plus the spans manifest for wall-clock
/// mapping (segment seek, scrubber gap shading).
class ConversationAudioUrlInfo {
  final String status; // 'cached' | 'pending' | 'unavailable'
  final String? signedUrl;
  final String? contentType;
  final double? duration; // wall-clock seconds
  final double? capturedDuration; // seconds of actual audio
  final List<ConversationAudioSpan> spans;

  ConversationAudioUrlInfo({
    required this.status,
    this.signedUrl,
    this.contentType,
    this.duration,
    this.capturedDuration,
    this.spans = const [],
  });

  factory ConversationAudioUrlInfo.fromGenerated(wire.GeneratedConversationAudioUrlInfo generated) {
    return ConversationAudioUrlInfo(
      status: generated.status,
      signedUrl: generated.signedUrl,
      contentType: generated.contentType,
      duration: generated.duration,
      capturedDuration: generated.capturedDuration,
      spans: generated.spans
          .map(
            (s) => ConversationAudioSpan(
              fileId: s.fileId,
              wallOffset: s.wallOffset,
              artifactOffset: s.artifactOffset,
              len: s.len,
            ),
          )
          .toList(),
    );
  }

  bool get isCached => status == 'cached' && signedUrl != null;
}

/// Response of the /urls endpoint. When audio is being prepared, poll again
/// after [pollAfterMs].
class AudioUrlsResponse {
  final List<AudioFileUrlInfo> files;
  final ConversationAudioUrlInfo? conversationAudio;
  final int? pollAfterMs;

  AudioUrlsResponse({required this.files, this.conversationAudio, this.pollAfterMs});

  factory AudioUrlsResponse.fromJson(Map<String, dynamic> json) {
    return AudioUrlsResponse.fromGenerated(wire.GeneratedAudioUrlsResponse.fromJson(json));
  }

  factory AudioUrlsResponse.fromGenerated(wire.GeneratedAudioUrlsResponse generated) {
    return AudioUrlsResponse(
      files: generated.audioFiles.map(AudioFileUrlInfo.fromGenerated).toList(),
      conversationAudio: generated.conversationAudio != null
          ? ConversationAudioUrlInfo.fromGenerated(generated.conversationAudio!)
          : null,
      pollAfterMs: generated.pollAfterMs,
    );
  }

  bool get hasPending {
    if (files.isNotEmpty) return files.any((f) => !f.isCached && f.status != 'unavailable');
    // An empty list can mean audio metadata is still being built.
    final artifact = conversationAudio;
    return artifact == null ? (pollAfterMs ?? 0) > 0 : artifact.status == 'pending';
  }

  /// Playback can start as soon as EITHER the conversation artifact or the
  /// full per-part set is ready — poll loops exit on this, not [hasPending].
  bool get playbackReady => (conversationAudio?.isCached ?? false) || !hasPending;
}

String getAudioStreamUrl({required String conversationId, required String audioFileId, String format = 'wav'}) {
  return '${Env.apiBaseUrl}v1/sync/audio/$conversationId/$audioFileId?format=$format';
}

List<String> getConversationAudioUrls({
  required String conversationId,
  required List<String> audioFileIds,
  String format = 'wav',
}) {
  return audioFileIds
      .map((audioFileId) => getAudioStreamUrl(conversationId: conversationId, audioFileId: audioFileId, format: format))
      .toList();
}

Future<Map<String, String>> getAudioHeaders() async {
  return await buildHeaders(requireAuthCheck: true);
}

/// Pre-cache audio files for a conversation.
Future<void> precacheConversationAudio(String conversationId) async {
  try {
    final headers = await buildHeaders(requireAuthCheck: true);
    await makeApiCall(
      url: '${Env.apiBaseUrl}v1/sync/audio/$conversationId/precache',
      headers: headers,
      method: 'POST',
      body: '',
    );
  } catch (e) {
    Logger.debug('Error pre-caching audio: $e');
  }
}

/// Get signed URLs for audio files in a conversation.
/// Returns direct GCS URLs when cached; pending files are being built
/// server-side and should be re-polled after [AudioUrlsResponse.pollAfterMs].
/// Transport and HTTP failures stay distinguishable in the [ApiProblem]; a
/// genuinely empty conversation still decodes to empty [AudioUrlsResponse.files].
Future<ApiResult<AudioUrlsResponse>> getConversationAudioSignedUrls(
  String conversationId, {
  ApiSend? send,
  ApiExecutionSeams? execution,
}) {
  return executeApi<AudioUrlsResponse>(
    request: ApiRequest(url: '${Env.apiBaseUrl}v1/sync/audio/$conversationId/urls', method: 'GET'),
    send: send,
    execution: execution,
    decode: (body) {
      try {
        final decoded = jsonDecode(body);
        if (decoded is! Map<String, dynamic>) throw const FormatException('Expected audio urls object');
        return AudioUrlsResponse.fromGenerated(wire.GeneratedAudioUrlsResponse.fromJson(decoded));
      } catch (_) {
        throw const FormatException('Invalid audio urls response');
      }
    },
  );
}
