import 'package:omi/services/telemetry/phone_resource_observations.dart';
import 'dart:async';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/analytics/lag_work_registry.dart';
import 'sync_upload_refusal.dart';
export 'sync_upload_refusal.dart' show SyncUploadHttpException;
import 'wal_retry_manifest.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:path_provider/path_provider.dart' show getApplicationDocumentsDirectory;
import 'package:omi/backend/preferences.dart';
import 'conversation_page_headers.dart';
export 'conversation_page_headers.dart';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:omi/services/wals/shared_capture_wire.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversation_detail_intent.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/streaming_error.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/services/capture/end_checkpoint.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/backend/http/http_pool_manager.dart';
import 'package:omi/backend/schema/gen/action_items_folders_wire.g.dart' as action_items_wire;
import 'package:omi/backend/schema/gen/apps_wire.g.dart' as apps_wire;
import 'package:omi/backend/schema/gen/conversation_wire.g.dart' as wire;
import 'package:omi/backend/schema/gen/misc_wire.g.dart' as misc_wire;
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/services/capture/calendar_capture_gap_monitor.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/integrations/google_calendar_service.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/conversations/home_member_fallback.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/wal_sync_upload.dart';
import 'package:omi/services/wals/silence_arm.dart';
import 'package:omi/services/wals/upload_trace.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/services/wals/wal_backlog_telemetry.dart';
import 'package:omi/services/experiments/mobile_batch_upload_hold_gate.dart';
import 'package:omi/services/phone_first/phone_first.dart';

part 'sync_job_fetch.dart';
part 'wal_receipt_lookup.dart';
part 'shared_capture_receipt.dart';
part 'conversation_home_list.dart';
part 'conversation_search_decode.dart';

/// Whether a non-200 response from POST /v1/conversations (process in-progress
/// conversation) is a benign race rather than a failure worth crash-reporting.
///
/// The backend returns 404 when there is no in-progress conversation to
/// process — which happens when the WS auto-finalize path already consumed the
/// in-progress conversation and cleared its Redis pointer before this
/// client-initiated create ran. Nothing to recover; the conversation is
/// already finalized. Reporting it floods crash reporting with noise.
bool isBenignInProgressConversationCreateStatus(int statusCode) => statusCode == 404;

/// Reliability experiment `end_open_conversation`: the server stored this End but no conversation has
/// landed for it yet (`X-Omi-End-Accepted: pending`; the body is the listening session's own empty
/// recording, still in progress). The conversation is ended and summarised as soon as its audio lands,
/// so this is "result to come", the same outcome as the 404 for a recording the server already
/// closed, and not "audio not received". Off, the header is not read and the answer is the baseline.
const endAcceptedHeader = 'x-omi-end-accepted';

bool endAcceptedWithNoConversationYet(http.Response response) =>
    ReliabilityExperiments.enabled('end_open_conversation') && response.headers[endAcceptedHeader] == 'pending';

/// True only for the backend's typed, recoverable processing failure.
@visibleForTesting
bool isRetryableConversationProcessingResponse(http.Response? response) {
  if (response?.statusCode != 503) return false;
  try {
    // omi-perf-allow: history-json-on-ui -- bounded typed error body, never conversation history
    final decoded = jsonDecode(response!.body);
    final detail = decoded is Map ? decoded['detail'] : null;
    return detail is Map && detail['code'] == 'conversation_processing_retryable';
  } catch (_) {
    return false;
  }
}

// Finish can return the whole transcript. Keep the isolate closure free of
// the account guard, transport and controller captured by the retry.
Future<CreateConversationResponse> _decodeFinish(String body) =>
    offUiIsolate(() => CreateConversationResponse.fromGeneratedWireJson(jsonDecode(body) as Map<String, dynamic>),
        size: body.length, threshold: conversationListBackgroundParseBytes, debugName: 'conversation_finish_parse');

/// Sends the serialized Process Now request.
typedef InProgressConversationRequestSender = Future<http.Response?> Function(ApiRequest request);

Future<CreateConversationResponse?> processInProgressConversation() async {
  return (await processInProgressConversationOutcome()).response;
}

/// Reliability experiment `end_open_conversation`: the moment the person ended the conversation, as
/// seconds since the epoch on this phone's clock (the clock that stamps its recordings).
const endedAtHeader = 'X-Omi-Ended-At';

Map<String, String> endedAtHeaders(DateTime? endedAt) =>
    endedAt == null ? const {} : {endedAtHeader: (endedAt.toUtc().millisecondsSinceEpoch / 1000).toStringAsFixed(3)};

/// Every End, whatever the experiments: the instant the person asked for it, as seconds since the epoch
/// on this phone's clock, taken before the request waits for anything. Measurement only: the server times
/// the wait from this instant to the request's arrival. Nothing in the app reads it, and it is not the
/// End time above, which only some experiments send and which decides where the conversation is cut.
const endTappedAtHeader = 'X-Omi-End-Tapped-At';

Map<String, String> endTappedAtHeaders(DateTime? tappedAt) => tappedAt == null
    ? const {}
    : {endTappedAtHeader: (tappedAt.toUtc().millisecondsSinceEpoch / 1000).toStringAsFixed(3)};

/// Reliability experiment `end_checkpoint`: the End's id and the lane that carried its last audio.
/// The server waits (bounded) until that audio is transcribed before finalizing.
const endIdHeader = 'X-Omi-End-Id';
const endLaneHeader = 'X-Omi-End-Lane';
const endBarrierHeader = 'X-Omi-End-Barrier';

Map<String, String> endCheckpointHeaders(
        {DateTime? endedAt, String? endId, EndLane? endLane, EndBarrier? endBarrier}) =>
    {
      ...endedAtHeaders(endedAt),
      if (endId != null) endIdHeader: endId,
      if (endId != null) endLaneHeader: (endLane ?? EndLane.none).wire,
      if (endId != null && endBarrier != null) endBarrierHeader: endBarrier.wire,
    };

Future<InProgressProcessOutcome> processInProgressConversationOutcome({
  // Unlike live_conversation_id, the exact route never resolves the user's
  // current recording. Never retry a detached phone close on the generic route.
  String? finalizeId,
  bool Function()? canSend,
  String? liveConversationId,
  DateTime? endedAt,
  // When the person asked for this End ([endTappedAtHeader]); sent whatever the experiments.
  DateTime? endTappedAt,
  // Reliability experiment `live_words_cascade`: the live words the phone was showing for the
  // conversation being ended (LiveTail.payload). The server keeps them with the stored End for that
  // conversation's first summary only. Null (the experiment is off, or no words): the field is not sent.
  Map<String, Object?>? liveTail,
  String? endId,
  EndLane? endLane,
  EndBarrier? endBarrier,
  InProgressConversationRequestSender? sendRequest,
  @visibleForTesting Future<void> Function(Duration)? waitBeforeRetry,
  @visibleForTesting void Function(http.Response)? reportUnexpectedResponse,
}) async {
  final request = ApiRequest(
    url: finalizeId == null
        ? '${Env.apiBaseUrl}v1/conversations'
        : '${Env.apiBaseUrl}v1/conversations/${Uri.encodeComponent(finalizeId)}/finalize',
    headers: {
      if (finalizeId == null)
        ...endCheckpointHeaders(endedAt: endedAt, endId: endId, endLane: endLane, endBarrier: endBarrier),
      ...endTappedAtHeaders(endTappedAt),
    },
    method: 'POST',
    body: jsonEncode({
      if (finalizeId == null && liveConversationId != null) 'live_conversation_id': liveConversationId,
      if (finalizeId == null && liveTail != null) 'live_tail': liveTail,
    }),
  );
  Future<http.Response?> sendProductionRequest(ApiRequest request) => makeApiCall(
        url: request.url,
        headers: request.headers,
        method: request.method,
        body: request.body,
        retries: 1,
        canSend: canSend,
        retryServerErrors: false,
      );

  final send = sendRequest ?? sendProductionRequest;
  CreateConversationResponse? decoded;
  Future<http.Response?> attempt() async {
    if (canSend?.call() == false) return null;
    final response = await send(request);
    if (canSend?.call() == false) return null;
    decoded = response != null && response.statusCode == 200 && !endAcceptedWithNoConversationYet(response)
        ? await _decodeFinish(response.body)
        : null;
    return canSend?.call() == false ? null : response;
  }

  bool waiting(http.Response? reply) {
    final row = decoded?.conversation;
    return finalizeId != null &&
        (reply?.statusCode == 503 || (row?.id == finalizeId && row?.status == ConversationStatus.in_progress));
  }

  var response = await attempt();
  if (waiting(response) || isRetryableConversationProcessingResponse(response)) {
    final delay = parseApiRetryAfter(response!, DateTime.now) ?? const Duration(seconds: 2);
    await (waitBeforeRetry ?? (duration) => Future<void>.delayed(duration))(delay);
    // Only retry typed admission failures or the idempotent exact close.
    response = await attempt();
  }
  if (response == null || waiting(response)) return const InProgressProcessOutcome(absence: ProcessAbsence.transport);
  Logger.debug('createConversationServer: ${response.statusCode}');
  if (response.statusCode == 200) {
    if (endAcceptedWithNoConversationYet(response)) {
      Logger.debug('processInProgressConversation: End stored; its conversation has not landed yet');
      return InProgressProcessOutcome(absence: ProcessAbsence.notFound, endStoredAt: endedAt);
    }
    final parsed = decoded!;
    if (parsed.conversation == null) {
      return InProgressProcessOutcome(response: parsed, absence: ProcessAbsence.emptyBody);
    }
    if (finalizeId != null && parsed.conversation!.id != finalizeId) {
      return const InProgressProcessOutcome(absence: ProcessAbsence.transport);
    }
    return InProgressProcessOutcome(response: parsed);
  } else if (isBenignInProgressConversationCreateStatus(response.statusCode)) {
    Logger.debug('processInProgressConversation: no in-progress conversation (already finalized), skipping');
    return const InProgressProcessOutcome(absence: ProcessAbsence.notFound);
  } else if (isRetryableConversationProcessingResponse(response)) {
    Logger.debug('processInProgressConversation: bounded retry exhausted; conversation remains recoverable');
    return const InProgressProcessOutcome(absence: ProcessAbsence.transport);
  }
  final report = reportUnexpectedResponse;
  if (report != null) {
    report(response);
  } else {
    PlatformManager.instance.crashReporter.reportCrash(
      Exception('Failed to create conversation'),
      StackTrace.current,
      userAttributes: {'response_status_code': response.statusCode.toString()},
    );
  }
  return const InProgressProcessOutcome(absence: ProcessAbsence.transport);
}

Future<List<ServerConversation>> getConversations({
  int limit = 50,
  int offset = 0,
  List<ConversationStatus> statuses = const [],
  bool includeDiscarded = false,
  DateTime? startDate,
  DateTime? endDate,
  String? folderId,
  bool? starred,
}) async {
  final result = await getConversationsResult(
    limit: limit,
    offset: offset,
    statuses: statuses,
    includeDiscarded: includeDiscarded,
    startDate: startDate,
    endDate: endDate,
    folderId: folderId,
    starred: starred,
  );
  return result.items;
}

const _homeListTranscriptHeader = 'X-Omi-Home-List-Transcript';

// Same as [getConversations] but reports whether the request actually
// succeeded. An empty `items` with `ok == false` means the fetch failed
// (no response / non-200, e.g. auth token not ready right after a cold
// start) — which callers must NOT treat as "the user has no conversations".
Future<({List<ServerConversation> items, bool ok, bool truncated})> getConversationsResult({
  bool acceptHomeListTranscriptEvidence = false,
  Map<String, List<ServerConversation>> heldHomeEpisodes = const {},
  void Function(int)? onStorageCount,
  void Function(ConversationPageHeaders)? onPageHeaders,
  int limit = 50,
  int offset = 0,
  String? cursor,
  String? homeMode,
  List<ConversationStatus> statuses = const [],
  bool includeDiscarded = false,
  DateTime? startDate,
  DateTime? endDate,
  String? folderId,
  bool? starred,
}) async {
  String url = conversationCollectionUrl(
    Env.apiBaseUrl ?? '',
    limit: limit,
    offset: offset,
    statuses: statuses,
    includeDiscarded: includeDiscarded,
    startDate: startDate,
    endDate: endDate,
    folderId: folderId,
    starred: starred,
    cursor: cursor,
  );

  final held = <String, ServerConversation>{};
  final pairs = <String>[];
  for (final entry in heldHomeEpisodes.entries) {
    for (final member in entry.value) {
      if (pairs.length == 50) break;
      pairs.add('${entry.key}:${member.id}');
      held[member.id] = member;
    }
    if (pairs.length == 50) break;
  }
  var response = await makeApiCall(
      url: url,
      headers: {
        'X-Omi-Home-Ownership': '1',
        if (acceptHomeListTranscriptEvidence) _homeListTranscriptHeader: '1',
        if (pairs.isNotEmpty) 'X-Omi-Home-Episode-Ids': pairs.join(','),
        if (homeMode != null) ConversationPageHeaders.homeModeHeader: homeMode,
      },
      method: 'GET',
      body: '');
  if (response == null) return (items: <ServerConversation>[], ok: false, truncated: false);
  if (response.statusCode == 200) {
    final memories = await decodeConversationListPage(response.bodyBytes);
    if (memories == null) return (items: <ServerConversation>[], ok: false, truncated: false);
    onStorageCount?.call(int.tryParse(response.headers['x-omi-conversation-page-size'] ?? '') ?? memories.length);
    onPageHeaders?.call(ConversationPageHeaders.parse(response.headers));
    // Preserve an exact local fallback for each server omission. If a later
    // overlay refresh drops this episode, its members can still render on Home.
    final retained =
        retainSuppressedHomeMembers(memories, held, (response.headers['x-omi-home-suppressed-ids'] ?? '').split(','));
    Logger.debug('getConversations length: ${retained.length}');
    return (items: retained, ok: true, truncated: isOmiListTruncated(response));
  }
  Logger.debug('getConversations error ${response.statusCode}');
  return (items: <ServerConversation>[], ok: false, truncated: false);
}

/// Decodes a 200 list page, or returns null when the body is malformed so the
/// caller reports a failed fetch instead of throwing.
@visibleForTesting
Future<List<ServerConversation>?> decodeConversationListPage(Uint8List bodyBytes) async {
  try {
    // Unlocked rows carry full transcripts, so a page can be megabytes; parse
    // it off the UI isolate (this runs on resume, right as the user scrolls).
    return await offUiIsolate(() => parseConversationListBody(jsonDecode(utf8.decode(bodyBytes)) as List<dynamic>),
        size: bodyBytes.length, threshold: conversationListBackgroundParseBytes, debugName: 'conversation_list_parse');
  } catch (e) {
    // Type only: the body holds the user's conversations.
    Logger.debug('getConversations malformed 200 body: ${e.runtimeType}');
    return null;
  }
}

/// Response bodies at or above this size are parsed on a background isolate.
@visibleForTesting
int conversationListBackgroundParseBytes = 64 * 1024;

/// Maps a decoded list body (decode the UTF-8 bytes first so multi-byte
/// characters survive) into conversations.
List<ServerConversation> parseConversationListBody(List<dynamic> decoded) {
  return decoded.map((conversation) => ServerConversation.fromJson(conversation as Map<String, dynamic>)).toList();
}

bool hasSpeakerReceiptSummaryCapability(Map<String, String> headers) => headers['x-omi-speaker-receipt-summary'] == '1';

/// What POST /v1/conversations/{id}/reprocess did. Never null: the detail page needs to tell "the
/// server is already working on it" (409) and "too many regenerations" (429) from a plain failure.
sealed class ReprocessResult {
  const ReprocessResult();

  /// The server's copy of the conversation: the reprocessed one on [ReprocessSuccess], the
  /// still-transcribing one on a 200 [ReprocessTranscriptionPending].
  ServerConversation? get conversation => null;

  /// Adapts a call that only knows "a conversation or nothing" (older seams, list-row retries).
  static ReprocessResult fromConversation(ServerConversation? conversation) =>
      conversation == null ? const ReprocessFailed() : ReprocessSuccess(conversation);
}

final class ReprocessSuccess extends ReprocessResult {
  const ReprocessSuccess(this.conversation);

  @override
  final ServerConversation conversation;
}

/// Another writer holds the conversation's processing claim (HTTP 409
/// `conversation_processing_in_progress`).
final class ReprocessBusy extends ReprocessResult {
  const ReprocessBusy();
}

/// The audio has not been transcribed, so a summary retry cannot help. Two server answers mean
/// this: HTTP 200 with the conversation back in Home step `transcribing` (still inside its
/// transcription window; [conversation] is that copy, to apply as is), and HTTP 409
/// `transcription_pending` (past the window; no copy). Neither promises the audio will be
/// transcribed.
final class ReprocessTranscriptionPending extends ReprocessResult {
  const ReprocessTranscriptionPending([this.conversation]);

  @override
  final ServerConversation? conversation;
}

/// The hourly reprocess limit (HTTP 429). [retryAfter] when the server said how long.
final class ReprocessRateLimited extends ReprocessResult {
  const ReprocessRateLimited({this.retryAfter});

  final Duration? retryAfter;
}

enum ReprocessProviderAccountCode { quota, rateLimit, invalidKey }

/// The configured provider account needs attention (HTTP 429 with a BYOK code).
final class ReprocessProviderAccountFailure extends ReprocessResult {
  const ReprocessProviderAccountFailure({this.code, this.gatewayMessage});

  final ReprocessProviderAccountCode? code;
  final String? gatewayMessage;
}

/// Anything else: transport failure, 5xx (502 `app_result_failed` when the selected template
/// returned nothing), an app the server will not run, an unacknowledged speaker receipt, an
/// undecodable body.
final class ReprocessFailed extends ReprocessResult {
  const ReprocessFailed({this.statusCode});

  final int? statusCode;
}

/// A reprocess runs the whole summary pipeline and can take minutes. It is not idempotent, so the
/// transport pool must never retry it. The explicit retry below is limited to the typed response
/// that guarantees the server left the conversation unchanged.
const Duration reprocessRequestTimeout = Duration(seconds: 180);

/// The one reprocess retry follows Retry-After, bounded to keep a malformed server value from
/// holding the detail page indefinitely.
@visibleForTesting
Duration reprocessRetryDelay(http.Response response, DateTime Function() now) {
  final delay = parseApiRetryAfter(response, now) ?? const Duration(seconds: 1);
  if (delay < const Duration(seconds: 1)) return const Duration(seconds: 1);
  if (delay > const Duration(seconds: 10)) return const Duration(seconds: 10);
  return delay;
}

/// The reprocess query: `app_id` for a template, `source=omi` for Omi's own notes ([forceOmi]),
/// nothing for the legacy "regenerate" (Omi notes plus the user's server preferred template).
/// A backend that predates `source` ignores the unknown parameter.
@visibleForTesting
String reprocessQuery({String? appId, bool forceOmi = false}) {
  if (appId != null) return '?app_id=${Uri.encodeQueryComponent(appId)}';
  if (forceOmi) return '?source=omi';
  return '';
}

Future<ReprocessResult> reProcessConversationServer(
  String conversationId, {
  String? appId,
  bool requireSpeakerReceipt = false,
  bool forceOmi = false,
  // Tests replace the transport; production sends through makeApiCall.
  Future<http.Response?> Function(String url)? send,
  @visibleForTesting Future<void> Function(Duration)? waitBeforeRetry,
}) async {
  final route = '${Env.apiBaseUrl}v1/conversations/$conversationId/reprocess';
  final url = '$route${reprocessQuery(appId: appId, forceOmi: forceOmi)}';
  final sendRequest = send ?? _sendReprocess;
  var response = await sendRequest(url);
  if (response == null) return const ReprocessFailed();
  if (isRetryableConversationProcessingResponse(response)) {
    final delay = reprocessRetryDelay(response, DateTime.now);
    await (waitBeforeRetry ?? (duration) => Future<void>.delayed(duration))(delay);
    response = await sendRequest(url);
    if (response == null) return const ReprocessFailed();
  }
  Logger.debug('reProcessConversationServer: ${response.statusCode}');
  return _recordReprocessWait(
    conversationId,
    reprocessResultFromResponse(response, requireSpeakerReceipt: requireSpeakerReceipt),
  );
}

ReprocessResult _recordReprocessWait(String conversationId, ReprocessResult result) {
  // Only the 409 has no copy to carry the answer; a returned copy speaks for itself.
  if (result is ReprocessTranscriptionPending && result.conversation == null) {
    TranscriptionPendingConversations.mark(conversationId);
  } else if (result.conversation != null) {
    TranscriptionPendingConversations.unmark(conversationId);
  }
  return result;
}

// Generic transport retries stay disabled: only the typed response above proves that the server
// refused the write and that sending the request again cannot duplicate a running reprocess.
Future<http.Response?> _sendReprocess(String url) => makeApiCall(
      url: url,
      headers: {},
      method: 'POST',
      body: '',
      timeout: reprocessRequestTimeout,
      retries: 0,
    );

/// The streamed reprocess: `POST /v1/conversations/{id}/reprocess/stream`, the same request as
/// [reProcessConversationServer] with progress. Every stage, title and text event goes to [onEvent];
/// the answer is the blocking call's own [ReprocessResult].
///
/// Null only when the server has no such route ([reprocessStreamRouteMissing]), so the caller may
/// send the blocking request. Any other end may have reached the summary pipeline, and running it
/// twice is never safe, so it is a result. A stream sends its headers before the pipeline runs, so
/// it cannot carry the speaker receipt: a request that requires one uses the blocking call.
Future<ReprocessResult?> streamReprocessConversation(
  String conversationId, {
  String? appId,
  bool forceOmi = false,
  required void Function(SummaryStreamEvent event) onEvent,
  ApiStreamingSeams? seams,
  @visibleForTesting Future<void> Function(Duration)? waitBeforeRetry,
}) async {
  final route = '${Env.apiBaseUrl}v1/conversations/$conversationId/reprocess/stream';
  final url = '$route${reprocessQuery(appId: appId, forceOmi: forceOmi)}';
  var attempt = await _streamReprocessOnce(url, onEvent, seams);
  var refusal = attempt.refusal;
  if (refusal != null && !attempt.started && reprocessStreamRouteMissing(refusal)) return null;
  if (refusal != null && isRetryableConversationProcessingResponse(refusal)) {
    final delay = reprocessRetryDelay(refusal, DateTime.now);
    await (waitBeforeRetry ?? (duration) => Future<void>.delayed(duration))(delay);
    attempt = await _streamReprocessOnce(url, onEvent, seams);
    refusal = attempt.refusal;
  }
  return _recordReprocessWait(
    conversationId,
    refusal != null ? reprocessResultFromResponse(refusal) : attempt.result ?? const ReprocessFailed(),
  );
}

/// One streamed attempt. [refusal] is the server's error, whether it came as the HTTP answer or as
/// the stream's `error:` frame; [started] says the stream had opened.
Future<({ReprocessResult? result, http.Response? refusal, bool started})> _streamReprocessOnce(
  String url,
  void Function(SummaryStreamEvent event) onEvent,
  ApiStreamingSeams? seams,
) async {
  http.Response? refusal;
  try {
    await for (final frame in makeStreamingApiCall(
      url: url,
      seams: seams,
      onErrorResponse: (response) => refusal = response,
    )) {
      if (refusal != null) break;
      switch (parseReprocessFrame(frame)) {
        case null:
          break;
        case ReprocessStreamDone(:final conversation):
          return (result: _reprocessResultFromConversation(conversation), refusal: null, started: true);
        case SummaryInProgress():
          return (result: const ReprocessBusy(), refusal: null, started: true);
        case SummaryFailed(:final statusCode?, :final body?):
          final response = http.Response.bytes(
            utf8.encode(body),
            statusCode,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
          return (result: null, refusal: response, started: true);
        case SummaryFailed() || SummaryDone():
          return (result: const ReprocessFailed(), refusal: null, started: true);
        case final SummaryStreamEvent event:
          onEvent(event);
      }
    }
  } on ChatStreamException catch (e) {
    Logger.debug('streamReprocessConversation: ${e.kind.name} ${e.statusCode}');
  }
  return (result: null, refusal: refusal, started: refusal == null);
}

/// Whether [response] says the server predates the streamed reprocess: 405, or the router's own 404
/// (`{"detail":"Not Found"}` or no body). A 404 for the conversation or the app names it.
@visibleForTesting
bool reprocessStreamRouteMissing(http.Response response) {
  if (response.statusCode == 405) return true;
  if (response.statusCode != 404) return false;
  final body = response.body.trim();
  return body.isEmpty || body.replaceAll(RegExp(r'\s'), '') == '{"detail":"NotFound"}';
}

/// Maps a reprocess response to its [ReprocessResult].
@visibleForTesting
ReprocessResult reprocessResultFromResponse(
  http.Response response, {
  bool requireSpeakerReceipt = false,
  DateTime Function() now = DateTime.now,
}) {
  switch (response.statusCode) {
    case 200:
      final ServerConversation conversation;
      try {
        conversation = ServerConversation.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
      } catch (e) {
        Logger.debug('reProcessConversationServer decode failed: ${e.runtimeType}');
        return const ReprocessFailed(statusCode: 200);
      }
      final result = _reprocessResultFromConversation(conversation);
      // No summary path ran, so the speaker receipt does not apply.
      if (result is ReprocessTranscriptionPending) return result;
      // A pre-fix backend can return 200 with a summary made from stale speaker
      // labels. Keep the detail page's retry action until the receipt-aware
      // processor explicitly acknowledges its summary path.
      if (requireSpeakerReceipt && !hasSpeakerReceiptSummaryCapability(response.headers)) {
        return const ReprocessFailed(statusCode: 200);
      }
      return result;
    case 409:
      // 409 is busy only with the structured `conversation_processing_in_progress` detail. The same
      // route answers 409 with a string detail when the selected app is disabled or not enabled:
      // that is the template failing, not the conversation being busy.
      return switch (_errorDetail(response.body)?.code) {
        'conversation_processing_in_progress' => const ReprocessBusy(),
        'transcription_pending' => const ReprocessTranscriptionPending(),
        _ => const ReprocessFailed(statusCode: 409),
      };
    case 429:
      final detail = _errorDetail(response.body);
      final code = switch (detail?.code) {
        'byok_quota' => ReprocessProviderAccountCode.quota,
        'byok_rate_limit' => ReprocessProviderAccountCode.rateLimit,
        'byok_invalid_key' => ReprocessProviderAccountCode.invalidKey,
        _ => null,
      };
      if (code != null) return ReprocessProviderAccountFailure(code: code);
      final message = detail?.message;
      if (message != null && message.trim().isNotEmpty) {
        return ReprocessProviderAccountFailure(gatewayMessage: message);
      }
      return ReprocessRateLimited(retryAfter: parseApiRetryAfter(response, now));
    default:
      return ReprocessFailed(statusCode: response.statusCode);
  }
}

/// A returned conversation still in its transcription window means the server ran nothing and
/// answered with the row's waiting state.
ReprocessResult _reprocessResultFromConversation(ServerConversation conversation) =>
    conversation.homeStep == 'transcribing'
        ? ReprocessTranscriptionPending(conversation)
        : ReprocessSuccess(conversation);

/// The typed detail object of an error response, if present.
({String? code, String? message})? _errorDetail(String body) {
  try {
    // omi-perf-allow: history-json-on-ui -- a small error body, never a conversation list
    final detail = misc_wire.GeneratedErrorResponse.fromJson(jsonDecode(body) as Map<String, dynamic>).detail;
    if (detail is! Map<String, dynamic>) return null;
    final code = detail['code'];
    final message = detail['message'];
    return (code: code is String ? code : null, message: message is String ? message : null);
  } catch (_) {
    return null;
  }
}

/// How long a delete keeps retrying while another delete on the same account holds the server's
/// gate (409 `account_gate_busy`).
const conversationDeleteRetryBudget = Duration(seconds: 30);

/// The pause before retrying a busy delete: the server's `Retry-After`, kept within 1–10 s, or 2 s
/// when it is missing or unreadable.
@visibleForTesting
Duration conversationDeleteRetryDelay(http.Response response, DateTime Function() now) {
  final delay = parseApiRetryAfter(response, now) ?? const Duration(seconds: 2);
  if (delay < const Duration(seconds: 1)) return const Duration(seconds: 1);
  if (delay > const Duration(seconds: 10)) return const Duration(seconds: 10);
  return delay;
}

/// Deletes a conversation with everything derived from it; true only on 204. A 409 is retried
/// after its Retry-After within [conversationDeleteRetryBudget]; any other answer fails at once.
/// [send], [wait] and [now] are test seams.
Future<bool> deleteConversationServer(
  String conversationId, {
  Future<http.Response?> Function()? send,
  Future<void> Function(Duration)? wait,
  DateTime Function()? now,
}) async {
  final clock = now ?? DateTime.now;
  final deadline = clock().add(conversationDeleteRetryBudget);
  while (true) {
    final response = await (send?.call() ??
        makeApiCall(
          url: '${Env.apiBaseUrl}v1/conversations/$conversationId?cascade=true',
          headers: {},
          method: 'DELETE',
          body: '',
        ));
    if (response == null) return false;
    Logger.debug('deleteConversation: ${response.statusCode}');
    if (response.statusCode != 409) return response.statusCode == 204;
    final delay = conversationDeleteRetryDelay(response, clock);
    if (clock().add(delay).isAfter(deadline)) return false;
    await (wait?.call(delay) ?? Future<void>.delayed(delay));
  }
}

Future<bool> unlinkCalendarEvent(String conversationId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/calendar-event',
    headers: {},
    method: 'DELETE',
    body: '',
  );
  if (response == null) return false;
  return response.statusCode == 200;
}

/// Link a specific Google Calendar event to a conversation.
/// Returns the linked CalendarEventLink if successful, null otherwise.
Future<CalendarEventLink?> linkCalendarEvent(String conversationId, String eventId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/calendar-event',
    headers: {},
    method: 'POST',
    body: jsonEncode({'event_id': eventId}),
  );
  if (response == null) return null;
  if (response.statusCode == 200) {
    return CalendarEventLink.fromGenerated(
      wire.GeneratedCalendarEventLink.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
    );
  }
  debugPrint('linkCalendarEvent error: ${response.statusCode}');
  return null;
}

/// Auto-link a conversation to the best overlapping Google Calendar event.
/// Returns the linked CalendarEventLink if found, null otherwise.
Future<CalendarEventLink?> autoLinkCalendarEvent(String conversationId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/calendar-event/auto-link',
    headers: {},
    method: 'POST',
    body: '',
  );
  if (response == null) return null;
  if (response.statusCode == 200) {
    return CalendarEventLink.fromGenerated(
      wire.GeneratedCalendarEventLink.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
    );
  }
  // 404 means no overlapping event found - not an error, just no match
  if (response.statusCode == 404) {
    debugPrint('autoLinkCalendarEvent: No overlapping calendar event found');
    return null;
  }
  debugPrint('autoLinkCalendarEvent error: ${response.statusCode}');
  return null;
}

/// List Google Calendar events within a time range for the event picker.
/// Returns null when the calendar could not be read.
Future<List<CalendarEventLink>?> listGoogleCalendarEvents({
  DateTime? timeMin,
  DateTime? timeMax,
  String? query,
  int maxResults = 20,
}) async {
  final cacheOwner = GoogleCalendarService.meetingCacheOwner;
  String url = '${Env.apiBaseUrl}v1/calendar/google/events?max_results=$maxResults';

  if (timeMin != null) {
    url += '&time_min=${timeMin.toUtc().toIso8601String()}';
  }
  if (timeMax != null) {
    url += '&time_max=${timeMax.toUtc().toIso8601String()}';
  }
  if (query != null && query.isNotEmpty) {
    url += '&q=${Uri.encodeComponent(query)}';
  }

  var response = await makeApiCall(url: url, headers: {}, method: 'GET', body: '');
  if (response == null) return null;
  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    final events = (jsonDecode(body) as List<dynamic>)
        .map(
          (event) =>
              CalendarEventLink.fromGenerated(wire.GeneratedCalendarEventLink.fromJson(event as Map<String, dynamic>)),
        )
        .toList();
    if (cacheOwner == GoogleCalendarService.meetingCacheOwner) {
      GoogleCalendarService.rememberMeetings(
        cacheOwner,
        events.map((e) => CalendarCaptureWindow(e.eventId, e.startTime, e.endTime)),
        now: DateTime.now(),
      );
    }
    return events;
  }
  debugPrint('listGoogleCalendarEvents error: ${response.statusCode}');
  return null;
}

typedef ConversationByIdResult = ({ServerConversation? item, bool ok, bool inaccessible});

Future<ConversationByIdResult> getConversationDetailReadResult(String conversationId,
    {bool userInitiated = false}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId',
    headers: conversationDetailHeaders(userOpen: userInitiated),
    method: 'GET',
    body: '',
  );
  if (response == null) return (item: null, ok: false, inaccessible: false);
  if (response.statusCode == 200) {
    return (
      item: ServerConversation.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
      ok: true,
      inaccessible: false
    );
  } else if (response.statusCode == 402) {
    // Locked conversations are still returned by the list endpoint as a
    // redacted completed row, but their detail endpoint intentionally returns
    // 402. Treat that response as an authoritative terminal result for
    // lifecycle reconciliation so a stale Processing card is cleared.
    Logger.debug('Conversation is locked/redacted: $conversationId');
    return (item: null, ok: true, inaccessible: true);
  } else if (response.statusCode == 404) {
    return (item: null, ok: true, inaccessible: true);
  }
  return (item: null, ok: false, inaccessible: response.statusCode == 401 || response.statusCode == 403);
}

/// Reliability experiment `fast_end_feedback`: a request that the server holds until the ended
/// conversation reaches a step (`GET /v1/conversations/{id}/summary/wait`, at most about 20 s),
/// answering with the conversation as a detail read does. With [untilOutline] it returns as soon as
/// the conversation is committed with its outline (title, emoji, one-liner; summary still to come);
/// without, when the summary is stored. `settled` is true only when the summary is stored (or failed);
/// otherwise the body is the conversation as it stands. A server without the experiment answers 404:
/// that falls back to the ordinary detail read, never to "this conversation is gone".
Future<({ConversationByIdResult result, bool settled})> waitForConversationSummary(
  String conversationId, {
  bool untilOutline = false,
  Future<http.Response?> Function(String url)? send,
  Future<ConversationByIdResult> Function(String conversationId)? detailRead,
}) async {
  final url =
      '${Env.apiBaseUrl}v1/conversations/$conversationId/summary/wait?until=${untilOutline ? 'outline' : 'summary'}';
  final response = await (send ??
      (url) => makeApiCall(
            url: url,
            headers: const {},
            method: 'GET',
            body: '',
            timeout: const Duration(seconds: 30),
            retries: 0,
            retryServerErrors: false,
          ))(url);
  if (response != null && response.statusCode == 200) {
    return (
      result: (
        // omi-perf-allow: history-json-on-ui -- one conversation, the same body the detail read decodes
        item: ServerConversation.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
        ok: true,
        inaccessible: false,
      ),
      settled: response.headers['x-omi-summary-wait'] == 'ready',
    );
  }
  return (result: await (detailRead ?? getConversationDetailReadResult)(conversationId), settled: false);
}

Future<({ServerConversation? item, bool ok})> getConversationByIdResult(String conversationId,
    {bool userInitiated = false}) async {
  final result = await getConversationDetailReadResult(conversationId, userInitiated: userInitiated);
  return (item: result.item, ok: result.ok);
}

/// Per local day in [tz], how many noise/media clips the server folded away from Home
/// (`GET /v1/conversations/hidden-noise-counts`). Null when the request failed: the caller keeps
/// what it showed, never reading a failure as "nothing hidden".
Future<Map<DateTime, int>?> getHiddenNoiseCounts({required DateTime start, required DateTime end, String? tz}) async {
  final base = Env.apiBaseUrl ?? '';
  final root = base.endsWith('/') ? base : '$base/';
  var url = '${root}v1/conversations/hidden-noise-counts'
      '?start_date=${Uri.encodeQueryComponent(start.toUtc().toIso8601String())}'
      '&end_date=${Uri.encodeQueryComponent(end.toUtc().toIso8601String())}';
  if (tz != null && tz.isNotEmpty) url += '&tz=${Uri.encodeQueryComponent(tz)}';
  final response = await makeApiCall(url: url, headers: {}, method: 'GET', body: '');
  if (response == null || response.statusCode != 200) return null;
  try {
    // omi-perf-allow: history-json-on-ui -- at most 31 day rows, independent of history size
    return parseHiddenNoiseCounts(jsonDecode(response.body));
  } catch (_) {
    return null;
  }
}

/// `{"days": [{"date": "2026-10-27", "count": 5}, ...]}` → local day keys.
Map<DateTime, int> parseHiddenNoiseCounts(Object? body) {
  final days = body is Map ? body['days'] : null;
  return {
    if (days is List)
      for (final day in days)
        if (day is Map && day['date'] is String && day['count'] is int && (day['count'] as int) > 0)
          DateTime.parse(day['date'] as String).let((d) => DateTime(d.year, d.month, d.day)): day['count'] as int,
  };
}

extension _Let<T> on T {
  R let<R>(R Function(T) f) => f(this);
}

Future<ServerConversation?> getConversationById(String conversationId, {bool userInitiated = false}) async {
  return (await getConversationByIdResult(conversationId, userInitiated: userInitiated)).item;
}

String conversationCollectionUrl(
  String baseUrl, {
  int limit = 50,
  int offset = 0,
  List<ConversationStatus> statuses = const [],
  bool includeDiscarded = false,
  DateTime? startDate,
  DateTime? endDate,
  String? folderId,
  bool? starred,
  String? cursor,
}) {
  final root = baseUrl.endsWith('/') ? baseUrl : '$baseUrl/';
  var url =
      '${root}v1/conversations?include_discarded=$includeDiscarded&limit=$limit&offset=$offset&statuses=${statuses.map((val) => val.toString().split(".").last).join(",")}';
  if (startDate != null) {
    url += '&start_date=${startDate.toUtc().toIso8601String()}';
  }
  if (endDate != null) {
    url += '&end_date=${endDate.toUtc().toIso8601String()}';
  }
  if (folderId != null) {
    url += '&folder_id=$folderId';
  }
  if (starred != null) {
    url += '&starred=$starred';
  }
  if (cursor != null && cursor.isNotEmpty) {
    url += '&cursor=${Uri.encodeQueryComponent(cursor)}';
  }
  return url;
}

/// Typed conversation list/detail. Legacy [getConversations]/[getConversationById]
/// stay for unmigrated callers; 403/503/missing are distinct here instead of null.
class ConversationApi {
  ConversationApi({required String baseUrl, ApiSend? send})
      : _baseUrl = baseUrl.endsWith('/') ? baseUrl : '$baseUrl/',
        _send = send;

  final String _baseUrl;
  final ApiSend? _send;

  Future<ApiResult<List<ServerConversation>>> list({
    bool acceptHomeListTranscriptEvidence = false,
    int limit = 50,
    int offset = 0,
    List<ConversationStatus> statuses = const [],
    bool includeDiscarded = false,
    DateTime? startDate,
    DateTime? endDate,
    String? folderId,
    bool? starred,
    Map<String, List<ServerConversation>> heldHomeEpisodes = const {},
    void Function(int)? onStorageCount,
    void Function(ConversationPageHeaders)? onPageHeaders,
    String? cursor,
    String? homeMode,
  }) =>
      _listHomeConversations(this,
          acceptHomeListTranscriptEvidence: acceptHomeListTranscriptEvidence,
          limit: limit,
          offset: offset,
          cursor: cursor,
          homeMode: homeMode,
          onPageHeaders: onPageHeaders,
          statuses: statuses,
          includeDiscarded: includeDiscarded,
          startDate: startDate,
          endDate: endDate,
          folderId: folderId,
          starred: starred,
          heldHomeEpisodes: heldHomeEpisodes,
          onStorageCount: onStorageCount);

  static ApiResult<List<ServerConversation>> _rows(List<ServerConversation> rows, int rejectedRows, bool truncated) {
    // decodeApiRows' partial-decode report, raised here because the decode may run on another isolate.
    if (rejectedRows > 0) {
      recordFallback(
        const ApiFallbackEvent(reason: ApiFallbackReason.partialDecode, outcome: ApiFallbackOutcome.degraded),
      );
    }
    return ApiSuccess(rows, rejectedRows: rejectedRows, truncated: truncated);
  }

  /// Unlocked conversations carry full transcripts, so a list page or one
  /// detail body can be megabytes. Parse large bodies off the UI isolate: this
  /// runs on Home's load-more while the user scrolls, and on the detail open
  /// right after a tap. [decode] is read before the hop because the other
  /// isolate has its own copy of every global.
  static Future<R> decodeOffUi<R>(String body, R Function(String) decode) => offUiIsolate(
        () => decode(body),
        size: body.length,
        threshold: conversationListBackgroundParseBytes,
        debugName: 'conversation_parse',
      );

  Future<ApiResult<ServerConversation>> byId(String id, {bool userInitiated = false}) async {
    final sent = await executeApi<String>(
      request: ApiRequest(
          url: '${_baseUrl}v1/conversations/$id',
          method: 'GET',
          headers: conversationDetailHeaders(userOpen: userInitiated)),
      send: _send,
      decode: (body) => body,
    );
    switch (sent) {
      case ApiFailure(:final problem):
        return ApiFailure(problem);
      case ApiSuccess(:final data, :final truncated):
        try {
          return ApiSuccess(await decodeOffUi(data, conversationDetailDecoder), truncated: truncated);
        } on FormatException {
          return const ApiFailure(ApiProblem(ApiProblemKind.decode));
        }
    }
  }
}

/// The list-page and detail decoders [ConversationApi] runs off the UI isolate.
/// Tests swap them to prove where they run; production never reassigns them.
@visibleForTesting
ApiResult<List<ServerConversation>> Function(String body) conversationRowsDecoder = decodeConversationRows;
@visibleForTesting
ServerConversation Function(String body) conversationDetailDecoder = decodeConversationDetail;

ApiResult<List<ServerConversation>> decodeConversationRows(String body) =>
    decodeApiRows<ServerConversation>(body, ServerConversation.fromJson);

ServerConversation decodeConversationDetail(String body) {
  final decoded = jsonDecode(body);
  if (decoded is! Map<String, dynamic>) {
    throw const FormatException('conversation detail is not an object');
  }
  return ServerConversation.fromJson(decoded);
}

/// Fetches conversation-lifetime photo bytes for storage-backed photos. Legacy
/// inline base64 photos continue to render without a network round trip.
Future<Uint8List?> getConversationPhotoImage(String conversationId, String photoId) async {
  final response = await makeApiCall(
    url:
        '${Env.apiBaseUrl}v1/conversations/${Uri.encodeComponent(conversationId)}/photos/${Uri.encodeComponent(photoId)}/image',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response?.statusCode != 200) return null;
  return response!.bodyBytes;
}

@visibleForTesting
String conversationTitlePath(String conversationId, String title) =>
    'v1/conversations/$conversationId/title?title=${Uri.encodeQueryComponent(title)}';

Future<bool> updateConversationTitle(String conversationId, String title) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}${conversationTitlePath(conversationId, title)}',
    headers: {},
    method: 'PATCH',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('updateConversationTitle: ${response.body}');
  return response.statusCode == 200;
}

/// [historyFull]: the server refused the edit because the transcript has reached its edit limit.
enum SegmentTextEditResult { saved, historyFull, failed }

Future<SegmentTextEditResult> updateConversationSegmentText(
    String conversationId, String segmentId, String text) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/segments/text',
    headers: {'Content-Type': 'application/json'},
    method: 'PATCH',
    body: jsonEncode({'segment_id': segmentId, 'text': text}),
  );
  if (response?.statusCode == 200) return SegmentTextEditResult.saved;
  if (response?.statusCode == 409 && response!.body.contains('"Transcript correction history is full"')) {
    return SegmentTextEditResult.historyFull;
  }
  return SegmentTextEditResult.failed;
}

Future<bool> updateConversationSummary(String conversationId, String? appId, String content) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/summary',
    headers: {'Content-Type': 'application/json'},
    method: 'PATCH',
    body: jsonEncode({'app_id': appId, 'content': content}),
  );
  if (response == null) return false;
  return response.statusCode == 200;
}

class TranscriptsResponse {
  List<TranscriptSegment> deepgram;
  List<TranscriptSegment> soniox;
  List<TranscriptSegment> whisperx;
  List<TranscriptSegment> speechmatics;
  List<TranscriptSegment> prerecorded;

  TranscriptsResponse({
    this.deepgram = const [],
    this.soniox = const [],
    this.whisperx = const [],
    this.speechmatics = const [],
    this.prerecorded = const [],
  });

  factory TranscriptsResponse.fromJson(Map<String, dynamic> json) {
    return TranscriptsResponse.fromGeneratedWireJson(json);
  }

  factory TranscriptsResponse.fromGeneratedWireJson(Map<String, dynamic> json) {
    List<TranscriptSegment> readSegments(String key) {
      final segments = json[key];
      if (segments is! List) return [];
      return segments
          .map(
            (segment) => TranscriptSegment.fromGenerated(
              wire.GeneratedTranscriptSegment.fromJson(segment as Map<String, dynamic>),
            ),
          )
          .toList();
    }

    return TranscriptsResponse(
      deepgram: readSegments('deepgram'),
      soniox: readSegments('soniox'),
      whisperx: readSegments('whisperx'),
      speechmatics: readSegments('speechmatics'),
      prerecorded: readSegments('prerecorded'),
    );
  }
}

Future<TranscriptsResponse> getConversationTranscripts(String conversationId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/transcripts',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null) return TranscriptsResponse();
  Logger.debug('getConversationTranscripts: ${response.statusCode}');
  if (response.statusCode == 200) {
    return TranscriptsResponse.fromGeneratedWireJson(jsonDecode(response.body) as Map<String, dynamic>);
  }
  return TranscriptsResponse();
}

Future<bool> assignBulkConversationTranscriptSegments(
  String conversationId,
  List<String> segmentIds, {
  bool? isUser,
  String? personId,
  int? speakerId,
}) async {
  String assignType;
  String? value;
  if (isUser == true) {
    assignType = 'is_user';
    value = 'true';
  } else {
    assignType = 'person_id';
    value = personId; // can be null for un-assign
  }

  var response = await makeApiCall(
    url: speakerId == null
        ? '${Env.apiBaseUrl}v1/conversations/$conversationId/segments/assign-bulk'
        : '${Env.apiBaseUrl}v1/conversations/$conversationId/assign-speaker/$speakerId?${Uri(queryParameters: {
                'assign_type': assignType,
                'value': value ?? 'null'
              }).query}',
    headers: {},
    method: 'PATCH',
    body: jsonEncode({'segment_ids': segmentIds, 'assign_type': assignType, 'value': value}),
  );
  if (response == null) return false;
  return response.statusCode == 200;
}

Future<bool> setConversationVisibility(String conversationId, {String visibility = 'shared'}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/visibility?value=$visibility',
    headers: {},
    method: 'PATCH',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('setConversationVisibility: ${response.body}');
  return response.statusCode == 200;
}

Future<bool> setConversationStarred(String conversationId, bool starred) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/starred?starred=$starred',
    headers: {},
    method: 'PATCH',
    body: '',
  );
  if (response == null) return false;
  Logger.debug('setConversationStarred: ${response.body}');
  return response.statusCode == 200;
}

enum CaptureGroupSeparationResult { separated, unchanged, failed }

/// Separates [conversationId] from the capture group (one event recorded by
/// several devices) it belongs to. Sticky on the server: the recording is never
/// regrouped with the members it left. `unchanged` means it was not grouped.
Future<CaptureGroupSeparationResult> separateConversationFromCaptureGroup(String conversationId) async {
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/capture-group/separate',
    headers: {},
    method: 'POST',
    body: '',
  );
  if (response == null || response.statusCode != 200) return CaptureGroupSeparationResult.failed;
  try {
    final status = misc_wire.GeneratedStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>).status;
    return status == 'unchanged' ? CaptureGroupSeparationResult.unchanged : CaptureGroupSeparationResult.separated;
  } catch (_) {
    return CaptureGroupSeparationResult.separated;
  }
}

Future<bool> setConversationActionItemState(String conversationId, List<int> actionItemsIdx, List<bool> values) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/action-items',
    headers: {},
    method: 'PATCH',
    body: jsonEncode({'items_idx': actionItemsIdx, 'values': values}),
  );
  if (response == null) return false;
  Logger.debug('setConversationActionItemState: ${response.body}');
  return response.statusCode == 200;
}

Future<bool> updateActionItemDescription(
  String conversationId,
  String oldDescription,
  String newDescription,
  int idx,
) async {
  var body = {'old_description': oldDescription, 'description': newDescription};
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/action-items/$idx',
    headers: {},
    method: 'PATCH',
    body: jsonEncode(body),
  );
  if (response == null) return false;
  Logger.debug('updateActionItemDescription: ${response.body}');
  return response.statusCode == 200;
}

Future<bool> deleteConversationActionItem(String conversationId, ActionItem item) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/action-items',
    headers: {},
    method: 'DELETE',
    body: jsonEncode({'completed': item.completed, 'description': item.description}),
  );
  if (response == null) return false;
  Logger.debug('deleteConversationActionItem: ${response.body}');
  return response.statusCode == 204;
}

/// POST /v2/sync-local-files returns a job, a synchronous result or a keep-on-phone decision.
class UploadFilesResult {
  final String? jobId;
  final SyncLocalFilesResponse? completed;
  final int pollAfterMs;

  /// Phone-first (SCA-6157 C): over the monthly allowance, the server kept nothing; the phone does.
  final bool keptOnDevice;

  final Map<String, String> sentDigests;
  const UploadFilesResult._(this.jobId, this.completed, this.pollAfterMs,
      {this.keptOnDevice = false, this.sentDigests = const {}});
  factory UploadFilesResult.queued(String jobId,
          {int pollAfterMs = 20000, Map<String, String> sentDigests = const {}}) =>
      UploadFilesResult._(jobId, null, pollAfterMs, sentDigests: sentDigests);
  factory UploadFilesResult.done(SyncLocalFilesResponse result) => UploadFilesResult._(null, result, 0);
  factory UploadFilesResult.kept() => const UploadFilesResult._(null, null, 0, keptOnDevice: true);

  bool get isQueued => jobId != null;
}

/// Unclassified 429s default to edge throttling. Fair-use and capacity require distinct explicit codes.
/// [planRefused]: this plan has no cloud transcription, so only a plan change or a phone that can transcribe helps.
enum SyncRateLimitKind { fairUse, backendCapacity, edgeThrottle, planRefused }

@visibleForTesting
bool shouldRequestSyncCaptureManifest(String? conversationId, bool claimLiveCapture) =>
    conversationId != null && claimLiveCapture;

final _walRetryManifests = WalRetryManifests(DateTime.now);
// Coverage waits live in app documents, not NSUserDefaults/SharedPreferences:
// the index grows with the backlog, and every preferences write of it blocked
// the iOS main thread. Saves encode and write off the UI isolate.
// Under `flutter test` (often a fake-async zone, where isolates and file I/O
// never complete) the waits stay on mocked preferences, as before.
final _walCoverageWaits = Platform.environment.containsKey('FLUTTER_TEST')
    ? WalCoverageWaits(
        DateTime.now,
        (key) => SharedPreferencesUtil().getString(key),
        (key, value) => SharedPreferencesUtil().saveString(key, value),
        purgeOwner: (key) async => await SharedPreferencesUtil().remove(key),
      )
    : _fileBackedWalCoverageWaits();

WalCoverageWaits _fileBackedWalCoverageWaits() {
  final store = WalCoverageFileStore(
    () async => (await getApplicationDocumentsDirectory()).path,
    legacyRead: (key) => SharedPreferencesUtil().getString(key),
    legacyWrite: (key, value) => SharedPreferencesUtil().saveString(key, value),
    legacyRemove: (key) => SharedPreferencesUtil().remove(key),
  );
  final waits = WalCoverageWaits(
    DateTime.now,
    store.read,
    store.write,
    encode: WalCoverageFileStore.encodeOffIsolate,
    ready: store.ready,
    append: store.append,
    purgeOwner: store.purgeOwner,
    purgeAll: store.purgeAll,
  );
  WalCoverageFileStore.registerClearAllHandler(waits.purgeAll);
  return waits;
}

/// Completes once the signed-in owner's coverage waits are loaded from disk.
Future<void> syncWalCoverageReady() => _walCoverageWaits.ready(SharedPreferencesUtil().uid);

/// Purges [owner]'s file-backed and in-memory coverage waits on account deletion.
Future<void> purgeWalCoverageWaitsForOwner(String owner) => _walCoverageWaits.purgeOwner(owner);

/// One drain turn's coverage view for the signed-in owner; see [WalCoverageTurn].
WalCoverageTurn syncWalCoverageTurn() => _walCoverageWaits.turn(SharedPreferencesUtil().uid);

bool syncWalHasAnyCoverageWaits() => _walCoverageWaits.hasAnyTracked(SharedPreferencesUtil().uid);

bool syncWalHasUnresolvedCoverage(String? filePath) =>
    _walCoverageWaits.hasTrackedFilePath(SharedPreferencesUtil().uid, filePath);

bool syncWalCoverageRecoveryDue(String? filePath) =>
    _walCoverageWaits.recoveryDueForFilePath(SharedPreferencesUtil().uid, filePath);

bool syncWalCoverageIsPaced(String? filePath) =>
    _walCoverageWaits.isPacedFilePath(SharedPreferencesUtil().uid, filePath);

Future<String?> _probeWalCoverage(
    String owner, String target, List<Map<String, String>> claims, String bundleKey, String? recordingSessionId) async {
  final nowMs = DateTime.now().millisecondsSinceEpoch;
  var retryAt = nowMs;
  var recoveryAt = nowMs + WalCoverageWaits.recoveryAfter.inMilliseconds;
  for (final claim in claims) {
    final wait = _walCoverageWaits.waitFor(owner, claim);
    if (wait == null) continue;
    retryAt = max(retryAt, min(wait.dueMs, nowMs + WalCoverageWaits.maxWait.inMilliseconds));
    recoveryAt = min(recoveryAt, WalCoverageWaits.recoveryAt(claim['name']!, wait.firstMs));
  }
  if (retryAt > nowMs && recoveryAt > nowMs) {
    throw SyncUploadHttpException(
      503,
      'Recording custody is pending',
      reasonCode: recordCapturePending,
      localWait: true,
      recordingWaitSeconds: max(1, (retryAt - nowMs) ~/ 1000),
    );
  }
  final recovering = recoveryAt <= nowMs;
  if (recovering && (claims.length != 1 || !await _walCoverageWaits.reserveRecovery(owner, claims.single))) {
    throw const SyncUploadHttpException(503, 'Recording recovery is pending',
        reasonCode: recordCapturePending, localWait: true, recordingWaitSeconds: 30);
  }
  final ticket = _walCoverageWaits.ticketFor(owner, bundleKey);
  if (!recovering && ticket == null) return null;
  const deadline = Duration(seconds: 3);
  final elapsed = Stopwatch()..start();
  final probeUrl = Uri.parse(_syncFilesEndpoint).replace(
    queryParameters: recovering && recordingSessionId != null ? {'recording_session_id': recordingSessionId} : null,
  );
  final probe = await makeApiCall(
    url: probeUrl.toString(),
    method: 'PUT',
    headers: recovering ? {WalCoverageWaits.recoveryHeader: 'prepare'} : {WalCoverageWaits.header: ticket!},
    body: _syncProbeBody(target, claims),
    timeout: const Duration(seconds: 2),
    retries: 0,
    retryServerErrors: false,
    canSend: () => SharedPreferencesUtil().uid == owner && elapsed.elapsed < deadline,
  ).timeout(deadline, onTimeout: () => null);
  if (SharedPreferencesUtil().uid != owner || probe?.statusCode == 401 || probe?.statusCode == 403) {
    throw SyncUploadHttpException(probe?.statusCode == 403 ? 403 : 401, 'Upload authentication failed');
  }
  if (recovering) {
    final grant = probe?.headers[WalCoverageWaits.recoveryHeader];
    if (probe?.statusCode == 204 && grant != null && WalCoverageWaits.recoveryGrantPattern.hasMatch(grant)) {
      return grant;
    }
    // The server may need to observe the exact coverage wait again after a
    // rollback or cache loss. The daily checkpoint still bounds this POST.
    return null;
  }
  if (probe == null ||
      probe.statusCode != 503 ||
      probe.headers[WalCoverageWaits.header] != 'wait' ||
      syncUploadServerWaitReasonCode(probe) != recordCapturePending) {
    return null;
  }
  final retrySeconds = syncUploadServerWaitSeconds(probe);
  final remaining = (recoveryAt - DateTime.now().millisecondsSinceEpoch) ~/ 1000;
  if (retrySeconds == null || remaining <= 0) return null;
  final delay = min(retrySeconds, remaining);
  await _walCoverageWaits.remember(owner, claims, bundleKey, ticket, delay);
  throw SyncUploadHttpException(
    503,
    'Recording custody is pending',
    reasonCode: recordCapturePending,
    recordingWaitSeconds: delay,
    retryAfterSeconds: syncRetryAfterSeconds(probe),
  );
}

Future<({String? manifest, String key})> _createSyncCaptureManifest(
  List<File> files,
  String conversationId,
  String uploadUrl,
) async {
  final owner = SharedPreferencesUtil().uid;
  final claims = await _syncFileClaims(files);
  final key = WalRetryManifests.key(owner, PlatformManager.instance.deviceIdHash, uploadUrl, claims);
  final body = _syncProbeBody(conversationId, claims);
  final handle = owner.isEmpty ? null : _walRetryManifests.take(key);
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v2/sync-capture-manifest',
    headers: {if (handle != null) 'X-Omi-Wal-Retry': handle},
    body: body,
    method: 'POST',
    canSend: handle == null ? null : () => SharedPreferencesUtil().uid == owner,
  );
  if (SharedPreferencesUtil().uid != owner) {
    throw const SyncUploadHttpException(401, 'Upload account changed');
  }
  if (response?.statusCode != 200) return (manifest: null, key: key);
  final result = wire.GeneratedSyncCaptureManifestResponse.fromJson(jsonDecode(response!.body) as Map<String, dynamic>);
  if (handle != null && response.headers['x-omi-wal-retry'] == 'check') {
    const deadline = Duration(seconds: 3);
    final elapsed = Stopwatch()..start();
    final probe = await makeApiCall(
      url: _syncFilesEndpoint,
      method: 'PUT',
      headers: {'X-Omi-Wal-Retry': handle},
      body: body,
      timeout: const Duration(seconds: 2),
      retries: 0,
      retryServerErrors: false,
      canSend: () => SharedPreferencesUtil().uid == owner && elapsed.elapsed < deadline,
    ).timeout(deadline, onTimeout: () => null);
    if (SharedPreferencesUtil().uid != owner || probe?.statusCode == 401 || probe?.statusCode == 403) {
      throw SyncUploadHttpException(probe?.statusCode == 403 ? 403 : 401, 'Upload authentication failed');
    }
    if (_walRetryManifests.confirmsWait(handle, probe)) {
      throw SyncUploadHttpException(
        503,
        'Recording custody is pending',
        reasonCode: recordCapturePending,
        recordingWaitSeconds: syncUploadServerWaitSeconds(probe!),
        retryAfterSeconds: syncRetryAfterSeconds(probe),
      );
    }
  }
  return (manifest: result.manifest, key: key);
}

/// Thrown when a sync upload is rate-limited (HTTP 429).
/// [retryAfterSeconds] is the server's Retry-After when provided.
/// [reasonCode] is the bounded `X-Omi-Rate-Limit-Reason` header when present.
class SyncRateLimitedException implements Exception {
  final SyncRateLimitKind kind;
  final int? retryAfterSeconds;
  final String? reasonCode;
  final int? statusCode;
  SyncRateLimitedException({required this.kind, this.retryAfterSeconds, this.reasonCode, this.statusCode});

  @override
  String toString() => 'SyncRateLimitedException(kind=$kind, retryAfter=$retryAfterSeconds, reason=$reasonCode)';
}

/// Thrown when the server permanently refuses a recording because its capture
/// time is older than the automatic-recovery window (HTTP 422
/// `backfill_lookback_exceeded`). No amount of retrying can make this upload
/// succeed, so callers must stop re-offering the file instead of spending the
/// recording's retry budget on it.
class SyncRecoveryWindowExceededException implements Exception {
  const SyncRecoveryWindowExceededException();

  @override
  String toString() => 'SyncRecoveryWindowExceededException()';
}

/// Classifies a sync 422 as the backend's terminal lookback rejection.
///
/// Keyed on the bounded `code` the sync routes emit, never on human-readable
/// detail text: any other 422 stays a generic retryable failure.
@visibleForTesting
bool isSyncRecoveryWindowExceededResponse(http.Response response) {
  if (response.statusCode != 422) return false;
  try {
    final body = wire.GeneratedSyncRecoveryWindowExceededResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
    return body.code == 'backfill_lookback_exceeded';
  } catch (_) {
    return false;
  }
}

/// Thrown when the server refuses an upload because its filename carries a
/// capture time it will not accept (HTTP 400 `invalid_capture_time`): before
/// 2024-01-01 or in the future. The audio is fine — only its claimed time is
/// not. The app never deletes or renames the file for this: the row parks on
/// attention with the reason kept, and a retry resends it unchanged, which a
/// later server-side widening of the clock window can still accept.
class SyncInvalidCaptureTimeException implements Exception {
  final String? serverReason;

  const SyncInvalidCaptureTimeException({this.serverReason});

  @override
  String toString() => 'SyncInvalidCaptureTimeException(reason: $serverReason)';
}

/// Unknown and partial results keep the WAL for retry. The backend deduplicates completed work.
class SyncUploadIncompleteException implements Exception {
  final int failedSegments;

  const SyncUploadIncompleteException(this.failedSegments);

  @override
  String toString() => 'SyncUploadIncompleteException(failedSegments=$failedSegments)';
}

@visibleForTesting
SyncLocalFilesResponse decodeCompletedSyncUpload(String body) {
  final result = wire.GeneratedSyncLocalFilesResultResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);
  if (result.newMemories == null ||
      result.updatedMemories == null ||
      result.heldAudio == true ||
      result.errors?.isNotEmpty == true ||
      result.failedSegments < 0) {
    throw SyncUploadIncompleteException(result.failedSegments);
  }
  return requireCompleteSyncUpload(SyncLocalFilesResponse.fromGenerated(result));
}

@visibleForTesting
SyncLocalFilesResponse requireCompleteSyncUpload(SyncLocalFilesResponse response) {
  if (response.hasPartialFailure) {
    throw SyncUploadIncompleteException(response.failedSegments);
  }
  return response;
}

/// The server took no audio: a free plan without cloud transcription, on a phone that did not offer to
/// keep the recording itself (`X-Omi-Phone-First`).
bool isCloudAdmissionRefusedResponse(http.Response response) {
  if (response.statusCode != 429) return false;
  final refusal = decodeSyncUploadRefusal(response);
  return refusal is ApiSuccess<SyncUploadRefusalBody> && refusal.data.code == 'cloud_admission_refused';
}

/// The application reason header classifies a sync 429; a plan refusal names itself in the body.
SyncRateLimitKind syncRateLimitKindForResponse(http.Response response) {
  if (isCloudAdmissionRefusedResponse(response)) return SyncRateLimitKind.planRefused;
  final reason = syncRateLimitReasonCode(response);
  if (reason == 'fair_use') return SyncRateLimitKind.fairUse;
  if (reason == 'backfill_capacity' || reason == 'backfill_paced' || reason == 'dispatch_hold') {
    return SyncRateLimitKind.backendCapacity;
  }
  return SyncRateLimitKind.edgeThrottle;
}

/// Bounded `X-Omi-Rate-Limit-Reason` value, or null when the header is absent.
String? syncRateLimitReasonCode(http.Response response) {
  final reason = response.headers['x-omi-rate-limit-reason']?.trim().toLowerCase();
  if (reason == null || reason.isEmpty) return null;
  return reason;
}

/// Account-scoped admission pacing the backend asks the client to wait out.
///
/// These reasons stay pending and retry on Retry-After without spending a WAL
/// retry; they are not a second failure taxonomy.
bool isPacedSyncAdmissionReasonCode(String? reasonCode) {
  switch (reasonCode?.trim().toLowerCase()) {
    case 'backfill_paced':
    case 'backfill_capacity':
    case 'dispatch_hold':
      return true;
    default:
      return false;
  }
}

/// Upload responses that are admission throttles rather than processing failures.
///
/// Every 429 is a throttle. A 503 is a throttle only when the backend scopes it
/// with a recognized admission reason. Unknown 503 reasons remain generic,
/// including job-status finalization retry and `sync_dispatch_unavailable`.
bool isSyncUploadRateLimitResponse(http.Response response) {
  if (response.statusCode == 429) return true;
  return response.statusCode == 503 && isPacedSyncAdmissionReasonCode(syncRateLimitReasonCode(response));
}

/// The server still owns these bytes; wait without spending recording retries.
@visibleForTesting
bool isSyncContentInProgressResponse(http.Response response) {
  if (response.statusCode != 409) return false;
  try {
    final body = wire.GeneratedSyncContentInProgressResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
    return body.code == 'sync_content_in_progress';
  } catch (_) {
    return false;
  }
}

/// Optional owner id in the additive 409 contract; old servers omit it.
@visibleForTesting
UploadFilesResult? syncContentInProgressResult(http.Response response) {
  if (!isSyncContentInProgressResponse(response)) return null;
  final body = wire.GeneratedSyncContentInProgressResponse.fromJson(
    jsonDecode(response.body) as Map<String, dynamic>,
  );
  final id = body.jobId;
  if (id == null || id.trim().isEmpty) return null;
  final pollAfterMs = body.pollAfterMs ?? 20000;
  return UploadFilesResult.queued(id,
      pollAfterMs: max(20000, max(pollAfterMs, (syncRetryAfterSeconds(response) ?? 10) * 1000)));
}

String get _syncFilesEndpoint => '${Env.apiBaseUrl}v2/sync-local-files';

/// Upload-only: POST files and return as soon as the server acknowledges
/// (HTTP 202 with a job_id, or the 200 fast-path with a finished result).
/// Does NOT wait for server-side processing — the caller marks the WAL
/// `uploaded` and a reconciler resolves [jobId] later via [fetchSyncJobStatus].
/// Error-status mapping matches the old polling path so callers' retry logic
/// is unchanged.
Future<UploadFilesResult> uploadLocalFilesV2(
  List<File> files, {
  UploadProgressCallback? onUploadProgress,
  String? conversationId,
  String? captureEvidence,
  String? recordingSessionId,
  double? audioStartSeconds,
  double? audioEndSeconds,
  bool claimLiveCapture = false,
  Geolocation? geolocation,
  Future<void>? abortTrigger,
  bool Function()? canResume,
}) async {
  final work = lagWork.begin(LagWork.upload);
  try {
    assertWalSyncFilesAreFramedBins(files.map((file) => file.path));
    var url = _syncFilesEndpoint;
    // A batch file sealed at an End names it, so the server finalizes that conversation once the
    // file is transcribed (end checkpoint).
    final endId = files.length == 1 ? EndCheckpointUploads.endIdFor([files.single.path]) : null;
    final query = <String, String>{
      if (endId != null) 'end_id': endId,
      if (conversationId != null && conversationId.isNotEmpty) 'conversation_id': conversationId,
      if (recordingSessionId != null && recordingSessionId.isNotEmpty) 'recording_session_id': recordingSessionId,
      if (audioStartSeconds != null) 'audio_start_seconds': audioStartSeconds.toString(),
      if (audioEndSeconds != null) 'audio_end_seconds': audioEndSeconds.toString(),
    };
    if (query.isNotEmpty) {
      url += '?${query.entries.map((entry) => '${entry.key}=${Uri.encodeQueryComponent(entry.value)}').join('&')}';
    }
    final owner = SharedPreferencesUtil().uid;
    final device = PlatformManager.instance.deviceIdHash;
    final target = query['conversation_id'] ?? '-';
    final attempt = owner.isNotEmpty && endId == null ? _WalUploadAttempt(owner, url, files) : null;
    if (await attempt?.recover(target) case _RecoveredJob(:final job)) return job;
    List<Map<String, String>>? coverageClaims;
    String? coverageKey, recoveryGrant;
    if (owner.isNotEmpty) await _walCoverageWaits.ready(owner);
    if (owner.isNotEmpty && files.any((file) => _walCoverageWaits.hasTrackedName(owner, file.uri.pathSegments.last))) {
      coverageClaims = await _syncFileClaims(files);
      coverageKey = WalCoverageWaits.bundleKey(device, url, coverageClaims);
      recoveryGrant =
          await _probeWalCoverage(owner, target, coverageClaims, coverageKey, query['recording_session_id']);
    }
    if (SharedPreferencesUtil().uid != owner) {
      throw const SyncUploadHttpException(401, 'Upload account changed');
    }
    final capture = recoveryGrant == null && shouldRequestSyncCaptureManifest(conversationId, claimLiveCapture)
        ? await _createSyncCaptureManifest(files, conversationId!, url)
        : null;
    if (SharedPreferencesUtil().uid != owner) {
      throw const SyncUploadHttpException(401, 'Upload account changed');
    }
    final captureManifest = capture?.manifest;
    // Measurement only; absent when nothing was parked for this upload.
    final uploadTrace = files.isEmpty ? null : UploadTrace.instance.take(files.first.path);
    await attempt?.remember();
    final sparse = await _prepareSharedReceipt(owner, conversationId, captureEvidence, files);
    Future<http.Response> send(_SparseUpload? plan) => makeMultipartApiCall(
          url: plan == null
              ? url
              : Uri.parse('${Env.apiBaseUrl}v2/capture-receipts/upload').replace(queryParameters: query).toString(),
          wireBytes: plan?.wireBytes ?? const {},
          files: files,
          onAttemptBody: PhoneResourceObservations.instance.uploadAttempt,
          headers: {
            if (plan != null) 'X-Omi-Shared-Receipt': plan.descriptor,
            if (captureManifest != null) 'X-Omi-Sync-Capture-Manifest': captureManifest,
            if (captureManifest != null) 'X-Omi-Wal-Retry': '1',
            if (owner.isNotEmpty) WalCoverageWaits.header: '1',
            if (recoveryGrant != null) WalCoverageWaits.recoveryHeader: recoveryGrant,
            if (captureEvidence != null) 'X-Omi-Capture-Evidence': captureEvidence,
            if (geolocation != null) 'X-Omi-Conversation-Geolocation': jsonEncode(geolocation.toJson()),
            ...SilenceArm.headers(files),
            if (uploadTrace != null) 'X-Omi-Upload-Trace': uploadTrace.trace,
            ...PhoneFirst.headers(),
          },
          headersAtSend: () {
            if (SharedPreferencesUtil().uid != owner) {
              throw const SyncUploadHttpException(401, 'Upload account changed');
            }
            if (canResume?.call() == false) {
              throw const SyncUploadHttpException(503, 'Recording is held locally',
                  reasonCode: recordCapturePending, localWait: true);
            }
            final holdEnabled = MobileBatchUploadHoldGate.enabled();
            return {
              ...UploadTrace.instance.holdHeadersAtSend(uploadTrace, holdEnabled: holdEnabled),
              ...UploadTrace.instance.holdSplitHeadersAtSend(uploadTrace, holdEnabled: holdEnabled),
              ...UploadTrace.instance.measurementHeadersAtSend(uploadTrace),
            };
          },
          onUploadProgress: onUploadProgress,
          abortTrigger: abortTrigger,
        );

    var response = await send(sparse.wireBytes.isEmpty ? null : sparse);
    if (sparse.wireBytes.isNotEmpty &&
        (response.statusCode == 404 ||
            response.statusCode == 405 ||
            (response.statusCode == 409 &&
                response.headers['x-omi-shared-receipt'] == 'miss' &&
                SyncUploadHttpException.refused(response).reasonCode != 'retain_local_audio'))) {
      response = await send(null);
    }

    if (SharedPreferencesUtil().uid != owner) {
      // A late refusal still belongs to the owner who dispatched the files.
      if (response.statusCode == 409) {
        final refusal = SyncUploadHttpException.refused(response);
        if (refusal.reasonCode == 'retain_local_audio' && !refusal.allowDailyRetry) throw refusal;
      }
      throw const SyncUploadHttpException(401, 'Upload account changed');
    }
    if (_definitelyNotAdmitted(response)) await attempt?.forget();
    if (captureManifest != null) _walRetryManifests.remember(capture!.key, response);

    if (SharedPreferencesUtil().uid == owner) {
      final ticket = response.headers[WalCoverageWaits.header];
      if (response.statusCode == 503 &&
          (ticket == 'pending' || _walCoverageWaits.validTicket(ticket)) &&
          syncUploadServerWaitReasonCode(response) == recordCapturePending) {
        coverageClaims ??= await _syncFileClaims(files);
        coverageKey ??= WalCoverageWaits.bundleKey(device, url, coverageClaims);
        await _walCoverageWaits.remember(
          owner,
          coverageClaims,
          coverageKey,
          ticket,
          syncUploadServerWaitSeconds(response) ?? 30,
        );
        if (recoveryGrant != null && response.headers[WalCoverageWaits.recoveryHeader] == 'retain') {
          await _walCoverageWaits.retainLocally(owner, coverageClaims.single);
        }
      }
    }

    if (response.statusCode == 200 || response.statusCode == 202) {
      // Phone-first: over this month's cloud minutes, the server kept nothing (contract §2).
      if (PhoneFirst.isKeptOnDeviceBody(response.body)) {
        await attempt?.forget();
        if (coverageClaims != null && coverageKey != null) {
          await _walCoverageWaits.clear(owner, coverageClaims, coverageKey);
        }
        return UploadFilesResult.kept();
      }
    }
    if (response.statusCode == 200) {
      // A known empty result ends retries, including a deleted conversation. It proves no audio.
      final completed = decodeCompletedSyncUpload(response.body);
      if (coverageClaims != null && coverageKey != null) {
        await _walCoverageWaits.clear(owner, coverageClaims, coverageKey);
      }
      return UploadFilesResult.done(completed);
    }
    if (response.statusCode == 202) {
      final start = SyncJobStartResponse.fromGenerated(
        wire.GeneratedSyncJobStartResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
      );
      if (start.jobId.isEmpty) {
        throw Exception('Upload accepted but no job id returned');
      }
      return UploadFilesResult.queued(start.jobId, pollAfterMs: start.pollAfterMs);
    }
    if (response.statusCode == 400) {
      final refusal = switch (decodeSyncUploadRefusal(response)) {
        ApiSuccess(:final data) => data,
        ApiFailure() => const SyncUploadRefusalBody(),
      };
      if (refusal.invalidCaptureTime) {
        throw const SyncInvalidCaptureTimeException(serverReason: 'invalid_capture_time');
      }
      // Other 400s stay terminal, but the server's own reason travels with the
      // refusal instead of being dropped at the HTTP boundary.
      throw SyncUploadHttpException(
        response.statusCode,
        'Audio file could not be processed by server',
        reasonCode: refusal.reasonCode,
        serverCode: refusal.serverCode,
      );
    } else if (response.statusCode == 401 || response.statusCode == 403) {
      throw SyncUploadHttpException(response.statusCode, 'Upload authentication failed');
    } else if (response.statusCode == 413) {
      throw SyncUploadHttpException(response.statusCode, 'Audio file is too large to upload', reasonCode: 'too_large');
    } else if (isSyncContentInProgressResponse(response)) {
      final existingJob = syncContentInProgressResult(response);
      if (existingJob != null) return existingJob;
      throw SyncRateLimitedException(
        kind: SyncRateLimitKind.edgeThrottle,
        retryAfterSeconds: max(60, syncRetryAfterSeconds(response) ?? 60),
        reasonCode: 'sync_content_in_progress',
      );
    } else if (isSyncUploadRateLimitResponse(response)) {
      throw SyncRateLimitedException(
        kind: syncRateLimitKindForResponse(response),
        retryAfterSeconds: syncRetryAfterSeconds(response),
        reasonCode: syncRateLimitReasonCode(response),
        statusCode: response.statusCode,
      );
    } else if (isSyncRecoveryWindowExceededResponse(response)) {
      if (recoveryGrant != null && coverageClaims != null && coverageClaims.length == 1) {
        await _walCoverageWaits.retainLocally(owner, coverageClaims.single);
      }
      throw const SyncRecoveryWindowExceededException();
    } else if (response.statusCode >= 500) {
      throw SyncUploadHttpException.server(response);
    }
    throw SyncUploadHttpException.refused(response);
  } finally {
    lagWork.end(work);
  }
}

/// Why a single job-status fetch did not yield a usable status.
/// - [notFound]  : 404/403 — job expired, unknown, or not ours. Unrecoverable
///                 for this job_id; the caller must fall back to re-upload.
/// - [throttled] : 429 — stop the pass and honor the account cooldown.
/// - [transient] : network/5xx/null — retry later, job may still be alive.
///                 Includes the 503 returned while backfill finalization is
///                 still retrying: the WAL stays `uploaded`, and this poll is
///                 not an upload failure.
enum SyncJobFetchOutcome { ok, notFound, transient, throttled }

/// Maps a job-status HTTP code before the body is parsed.
///
/// 503 while a failed backfill job is still finalizing is [SyncJobFetchOutcome.transient]:
/// keep the local recording pending and poll again. It is not a missing job
/// and not a terminal failure. Unscoped 5xx on this GET stay transient too;
/// user-visible upload failures are minted only for admitted upload attempts.
@visibleForTesting
SyncJobFetchOutcome syncJobFetchOutcomeForStatusCode(int statusCode) {
  if (statusCode == 429) return SyncJobFetchOutcome.throttled;
  if (statusCode == 404 || statusCode == 403) return SyncJobFetchOutcome.notFound;
  if (statusCode != 200) return SyncJobFetchOutcome.transient;
  return SyncJobFetchOutcome.ok;
}

/// Single GET of a sync job's status — no polling loop. The reconciler owns
/// the polling cadence and decides what to do per [SyncJobFetchOutcome].
Future<SyncJobFetch> fetchSyncJobStatus(String jobId) async {
  final work = lagWork.begin(LagWork.reconcilePoll);
  try {
    final response = await makeApiCall(
      url: '${Env.apiBaseUrl}v2/sync-local-files/$jobId',
      headers: {},
      method: 'GET',
      body: '',
    );
    if (response == null) {
      DebugLogManager.logEvent('fetch_sync_job_status', {'jobId': jobId, 'httpStatus': null, 'outcome': 'transient'});
      return const SyncJobFetch(SyncJobFetchOutcome.transient);
    }
    final outcome = syncJobFetchOutcomeForStatusCode(response.statusCode);
    if (outcome == SyncJobFetchOutcome.throttled) {
      return SyncJobFetch.throttled(SyncRateLimitedException(
        kind: syncRateLimitKindForResponse(response),
        retryAfterSeconds: syncRetryAfterSeconds(response),
        reasonCode: syncRateLimitReasonCode(response),
      ));
    }
    if (outcome == SyncJobFetchOutcome.notFound) {
      DebugLogManager.logEvent('fetch_sync_job_status', {
        'jobId': jobId,
        'httpStatus': response.statusCode,
        'outcome': 'notFound',
      });
      return const SyncJobFetch(SyncJobFetchOutcome.notFound);
    }
    if (outcome == SyncJobFetchOutcome.transient) {
      DebugLogManager.logEvent('fetch_sync_job_status', {
        'jobId': jobId,
        'httpStatus': response.statusCode,
        'outcome': 'transient',
      });
      return const SyncJobFetch(SyncJobFetchOutcome.transient);
    }
    try {
      return SyncJobFetch(
        SyncJobFetchOutcome.ok,
        SyncJobStatusResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
      );
    } catch (e) {
      Logger.debug('fetchSyncJobStatus parse error: $e');
      return const SyncJobFetch(SyncJobFetchOutcome.transient);
    }
  } finally {
    lagWork.end(work);
  }
}

class SyncReceiptBatch {
  final Map<String, SyncJobFetch> receipts;
  final Set<String> fallback;
  const SyncReceiptBatch(this.receipts, this.fallback);
}

Future<SyncReceiptBatch> waitForSyncReceipts(List<String> jobs, Future<void> abort) async {
  // The endpoint exists only with the experiment; off, nothing may reach it.
  if (!ReliabilityExperiments.enabled('receipt_long_poll')) throw StateError('receipt_long_poll is off');
  final url = '${Env.apiBaseUrl}v2/sync-local-files/receipts/wait';
  final headers = await buildHeaders(requireAuthCheck: true, url: url, method: 'POST');
  final request = http.AbortableRequest('POST', Uri.parse(url), abortTrigger: abort)
    ..headers.addAll(headers)
    ..headers['Content-Type'] = 'application/json'
    // omi-perf-allow: history-json-on-ui -- the job ids being waited on, a handful per request
    ..body = jsonEncode({'job_ids': jobs, 'polls_waiting_jobs': true});
  final stream = await HttpPoolManager.instance.sendStreaming(request, timeout: const Duration(seconds: 28));
  final response = await http.Response.fromStream(stream).timeout(const Duration(seconds: 5));
  if (response.statusCode == 429) {
    throw SyncRateLimitedException(
        kind: syncRateLimitKindForResponse(response), retryAfterSeconds: syncRetryAfterSeconds(response));
  }
  if (response.statusCode != 200) throw HttpException('Receipt wait HTTP ${response.statusCode}');
  // omi-perf-allow: history-json-on-ui -- receipts of at most the job ids asked for, independent of history size
  final body = jsonDecode(response.body) as Map<String, dynamic>;
  final receipts = <String, SyncJobFetch>{};
  for (final item in body['receipts'] as List) {
    final job = SyncJobStatusResponse.fromJson(item as Map<String, dynamic>);
    if (!jobs.contains(job.jobId) || !job.isSettled) throw const FormatException('Unexpected receipt');
    receipts[job.jobId] = SyncJobFetch(SyncJobFetchOutcome.ok, job);
  }
  return SyncReceiptBatch(receipts, (body['fallback'] as List).cast<String>().where(jobs.contains).toSet());
}

/// Serialize a local calendar-day bound for conversation search.
///
/// Local [DateTime] values have no offset in [DateTime.toIso8601String], and
/// `search_conversations_endpoint` parses naive datetimes in the server TZ.
/// Convert to UTC first, matching the conversation-list date filter.
String serializeConversationSearchDateBound(DateTime date) => date.toUtc().toIso8601String();

enum ConversationSearchResultOutcome { success, failure }

/// A search response keeps transport/parse failures distinct from an empty,
/// successful result. An empty list is valid data only when [outcome] is
/// [ConversationSearchResultOutcome.success].
class ConversationSearchResult {
  final List<ServerConversation> items;
  final int currentPage;
  final int totalPages;
  final ConversationSearchResultOutcome outcome;
  final int? statusCode;

  const ConversationSearchResult({
    required this.items,
    required this.currentPage,
    required this.totalPages,
    required this.outcome,
    this.statusCode,
  });

  const ConversationSearchResult.failure({this.statusCode})
      : items = const [],
        currentPage = 0,
        totalPages = 0,
        outcome = ConversationSearchResultOutcome.failure;

  bool get isSuccess => outcome == ConversationSearchResultOutcome.success;
}

Future<ConversationSearchResult> searchConversationsServerResult(
  String query, {
  int? page,
  int? limit,
  bool includeDiscarded = true,
  DateTime? startDate,
  DateTime? endDate,
  String? speakerId,
}) async {
  Logger.debug(Env.apiBaseUrl);
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/search',
    headers: {},
    method: 'POST',
    timeout: const Duration(seconds: 15),
    retries: 0,
    body: jsonEncode({
      'query': query,
      'page': page ?? 1,
      'per_page': limit ?? 10,
      'include_discarded': includeDiscarded,
      if (startDate != null) 'start_date': serializeConversationSearchDateBound(startDate),
      if (endDate != null) 'end_date': serializeConversationSearchDateBound(endDate),
      if (speakerId != null) 'speaker_id': speakerId,
    }),
  );
  if (response == null) return const ConversationSearchResult.failure();
  if (response.statusCode == 200) {
    try {
      final json = jsonDecode(response.body) as Map<String, dynamic>;
      final generated = wire.GeneratedSearchConversationsResponse.fromJson(json);
      return decodeConversationSearchResponse(json, generated: generated, statusCode: response.statusCode);
    } catch (e) {
      Logger.debug('searchConversationsServer parse error: $e');
      return ConversationSearchResult.failure(statusCode: response.statusCode);
    }
  }
  return ConversationSearchResult.failure(statusCode: response.statusCode);
}

/// Compatibility tuple for callers that do not yet consume typed outcomes.
/// New product journeys should use [searchConversationsServerResult].
Future<(List<ServerConversation>, int, int)> searchConversationsServer(
  String query, {
  int? page,
  int? limit,
  bool includeDiscarded = true,
  DateTime? startDate,
  DateTime? endDate,
  String? speakerId,
}) async {
  final result = await searchConversationsServerResult(
    query,
    page: page,
    limit: limit,
    includeDiscarded: includeDiscarded,
    startDate: startDate,
    endDate: endDate,
    speakerId: speakerId,
  );
  return (result.items, result.currentPage, result.totalPages);
}

Future<String> testConversationPrompt(String prompt, String conversationId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/test-prompt',
    headers: {},
    method: 'POST',
    body: jsonEncode({'prompt': prompt}),
  );
  if (response == null) return '';
  if (response.statusCode == 200) {
    return wire.GeneratedConversationTestPromptResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).summary;
  } else {
    return '';
  }
}

// *********************************
// ******** ACTION ITEMS ***********
// *********************************

Future<ActionItemsResponse> getActionItems({
  int limit = 50,
  int offset = 0,
  bool includeCompleted = true,
  DateTime? startDate,
  DateTime? endDate,
}) async {
  String url = '${Env.apiBaseUrl}v1/action-items?limit=$limit&offset=$offset&include_completed=$includeCompleted';

  if (startDate != null) {
    url += '&start_date=${startDate.toIso8601String()}';
  }
  if (endDate != null) {
    url += '&end_date=${endDate.toIso8601String()}';
  }

  var response = await makeApiCall(url: url, headers: {}, method: 'GET', body: '');

  if (response == null) return const ActionItemsResponse(actionItems: [], hasMore: false);

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    return action_items_wire.GeneratedActionItemsResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);
  } else {
    Logger.debug('getActionItems error ${response.statusCode}');
    return const ActionItemsResponse(actionItems: [], hasMore: false);
  }
}

/// The templates the server suggests for this conversation; null when the request failed (an
/// empty list is a real "no suggestions").
Future<List<App>?> getConversationSuggestedApps(String conversationId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/$conversationId/suggested-apps',
    headers: {},
    method: 'GET',
    body: '',
  );

  if (response == null) return null;
  Logger.debug('getConversationSuggestedApps: ${response.statusCode}');
  if (response.statusCode != 200) return null;
  try {
    final data = apps_wire.GeneratedConversationSuggestedAppsResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
    return data.suggestedApps.map(App.fromGeneratedDetail).toList();
  } catch (e) {
    Logger.debug('getConversationSuggestedApps decode failed: ${e.runtimeType}');
    return null;
  }
}

// *********************************
// ******** MERGE CONVERSATIONS ****
// *********************************

/// Response from the merge conversations API
class MergeConversationsResponse {
  final String status;
  final String message;
  final String? warning;
  final List<String> conversationIds;
  final String? mergedConversationId;

  MergeConversationsResponse({
    required this.status,
    required this.message,
    this.warning,
    this.mergedConversationId,
    required this.conversationIds,
  });

  factory MergeConversationsResponse.fromJson(Map<String, dynamic> json) {
    return MergeConversationsResponse.fromGenerated(wire.GeneratedMergeConversationsResponse.fromJson(json));
  }

  factory MergeConversationsResponse.fromGenerated(wire.GeneratedMergeConversationsResponse generated) {
    return MergeConversationsResponse(
      status: generated.status,
      message: generated.message,
      warning: generated.warning,
      mergedConversationId: generated.mergedConversationId,
      conversationIds: generated.conversationIds,
    );
  }
}

/// A merge admission answer. [response] is set when the server admitted the merge. [rejected] means
/// the server answered with a 4xx, so nothing was admitted; otherwise (no answer, or a 5xx) the
/// merge may have been admitted even though no response arrived.
typedef MergeAdmission = ({MergeConversationsResponse? response, bool rejected});

/// Initiate merging of multiple conversations
Future<MergeAdmission> mergeConversations(List<String> conversationIds, {bool reprocess = true}) async {
  if (conversationIds.length < 2) {
    Logger.debug('mergeConversations: At least 2 conversations required');
    return (response: null, rejected: true);
  }

  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/conversations/merge',
    headers: {},
    method: 'POST',
    body: jsonEncode({'conversation_ids': conversationIds, 'reprocess': reprocess}),
  );

  if (response == null) return (response: null, rejected: false);

  Logger.debug('mergeConversations: ${response.body}');

  if (response.statusCode == 200) {
    return (
      response: MergeConversationsResponse.fromGenerated(
        wire.GeneratedMergeConversationsResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>),
      ),
      rejected: false,
    );
  } else {
    Logger.debug('mergeConversations error: ${response.statusCode} - ${response.body}');
    return (response: null, rejected: response.statusCode >= 400 && response.statusCode < 500);
  }
}
