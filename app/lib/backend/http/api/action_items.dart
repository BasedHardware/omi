import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/schema/gen/action_items_folders_wire.g.dart' as wire;
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/off_ui_isolate.dart';

const actionItemsPageBackgroundParseBytes = 64 * 1024;

/// Pure decoder seam: no telemetry or provider closures cross isolates.
@visibleForTesting
ApiResult<ActionItemsResponse> Function(String) actionItemsPageDecoder = decodeActionItemsEnvelope;

Future<ApiResult<ActionItemsResponse>> parseActionItemsPage(
  String body, {
  void Function(ApiFallbackEvent) fallback = recordFallback,
}) async {
  final decoder = actionItemsPageDecoder;
  final result = await offUiIsolate(
    () => decoder(body),
    size: body.length,
    threshold: actionItemsPageBackgroundParseBytes,
    debugName: 'action_items_parse',
  );
  if (result is ApiSuccess<ActionItemsResponse> && result.rejectedRows > 0) {
    fallback(const ApiFallbackEvent(reason: ApiFallbackReason.partialDecode, outcome: ApiFallbackOutcome.degraded));
  }
  return result;
}

ActionItemsResponse decodeLegacyActionItemsPage(String body) =>
    wire.GeneratedActionItemsResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);

@visibleForTesting
ActionItemsResponse Function(String) legacyActionItemsPageDecoder = decodeLegacyActionItemsPage;

/// Legacy callers keep their strict envelope/row decoding semantics.
Future<ActionItemsResponse> parseLegacyActionItemsPage(String body) {
  final decoder = legacyActionItemsPageDecoder;
  return offUiIsolate(
    () => decoder(body),
    size: body.length,
    threshold: actionItemsPageBackgroundParseBytes,
    debugName: 'action_items_parse',
  );
}

Future<ActionItemsResponse> getActionItems({
  int limit = 50,
  int offset = 0,
  bool? completed,
  String? conversationId,
  DateTime? startDate,
  DateTime? endDate,
  DateTime? dueStartDate,
  DateTime? dueEndDate,
}) async {
  return await tryGetActionItems(
        limit: limit,
        offset: offset,
        completed: completed,
        conversationId: conversationId,
        startDate: startDate,
        endDate: endDate,
        dueStartDate: dueStartDate,
        dueEndDate: dueEndDate,
      ) ??
      const ActionItemsResponse(actionItems: [], hasMore: false);
}

/// Returns null when the action-items request fails instead of conflating a failure with an empty list.
Future<ActionItemsResponse?> tryGetActionItems({
  int limit = 50,
  int offset = 0,
  bool? completed,
  String? conversationId,
  DateTime? startDate,
  DateTime? endDate,
  DateTime? dueStartDate,
  DateTime? dueEndDate,
}) async {
  String url = '${Env.apiBaseUrl}v1/action-items?limit=$limit&offset=$offset';

  if (completed != null) {
    url += '&completed=$completed';
  }
  if (conversationId != null) {
    url += '&conversation_id=$conversationId';
  }
  if (startDate != null) {
    url += '&start_date=${startDate.toUtc().toIso8601String()}';
  }
  if (endDate != null) {
    url += '&end_date=${endDate.toUtc().toIso8601String()}';
  }
  if (dueStartDate != null) {
    url += '&due_start_date=${dueStartDate.toUtc().toIso8601String()}';
  }
  if (dueEndDate != null) {
    url += '&due_end_date=${dueEndDate.toUtc().toIso8601String()}';
  }

  var response = await makeApiCall(url: url, headers: {}, method: 'GET', body: '', retries: 0);

  if (response == null) return null;

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    return parseLegacyActionItemsPage(body);
  } else {
    Logger.debug('getActionItems error ${response.statusCode}');
    return null;
  }
}

String _actionItemsCollectionUrl(
  String baseUrl, {
  required int limit,
  required int offset,
  bool? completed,
  String? conversationId,
  DateTime? startDate,
  DateTime? endDate,
  DateTime? dueStartDate,
  DateTime? dueEndDate,
}) {
  final root = baseUrl.endsWith('/') ? baseUrl : '$baseUrl/';
  var url = '${root}v1/action-items?limit=$limit&offset=$offset';
  if (completed != null) url += '&completed=$completed';
  if (conversationId != null) url += '&conversation_id=$conversationId';
  if (startDate != null) url += '&start_date=${startDate.toUtc().toIso8601String()}';
  if (endDate != null) url += '&end_date=${endDate.toUtc().toIso8601String()}';
  if (dueStartDate != null) url += '&due_start_date=${dueStartDate.toUtc().toIso8601String()}';
  if (dueEndDate != null) url += '&due_end_date=${dueEndDate.toUtc().toIso8601String()}';
  return url;
}

/// Decode the action-items envelope once and rows independently. A valid empty
/// list is success; a wholly invalid nonempty list is decode failure.
ApiResult<ActionItemsResponse> decodeActionItemsEnvelope(String body, {void Function(ApiFallbackEvent)? fallback}) {
  late final Object? decoded;
  try {
    decoded = jsonDecode(body);
  } on FormatException {
    return const ApiFailure(ApiProblem(ApiProblemKind.decode));
  }
  if (decoded is! Map) {
    return const ApiFailure(ApiProblem(ApiProblemKind.decode));
  }
  final rows = decoded['action_items'];
  if (rows is! List) {
    return const ApiFailure(ApiProblem(ApiProblemKind.decode));
  }
  final kept = <ActionItemWithMetadata>[];
  var rejected = 0;
  for (final item in rows) {
    if (item is! Map) {
      rejected++;
      continue;
    }
    try {
      kept.add(wire.GeneratedActionItemResponse.fromJson(Map<String, dynamic>.from(item)));
    } catch (_) {
      rejected++;
    }
  }
  if (rows.isNotEmpty && kept.isEmpty) {
    return const ApiFailure(ApiProblem(ApiProblemKind.decode));
  }
  if (rejected > 0) {
    fallback?.call(
      const ApiFallbackEvent(reason: ApiFallbackReason.partialDecode, outcome: ApiFallbackOutcome.degraded),
    );
  }
  return ApiSuccess(
    ActionItemsResponse(
      actionItems: kept,
      hasMore: decoded['has_more'] == true,
      truncated: decoded['truncated'] == true,
    ),
    rejectedRows: rejected,
  );
}

/// Typed action-items list. Legacy [getActionItems]/[tryGetActionItems] stay for
/// unmigrated callers; a 503 is distinct here instead of an empty task list.
class ActionItemsApi {
  ActionItemsApi({required String baseUrl, ApiSend? send})
      : _baseUrl = baseUrl.endsWith('/') ? baseUrl : '$baseUrl/',
        _send = send;

  final String _baseUrl;
  final ApiSend? _send;

  Future<ApiResult<ActionItemWithMetadata>> moveProject(String id, String? workstreamId, bool Function() current) =>
      executeApi<ActionItemWithMetadata>(
        request: ApiRequest(
            url: '${_baseUrl}v1/action-items/${Uri.encodeComponent(id)}',
            method: 'PATCH',
            body: jsonEncode({'workstream_id': workstreamId})),
        send: _send,
        canSend: current,
        decode: (body) => wire.GeneratedActionItemResponse.fromJson(jsonDecode(body) as Map<String, dynamic>),
      );

  /// Resolve a task independently of the visible, filtered task page.
  Future<ApiResult<ActionItemWithMetadata>> getById(String id) => executeApi<ActionItemWithMetadata>(
        request: ApiRequest(url: '${_baseUrl}v1/action-items/${Uri.encodeComponent(id)}', method: 'GET'),
        send: _send,
        decode: (body) {
          try {
            final value = jsonDecode(body);
            if (value is! Map<String, dynamic>) throw const FormatException('Expected action item object');
            return wire.GeneratedActionItemResponse.fromJson(value);
          } catch (_) {
            throw const FormatException('Invalid action item');
          }
        },
      );

  Future<ApiResult<ActionItemsResponse>> list({
    int limit = 50,
    int offset = 0,
    bool? completed,
    String? conversationId,
    DateTime? startDate,
    DateTime? endDate,
    DateTime? dueStartDate,
    DateTime? dueEndDate,
  }) async {
    final sent = await executeApi<String>(
      request: ApiRequest(
        url: _actionItemsCollectionUrl(
          _baseUrl,
          limit: limit,
          offset: offset,
          completed: completed,
          conversationId: conversationId,
          startDate: startDate,
          endDate: endDate,
          dueStartDate: dueStartDate,
          dueEndDate: dueEndDate,
        ),
        method: 'GET',
      ),
      send: _send,
      decode: (body) => body,
    );
    return switch (sent) {
      ApiFailure(:final problem) => ApiFailure(problem),
      ApiSuccess(:final data, :final truncated) => switch (await parseActionItemsPage(data)) {
          ApiSuccess(:final data, :final rejectedRows) =>
            ApiSuccess(data, rejectedRows: rejectedRows, truncated: truncated),
          ApiFailure(:final problem) => ApiFailure(problem),
        },
    };
  }
}

Future<ActionItemWithMetadata?> createActionItem({
  required String description,
  DateTime? dueAt,
  String? conversationId,
  bool completed = false,
  String? idempotencyKey,
  String? workstreamId,
}) async {
  var requestBody = {
    'description': description,
    'completed': completed,
    if (workstreamId != null) 'workstream_id': workstreamId
  };

  if (dueAt != null) {
    requestBody['due_at'] = dueAt.toUtc().toIso8601String();
  }
  if (conversationId != null) {
    requestBody['conversation_id'] = conversationId;
  }

  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/action-items',
    headers: {if (idempotencyKey != null) 'Idempotency-Key': idempotencyKey},
    method: 'POST',
    body: jsonEncode(requestBody),
  );

  if (response == null) return null;

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    return wire.GeneratedActionItemResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);
  } else {
    Logger.debug('createActionItem error ${response.statusCode}');
    return null;
  }
}

Future<ActionItemWithMetadata?> updateActionItem(
  String actionItemId, {
  String? description,
  bool? completed,
  DateTime? dueAt,
  bool clearDueAt = false, // Flag to explicitly clear due date
  bool? exported,
  DateTime? exportDate,
  String? exportPlatform,
  String? appleReminderId,
  int? sortOrder,
  int? indentLevel,
  bool Function()? canSend,
}) async {
  var requestBody = <String, dynamic>{};

  if (description != null) {
    requestBody['description'] = description;
  }
  if (completed != null) {
    requestBody['completed'] = completed;
  }
  // Handle dueAt - send ISO string if set, or null to clear deadline
  if (clearDueAt) {
    requestBody['due_at'] = null;
  } else if (dueAt != null) {
    requestBody['due_at'] = dueAt.toUtc().toIso8601String();
  }
  if (exported != null) {
    requestBody['exported'] = exported;
  }
  if (exportDate != null) {
    requestBody['export_date'] = exportDate.toUtc().toIso8601String();
  }
  if (exportPlatform != null) {
    requestBody['export_platform'] = exportPlatform;
  }
  if (appleReminderId != null) {
    requestBody['apple_reminder_id'] = appleReminderId;
  }
  if (sortOrder != null) {
    requestBody['sort_order'] = sortOrder;
  }
  if (indentLevel != null) {
    requestBody['indent_level'] = indentLevel;
  }

  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/action-items/$actionItemId',
    headers: {},
    method: 'PATCH',
    body: jsonEncode(requestBody),
    canSend: canSend,
    signOutOn401: canSend == null,
  );

  if (response == null) return null;

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    return wire.GeneratedActionItemResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);
  } else {
    Logger.debug('updateActionItem error ${response.statusCode}');
    return null;
  }
}

Future<bool> deleteActionItem(String actionItemId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/action-items/$actionItemId',
    headers: {},
    method: 'DELETE',
    body: '',
  );

  if (response == null) return false;

  return response.statusCode == 204;
}

Future<List<String>?> bulkDeleteActionItems(List<String> ids) async {
  if (ids.isEmpty) return const [];
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/action-items/batch-delete',
    headers: {'Content-Type': 'application/json'},
    method: 'POST',
    body: jsonEncode({'ids': ids}),
  );

  if (response == null) return null;
  if (response.statusCode != 200) {
    Logger.debug('bulkDeleteActionItems error ${response.statusCode}');
    return null;
  }

  final generated = wire.GeneratedBatchDeleteActionItemsResponse.fromJson(
    jsonDecode(utf8.decode(response.bodyBytes)) as Map<String, dynamic>,
  );
  return generated.deletedIds;
}

// Task sharing
Future<Map<String, dynamic>?> shareActionItems(List<String> taskIds) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/action-items/share',
    headers: {},
    method: 'POST',
    body: jsonEncode({'task_ids': taskIds}),
  );

  if (response == null) return null;

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    return wire.GeneratedShareActionItemsResponse.fromJson(jsonDecode(body) as Map<String, dynamic>).toJson();
  } else {
    Logger.debug('shareActionItems error ${response.statusCode}');
    return null;
  }
}

/// [data] is set only for a 200. [statusCode] is null when there was no response.
typedef SharedTasksResponse = ({int? statusCode, Map<String, dynamic>? data});

/// Answers 200, 402 (all tasks locked) and 404 (expired or unknown link). Throws when it could not be read.
Future<SharedTasksResponse> getSharedActionItems(String token,
    {Future<http.Response?> Function(String url)? send}) async {
  final url = '${Env.apiBaseUrl}v1/action-items/shared/$token';
  final response = send != null ? await send(url) : await makeApiCall(url: url, headers: {}, method: 'GET', body: '');

  final status = response?.statusCode;
  if (status == 402 || status == 404) return (statusCode: status, data: null);

  if (response != null && status == 200) {
    var body = utf8.decode(response.bodyBytes);
    final data = wire.GeneratedSharedActionItemsResponse.fromJson(jsonDecode(body) as Map<String, dynamic>).toJson();
    return (statusCode: status, data: data);
  } else {
    throw Exception('Failed to load shared tasks: $status');
  }
}

Future<SharedTasksResponse> acceptSharedActionItems(
  String token, {
  Future<http.Response?> Function(String url, String body)? send,
}) async {
  final url = '${Env.apiBaseUrl}v1/action-items/accept';
  final payload = jsonEncode({'token': token});
  final response =
      send != null ? await send(url, payload) : await makeApiCall(url: url, headers: {}, method: 'POST', body: payload);

  if (response == null) return (statusCode: null, data: null);

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    final data =
        wire.GeneratedAcceptSharedActionItemsResponse.fromJson(jsonDecode(body) as Map<String, dynamic>).toJson();
    return (statusCode: 200, data: data);
  } else {
    Logger.debug('acceptSharedActionItems error ${response.statusCode}');
    return (statusCode: response.statusCode, data: null);
  }
}

// Batch update sort_order/indent_level
Future<bool> batchUpdateActionItems(List<Map<String, dynamic>> items) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/action-items/batch',
    headers: {},
    method: 'PATCH',
    body: jsonEncode({'items': items}),
  );

  if (response == null) return false;

  if (response.statusCode == 200) {
    wire.GeneratedBatchMutationResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    return true;
  } else {
    Logger.debug('batchUpdateActionItems error ${response.statusCode}');
    return false;
  }
}

// Apple Reminders sync
Future<PendingSyncResponse?> getPendingSyncItems({String platform = 'apple_reminders'}) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/action-items/pending-sync?platform=$platform',
    headers: {},
    method: 'GET',
    body: '',
  );

  if (response == null) return null;

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    return wire.GeneratedPendingSyncResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);
  } else {
    Logger.debug('getPendingSyncItems error ${response.statusCode}');
    return null;
  }
}

/// The ids in [items] that the server wrote. It answers 200 even when it skipped deleted or locked tasks.
@visibleForTesting
Set<String> syncBatchWrittenIds(List<Map<String, dynamic>> items, String body) {
  final receipt = wire.GeneratedBatchMutationResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);
  return {for (final item in items) item['id'] as String}.difference({...?receipt.missingIds, ...?receipt.lockedIds});
}

/// The ids the server wrote; none when the request failed.
Future<Set<String>> syncBatchUpdate(List<Map<String, dynamic>> items) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/action-items/sync-batch',
    headers: {},
    method: 'PATCH',
    body: jsonEncode({'items': items}),
  );

  if (response == null) return const {};

  if (response.statusCode == 200) {
    return syncBatchWrittenIds(items, response.body);
  } else {
    Logger.debug('syncBatchUpdate error ${response.statusCode}');
    return const {};
  }
}
