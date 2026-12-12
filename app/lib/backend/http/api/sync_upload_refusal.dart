import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api_result.dart';

/// Optional refusal metadata, separate from the authoritative HTTP failure.
class SyncUploadRefusalBody {
  const SyncUploadRefusalBody({this.code, this.detail});
  final String? code;
  final String? detail;

  bool get invalidCaptureTime =>
      code == 'invalid_capture_time' || detail == 'Invalid sync file format: invalid timestamp';

  /// The server's own body code when it is a short machine token, else null. Diagnostic only:
  /// it reaches analytics as `server_code` and never decides custody. Never the detail text.
  String? get serverCode => code != null && _serverCode.hasMatch(code!) ? code : null;

  /// Only closed tokens can reach the WAL ledger or analytics.
  String get reasonCode {
    const tokens = {
      'invalid_capture_time',
      'invalid_file',
      'malformed_multipart',
      'too_many_parts',
      'too_large',
      'empty_clip',
      'server_refused'
    };
    if (tokens.contains(code)) return code!;
    if (invalidCaptureTime) return 'invalid_capture_time';
    if (detail == 'Uploaded file is missing a filename' || detail == 'Invalid sync file format') return 'invalid_file';
    if (detail == 'Missing boundary in multipart.' ||
        detail == 'Malformed multipart body' ||
        detail == 'The Content-Disposition header field "name" must be provided.') {
      return 'malformed_multipart';
    }
    if (detail?.startsWith('Part exceeded maximum size of ') ?? false) return 'too_large';
    if ((detail?.startsWith('Too many files. Maximum number of files is ') ?? false) ||
        (detail?.startsWith('Too many fields. Maximum number of fields is ') ?? false)) {
      return 'too_many_parts';
    }
    return 'server_refused';
  }
}

String? _optionalText(Object? value) {
  final text = value is String ? value.trim() : null;
  return text == null || text.isEmpty ? null : text.substring(0, text.length > 200 ? 200 : text.length);
}

/// Decode once. A malformed body is an explicit decode failure; the upload
/// caller still retains the HTTP refusal and its audio, with an unknown token.
ApiResult<SyncUploadRefusalBody> decodeSyncUploadRefusal(http.Response response) {
  try {
    // omi-perf-allow: history-json-on-ui -- a small error body, never a conversation list
    final decoded = jsonDecode(response.body);
    if (decoded is! Map<String, dynamic>) {
      return ApiFailure(ApiProblem(ApiProblemKind.decode, statusCode: response.statusCode));
    }
    final detail = decoded['detail'];
    final code = decoded['code'] ?? (detail is Map ? detail['code'] : null);
    String? reason;
    for (final key in ['detail', 'message', 'error']) {
      reason = _optionalText(decoded[key]);
      if (reason != null) break;
    }
    return ApiSuccess(SyncUploadRefusalBody(code: _optionalText(code), detail: reason));
  } on FormatException {
    return ApiFailure(ApiProblem(ApiProblemKind.decode, statusCode: response.statusCode));
  }
}

/// A 5xx that holds one recording, never the account: the server still waits
/// for that conversation's registered record before it can prove coverage.
const recordCapturePending = 'record_capture_pending';

bool isRecordingScopedSyncWaitReasonCode(String? reasonCode) => reasonCode == recordCapturePending;

// Keep a bounded machine token in debug exports, never a message, URL or free text.
// Do not normalize a near-match into the recording-scoped control token.
final _serverCode = RegExp(r'^[a-z][a-z0-9_]{0,63}$');

/// The top-level server code. Only [isRecordingScopedSyncWaitReasonCode] grants
/// a recording-scoped wait. Every other code is diagnostic only.
String? syncUploadServerWaitReasonCode(http.Response response) {
  try {
    final decoded = jsonDecode(response.body);
    if (decoded is Map<String, dynamic>) {
      final code = decoded['code'];
      if (code is String && _serverCode.hasMatch(code)) return code;
    }
  } catch (_) {}
  return null;
}

/// The server's per-recording pacing for a recording-scoped 5xx wait, else null.
int? syncUploadServerWaitSeconds(http.Response response) {
  try {
    final decoded = jsonDecode(response.body);
    if (decoded is Map<String, dynamic> && isRecordingScopedSyncWaitReasonCode(decoded['code'] as String?)) {
      final seconds = decoded['retry_after_seconds'];
      if (seconds is int && seconds > 0) return seconds;
    }
  } catch (_) {}
  return null;
}

/// Parse a Retry-After header expressed in delta-seconds. Returns null for an
/// absent or non-integer (HTTP-date) value; the caller falls back to a default.
int? syncRetryAfterSeconds(http.Response response) {
  final raw = response.headers['retry-after'];
  if (raw == null) return null;
  return int.tryParse(raw.trim());
}

/// The server's body code on a refusal, as a bounded machine token, else null.
String? syncUploadRefusalServerCode(http.Response response) => switch (decodeSyncUploadRefusal(response)) {
      ApiSuccess(:final data) => data.serverCode,
      ApiFailure() => null,
    };

class SyncUploadHttpException implements Exception {
  final int statusCode;
  final String message;

  /// A closed rejection token for 4xx, or a bounded server diagnostic for 5xx.
  /// Only record_capture_pending changes the scope of the cooldown.
  final String? reasonCode;

  /// The server's `Retry-After` (delta-seconds), when provided. The sync
  /// dispatch and ledger-fence 5xx refusals carry one so the client pauses
  /// instead of failing every remaining batch on the same gate; null when the
  /// server gave no pacing guidance (e.g. platform-generated 503s). On an
  /// unrecognised 4xx it is the first wait of that file's backoff.
  final int? retryAfterSeconds;

  /// Body pacing for one recording's wait; never an account cooldown.
  final int? recordingWaitSeconds;

  /// The body code of a 4xx refusal as the server wrote it ([SyncUploadRefusalBody.serverCode]).
  /// Analytics only; [reasonCode] stays the closed token the ledger and the cooldown read.
  final String? serverCode;

  const SyncUploadHttpException(this.statusCode, this.message,
      {this.retryAfterSeconds, this.reasonCode, this.recordingWaitSeconds, this.serverCode});

  factory SyncUploadHttpException.server(http.Response response) => SyncUploadHttpException(
        response.statusCode,
        'Server is temporarily unavailable',
        retryAfterSeconds: syncRetryAfterSeconds(response),
        reasonCode: syncUploadServerWaitReasonCode(response),
        recordingWaitSeconds: syncUploadServerWaitSeconds(response),
      );

  /// An answer the upload path has no branch for. A 4xx among them is an
  /// [isUnrecognisedUploadRefusal]: the audio stays queued and its re-posts back off.
  factory SyncUploadHttpException.unhandled(http.Response response) => SyncUploadHttpException(
        response.statusCode,
        'Upload failed unexpectedly',
        retryAfterSeconds: syncRetryAfterSeconds(response),
        serverCode: syncUploadRefusalServerCode(response),
      );

  @override
  String toString() => 'SyncUploadHttpException(status=$statusCode): $message';
}

const _handledUploadRefusalStatusCodes = {400, 401, 403, 408, 413, 429};

/// A 4xx this build has no handling for (for example 409 `sync_batch_privacy_blocked`): the server
/// said no and repeating the same bytes a few seconds later gets the same answer. Not the definitive
/// 400/413, not authentication, not a request timeout and not a rate limit, which keep their own paths.
bool isUnrecognisedUploadRefusal(Object error) =>
    error is SyncUploadHttpException &&
    error.statusCode >= 400 &&
    error.statusCode < 500 &&
    !_handledUploadRefusalStatusCodes.contains(error.statusCode);
