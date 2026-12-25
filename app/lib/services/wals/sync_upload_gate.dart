import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_privacy_check.dart';
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/experiments/parked_recording_recheck.dart';
import 'package:omi/services/telemetry/client_telemetry.dart';
import 'package:omi/services/telemetry/client_telemetry_flags.dart';
import 'package:omi/services/wals/checked_wal_file.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/recording_upload_counts.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limit_reconciliation.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/mutex.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:uuid/uuid.dart';

typedef SyncFilesUploader = Future<UploadFilesResult> Function(
  List<File> files, {
  UploadProgressCallback? onUploadProgress,
  String? conversationId,
  String? captureEvidence,
  String? recordingSessionId,
  double? audioStartSeconds,
  double? audioEndSeconds,
  bool claimLiveCapture,
  Geolocation? geolocation,
});
typedef SyncAbortableFilesUploader = Future<UploadFilesResult> Function(
  List<File> files, {
  UploadProgressCallback? onUploadProgress,
  String? conversationId,
  String? captureEvidence,
  String? recordingSessionId,
  double? audioStartSeconds,
  double? audioEndSeconds,
  bool claimLiveCapture,
  Geolocation? geolocation,
  required Future<void> abortTrigger,
  bool Function()? canResume,
});
typedef FairUseStatusLoader = Future<Map<String, dynamic>?> Function();
typedef UploadTelemetryEmitter = void Function(String eventName, Map<String, dynamic> properties);
typedef UploadAttemptIdFactory = String Function();
typedef UploadClock = DateTime Function();

/// A stored file and the recording a permission check would name.
typedef ParkedRecordingFile = ({String path, String conversationId, String recordingSessionId, bool askable});

/// Raised before dispatch when this recording has an active custody wait.
class SyncRecordingWaitException extends SyncUploadHttpException {
  const SyncRecordingWaitException() : super(503, 'Recording custody is pending', reasonCode: recordCapturePending);
}

/// `locked_uplink_park` held the coordinator pass that owns this upload. Nothing was sent; the WALs stay
/// pending for the next burst or the unpark. A rate-limit stop to its callers: no retry budget, no failure.
class SyncParkedUplinkHeldException extends SyncRateLimitedException {
  SyncParkedUplinkHeldException() : super(kind: SyncRateLimitKind.backendCapacity, reasonCode: 'parked_uplink');
}

/// Account-global admission gate for every `custody upload` upload.
///
/// Uploads are serialized so independent WAL, live-capture, and Transcribe
/// Later loops cannot race past a newly established cooldown. Persisted fair-
/// use state is reconciled through a single in-flight status request before an
/// upload is admitted.
class SyncUploadGate {
  SyncUploadGate({
    required SyncRateLimiter limiter,
    required SyncFilesUploader uploader,
    SyncAbortableFilesUploader? abortableUploader,
    required FairUseStatusLoader fairUseStatusLoader,
    UploadTelemetryEmitter? telemetryEmitter,
    UploadAttemptIdFactory? attemptIdFactory,
    UploadClock? clock,
    ClientTelemetry? clientTelemetry,
    RecordingWaitDeferrals? recordingWaits,
    Future<bool> Function(String, String, bool Function()) privacyCheck = checkSyncPrivacy,
    Future<SyncPrivacyAnswer> Function(String, String, bool Function()) parkCheck = askUnexplainedPark,
    bool Function()? dispatchHeld,
  })  : _limiter = limiter,
        _dispatchHeld = dispatchHeld,
        _privacyCheck = privacyCheck,
        _parkCheck = parkCheck,
        _uploader = uploader,
        _abortableUploader = abortableUploader,
        _fairUseStatusLoader = fairUseStatusLoader,
        _telemetryEmitter = telemetryEmitter,
        _attemptIdFactory = attemptIdFactory ?? _defaultAttemptId,
        _clock = clock ?? DateTime.now,
        _clientTelemetry = clientTelemetry,
        _recordingWaits = recordingWaits ?? RecordingWaitDeferrals(clock ?? DateTime.now) {
    _recordingWaits.onExpired503 = (files, {required parked}) => _emitTelemetry(
          RecordingUploadTelemetry.heldEvent,
          RecordingUploadTelemetry.heldPayload(fileCount: files, parked: parked, reason: 'temporary_503'),
        );
  }

  static final SyncUploadGate instance = SyncUploadGate(
    limiter: SyncRateLimiter.instance,
    uploader: uploadLocalFilesV2,
    abortableUploader: uploadLocalFilesV2,
    fairUseStatusLoader: getFairUseStatus,
    telemetryEmitter: _emitProductionTelemetry,
    recordingWaits: RecordingWaitDeferrals(DateTime.now, persist: true),
    dispatchHeld: () => RecordingTransferCoordinator.instance.holdActiveDispatch(),
  );

  static const int _statusRetryCooldownSeconds = 60;
  static const int _capableRefusalCooldownSeconds = 15 * 60;

  final SyncRateLimiter _limiter;
  final SyncFilesUploader _uploader;
  final SyncAbortableFilesUploader? _abortableUploader;
  final FairUseStatusLoader _fairUseStatusLoader;
  final UploadTelemetryEmitter? _telemetryEmitter;
  final UploadAttemptIdFactory _attemptIdFactory;
  final UploadClock _clock;
  final ClientTelemetry? _clientTelemetry;
  final RecordingWaitDeferrals _recordingWaits;
  final Future<bool> Function(String, String, bool Function()) _privacyCheck;
  final Future<SyncPrivacyAnswer> Function(String, String, bool Function()) _parkCheck;

  static void confirmAccountSync(String owner, bool enabled) {
    if (owner.isEmpty || owner != SharedPreferencesUtil().uid) return;
    if (instance._recordingWaits.confirmAccountSync(owner, enabled)) {
      unawaited(RecordingTransferCoordinator.instance.wake(WakeTrigger.phoneBacklogReady));
    }
  }

  /// What each file of an accepted upload sent, by name; null unless every one has proof. The upload already
  /// succeeded, so a worker failure costs the proof (the phone keeps its copy), never the receipt.
  static Future<Map<String, String>?> _sentDigests(List<File> files) async {
    try {
      final digests = await sentWalDigests(files);
      final sent = {
        for (final (i, file) in files.indexed)
          if (digests[i] != null) file.uri.pathSegments.last: digests[i].toString(),
      };
      return sent.length == files.length ? sent : null;
    } catch (error) {
      Logger.debug('Upload digest unavailable: $error');
      return null;
    }
  }

  /// Bind the exception to the sealed files and their original target. Only the
  /// conversation and session IDs are sent during a metadata check. Empty, never an
  /// error, when a file cannot be read or hashed.
  static Future<Map<String, String>> _fingerprints(
      List<File> files, String owner, String? conversation, String? session) async {
    if (owner.isEmpty ||
        conversation == null ||
        conversation.trim().isEmpty ||
        session == null ||
        session.trim().isEmpty) {
      return const {};
    }
    final result = <String, String>{};
    try {
      for (final file in files) {
        final key = RecordingWaitDeferrals.key(filePath: file.path);
        if (key == null || result.containsKey(key)) return const {};
        final digest = await walFileDigest(file);
        if (digest == null) return const {};
        result[key] =
            sha256.convert(utf8.encode(jsonEncode([owner, key, conversation, session, digest.toString()]))).toString();
      }
    } catch (error) {
      Logger.debug('Upload fingerprint unavailable: $error');
      return const {};
    }
    return result;
  }

  /// True when `locked_uplink_park` holds the pass this upload belongs to. Asked after the mutex, at the
  /// last edge before the request: a pass queued here when the phone parked sends nothing.
  final bool Function()? _dispatchHeld;
  final Mutex _uploadMutex = Mutex();
  Future<bool>? _reconciliation;

  /// The server failed a job for a file it had held for the monthly allowance. The hold may only
  /// have expired, and the answer does not say, so the file is tried again once a day.
  bool failedHold(String? filePath) => _recordingWaits.failedHold(RecordingWaitDeferrals.key(filePath: filePath));
  Future<void> deferFailedHold(String? filePath) =>
      _recordingWaits.deferFailedHold(RecordingWaitDeferrals.key(filePath: filePath));
  Future<void> settleFailedHold(String? filePath) =>
      _recordingWaits.settleFailedHold(RecordingWaitDeferrals.key(filePath: filePath));

  bool get hasActiveRecordingWaits => _recordingWaits.hasActiveWaits;

  bool blocksFileRecovery(String? filePath) =>
      _recordingWaits.blocksRecovery(RecordingWaitDeferrals.key(filePath: filePath));

  /// Counts for one fleet report over the files still waiting on this phone. Changes no upload decision.
  Future<Map<String, int>> takeUploadCounts(Iterable<String?> filePaths) => _recordingWaits.takeUploadCounts({
        for (final path in filePaths)
          if (RecordingWaitDeferrals.key(filePath: path) case final key?) key,
      });

  bool isDailyProbe(String? filePath) => _recordingWaits.isDailyProbe(RecordingWaitDeferrals.key(filePath: filePath));

  bool isRecordingWaiting({String? recordingGroup, String? filePath}) {
    if (!_recordingWaits.hasActiveWaits) return false;
    return _recordingWaits.isWaiting(RecordingWaitDeferrals.key(recordingGroup: recordingGroup, filePath: filePath));
  }

  /// Bumped when a recording wait ended early (see [RecordingWaitDeferrals.releases]).
  int get recordingWaitReleases => _recordingWaits.releases;

  /// When this wait can end by itself; null when it does not hold or only an event ends it.
  int? recordingWaitEndsAt({String? recordingGroup, String? filePath}) =>
      _recordingWaits.waitEndsAt(RecordingWaitDeferrals.key(recordingGroup: recordingGroup, filePath: filePath));

  /// Ask the server about recordings an earlier build parked without a reason. Sends two IDs per recording,
  /// never audio. An allowed recording joins the daily retry; the normal upload still runs every check.
  /// [candidates] is only read when a check may be sent now, and must be ordered by urgency.
  Future<void> recheckParkedRecordings(Iterable<ParkedRecordingFile> Function() candidates,
      {required bool Function() current}) async {
    final allowance = ParkedRecordingRecheck.enabled ? _recordingWaits.parkCheckAllowance : 0;
    if (allowance <= 0) return;
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    final session = prefs.accountSession;
    final revision = _recordingWaits.accountRevision;
    bool valid() =>
        current() &&
        session == prefs.accountSession &&
        owner == prefs.uid &&
        _recordingWaits.canResume(owner, revision) &&
        ParkedRecordingRecheck.enabled &&
        AccountCutoverRuntime.instance.allowsOfflineQueueUpload &&
        _dispatchHeld?.call() != true;
    if (!valid()) return;
    final byRecording = <(String, String), List<ParkedRecordingFile>>{};
    for (final file in candidates()) {
      (byRecording[(file.conversationId, file.recordingSessionId)] ??= []).add(file);
    }
    final recordings = <(String, String), Set<String>>{};
    for (final MapEntry(key: recording, value: files) in byRecording.entries) {
      if (recordings.length >= allowance) break;
      // The question says no reason is stored, so one file with a known refusal rules out the whole recording.
      if (files.any((file) => _recordingWaits.isExplainedPark(RecordingWaitDeferrals.key(filePath: file.path)))) {
        continue;
      }
      final keys = {
        for (final file in files)
          if (file.askable)
            if (RecordingWaitDeferrals.key(filePath: file.path) case final key?) key,
      };
      if (keys.any(_recordingWaits.isUnexplainedPark)) recordings[recording] = keys;
    }
    if (!await _recordingWaits.reserveParkChecks(recordings.length) || recordings.isEmpty) return;
    var failed = false;
    try {
      for (final MapEntry(key: (conversation, recording), value: keys) in recordings.entries) {
        if (!valid()) return;
        await _uploadMutex.acquire();
        try {
          if (!valid()) return;
          var answer = SyncPrivacyAnswer.none;
          try {
            answer = await _parkCheck(conversation, recording, valid);
          } catch (_) {
            // No answer: the file stays parked and is asked about later.
          }
          if (!valid()) return;
          if (answer == SyncPrivacyAnswer.none) {
            _recordingWaits.noteUnansweredParkCheck(keys);
            failed = true;
            return;
          }
          final allowed = answer == SyncPrivacyAnswer.allowed;
          final answered = _recordingWaits.answerParkCheck(keys, allowed: allowed);
          if (answered > 0) {
            _emitTelemetry(
              RecordingUploadTelemetry.heldEvent,
              RecordingUploadTelemetry.heldPayload(fileCount: answered, parked: !allowed, reason: 'recheck'),
            );
          }
        } finally {
          _uploadMutex.release();
        }
      }
    } finally {
      // Another account's ledger is loaded after a switch. Its own checks start from its own row.
      if (session == prefs.accountSession && owner == prefs.uid) {
        await _recordingWaits.finishParkChecks(failed: failed);
      }
    }
  }

  static String _defaultAttemptId() => const Uuid().v4();

  static void _emitProductionTelemetry(String eventName, Map<String, dynamic> properties) {
    if (ClientTelemetryFlags.posthogRetirementEnabled) {
      AnalyticsManager.mirrorDeviceSignal(eventName, properties);
      return;
    }
    final analytics = AnalyticsManager();
    switch (eventName) {
      case RecordingUploadTelemetry.startedEvent:
        analytics.recordingUploadStarted(
          attemptId: properties['upload_attempt_id'] as String,
          recordingId: properties['recording_id'] as String?,
          fileCount: properties['file_count'] as int,
          totalBytes: properties['total_bytes'] as int,
          claimsLiveCapture: properties['claims_live_capture'] as bool,
          heldForUser: properties['held_for_user'] as bool? ?? false,
        );
        return;
      case RecordingUploadTelemetry.completedEvent:
        analytics.recordingUploadCompleted(
          attemptId: properties['upload_attempt_id'] as String,
          recordingId: properties['recording_id'] as String?,
          fileCount: properties['file_count'] as int,
          totalBytes: properties['total_bytes'] as int,
          claimsLiveCapture: properties['claims_live_capture'] as bool,
          heldForUser: properties['held_for_user'] as bool? ?? false,
          durationSeconds: properties['duration_seconds'] as double,
          result: properties['result'] as String,
        );
        return;
      case RecordingUploadTelemetry.heldEvent:
        analytics.track(eventName, properties: properties);
        return;
      case RecordingUploadTelemetry.failedEvent:
        // [RecordingUploadTelemetry.failedPayload] is the closed schema, optional `server_code` included.
        analytics.track(eventName, properties: properties);
        return;
    }
  }

  /// Reconciles a previously confirmed fair-use restriction with the server.
  /// Returns whether uploads are currently allowed after all cooldowns.
  Future<bool> prepareToUpload() async {
    if (_limiter.hasPersistedFairUseState) {
      await reconcileFairUseStatus();
    }
    return !_limiter.isLimited;
  }

  /// Single-flight authoritative fair-use reconciliation.
  Future<bool> reconcileFairUseStatus() {
    if (!_limiter.hasPersistedFairUseState) {
      return Future.value(!_limiter.isLimited);
    }
    final active = _reconciliation;
    if (active != null) return active;

    final future = _reconcileFairUseStatus();
    _reconciliation = future;
    return future.whenComplete(() {
      if (identical(_reconciliation, future)) _reconciliation = null;
    });
  }

  Future<bool> _reconcileFairUseStatus() async {
    Map<String, dynamic>? status;
    try {
      status = await _fairUseStatusLoader();
    } catch (_) {
      status = null;
    }

    if (shouldClearSyncRateLimitForFairUseStatus(status)) {
      _limiter.clearRateLimit();
    } else if (!_limiter.isFairUseLimited) {
      // A hard restriction or failed status fetch remains authoritative. Retry
      // reconciliation soon without hitting upload after the local deadline.
      _limiter.markLimited(retryAfterSeconds: _statusRetryCooldownSeconds, reason: RateLimitReason.fairUse);
    }
    return !_limiter.isLimited;
  }

  Future<UploadFilesResult> upload(
    List<File> files, {
    UploadProgressCallback? onUploadProgress,
    String? conversationId,
    String? captureEvidence,
    String? recordingSessionId,
    String? recordingGroup,
    double? audioStartSeconds,
    double? audioEndSeconds,
    bool claimLiveCapture = false,
    Geolocation? geolocation,
    String telemetrySource = 'unknown',
    bool heldForUser = false,
    Future<void>? abortTrigger,
    void Function()? onDispatch,
    bool Function()? sessionCurrent,
  }) async {
    // Pin identity before joining the queue. Looking it up after the mutex
    // would let a replacement login adopt the previous account's files.
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    final session = prefs.accountSession;
    bool sameSession() => session == prefs.accountSession && owner == prefs.uid && (sessionCurrent?.call() ?? true);
    await _uploadMutex.acquire();
    try {
      if (!sameSession()) throw const SyncRecordingWaitException();
      if (_dispatchHeld?.call() == true) throw SyncParkedUplinkHeldException();
      if (!AccountCutoverRuntime.instance.allowsOfflineQueueUpload) {
        throw const SyncOfflineQueueQuarantinedException();
      }
      // Honor an active Retry-After without immediately probing fair-use
      // status. Lifecycle/manual entry points may reconcile active state, but
      // queued parallel uploads must stop at the established cooldown.
      var allowed = !_limiter.isLimited;
      if (allowed && _limiter.hasPersistedFairUseState) {
        allowed = await reconcileFairUseStatus();
      }
      if (!allowed) {
        final reason = _limiter.reason;
        throw SyncRateLimitedException(
          kind: switch (reason) {
            RateLimitReason.backendBusy || RateLimitReason.dispatchHold => SyncRateLimitKind.backendCapacity,
            RateLimitReason.edgeThrottle => SyncRateLimitKind.edgeThrottle,
            RateLimitReason.planRefused => SyncRateLimitKind.planRefused,
            _ => SyncRateLimitKind.fairUse,
          },
          retryAfterSeconds: _limiter.activeRetryAfterSeconds,
          reasonCode: reason == RateLimitReason.dispatchHold ? 'dispatch_hold' : null,
        );
      }

      if (!sameSession()) throw const SyncRecordingWaitException();
      final recordingKey = RecordingWaitDeferrals.key(recordingGroup: recordingGroup);
      final fileKeys = {
        for (final file in files)
          if (RecordingWaitDeferrals.key(filePath: file.path) case final key?) key,
      };
      final coverageRecovery = files.length == 1 && syncWalCoverageRecoveryDue(files.single.path);
      final attemptWaitKeys = {...fileKeys, if (!coverageRecovery && recordingKey != null) recordingKey};
      if (attemptWaitKeys.any(coverageRecovery ? _recordingWaits.blocksRecovery : _recordingWaits.isWaiting)) {
        throw const SyncRecordingWaitException();
      }

      final resuming = fileKeys.any(_recordingWaits.isParked);
      final revision = _recordingWaits.accountRevision;
      bool current() => sameSession() && (!resuming || _recordingWaits.canResume(owner, revision));
      var outgoing = files;
      Map<String, String>? checked;
      if (resuming) {
        final fingerprints = await _fingerprints(files, owner, conversationId, recordingSessionId);
        if (fingerprints.isEmpty || !current()) throw const SyncRecordingWaitException();
        final parked = Map.of(fingerprints)..removeWhere((key, _) => !_recordingWaits.isParked(key));
        if (!await _recordingWaits.reserveAccountCheck(parked) ||
            !current() ||
            !await _privacyCheck(conversationId!, recordingSessionId!, current) ||
            !current()) {
          throw const SyncRecordingWaitException();
        }
        final snapshot = await CheckedWalFile.capture(files);
        if (snapshot == null) throw const SyncRecordingWaitException();
        final after = await _fingerprints(snapshot, owner, conversationId, recordingSessionId);
        if (!current() || fingerprints.entries.any((entry) => after[entry.key] != entry.value)) {
          throw const SyncRecordingWaitException();
        }
        outgoing = snapshot;
        checked = fingerprints;
      } else if (owner.isNotEmpty && conversationId != null && recordingSessionId != null) {
        outgoing = files.map<File>(SentWalFile.new).toList(growable: false);
      }
      final attemptId = _attemptIdFactory();
      final startedAt = _clock();
      // Read before this answer is stored, or a file refused for the first time would look refused before.
      final firstRefusedAt = _recordingWaits.firstRefusedAt(fileKeys);
      UploadRefusalFacts? refusal(Object error) {
        final status = RecordingUploadTelemetry.refusalStatus(error);
        if (status == null) return null;
        return UploadRefusalFacts(
          status: status,
          firstRefusalAge: RecordingUploadTelemetry.refusalAge(firstRefusedAt, _clock()),
          // Another account's ledger may be loaded by now, and an opted-out phone keeps no count.
          newFiles:
              sameSession() && AnalyticsManager.trackingEnabled ? _recordingWaits.countRefusal(fileKeys, status) : null,
        );
      }

      final totalBytes = await RecordingUploadTelemetry.totalBytes(files);
      // A park can begin during the awaits above (fair-use check, sizing): nothing is sent yet.
      if (_dispatchHeld?.call() == true) throw SyncParkedUplinkHeldException();
      if (!current()) throw const SyncRecordingWaitException();
      _emitTelemetry(
        RecordingUploadTelemetry.startedEvent,
        RecordingUploadTelemetry.startedPayload(
          attemptId: attemptId,
          recordingId: conversationId,
          fileCount: files.length,
          totalBytes: totalBytes,
          claimsLiveCapture: claimLiveCapture,
          heldForUser: heldForUser,
        ),
      );
      _mirrorUpload(
        attemptId: attemptId,
        phase: 'started',
        source: telemetrySource,
        occurredAt: startedAt,
      );

      try {
        onDispatch?.call();
        if (!current()) throw const SyncRecordingWaitException();
        final abortableUploader = _abortableUploader;
        final result = abortableUploader == null
            ? await _uploader(
                outgoing,
                onUploadProgress: onUploadProgress,
                conversationId: conversationId,
                captureEvidence: captureEvidence,
                recordingSessionId: recordingSessionId,
                audioStartSeconds: audioStartSeconds,
                audioEndSeconds: audioEndSeconds,
                claimLiveCapture: claimLiveCapture,
                geolocation: geolocation,
              )
            : await abortableUploader(
                outgoing,
                onUploadProgress: onUploadProgress,
                conversationId: conversationId,
                captureEvidence: captureEvidence,
                recordingSessionId: recordingSessionId,
                audioStartSeconds: audioStartSeconds,
                audioEndSeconds: audioEndSeconds,
                claimLiveCapture: claimLiveCapture,
                geolocation: geolocation,
                abortTrigger: abortTrigger ?? Completer<void>().future,
                canResume: current,
              );
        // Never retire a replacement file on the strength of the original's receipt.
        if (checked != null) {
          final saved = await _fingerprints(files, owner, conversationId, recordingSessionId);
          if (!current() || checked.entries.any((entry) => saved[entry.key] != entry.value)) {
            throw const SyncRecordingWaitException();
          }
        }
        SyncJobPoller.instance.validateOwner(result);
        if (sameSession() && !(resuming && result.keptOnDevice)) await _recordingWaits.clear(attemptWaitKeys);
        if (sameSession() && result.completed != null) {
          for (final key in fileKeys) {
            await _recordingWaits.settleFailedHold(key);
          }
        }
        if (ReliabilityExperiments.enabled('keep_cooldown_after_upload')) {
          // A status GET can establish a new account cooldown during this POST.
          if (!_limiter.isLimited) _limiter.clear();
        } else if (_limiter.reason != RateLimitReason.edgeThrottle) {
          _limiter.clear();
        }
        final queued = result.isQueued;
        _emitTelemetry(
          RecordingUploadTelemetry.completedEvent,
          RecordingUploadTelemetry.completedPayload(
            attemptId: attemptId,
            recordingId: conversationId,
            fileCount: files.length,
            totalBytes: totalBytes,
            claimsLiveCapture: claimLiveCapture,
            heldForUser: heldForUser,
            durationSeconds: _durationSeconds(startedAt),
            result: queued ? 'accepted' : 'completed',
          ),
        );
        _mirrorUpload(
          attemptId: attemptId,
          phase: queued ? 'accepted' : 'completed',
          source: telemetrySource,
          occurredAt: _clock(),
          latencyMs: _latencyMs(startedAt),
          httpStatus: queued ? 202 : 200,
          jobId: result.jobId,
        );
        // Bind the receipt to the actual dispatched stream. A reopened path may now hold different bytes.
        if (result.jobId?.startsWith('bp_wh_') == true) {
          final sent = await _sentDigests(outgoing);
          if (sent != null) {
            return UploadFilesResult.queued(result.jobId!, pollAfterMs: result.pollAfterMs, sentDigests: sent);
          }
        }
        return result;
      } on SyncRateLimitedException catch (error) {
        if (error.statusCode == 503 && owner == SharedPreferencesUtil().uid) {
          await _recordingWaits.defer(fileKeys, error.retryAfterSeconds);
        }
        if (error.reasonCode == 'dispatch_hold') {
          _limiter.markDispatchHoldLimited(retryAfterSeconds: error.retryAfterSeconds);
        } else if (error.kind == SyncRateLimitKind.planRefused && PhoneFirst.capable) {
          // Sent before this phone was known to transcribe by itself. The next try offers to keep
          // the recording here, so it must not wait out the plan's day.
          _limiter.markLimited(
            retryAfterSeconds: _capableRefusalCooldownSeconds,
            reason: RateLimitReason.edgeThrottle,
          );
        } else {
          _limiter.markLimited(
            retryAfterSeconds: error.retryAfterSeconds,
            reason: error.kind.cooldownReason,
          );
        }
        // Paced admission is the server asking this account to wait. The WAL
        // stays pending and retries on Retry-After; it is not a user-visible
        // upload failure. Fair-use and unscoped 429s still are.
        if (!isPacedSyncAdmissionReasonCode(error.reasonCode) && error.reasonCode != 'sync_content_in_progress') {
          _recordUploadFailure(
            error,
            attemptId: attemptId,
            recordingId: conversationId,
            fileCount: files.length,
            totalBytes: totalBytes,
            claimsLiveCapture: claimLiveCapture,
            heldForUser: heldForUser,
            startedAt: startedAt,
            telemetrySource: telemetrySource,
            refusal: refusal(error),
          );
        } else {
          _mirrorUpload(
            attemptId: attemptId,
            phase: 'deferred',
            source: telemetrySource,
            occurredAt: _clock(),
            latencyMs: _latencyMs(startedAt),
            httpStatus: error.statusCode ?? 429,
          );
        }
        rethrow;
      } catch (error) {
        if (error is SyncUploadHttpException &&
            error.statusCode >= 500 &&
            (error.retryAfterSeconds ?? 0) > 0 &&
            !isRecordingScopedSyncWaitReasonCode(error.reasonCode)) {
          // An unscoped 5xx with an explicit Retry-After (sync dispatch
          // unavailable while an account gate holds, ledger-fence cutover) is
          // the server asking this account to pause — the same instruction a
          // scoped 503/429 encodes. Without this, a drain keeps failing every
          // remaining batch against the same gate for as long as it holds.
          // backendBusy is in-memory, so an app restart re-probes immediately.
          // A recording-scoped custody wait is excluded: it holds only that
          // recording, so pausing the account would stall every other WAL
          // behind one stuck conversation (2026-11-07 503 storm).
          _limiter.markLimited(
            retryAfterSeconds: error.retryAfterSeconds,
            reason: RateLimitReason.backendBusy,
          );
        }
        if (error is SyncUploadHttpException && !isRecordingScopedSyncWaitReasonCode(error.reasonCode)) {
          if (error.statusCode == 503 && sameSession()) {
            await _recordingWaits.defer(fileKeys, error.retryAfterSeconds);
          } else if (error.statusCode == 409 && error.reasonCode == 'retain_local_audio') {
            if (error.allowDailyRetry) {
              if (sameSession()) await _recordingWaits.defer(fileKeys, null, park: true, allowDailyRetry: true);
            } else {
              if (error.accountSyncDisabled && sameSession() && revision == _recordingWaits.accountRevision) {
                _recordingWaits.confirmAccountSync(owner, false);
              }
              // Store the park before hashing. A hash that fails costs the later retry, never the park.
              final parked = await _recordingWaits.parkRefusal(owner, fileKeys,
                  fingerprints: error.accountSyncDisabled ? checked ?? const {} : null,
                  stop: error.accountSyncDisabled
                      ? UploadStop.syncOff
                      : RecordingUploadTelemetry.uploadStop(error.serverCode));
              if (error.accountSyncDisabled && checked == null && parked.isNotEmpty) {
                final proofs = await _fingerprints(outgoing, owner, conversationId, recordingSessionId);
                await _recordingWaits.attachProof(owner, parked, proofs);
              }
            }
          }
        }
        if (error is SyncUploadHttpException && isRecordingScopedSyncWaitReasonCode(error.reasonCode)) {
          if (!error.localWait && owner == SharedPreferencesUtil().uid) {
            // Install pacing under the same mutex that admits subsequent uploads.
            await _recordingWaits.defer(
              attemptWaitKeys,
              error.retryAfterSeconds,
              recordingWaitSeconds: error.recordingWaitSeconds,
              allowDailyRetry: error.allowDailyRetry,
            );
          }
          // The WAL stays pending until its record is complete.
          _mirrorUpload(
            attemptId: attemptId,
            phase: 'deferred',
            source: telemetrySource,
            occurredAt: _clock(),
            latencyMs: _latencyMs(startedAt),
            httpStatus: error.statusCode,
          );
        } else {
          _recordUploadFailure(
            error,
            attemptId: attemptId,
            recordingId: conversationId,
            fileCount: files.length,
            totalBytes: totalBytes,
            claimsLiveCapture: claimLiveCapture,
            heldForUser: heldForUser,
            startedAt: startedAt,
            telemetrySource: telemetrySource,
            refusal: refusal(error),
          );
        }
        rethrow;
      }
    } finally {
      _uploadMutex.release();
    }
  }

  double _durationSeconds(DateTime startedAt) {
    final milliseconds = _latencyMs(startedAt) ?? 0;
    return milliseconds / 1000.0;
  }

  int? _latencyMs(DateTime startedAt) {
    // sol blocker: wall-clock deltas fabricate latency across NTP steps. The
    // gate records latency only when it is within the credible window
    // (ClientTelemetrySchema.maxLatencyMs); otherwise omit it.
    final milliseconds = _clock().difference(startedAt).inMilliseconds;
    if (milliseconds < 0 || milliseconds > 86400000) return null;
    return milliseconds;
  }

  void _recordUploadFailure(
    Object error, {
    required String attemptId,
    required String? recordingId,
    required int fileCount,
    required int totalBytes,
    required bool claimsLiveCapture,
    bool heldForUser = false,
    required DateTime startedAt,
    required String telemetrySource,
    required UploadRefusalFacts? refusal,
  }) {
    if (error is SyncUploadHttpException && error.reasonCode == 'retain_local_audio' && !error.allowDailyRetry) {
      _emitTelemetry(
        RecordingUploadTelemetry.heldEvent,
        RecordingUploadTelemetry.heldPayload(
          fileCount: fileCount,
          parked: true,
          reason: RecordingUploadTelemetry.parkReason(error.serverCode),
        ),
      );
    }
    _emitTelemetry(
      RecordingUploadTelemetry.failedEvent,
      RecordingUploadTelemetry.failedPayload(
        attemptId: attemptId,
        recordingId: recordingId,
        fileCount: fileCount,
        totalBytes: totalBytes,
        claimsLiveCapture: claimsLiveCapture,
        heldForUser: heldForUser,
        durationSeconds: _durationSeconds(startedAt),
        failureClass: RecordingUploadTelemetry.failureClass(error),
        serverCode: error is SyncUploadHttpException ? error.serverCode : null,
        refusal: refusal,
      ),
    );
    _mirrorUpload(
      attemptId: attemptId,
      phase: 'failed',
      source: telemetrySource,
      occurredAt: _clock(),
      latencyMs: _latencyMs(startedAt),
      httpStatus: error is SyncUploadHttpException
          ? error.statusCode
          : error is SyncRateLimitedException
              ? error.statusCode
              : null,
      failureClass: RecordingUploadTelemetry.failureClass(error),
    );
  }

  void _mirrorUpload({
    required String attemptId,
    required String phase,
    required String source,
    required DateTime occurredAt,
    int? latencyMs,
    int? httpStatus,
    String? failureClass,
    String? jobId,
  }) {
    try {
      (_clientTelemetry ?? ClientTelemetry.instance).observeUpload(
        UploadMirror(
          attemptId: attemptId,
          phase: phase,
          source: source,
          occurredAt: occurredAt,
          latencyMs: latencyMs,
          httpStatus: httpStatus,
          failureClass: failureClass,
          jobId: jobId,
        ),
      );
    } catch (_) {
      // Replacement telemetry must never change upload admission or retry.
    }
  }

  void _emitTelemetry(String eventName, Map<String, dynamic> properties) {
    try {
      _telemetryEmitter?.call(eventName, properties);
    } catch (_) {
      // Analytics must never change upload success, failure, or retry behavior.
    }
  }
}

/// What the server's refusal adds to the failure event. [newFiles]: files of this request that this phone
/// and account had not counted under this status before; null when that is not known.
class UploadRefusalFacts {
  const UploadRefusalFacts({required this.status, required this.firstRefusalAge, required this.newFiles});
  final int status;
  final String firstRefusalAge;
  final int? newFiles;
}

class RecordingUploadTelemetry {
  static const String startedEvent = 'Recording Upload Started';
  static const String completedEvent = 'Recording Upload Completed';
  static const String failedEvent = 'Recording Upload Failed';

  /// Files that just left the ordinary backoff: parked, or moved to the daily retry.
  static const String heldEvent = 'Recording Upload Held';

  static Map<String, dynamic> heldPayload({required int fileCount, required bool parked, required String reason}) => {
        'file_count': fileCount,
        'hold': parked ? 'parked' : 'daily_retry',
        'reason': reason,
      };

  static String parkReason(String? serverCode) => switch (serverCode) {
        'record_capture_privacy_blocked' || 'sync_batch_privacy_blocked' => 'privacy',
        'record_capture_byok_conflict' => 'own_key',
        _ => 'other',
      };

  static UploadStop? uploadStop(String? serverCode) => switch (parkReason(serverCode)) {
        'privacy' => UploadStop.privacyOrDeleted,
        'own_key' => UploadStop.ownKey,
        _ => null,
      };

  /// The HTTP status of the server's refusal. Null when the server gave no answer to this upload, and for 401:
  /// that is about the sign-in, and the app raises it by itself when the account changes during an upload.
  static int? refusalStatus(Object error) {
    final status = switch (error) {
      SyncUploadHttpException(:final statusCode) => statusCode,
      SyncRateLimitedException(:final statusCode) => statusCode,
      SyncInvalidCaptureTimeException() => 400,
      SyncRecoveryWindowExceededException() => 422,
      _ => null,
    };
    return status == 401 ? null : status;
  }

  /// How long ago the server first refused the oldest file of the request. `first`: never before.
  static String refusalAge(int? firstRefusedAtMs, DateTime now) {
    if (firstRefusedAtMs == null) return 'first';
    final hours = (now.millisecondsSinceEpoch - firstRefusedAtMs) / Duration.millisecondsPerHour;
    return switch (hours) {
      < 1 => 'under_1h',
      < 24 => 'under_1d',
      < 72 => 'under_3d',
      < 168 => 'under_7d',
      _ => 'over_7d',
    };
  }

  static Future<int> totalBytes(List<File> files) async {
    var bytes = 0;
    for (final file in files) {
      try {
        bytes += await file.length();
      } catch (_) {
        // A missing/unreadable file will be classified by the authoritative
        // uploader. Telemetry remains best-effort and content-free.
      }
    }
    return bytes;
  }

  static Map<String, dynamic> startedPayload({
    required String attemptId,
    required String? recordingId,
    required int fileCount,
    required int totalBytes,
    required bool claimsLiveCapture,
    bool heldForUser = false,
  }) =>
      _basePayload(
        attemptId: attemptId,
        recordingId: recordingId,
        fileCount: fileCount,
        totalBytes: totalBytes,
        claimsLiveCapture: claimsLiveCapture,
        heldForUser: heldForUser,
      );

  static Map<String, dynamic> completedPayload({
    required String attemptId,
    required String? recordingId,
    required int fileCount,
    required int totalBytes,
    required bool claimsLiveCapture,
    bool heldForUser = false,
    required double durationSeconds,
    required String result,
  }) =>
      {
        ..._basePayload(
          attemptId: attemptId,
          recordingId: recordingId,
          fileCount: fileCount,
          totalBytes: totalBytes,
          claimsLiveCapture: claimsLiveCapture,
          heldForUser: heldForUser,
        ),
        'duration_seconds': durationSeconds < 0 ? 0.0 : durationSeconds,
        'result': result == 'completed' ? 'completed' : 'accepted',
      };

  static Map<String, dynamic> failedPayload({
    required String attemptId,
    required String? recordingId,
    required int fileCount,
    required int totalBytes,
    required bool claimsLiveCapture,
    bool heldForUser = false,
    required double durationSeconds,
    required String failureClass,
    String? serverCode,
    UploadRefusalFacts? refusal,
  }) =>
      {
        ..._basePayload(
          attemptId: attemptId,
          recordingId: recordingId,
          fileCount: fileCount,
          totalBytes: totalBytes,
          claimsLiveCapture: claimsLiveCapture,
          heldForUser: heldForUser,
        ),
        'duration_seconds': durationSeconds < 0 ? 0.0 : durationSeconds,
        'failure_class': _failureClasses.contains(failureClass) ? failureClass : 'unknown',
        // The server's body code on a 4xx refusal, and only a code from the closed list.
        if (syncUploadServerCodes.contains(serverCode)) 'server_code': serverCode,
        if (refusal != null) ...{
          'http_status': refusal.status,
          'first_refusal_age': refusal.firstRefusalAge,
          if (refusal.newFiles != null) 'new_file_count': refusal.newFiles,
        },
      };

  static const Set<String> _failureClasses = {
    'rate_limited',
    'timeout',
    'network',
    'authentication',
    'server',
    'refused',
    'unknown',
  };

  static String failureClass(Object error) {
    // Expected backfill backoff never reaches here: the gate does not mint
    // Recording Upload Failed for [isPacedSyncAdmissionReasonCode]. An unscoped
    // rate limit is still `rate_limited`.
    if (error is SyncRateLimitedException) return 'rate_limited';
    if (error is TimeoutException) return 'timeout';
    if (isTransientNetworkError(error)) return 'network';
    if (error is SyncUploadHttpException) {
      if (error.statusCode == 401 || error.statusCode == 403) return 'authentication';
      if (error.statusCode == 429) return 'rate_limited';
      if (error.statusCode >= 500) return 'server';
      // The server answered and said no (400 `audio_decode_failed`, 409 `sync_batch_privacy_blocked`).
      if (error.statusCode >= 400 && error.statusCode != 408) return 'refused';
    }
    final normalized = error.toString().toLowerCase();
    if (normalized.contains('401') || normalized.contains('403') || normalized.contains('unauthorized')) {
      return 'authentication';
    }
    if (normalized.contains('500') ||
        normalized.contains('502') ||
        normalized.contains('503') ||
        normalized.contains('504')) {
      return 'server';
    }
    return 'unknown';
  }

  static Map<String, dynamic> _basePayload({
    required String attemptId,
    required String? recordingId,
    required int fileCount,
    required int totalBytes,
    required bool claimsLiveCapture,
    bool heldForUser = false,
  }) =>
      {
        'upload_attempt_id': attemptId,
        if (recordingId != null && recordingId.isNotEmpty) 'recording_id': recordingId,
        'file_count': fileCount < 0 ? 0 : fileCount,
        'total_bytes': totalBytes < 0 ? 0 : totalBytes,
        'claims_live_capture': claimsLiveCapture,
        // A Transcribe Later recording the person sent, apart from automatic sync.
        'held_for_user': heldForUser,
        'upload_source': 'offline_audio_queue',
      };
}

/// Raised when the server cutover control quarantines legacy offline uploads.
class SyncOfflineQueueQuarantinedException implements Exception {
  const SyncOfflineQueueQuarantinedException();

  @override
  String toString() => 'SyncOfflineQueueQuarantinedException';
}
