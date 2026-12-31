import 'dart:convert';

import 'package:collection/collection.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_timezone/flutter_timezone.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/api_result.dart' show ApiExecutionSeams;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/user_data_export.dart' as export_user_data;
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/gen/misc_wire.g.dart' as misc_wire;
import 'package:omi/backend/schema/gen/people_wire.g.dart' as people_wire;
import 'package:omi/backend/schema/gen/subscription_usage_wire.g.dart' as subscription_wire;
import 'package:omi/backend/schema/gen/users_wire.g.dart' as wire;
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/legacy_pendant_cleanup.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/analytics/registry/events.g.dart' show PendantStopQuestionAnsweredReason;
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:uuid/uuid.dart';

/// Optional note delivery is independent of the reason event and confirmation.
Future<void> submitPendantStopFeedback(
  String uid,
  PendantStopQuestionAnsweredReason reason,
  String details,
  int daysWithoutConnection, {
  ApiExecutionSeams? execution,
}) async {
  final response = await sendUncaughtApiCall(
    url: '${Env.apiBaseUrl}v1/users/pendant-stop-feedback',
    headers: const {},
    method: 'POST',
    body: jsonEncode({
      'reason': reason.wireName,
      'details': details,
      'days_without_connection': daysWithoutConnection,
    }),
    retries: 0,
    signOutOn401: false,
    execution: execution,
    canSend: () => SharedPreferencesUtil().uid == uid,
  );
  if (response.statusCode != 204) {
    Logger.debug('Pendant feedback note delivery incomplete: ${response.statusCode}');
  }
}

enum MobileFeedbackKind { summaryHelpfulness, recordingQuality }

/// The server-owned object used to verify the feedback target. Recording
/// quality can be attached to a conversation when the client only has the
/// conversation projection; the server must then verify that conversation
/// directly rather than guessing a recording-session identity.
enum MobileFeedbackTargetKind { conversation, recording }

enum MobileFeedbackReason {
  summaryInaccurate,
  summaryIncomplete,
  summaryIrrelevant,
  summaryWrongContext,
  summaryOther,
  recordingMissingAudio,
  recordingPoorTranscription,
  recordingWrongSpeaker,
  recordingDelayedOrStuck,
  recordingFragmentedOrDuplicated,
  recordingOther,
}

String _mobileFeedbackKindValue(MobileFeedbackKind kind) => switch (kind) {
      MobileFeedbackKind.summaryHelpfulness => 'summary_helpfulness',
      MobileFeedbackKind.recordingQuality => 'recording_quality',
    };

String _mobileFeedbackTargetKindValue(MobileFeedbackTargetKind kind) => switch (kind) {
      MobileFeedbackTargetKind.conversation => 'conversation',
      MobileFeedbackTargetKind.recording => 'recording',
    };

String _mobileFeedbackReasonValue(MobileFeedbackReason reason) => switch (reason) {
      MobileFeedbackReason.summaryInaccurate => 'summary_inaccurate',
      MobileFeedbackReason.summaryIncomplete => 'summary_incomplete',
      MobileFeedbackReason.summaryIrrelevant => 'summary_irrelevant',
      MobileFeedbackReason.summaryWrongContext => 'summary_wrong_context',
      MobileFeedbackReason.summaryOther => 'summary_other',
      MobileFeedbackReason.recordingMissingAudio => 'recording_missing_audio',
      MobileFeedbackReason.recordingPoorTranscription => 'recording_poor_transcription',
      MobileFeedbackReason.recordingWrongSpeaker => 'recording_wrong_speaker',
      MobileFeedbackReason.recordingDelayedOrStuck => 'recording_delayed_or_stuck',
      MobileFeedbackReason.recordingFragmentedOrDuplicated => 'recording_fragmented_or_duplicated',
      MobileFeedbackReason.recordingOther => 'recording_other',
    };

/// Persist explicit, content-free mobile feedback through the idempotent
/// feedback ledger. The caller can reuse [feedbackId] when retrying a 503.
class MobileFeedbackReceipt {
  const MobileFeedbackReceipt({required this.feedbackId, required this.eventId, required this.created});

  final String feedbackId;
  final String eventId;
  final bool created;

  /// Parses the server's durable-write receipt. A 201 alone is insufficient:
  /// callers may only complete the product journey after the ledger confirms
  /// persistence and returns its bounded event coordinate.
  static MobileFeedbackReceipt? fromJson(Map<String, dynamic> payload, {required String expectedFeedbackId}) {
    try {
      // The generated model applies OpenAPI defaults for these fields. Keep
      // the receipt gate strict: both markers must be present on the wire so
      // a bare 201-shaped body cannot masquerade as a durable ledger write.
      if (!payload.containsKey('persisted') || !payload.containsKey('schema_version')) {
        return null;
      }
      final generated = wire.GeneratedMobileFeedbackReceipt.fromJson(payload);
      return fromGenerated(generated, expectedFeedbackId: expectedFeedbackId);
    } catch (_) {
      return null;
    }
  }

  static MobileFeedbackReceipt? fromGenerated(
    wire.GeneratedMobileFeedbackReceipt payload, {
    required String expectedFeedbackId,
  }) {
    if (payload.schemaVersion != 'mobile_feedback_receipt.v1' ||
        payload.persisted != true ||
        payload.feedbackId != expectedFeedbackId ||
        payload.eventId.isEmpty ||
        payload.eventId.length > 128) {
      return null;
    }
    return MobileFeedbackReceipt(feedbackId: expectedFeedbackId, eventId: payload.eventId, created: payload.created);
  }
}

/// Signature of [submitMobileFeedback]. Callers that surface the feedback flow
/// accept an override of this shape so tests can observe the request path.
typedef MobileFeedbackSubmit = Future<MobileFeedbackReceipt?> Function({
  required MobileFeedbackKind kind,
  required String targetId,
  required int value,
  MobileFeedbackReason? reason,
  String? correlationId,
  String? feedbackId,
  required MobileFeedbackTargetKind targetKind,
});

Future<MobileFeedbackReceipt?> submitMobileFeedback({
  required MobileFeedbackKind kind,
  required String targetId,
  required int value,
  MobileFeedbackReason? reason,
  String? correlationId,
  String? feedbackId,
  required MobileFeedbackTargetKind targetKind,
}) async {
  if (targetId.isEmpty || (value != -1 && value != 1)) return null;
  final id = feedbackId ?? correlationId ?? const Uuid().v4();
  String appNamespace;
  try {
    appNamespace = PlatformManager.instance.appNamespace;
  } catch (_) {
    appNamespace = 'unknown';
  }
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/mobile/feedback',
    headers: {},
    method: 'POST',
    body: jsonEncode({
      'schema_version': 'mobile_feedback.v1',
      'feedback_id': id,
      'kind': _mobileFeedbackKindValue(kind),
      'target_kind': _mobileFeedbackTargetKindValue(targetKind),
      'target_id': targetId,
      'value': value,
      'client_app_namespace': appNamespace,
      'client_app_profile': Env.profile.name,
      if (reason != null) 'reason': _mobileFeedbackReasonValue(reason),
      if (correlationId != null) 'correlation_id': correlationId,
    }),
  );
  if (response?.statusCode != 201 || response == null) return null;
  try {
    final payload = wire.GeneratedMobileFeedbackReceipt.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    return MobileFeedbackReceipt.fromGenerated(payload, expectedFeedbackId: id);
  } catch (_) {
    return null;
  }
}

Future<bool> updateUserGeolocation({required Geolocation geolocation}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/geolocation',
    headers: {},
    method: 'PATCH',
    body: jsonEncode(geolocation.toJson()),
  );
  if (response == null) return false;
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

/// Saves the URL without enabling delivery. Older backends refuse PUT without changing anything;
/// do not fall back to POST, which implicitly enables webhooks.
Future<bool> setUserWebhookUrl({
  required String type,
  required String url,
  bool Function()? canSend,
  ApiExecutionSeams? execution,
}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/developer/webhook/$type',
    headers: {},
    method: 'PUT',
    body: jsonEncode({'url': url}),
    canSend: canSend,
    execution: execution,
  );
  if (!(canSend?.call() ?? true)) return false;
  if (response == null) return false;
  if (response.statusCode == 200) return true;
  return false;
}

/// The webhook URL saved for [type], `''` when none is set, or null when it could not be read: a
/// failed read is not an unset webhook, and saving it back as empty turns the webhook off.
Future<String?> getUserWebhookUrl({
  required String type,
  bool Function()? canSend,
  ApiExecutionSeams? execution,
}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/developer/webhook/$type',
    headers: {},
    method: 'GET',
    body: '',
    canSend: canSend,
    execution: execution,
  );
  if (!(canSend?.call() ?? true)) return null;
  if (response == null) return null;
  if (response.statusCode == 200) {
    final data = wire.GeneratedUserWebhookUrlResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    return data.url ?? '';
  }
  return null;
}

Future<bool> disableWebhook({required String type, bool Function()? canSend, ApiExecutionSeams? execution}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/developer/webhook/$type/disable',
    headers: {},
    method: 'POST',
    body: '',
    canSend: canSend,
    execution: execution,
  );
  if (!(canSend?.call() ?? true)) return false;
  if (response == null) return false;
  if (response.statusCode == 200) return true;
  return false;
}

Future<bool> enableWebhook({required String type, bool Function()? canSend, ApiExecutionSeams? execution}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/developer/webhook/$type/enable',
    headers: {},
    method: 'POST',
    body: '',
    canSend: canSend,
    execution: execution,
  );
  if (!(canSend?.call() ?? true)) return false;
  if (response == null) return false;
  if (response.statusCode == 200) return true;
  return false;
}

Future webhooksStatus({bool Function()? canSend, ApiExecutionSeams? execution}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/developer/webhooks/status',
    headers: {},
    method: 'GET',
    body: '',
    canSend: canSend,
    execution: execution,
  );
  if (!(canSend?.call() ?? true)) return null;
  if (response == null) return null;
  if (response.statusCode == 200) {
    final decoded = jsonDecode(response.body) as Map<String, dynamic>;
    return wire.GeneratedUserWebhooksStatusResponse.fromJson(decoded).toJson();
  }
  return null;
}

/// [onAccepted] gets the date of the deletion. Joining one that runs keeps its date, a new one after a restore has another.
Future<bool> deleteAccount({String? reason, String? reasonDetails, void Function(DateTime? wipeAt)? onAccepted}) async {
  final hasFeedback = (reason != null && reason.isNotEmpty) || (reasonDetails != null && reasonDetails.isNotEmpty);
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/delete-account?grace=true',
    headers: hasFeedback ? {'Content-Type': 'application/json'} : {},
    method: 'DELETE',
    body: hasFeedback ? jsonEncode({'reason': reason, 'reason_details': reasonDetails}) : '',
  );
  if (response == null) return false;
  Logger.debug('deleteAccount response: ${response.body}');
  if (response.statusCode != 200) return false;
  final json = jsonDecode(response.body) as Map<String, dynamic>;
  if (wire.GeneratedUserStatusResponse.fromJson(json).status != 'ok') return false;
  onAccepted?.call(DateTime.tryParse('${json['wipe_at']}'));
  return true;
}

Future<bool> setRecordingPermission(bool value) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/store-recording-permission?value=$value',
    headers: {},
    method: 'POST',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('storeRecordingPermission response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

Future<bool?> getStoreRecordingPermission() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/store-recording-permission',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null) return null;
  Logger.debug('getStoreRecordingPermission response: ${response.body}');
  if (response.statusCode == 200) {
    return wire.GeneratedStoreRecordingPermissionResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).storeRecordingPermission;
  }
  return null;
}

Future<bool> deletePermissionAndRecordings() async {
  final auth = AuthService.instance;
  final session = auth.captureSessionSnapshot();
  if (session == null) return false;
  bool current() => auth.isSessionSnapshotCurrent(session);
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/store-recording-permission',
    headers: {},
    method: 'DELETE',
    canSend: current,
    body: '',
  );
  if (response == null) return false;
  Logger.debug('deletePermissionAndRecordings response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  if (data.status != 'ok' || !current()) return false;
  await eraseLegacyPendantRecordings(session.ownerUid);
  return true;
}

Future<bool> setPrivateCloudSyncEnabled(
  bool value, {
  bool Function()? canSend,
  @visibleForTesting ApiExecutionSeams? execution,
}) async {
  final auth = execution?.auth ?? AuthService.instance;
  final session = auth.captureSessionSnapshot();
  bool current() => session != null && auth.isSessionSnapshotCurrent(session) && (canSend?.call() ?? true);
  if (!current()) return false;

  try {
    final response = await sendUncaughtApiCall(
      url: '${Env.apiBaseUrl}v1/users/private-cloud-sync?value=$value',
      headers: {},
      method: 'POST',
      body: '',
      // The server normally ends this request after 20 seconds.
      timeout: const Duration(seconds: 30),
      execution: execution,
      canSend: current,
    );
    if (!current() || response.statusCode != 200) return false;
    final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    return data.status == 'ok';
  } on AuthTokenUnavailableException {
    return false;
  }
}

/// Returns the server's private-cloud-sync flag, or `null` when the value
/// could not be fetched (no response / non-200). Never coerce a fetch failure
/// into `false` — callers must preserve the last known state instead of
/// silently flipping the toggle off on a transient network error.
/// Each read is a request of its own, so its answer cannot predate a write that came before it.
Future<bool?> getPrivateCloudSyncEnabled() async {
  final auth = AuthService.instance;
  final session = auth.captureSessionSnapshot();
  if (session == null) return null;
  bool current() => auth.isSessionSnapshotCurrent(session);

  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/private-cloud-sync',
    headers: {},
    method: 'GET',
    body: '',
    shareGet: false,
    canSend: current,
  );
  if (!current() || response?.statusCode != 200) return null;
  return wire.GeneratedPrivateCloudSyncResponse.fromJson(
    jsonDecode(response!.body) as Map<String, dynamic>,
  ).privateCloudSyncEnabled;
}

Future<Person?> createPerson(String name) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/people',
    headers: {},
    method: 'POST',
    body: jsonEncode({'name': name}),
  );
  if (response == null) return null;
  Logger.debug('createPerson response: ${response.body}');
  if (response.statusCode == 200) {
    return Person.fromGenerated(
      people_wire.GeneratedPerson.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
    );
  }
  return null;
}

class PeopleListResponse {
  const PeopleListResponse({required this.people, this.statsTruncated = false});

  final List<Person> people;
  final bool statsTruncated;

  static PeopleListResponse? fromResponse(http.Response response) {
    if (response.statusCode != 200) return null;
    List<dynamic> peopleJson = jsonDecode(response.body);
    List<Person> people = peopleJson.mapIndexed((idx, json) {
      return Person.fromGenerated(
        people_wire.GeneratedPerson.fromJson(json as Map<String, dynamic>),
        colorIdx: idx % speakerColors.length,
      );
    }).toList();
    // sort by name
    people.sort((a, b) => a.name.compareTo(b.name));
    return PeopleListResponse(people: people, statsTruncated: isOmiListTruncated(response));
  }
}

Future<PeopleListResponse?> getAllPeople({bool includeSpeechSamples = true, bool includeStats = false}) async {
  var response = await makeApiCall(
    url:
        '${Env.apiBaseUrl}v1/users/people?include_speech_samples=$includeSpeechSamples${includeStats ? '&include_stats=true' : ''}',
    headers: {},
    method: 'GET',
    // People reloads after a pin or sample edit must not join a pre-edit read.
    shareGet: !includeStats,
    body: '',
  );
  if (response == null) return null;
  return PeopleListResponse.fromResponse(response);
}

@visibleForTesting
String personNamePath(String personId, String newName) =>
    'v1/users/people/$personId/name?value=${Uri.encodeQueryComponent(newName)}';

Future<bool> updatePersonName(String personId, String newName) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}${personNamePath(personId, newName)}',
    headers: {},
    method: 'PATCH',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('updatePersonName response: ${response.body}');
  return response.statusCode == 200;
}

@visibleForTesting
String personPinnedPath(String personId, bool pinned) => 'v1/users/people/$personId/pinned?value=$pinned';

/// Pins or unpins a person. True when the server stored it.
Future<bool> setPersonPinned(String personId, bool pinned) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}${personPinnedPath(personId, pinned)}',
    headers: {},
    method: 'PATCH',
    body: '',
  );
  return response != null && response.statusCode == 200;
}

Future<bool> deletePerson(String personId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/people/$personId',
    headers: {},
    method: 'DELETE',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('deletePerson response: ${response.body}');
  return response.statusCode == 204;
}

/// Sent once: the server deletes by position, so a repeat after a lost answer would delete the next sample.
/// [sampleId] is the file name in the sample's URL; the server refuses when another sample holds the position.
/// False when it was refused or when the answer is unknown.
Future<bool> deletePersonSpeechSample(String personId, int sampleIndex, String sampleId) async {
  var response = await makeApiCall(
    url:
        '${Env.apiBaseUrl}v1/users/people/$personId/speech-samples/$sampleIndex?sample_id=${Uri.encodeQueryComponent(sampleId)}',
    headers: {},
    method: 'DELETE',
    body: '',
    retries: 0,
  );
  if (response == null) return false;
  Logger.debug('deletePersonSpeechSample: ${response.statusCode}');
  return response.statusCode == 200;
}

/*Analytics*/

@visibleForTesting
String conversationSummaryRatingPath(String conversationId, int value, {String? reason}) {
  var path = 'v1/users/analytics/memory_summary?memory_id=$conversationId&value=$value';
  if (reason != null && reason.isNotEmpty) {
    path += '&reason=${Uri.encodeQueryComponent(reason)}';
  }
  return path;
}

Future<bool> setConversationSummaryRating(String conversationId, int value, {String? reason}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}${conversationSummaryRatingPath(conversationId, value, reason: reason)}',
    headers: {},
    method: 'POST',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('setConversationSummaryRating response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

@visibleForTesting
String chatMessageRatingPath(String messageId, int value, {String? reason}) {
  var path = 'v1/users/analytics/chat_message?message_id=$messageId&value=$value';
  if (reason != null && reason.isNotEmpty) {
    path += '&reason=${Uri.encodeQueryComponent(reason)}';
  }
  return path;
}

Future<bool> setMessageResponseRating(String messageId, int value, {String? reason}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}${chatMessageRatingPath(messageId, value, reason: reason)}',
    headers: {},
    method: 'POST',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('setMessageResponseRating response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

Future<bool> getHasConversationSummaryRating(String conversationId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/analytics/memory_summary?memory_id=$conversationId',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('getHasConversationSummaryRating response: ${response.body}');

  try {
    return wire.GeneratedMemorySummaryRatingResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).hasRating;
  } catch (e) {
    return false;
  }
}

// User language preference API calls

/// Picker options as name -> code, in server order. Null on any failure.
Future<Map<String, String>?> getAvailableLanguages() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/available-languages',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null || response.statusCode != 200) return null;

  try {
    final parsed = wire.GeneratedAvailableLanguagesResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    if (parsed.languages.isEmpty) return null;
    return {for (final language in parsed.languages) language.name: language.code};
  } catch (e) {
    Logger.debug('Error parsing getAvailableLanguages response: $e');
    return null;
  }
}

/// Null when the account has no language yet. Throws when it could not be read: the app asks an account
/// without a language to choose one, and that choice replaces the saved one.
Future<String?> getUserPrimaryLanguage() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v1/users/language', headers: {}, method: 'GET', body: '');
  if (response == null || response.statusCode != 200) throw Exception('Failed to load the primary language');
  Logger.debug('getUserPrimaryLanguage response: ${response.body}');
  final language =
      wire.GeneratedUserLanguageResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>).language;
  return language == null || language.isEmpty ? null : language;
}

/// Returns the server-decided `single_language_mode` on success, null on
/// failure. The server derives eligibility from the live STT capability
/// policy (#10022) — clients must not re-decide it locally.
Future<bool?> setUserPrimaryLanguage(
  String languageCode, {
  bool Function()? canSend,
  ApiExecutionSeams? execution,
}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/language',
    headers: {},
    method: 'PATCH',
    body: jsonEncode({'language': languageCode}),
    canSend: canSend,
    execution: execution,
  );
  if (response == null) return null;
  Logger.debug('setUserPrimaryLanguage response: ${response.body}');
  if (response.statusCode != 200) return null;
  final data = wire.GeneratedUserLanguageUpdateResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  if (data.status != 'ok') return null;
  return data.singleLanguageMode;
}

Future<bool> setPreferredSummarizationAppServer(String appId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/preferences/app?app_id=$appId',
    headers: {},
    method: 'PUT',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('setPreferredSummarizationAppServer response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

/// Clears the server preferred summary template, so automatic processing uses Omi's own summary.
Future<bool> clearPreferredSummarizationAppServer() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/preferences/app',
    headers: {},
    method: 'DELETE',
    body: '',
  );
  if (response == null) return false;
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

Future<String?> getUsageDeviceTimeZone() async {
  try {
    return (await FlutterTimezone.getLocalTimezone()).identifier;
  } catch (_) {
    // The server falls back to the stored timezone, then UTC.
    return null;
  }
}

Future<UserUsageResponse?> getUserUsage({required String period, required String? timeZone}) async {
  final url = Uri.parse(
    '${Env.apiBaseUrl}v1/users/me/usage',
  ).replace(queryParameters: {'period': period, if (timeZone != null) 'time_zone': timeZone});
  var response = await makeApiCall(url: url.toString(), headers: {}, method: 'GET', body: '');
  if (response == null) return null;
  Logger.debug('getUserUsage response: ${response.body}');
  if (response.statusCode == 200) {
    return UserUsageResponse.fromGenerated(
      subscription_wire.GeneratedUserUsageResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
    );
  }
  return null;
}

/// Returns `null` on a failed fetch, so a transient error is not read as a user
/// who never opted in.
Future<Map<String, dynamic>?> getTrainingDataOptIn() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/training-data-opt-in',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null) return null;
  Logger.debug('getTrainingDataOptIn response: ${response.body}');
  if (response.statusCode == 200) {
    return wire.GeneratedTrainingDataOptInResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>).toJson();
  }
  return null;
}

Future<bool> setTrainingDataOptIn() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/training-data-opt-in',
    headers: {},
    method: 'POST',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('setTrainingDataOptIn response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

// Transcription Preferences

Future<Map<String, dynamic>?> getTranscriptionPreferences() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/transcription-preferences',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null) return null;
  Logger.debug('getTranscriptionPreferences response: ${response.body}');
  if (response.statusCode == 200) {
    return wire.GeneratedTranscriptionPreferencesResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).toJson();
  }
  return null;
}

Future<bool> setTranscriptionPreferences({bool? singleLanguageMode, List<String>? vocabulary}) async {
  final body = wire.GeneratedTranscriptionPreferencesUpdate(
    singleLanguageMode: singleLanguageMode,
    vocabulary: vocabulary,
  );

  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/transcription-preferences',
    headers: {},
    method: 'PATCH',
    body: jsonEncode(body.toJson()),
  );
  if (response == null) return false;
  Logger.debug('setTranscriptionPreferences response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

Future<UserSubscriptionResponse?> getUserSubscription() async {
  final owner = PhoneFirst.captureAllowanceOwner();
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/me/subscription',
    headers: PhoneFirst.subscriptionHeaders(),
    method: 'GET',
    body: '',
    canSend: owner == null ? null : () => owner == PhoneFirst.captureAllowanceOwner(),
  );
  if (response == null) return null;
  Logger.debug('getUserSubscription response: ${response.body}');
  if (response.statusCode == 200) {
    // fromJson also reads `cloud_held_audio` (SCA-6157 C), which the generated wire does not carry yet.
    return UserSubscriptionResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  }
  return null;
}

/// What `POST /v1/users/cloud-held-audio/process` answered (SCA-6157 C, contract §4).
sealed class CloudHeldProcessOutcome {
  const CloudHeldProcessOutcome();
}

/// Held units released newest first within this month's remaining minutes; [leftCount] stay held.
class CloudHeldProcessReleased extends CloudHeldProcessOutcome {
  const CloudHeldProcessReleased({
    required this.releasedCount,
    required this.releasedSeconds,
    required this.leftCount,
    required this.leftSeconds,
    this.remainingSeconds,
    this.truncated = false,
  });

  final int releasedCount;
  final int releasedSeconds;
  final int leftCount;
  final int leftSeconds;

  /// Minutes left after the run; null means unlimited.
  final int? remainingSeconds;

  /// The server stopped at its per-request bound; another request (new key) may release more.
  final bool truncated;

  static CloudHeldProcessReleased fromJson(Map<String, dynamic> json) {
    int readInt(Object? value) => value is num ? value.toInt() : 0;
    final remaining = json['remaining_seconds'];
    return CloudHeldProcessReleased(
      releasedCount: readInt(json['released_count']),
      releasedSeconds: readInt(json['released_seconds']),
      leftCount: readInt(json['left_count']),
      leftSeconds: readInt(json['left_seconds']),
      remainingSeconds: remaining is num ? remaining.toInt() : null,
      truncated: json['truncated'] == true,
    );
  }
}

/// 402: no minutes left this month and nothing was released.
class CloudHeldProcessNoMinutes extends CloudHeldProcessOutcome {
  const CloudHeldProcessNoMinutes();
}

/// 404: nothing is held (for that conversation).
class CloudHeldProcessNothingHeld extends CloudHeldProcessOutcome {
  const CloudHeldProcessNothingHeld();
}

/// 409: another process run for this owner is already going.
class CloudHeldProcessInProgress extends CloudHeldProcessOutcome {
  const CloudHeldProcessInProgress();
}

/// Transport failure, 503 or an unexpected answer; the same idempotency key may be retried.
class CloudHeldProcessFailed extends CloudHeldProcessOutcome {
  const CloudHeldProcessFailed();
}

/// Explicit, idempotent: process held cloud audio newest first within this month's minutes, or
/// only [conversationId]'s held audio.
Future<CloudHeldProcessOutcome> postCloudHeldAudioProcess(
    {required String idempotencyKey, String? conversationId}) async {
  if (idempotencyKey.length < 8 || idempotencyKey.length > 128) {
    throw ArgumentError.value(idempotencyKey, 'idempotencyKey', 'Must contain 8..128 characters');
  }
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/cloud-held-audio/process',
    headers: {'Idempotency-Key': idempotencyKey},
    method: 'POST',
    body: jsonEncode({if (conversationId != null) 'conversation_id': conversationId}),
  );
  return cloudHeldProcessOutcome(response?.statusCode, response?.body);
}

@visibleForTesting
CloudHeldProcessOutcome cloudHeldProcessOutcome(int? statusCode, String? body) {
  switch (statusCode) {
    case 200:
      try {
        final decoded = jsonDecode(body ?? '');
        if (decoded is Map<String, dynamic>) return CloudHeldProcessReleased.fromJson(decoded);
      } catch (_) {}
      return const CloudHeldProcessFailed();
    case 402:
      return const CloudHeldProcessNoMinutes();
    case 404:
      return const CloudHeldProcessNothingHeld();
    case 409:
      return const CloudHeldProcessInProgress();
    default:
      return const CloudHeldProcessFailed();
  }
}

/// Explicit, authenticated and idempotent backlog choice. Reset alone never calls this.
Future<ProcessingBacklog?> processProcessingBacklog({required String idempotencyKey}) async {
  if (idempotencyKey.length < 8 || idempotencyKey.length > 128) {
    throw ArgumentError.value(idempotencyKey, 'idempotencyKey', 'Must contain 8..128 characters');
  }
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/processing-backlog/process',
    headers: {'Idempotency-Key': idempotencyKey},
    method: 'POST',
    body: '{}',
  );
  // The server's own refusal: the limit was reached after the last subscription read.
  if (response?.statusCode == 402) return const ProcessingBacklog(state: 'capped', budgetExhausted: true);
  if (response == null || response.statusCode != 200) return null;
  return ProcessingBacklog.fromGenerated(
    subscription_wire.GeneratedProcessingBacklog.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
  );
}

// Daily Summary Settings

class DailySummarySettings {
  final bool enabled;
  final int hour; // Local hour (0-23)

  DailySummarySettings({required this.enabled, required this.hour});

  factory DailySummarySettings.fromJson(Map<String, dynamic> json) {
    return DailySummarySettings(
      enabled: json['enabled'] ?? true,
      hour: json['hour'] ?? 22, // Default to 10 PM
    );
  }
}

Future<DailySummarySettings?> getDailySummarySettings() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/daily-summary-settings',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null) return null;
  Logger.debug('getDailySummarySettings response: ${response.body}');
  if (response.statusCode == 200) {
    final data = wire.GeneratedDailySummarySettingsResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    return DailySummarySettings(enabled: data.enabled, hour: data.hour);
  }
  return null;
}

Future<bool> setDailySummarySettings({bool? enabled, int? hour}) async {
  Map<String, dynamic> body = {};
  if (enabled != null) {
    body['enabled'] = enabled;
  }
  if (hour != null) {
    body['hour'] = hour;
  }

  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/daily-summary-settings',
    headers: {},
    method: 'PATCH',
    body: jsonEncode(body),
  );
  if (response == null) return false;
  Logger.debug('setDailySummarySettings response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

// Daily Summaries API

/// `ok` is false when the recaps could not be read (no response / non-200 /
/// unparsable body). Callers must not treat that as the user having no recaps.
Future<({List<DailySummary> items, bool ok})> getDailySummaries({int limit = 30, int offset = 0}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/daily-summaries?limit=$limit&offset=$offset',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null || response.statusCode != 200) return (items: const <DailySummary>[], ok: false);

  try {
    final data = wire.GeneratedDailySummariesResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    if (data.summaries == null) {
      throw const FormatException('Invalid daily recap list response');
    }
    return (items: data.summaries?.map(DailySummary.fromGenerated).toList() ?? <DailySummary>[], ok: true);
  } catch (e) {
    Logger.debug('Error parsing daily summaries: $e');
    return (items: const <DailySummary>[], ok: false);
  }
}

/// Null when there is no such summary (404). Throws when it could not be read.
Future<DailySummary?> getDailySummary(String summaryId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/daily-summaries/$summaryId',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response?.statusCode == 404) return null;
  if (response == null || response.statusCode != 200) throw Exception('Failed to load the summary');
  final data = wire.GeneratedDailySummaryResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return DailySummary.fromGenerated(data);
}

Future<bool> setDailySummaryVisibility(String summaryId, {String visibility = 'shared'}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/daily-summaries/$summaryId/visibility?value=$visibility',
    headers: {},
    method: 'PATCH',
    body: '',
  );
  if (response == null || response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status.toLowerCase() == 'ok';
}

/// Regenerate a daily summary in place. Backend re-runs generation for the
/// summary's date and overwrites the same doc. Returns the refreshed
/// summary on success, null on failure.
/// Backend route: POST /v1/users/daily-summaries/{summary_id}/regenerate.
/// Returns a `RegenerateResult` carrying the new summary or a structured
/// error so the UI can distinguish "no conversations" / cooldown / other.
class RegenerateDailySummaryResult {
  final DailySummary? summary;
  final int? statusCode;
  final String? errorDetail;

  RegenerateDailySummaryResult({this.summary, this.statusCode, this.errorDetail});

  bool get success => summary != null;
}

Future<RegenerateDailySummaryResult> regenerateDailySummary(String summaryId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/daily-summaries/$summaryId/regenerate',
    headers: {},
    method: 'POST',
    body: '',
  );
  if (response == null) {
    return RegenerateDailySummaryResult(statusCode: null, errorDetail: null);
  }
  if (response.statusCode != 200) {
    String? detail;
    try {
      final body = misc_wire.GeneratedErrorResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
      if (body.detail is String) detail = body.detail as String;
    } catch (_) {}
    return RegenerateDailySummaryResult(statusCode: response.statusCode, errorDetail: detail);
  }
  try {
    final data = wire.GeneratedDailySummaryResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    return RegenerateDailySummaryResult(summary: DailySummary.fromGenerated(data), statusCode: 200);
  } catch (e) {
    Logger.debug('Error parsing regenerated daily summary: $e');
    return RegenerateDailySummaryResult(statusCode: 200);
  }
}

/// Delete a daily summary by id. Returns true on success.
/// Backend route: DELETE /v1/users/daily-summaries/{summary_id}.
Future<bool> deleteDailySummary(String summaryId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/daily-summaries/$summaryId',
    headers: {},
    method: 'DELETE',
    body: '',
  );
  if (response == null) return false;
  // 200 = deleted, 404 = already gone (treat as success — user expectation matches).
  if (response.statusCode == 404) return true;
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

// Onboarding State

Future<Map<String, dynamic>?> getUserOnboardingState() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v1/users/onboarding', headers: {}, method: 'GET', body: '');
  Logger.debug('getUserOnboardingState status: ${response?.statusCode}');
  if (response == null) return null;
  if (response.statusCode == 200) {
    return wire.GeneratedOnboardingStateResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>).toJson();
  }
  return null;
}

Future<bool> updateUserOnboardingState({
  required AuthSessionSnapshot session,
  bool? completed,
  String? acquisitionSource,
  bool? deviceOnboardingCompleted,
}) async {
  Map<String, dynamic> body = {};
  if (completed != null) {
    body['completed'] = completed;
  }
  if (acquisitionSource != null) {
    body['acquisition_source'] = acquisitionSource;
  }
  if (deviceOnboardingCompleted != null) {
    body['device_onboarding_completed'] = deviceOnboardingCompleted;
  }

  return _postOnboardingUpdate(session, 'onboarding', 'PATCH', body);
}

Future<bool> recordWaitingRoomVisit(AuthSessionSnapshot session, String action) =>
    _postOnboardingUpdate(session, 'waiting-room', 'POST', {'action': action});

Future<bool> _postOnboardingUpdate(
  AuthSessionSnapshot session,
  String path,
  String method,
  Map<String, dynamic> body,
) async {
  try {
    final response = await sendUncaughtApiCall(
      url: '${Env.apiBaseUrl}v1/users/$path',
      headers: {},
      method: method,
      body: jsonEncode(body),
      canSend: () => AuthService.instance.isSessionSnapshotCurrent(session),
    );
    if (!AuthService.instance.isSessionSnapshotCurrent(session) || response.statusCode != 200) return false;
    final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    return data.status == 'ok';
  } catch (_) {
    return false;
  }
}

// Mentor Notification Settings

class MentorNotificationSettings {
  final int frequency; // 0-5 where 0=disabled, 1=most selective, 5=most proactive

  MentorNotificationSettings({required this.frequency});

  factory MentorNotificationSettings.fromJson(Map<String, dynamic> json) {
    return MentorNotificationSettings(
      frequency: json['frequency'] ?? 0, // Default to 0 (disabled)
    );
  }
}

Future<MentorNotificationSettings?> getMentorNotificationSettings() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/mentor-notification-settings',
    headers: {},
    method: 'GET',
    body: '',
  );

  Logger.debug('getMentorNotificationSettings response: ${response?.body}');
  if (response != null && response.statusCode == 200) {
    final data = wire.GeneratedMentorNotificationSettingsResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
    return MentorNotificationSettings(frequency: data.frequency);
  }
  return null;
}

Future<bool> setMentorNotificationSettings(int frequency) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/users/mentor-notification-settings',
    headers: {},
    method: 'PATCH',
    body: jsonEncode({'frequency': frequency}),
  );
  if (response == null) return false;

  Logger.debug('setMentorNotificationSettings response: ${response.body}');
  if (response.statusCode != 200) return false;
  final data = wire.GeneratedUserStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  return data.status == 'ok';
}

/// Streams the /v1/users/export endpoint directly to a file, avoiding loading
/// the entire JSON into memory. Returns the file path on success, null on failure.
Future<String?> exportUserDataToFile(
  String filePath, {
  void Function(int bytesReceived)? onProgress,
  void Function(export_user_data.ExportDownloadFailure)? onFailure,
  Future<void>? abortTrigger,
  AuthSessionSnapshot? authorizationSnapshot,
  AuthService? authService,
}) =>
    export_user_data.exportUserDataToFile(
      filePath,
      onProgress: onProgress,
      onFailure: onFailure,
      abortTrigger: abortTrigger,
      authorizationSnapshot: authorizationSnapshot,
      authService: authService,
    );

Future<Map<String, dynamic>?> getFairUseStatus() async {
  var response = await makeApiCall(url: '${Env.apiBaseUrl}v1/fair-use/status', headers: {}, method: 'GET', body: '');
  if (response == null) return null;
  Logger.debug('getFairUseStatus response: ${response.statusCode}');
  if (response.statusCode == 200) {
    final decoded = jsonDecode(response.body) as Map<String, dynamic>;
    return wire.GeneratedFairUseStatusResponse.fromJson(decoded).toJson();
  }
  return null;
}

class DevicePairingState {
  const DevicePairingState({
    required this.previouslyPaired,
    this.firstPairedAt,
    this.firstDevicePairedAt,
    this.accountCreatedAt,
    this.isFirstTimeBuyer,
    this.firstPairingSeenAt,
  });

  final bool previouslyPaired;
  final String? firstPairedAt;
  final String? firstDevicePairedAt;
  final String? accountCreatedAt;
  final bool? isFirstTimeBuyer;
  final String? firstPairingSeenAt;

  factory DevicePairingState.fromJson(Map<String, dynamic> json) {
    final previouslyPaired = json['previously_paired'];
    if (previouslyPaired is! bool) {
      throw const FormatException('Missing boolean previously_paired field');
    }
    return DevicePairingState(
      previouslyPaired: previouslyPaired,
      firstPairedAt: json['first_paired_at'] as String?,
      firstDevicePairedAt: json['first_device_paired_at'] as String?,
      accountCreatedAt: json['account_created_at'] as String?,
      isFirstTimeBuyer: json['is_first_time_buyer'] as bool?,
      firstPairingSeenAt: json['first_pairing_seen_at'] as String?,
    );
  }
}

/// Normalizes a hardware serial or device identifier into a stable pairing key.
String? normalizeDevicePairingKey(String? raw) {
  if (raw == null) return null;
  final trimmed = raw.trim();
  if (trimmed.isEmpty || trimmed.toLowerCase() == 'unknown') return null;
  final normalized = trimmed.replaceAll(':', '').replaceAll('-', '').toUpperCase();
  return normalized.isEmpty ? null : normalized;
}

String _safeCurrentUserId() {
  try {
    return SharedPreferencesUtil().uid;
  } catch (_) {
    return '';
  }
}

/// Queries or records server-side device pairing state for [deviceKey].
///
/// Fails safe by returning `null` when unconfigured, offline, timed out, or
/// when the server returns non-200 / invalid JSON.
Future<DevicePairingState?> checkOrMarkDevicePairingState({
  required String deviceKey,
  String? firmwareVersion,
  required bool markPaired,
  ApiExecutionSeams? execution,
  String? uid,
  void Function(ApiFallbackEvent)? fallback,
}) async {
  final normalizedKey = normalizeDevicePairingKey(deviceKey);
  if (normalizedKey == null) return null;

  String? baseUrl;
  try {
    baseUrl = Env.apiBaseUrl;
  } catch (_) {
    baseUrl = null;
  }
  if ((baseUrl == null || baseUrl.isEmpty) && execution == null) {
    return null;
  }

  final currentUid = uid ?? _safeCurrentUserId();
  if (currentUid.isEmpty && execution == null) {
    return null;
  }

  final effectiveBase = (baseUrl != null && baseUrl.isNotEmpty) ? baseUrl : 'https://api.omi.me/';
  final normalizedBase = effectiveBase.endsWith('/') ? effectiveBase : '$effectiveBase/';
  final body = <String, dynamic>{
    'device_key': normalizedKey,
    if (firmwareVersion != null && firmwareVersion.isNotEmpty && firmwareVersion != 'Unknown')
      'firmware_version': firmwareVersion,
    'mark_paired': markPaired,
  };

  void emitFallback(ApiFallbackReason reason) {
    (fallback ?? recordFallback)(ApiFallbackEvent(reason: reason, outcome: ApiFallbackOutcome.degraded));
  }

  try {
    final response = await makeApiCall(
      url: '${normalizedBase}v1/users/devices/pairing-state',
      headers: const {},
      method: 'POST',
      body: jsonEncode(body),
      timeout: const Duration(seconds: 10),
      retries: 0,
      retryServerErrors: false,
      signOutOn401: false,
      execution: execution,
      canSend: currentUid.isEmpty ? null : () => _safeCurrentUserId() == currentUid,
    );
    if (response == null) {
      emitFallback(ApiFallbackReason.offline);
      return null;
    }
    if (response.statusCode != 200) {
      emitFallback(ApiFallbackReason.error);
      return null;
    }
    final decoded = jsonDecode(response.body);
    if (decoded is! Map<String, dynamic>) {
      emitFallback(ApiFallbackReason.partialDecode);
      return null;
    }
    return DevicePairingState.fromJson(decoded);
  } catch (e) {
    Logger.debug('checkOrMarkDevicePairingState failed: $e');
    emitFallback(ApiFallbackReason.error);
    return null;
  }
}
