import 'dart:convert';
import 'dart:io';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/schema/gen/device_speech_wire.g.dart' as wire;
import 'package:omi/backend/schema/gen/misc_wire.g.dart' as misc_wire;
import 'package:omi/env/env.dart';
import 'package:omi/utils/logger.dart';

class SpeechProfileUploadException implements Exception {
  const SpeechProfileUploadException(this.statusCode, {this.detail});
  final int statusCode;
  final String? detail;
  @override
  String toString() => 'Speech profile upload failed ($statusCode)';
}

Future<bool> userHasSpeakerProfile() async {
  // True when the read fails, to avoid showing the banner if the request fails or there's no internet.
  return await userSpeakerProfileStatus() ?? true;
}

/// Whether the account has a voice profile, or null when the read failed (no answer, an error
/// status, or an unreadable body). Voice setup needs to tell "no profile" from "could not tell".
Future<bool?> userSpeakerProfileStatus() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v3/speech-profile', headers: {}, method: 'GET', body: '');
  if (response == null) return null;
  Logger.debug('userHasSpeakerProfile: ${response.body}');
  if (response.statusCode != 200) return null;
  try {
    return wire.GeneratedHasSpeechProfileResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).hasProfile;
  } catch (e) {
    Logger.debug('Failed to parse userHasSpeakerProfile response: $e');
    return null;
  }
}

/// Pre-flight check before entering the recording UI, so a known-down
/// streaming primary surfaces as an upfront error dialog instead of a dead
/// recording screen with no questions/progress ever arriving.
Future<bool> isSttAvailable() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v3/speech-profile/stt-availability',
    headers: {},
    method: 'GET',
    body: '',
  );
  // Fail open: a hiccup on the check itself shouldn't block a working flow —
  // the existing STT_UNAVAILABLE detection after repeated failed connects is
  // still the real safety net.
  if (response == null) return true;
  if (response.statusCode == 200) {
    try {
      return wire.GeneratedSttAvailabilityResponse.fromJson(
        jsonDecode(response.body) as Map<String, dynamic>,
      ).available;
    } catch (e) {
      Logger.debug('Failed to parse isSttAvailable response: $e');
      return true;
    }
  }
  return true;
}

Future<String?> getUserSpeechProfile() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v4/speech-profile', headers: {}, method: 'GET', body: '');
  if (response == null) return null;
  Logger.debug('userHasSpeakerProfile: ${response.body}');
  if (response.statusCode == 200) {
    return wire.GeneratedSpeechProfileResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>).url;
  }
  return null;
}

String? _errorDetail(String body) {
  try {
    final detail = misc_wire.GeneratedErrorResponse.fromJson(jsonDecode(body) as Map<String, dynamic>).detail;
    return detail is String ? detail : null;
  } catch (_) {
    return null;
  }
}

Future<bool> uploadProfile(File file) async {
  try {
    var response = await makeMultipartApiCall(
      url: '${Env.apiBaseUrl}v3/upload-audio',
      files: [file],
      fileFieldName: 'file',
    );

    if (response.statusCode == 200) {
      final data = wire.GeneratedSpeechProfileUploadResponse.fromJson(
        jsonDecode(response.body) as Map<String, dynamic>,
      );
      Logger.debug('uploadProfile Response url: ${data.url}');
      return true;
    } else {
      Logger.debug('Failed to upload sample. Status code: ${response.statusCode} body: ${response.body}');
      throw SpeechProfileUploadException(response.statusCode, detail: _errorDetail(response.body));
    }
  } catch (e) {
    Logger.debug('An error occurred uploadSample: $e');
    rethrow;
  }
}

Future<List<String>> getExpandedProfileSamples() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v3/speech-profile/expand',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null) return [];
  Logger.debug('getExpandedProfileSamples: ${response.body}');
  if (response.statusCode == 200) {
    try {
      final decoded = jsonDecode(response.body);
      if (decoded is! List<dynamic>) return [];
      return wire.GeneratedExpandedSpeechProfileSamplesResponse.fromJsonList(decoded).items;
    } catch (e) {
      Logger.debug('Failed to parse getExpandedProfileSamples response: $e');
      return [];
    }
  }
  return [];
}

Future<bool> deleteProfileSample(String conversationId, int segmentIdx, {String? personId}) async {
  var response = await makeApiCall(
    url:
        '${Env.apiBaseUrl}v3/speech-profile/expand?memory_id=$conversationId&segment_idx=$segmentIdx&person_id=$personId',
    headers: {},
    method: 'DELETE',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('deleteProfileSample: ${response.body}');
  if (response.statusCode == 200) {
    try {
      final data = wire.GeneratedSpeechProfileMutationResponse.fromJson(
        jsonDecode(response.body) as Map<String, dynamic>,
      );
      return data.status == 'ok';
    } catch (e) {
      Logger.debug('Failed to parse deleteProfileSample response: $e');
      return false;
    }
  }
  return false;
}
