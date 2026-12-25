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

/// Whether the account has a voice profile, or null when the read failed (no answer, an error
/// status, or an unreadable body). Voice setup needs to tell "no profile" from "could not tell".
Future<bool?> userSpeakerProfileStatus() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v3/speech-profile', headers: {}, method: 'GET', body: '');
  if (response == null) return null;
  Logger.debug('userSpeakerProfileStatus: ${response.statusCode}');
  if (response.statusCode != 200) return null;
  try {
    return wire.GeneratedHasSpeechProfileResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).hasProfile;
  } catch (e) {
    Logger.debug('Failed to parse speech profile status: ${e.runtimeType}');
    return null;
  }
}

Future<String?> getUserSpeechProfile() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v4/speech-profile', headers: {}, method: 'GET', body: '');
  if (response == null) return null;
  Logger.debug('getUserSpeechProfile: ${response.statusCode}');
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
    Logger.debug('uploadProfile: ${response.statusCode}');

    if (response.statusCode == 200) {
      wire.GeneratedSpeechProfileUploadResponse.fromJson(
        jsonDecode(response.body) as Map<String, dynamic>,
      );
      return true;
    }
    throw SpeechProfileUploadException(response.statusCode, detail: _errorDetail(response.body));
  } catch (e) {
    Logger.debug('Voice sample upload did not finish: ${e.runtimeType}');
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
  Logger.debug('getExpandedProfileSamples: ${response.statusCode}');
  if (response.statusCode == 200) {
    try {
      final decoded = jsonDecode(response.body);
      if (decoded is! List<dynamic>) return [];
      return wire.GeneratedExpandedSpeechProfileSamplesResponse.fromJsonList(decoded).items;
    } catch (e) {
      Logger.debug('Failed to parse voice samples: ${e.runtimeType}');
      return [];
    }
  }
  return [];
}
