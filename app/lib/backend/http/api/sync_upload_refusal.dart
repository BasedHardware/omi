import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api_result.dart';

/// Optional refusal metadata, separate from the authoritative HTTP failure.
class SyncUploadRefusalBody {
  const SyncUploadRefusalBody({this.code, this.detail});
  final String? code;
  final String? detail;

  bool get invalidCaptureTime =>
      code == 'invalid_capture_time' || detail == 'Invalid sync file format: invalid timestamp';

  /// The server's own body code when it is one of [syncUploadServerCodes], else null. Diagnostic
  /// only: it reaches analytics as `server_code` and never decides custody or retries.
  String? get serverCode => syncUploadServerCodes.contains(code) ? code : null;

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
/// a recording-scoped wait. A conflict can separately hold a single file.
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

/// Keep the submitted WAL on disk. Only an unresolved record may be probed again.
const _retainLocalCodes = {
  'record_capture_privacy_blocked',
  'sync_batch_privacy_blocked',
  'record_capture_conflict',
  'record_capture_byok_conflict',
};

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

/// Retry-After can carry delta seconds or an HTTP date.
int? syncRetryAfterSeconds(http.Response response) {
  final raw = response.headers['retry-after'];
  if (raw == null) return null;
  final seconds = int.tryParse(raw.trim());
  if (seconds != null) return seconds;
  try {
    final delay = HttpDate.parse(raw.trim()).difference(DateTime.now()).inMilliseconds;
    return delay <= 0 ? null : (delay / 1000).ceil();
  } on HttpException {
    return null;
  } on FormatException {
    return null;
  }
}

/// Every body code the upload routes answer with: `BODY_CODES` in
/// `backend/utils/sync/upload_response_attribution.py` (a test keeps this inside that list).
/// A code outside it is dropped, so no server-written text can reach analytics as `server_code`.
const syncUploadServerCodes = {
  'audio_decode_failed',
  'backfill_capacity',
  'backfill_lookback_exceeded',
  'capture_clock_identity_required',
  'capture_manifest_mismatch',
  'dispatch_hold',
  'end_checkpoint_owner_mismatch',
  'fair_use_restricted',
  'invalid_capture_time',
  'invalid_file',
  'malformed_multipart',
  'record_capture_byok_conflict',
  'record_capture_pending',
  'record_capture_privacy_blocked',
  'sync_batch_privacy_blocked',
  'sync_batch_unavailable',
  'sync_content_in_progress',
  'sync_content_retry_later',
  'sync_dispatch_unavailable',
  'sync_job_cancel_disabled',
  'sync_ledger_fence_cutover',
  'sync_repair_bundle_changed',
  'sync_v1_retired',
  'too_large',
  'too_many_parts',
};

/// The server's body code on a refusal when it is one of [syncUploadServerCodes], else null.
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

  /// The server's `Retry-After` (delta-seconds) on a 5xx, when provided. The
  /// sync dispatch and ledger-fence refusals carry one so the client pauses
  /// instead of failing every remaining batch on the same gate; null when the
  /// server gave no pacing guidance (e.g. platform-generated 503s).
  final int? retryAfterSeconds;

  /// Body pacing for one recording's wait; never an account cooldown.
  final int? recordingWaitSeconds;

  /// The coverage precheck can decline locally without an HTTP refusal.
  final bool localWait;

  /// A record can still gain processing jobs after the ordinary wait deadline.
  final bool allowDailyRetry;

  /// Only an explicit account opt-out can be reconsidered after enabling sync.
  final bool accountSyncDisabled;

  /// The body code of a 4xx refusal ([SyncUploadRefusalBody.serverCode]). Analytics only;
  /// [reasonCode] stays the closed token the ledger and the cooldown read.
  final String? serverCode;

  /// A 409 that refuses the file and leaves it on the phone ([_retainLocalCodes]).
  bool get keepsAudioOnPhone => statusCode == 409 && reasonCode == 'retain_local_audio';

  const SyncUploadHttpException(this.statusCode, this.message,
      {this.retryAfterSeconds,
      this.reasonCode,
      this.recordingWaitSeconds,
      this.serverCode,
      this.localWait = false,
      this.accountSyncDisabled = false,
      this.allowDailyRetry = false});

  factory SyncUploadHttpException.refused(http.Response response) {
    final conflict = response.statusCode == 409 ? syncUploadServerWaitReasonCode(response) : null;
    return SyncUploadHttpException(
      response.statusCode,
      'Upload failed unexpectedly',
      reasonCode: _retainLocalCodes.contains(conflict) ? 'retain_local_audio' : null,
      allowDailyRetry: conflict == 'record_capture_conflict',
      accountSyncDisabled: (conflict == 'record_capture_privacy_blocked' || conflict == 'sync_batch_privacy_blocked') &&
          response.headers['x-omi-sync-disabled'] == 'account',
      serverCode: syncUploadRefusalServerCode(response),
    );
  }

  factory SyncUploadHttpException.server(http.Response response) {
    final reason = syncUploadServerWaitReasonCode(response);
    return SyncUploadHttpException(
      response.statusCode,
      'Server is temporarily unavailable',
      retryAfterSeconds: syncRetryAfterSeconds(response),
      reasonCode: reason,
      allowDailyRetry: response.statusCode == 503 &&
          reason == recordCapturePending &&
          response.headers['x-omi-record-retry'] == 'missing-jobs-v1',
      recordingWaitSeconds: syncUploadServerWaitSeconds(response),
    );
  }

  @override
  String toString() => 'SyncUploadHttpException(status=$statusCode): $message';
}
