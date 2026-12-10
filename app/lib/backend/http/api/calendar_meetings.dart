// Typed HTTP upsert for device calendar meetings (`POST /v1/calendar/meetings`).
// Classifies 4xx payload rejections separately from transient transport/server failures.
import 'dart:convert';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/logger.dart';

/// What happened to one `POST /v1/calendar/meetings` upsert.
enum CalendarMeetingPostOutcome {
  /// Stored or updated on the server.
  stored,

  /// The server refused this payload (4xx); resending the same bytes cannot succeed.
  rejected,

  /// Transport, auth or server failure; a later sync may retry.
  failed,
}

/// Upserts one meeting keyed by `calendar_event_id` + `calendar_source`.
Future<CalendarMeetingPostOutcome> postCalendarMeeting(Map<String, dynamic> payload, {bool Function()? canSend}) async {
  final result = await executeApi<void>(
    request: ApiRequest(
      url: '${Env.apiBaseUrl}v1/calendar/meetings',
      method: 'POST',
      body: jsonEncode(payload),
    ),
    canSend: canSend,
    decode: (_) {},
  );
  switch (result) {
    case ApiSuccess<void>():
      return CalendarMeetingPostOutcome.stored;
    case ApiFailure<void>(:final problem):
      final status = problem.statusCode;
      Logger.debug('postCalendarMeeting error ${problem.kind} $status');
      if (status != null && status >= 400 && status < 500 && status != 401 && status != 408 && status != 429) {
        return CalendarMeetingPostOutcome.rejected;
      }
      return CalendarMeetingPostOutcome.failed;
  }
}

/// Sends the device's complete event-ID snapshot for one window so the server can mark
/// future meetings the device no longer has (deleted, canceled, deselected). True when accepted.
Future<bool> reconcileDeviceCalendarMeetings(Map<String, dynamic> body, {bool Function()? canSend}) async {
  final result = await executeApi<void>(
    request: ApiRequest(
      url: '${Env.apiBaseUrl}v1/calendar/meetings/reconcile',
      method: 'POST',
      body: jsonEncode(body),
    ),
    canSend: canSend,
    decode: (_) {},
  );
  switch (result) {
    case ApiSuccess<void>():
      return true;
    case ApiFailure<void>(:final problem):
      Logger.debug('reconcileDeviceCalendarMeetings error ${problem.kind} ${problem.statusCode}');
      return false;
  }
}
