import 'dart:io';

import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_evidence_runs.dart';
import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart' show walTimerStartPlausible;

/// Collected during the existing startup/resume pass, before the drain can reset retries.
/// A receipt stores a job ID, not its verdict. Only unsupportedAudio proves a permanent
/// whole-job input failure. Exhaustion can also follow HTTP or transport errors.
class LocalWalFailures {
  static const maxFiles = 512;
  final _files = <String, ({bool unsupported, int start, double seconds})>{};

  void consider(Wal wal) {
    if (_files.length >= maxFiles) return;
    try {
      if (wal.storage != WalStorage.disk || wal.playbackCopy || wal.audioReclaimed) return;
      final unsupported = wal.status == WalStatus.unsupportedAudio;
      if (!unsupported && wal.syncDisplayState != WalSyncDisplayState.failed) return;
      final path = wal.filePath;
      if (path == null || path.isEmpty || path.startsWith('$walPlaybackCopyDirectory/')) return;
      _files.putIfAbsent(
          wal.fileBasename, () => (unsupported: unsupported, start: wal.timerStart, seconds: walAudioSeconds(wal)));
    } catch (_) {
      // A malformed observation cannot interrupt the ledger's startup pass.
    }
  }

  Future<WalLocalFailuresDaily?> _count(DateTime now, bool Function() current) async {
    final directory = await getApplicationDocumentsDirectory();
    final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
    var unsupported = 0, exhausted = 0;
    var seconds = 0.0;
    int? oldest;
    final ages = List.filled(5, 0);
    for (final entry in _files.entries) {
      if (!current()) return null;
      // Asynchronous stat only, one outstanding at a time. Never open the audio.
      final stat = await FileStat.stat('${directory.path}/${entry.key}');
      if (stat.type != FileSystemEntityType.file || stat.size <= 0) continue;
      final file = entry.value;
      if (file.unsupported) {
        unsupported++;
      } else {
        exhausted++;
      }
      seconds += file.seconds;
      if (!walTimerStartPlausible(file.start) || file.start > nowSeconds) continue;
      // Match the server boundary: even one second past 60 days is over the limit.
      final days = ((nowSeconds - file.start) / Duration.secondsPerDay).ceil();
      if (oldest == null || days > oldest) oldest = days;
      final bucket = switch (days) { <= 7 => 0, <= 30 => 1, <= 45 => 2, <= 60 => 3, _ => 4 };
      ages[bucket]++;
    }
    if (unsupported + exhausted == 0) return null;
    return WalLocalFailuresDaily(
      unsupportedAudioCount: unsupported,
      retryExhaustedCount: exhausted,
      audioMinutes: (seconds / 60).round(),
      oldestAgeDays: oldest,
      age0To7Count: ages[0],
      age8To30Count: ages[1],
      age31To45Count: ages[2],
      age46To60Count: ages[3],
      ageOver60Count: ages[4],
    );
  }
}

/// Count-only observations. No identifiers, paths, content, or client sampling.
/// The PostHog ingestion keep-list is a separate operator-owned requirement.
class WalBacklogTelemetry {
  WalBacklogTelemetry({void Function(RegisteredEvent)? emit}) : _emit = emit ?? const TypedEvents().emit;

  final void Function(RegisteredEvent) _emit;
  final Map<PendantFramesDroppedReason, int> _drops = {};
  int _totalDrops = 0;

  void pendantFrameDropped({required String? retentionReason, required bool storageWriteBlocked}) {
    final reason = switch (retentionReason) {
      'disk_reserve' => PendantFramesDroppedReason.diskReserve,
      'disk_space_unknown' => PendantFramesDroppedReason.diskSpaceUnknown,
      'count_cap' when !storageWriteBlocked => PendantFramesDroppedReason.countCap,
      _ => PendantFramesDroppedReason.storageWriteFailed,
    };
    _drops.update(reason, (n) => n + 1, ifAbsent: () => 1);
    _totalDrops++;
    DebugLogManager.logWarning('LocalWalSync: pendant frame dropped, storage admission blocked', {
      'dropped_count': _totalDrops,
    });
  }

  /// Called synchronously at the start of a flush: arrivals during its I/O
  /// belong to the next window. Empty windows emit nothing.
  void flushPendantDrops() {
    final window = Map.of(_drops);
    _drops.clear();
    for (final entry in window.entries) {
      _safeEmit(PendantFramesDropped(count: entry.value, reason: entry.key));
    }
  }

  void receiptRecovery(WalReceiptRecoveryOutcome outcome, {int bytes = 0}) =>
      _safeEmit(WalReceiptRecovery(outcome: outcome, bytesAvoided: bytes));

  void uploadRefused({required String reason, required int statusCode}) {
    _safeEmit(WalUploadRefused(
      reason: WalUploadRefusedReason.values
          .firstWhere((r) => r.wireName == reason, orElse: () => WalUploadRefusedReason.serverRefused),
      statusCode: statusCode,
    ));
  }

  // Ordinary preference, deliberately absent from kPreferencesKeptOnSignOut.
  static const _lastDayKey = 'wal_local_failures_utc_day';
  static const _lastRecoveryDayKey = 'wal_refusal_recovery_utc_day';
  int _accountEpoch = 0;
  bool _checking = false;

  Future<void> localFailures(LocalWalFailures sample, DateTime now) async {
    if (_checking || sample._files.isEmpty) return;
    _checking = true;
    try {
      final prefs = SharedPreferencesUtil();
      final epoch = _accountEpoch, session = prefs.accountSession, identity = AnalyticsManager.identityEpoch;
      final day = now.millisecondsSinceEpoch ~/ Duration.millisecondsPerDay;
      bool current() =>
          epoch == _accountEpoch &&
          session == prefs.accountSession &&
          identity == AnalyticsManager.identityEpoch &&
          AnalyticsManager.trackingEnabled &&
          prefs.getBool('product_analytics_enabled', defaultValue: true);
      if (!current() || prefs.getInt(_lastDayKey) >= day) return;
      final event = await sample._count(now, current);
      if (event == null || !current() || prefs.getInt(_lastDayKey) >= day) return;
      // Reserve before handoff, even if the emitter throws. Clock rollback cannot replay a day.
      if (await prefs.saveInt(_lastDayKey, day) && current()) _safeEmit(event);
    } catch (_) {
      // A locked directory or unavailable preferences must never delay sync.
    } finally {
      _checking = false;
    }
  }

  /// [take] hands over the sums and starts them again at zero. Without consent they are thrown away.
  Future<void> refusalRecovery(WalRefusalRecoveryDaily? Function() take, DateTime now) async {
    try {
      final prefs = SharedPreferencesUtil();
      final epoch = _accountEpoch, session = prefs.accountSession, identity = AnalyticsManager.identityEpoch;
      if (!AnalyticsManager.trackingEnabled || !prefs.getBool('product_analytics_enabled', defaultValue: true)) {
        take();
        return;
      }
      final day = now.millisecondsSinceEpoch ~/ Duration.millisecondsPerDay;
      if (prefs.getInt(_lastRecoveryDayKey) >= day || !await prefs.saveInt(_lastRecoveryDayKey, day)) return;
      if (epoch != _accountEpoch ||
          session != prefs.accountSession ||
          identity != AnalyticsManager.identityEpoch ||
          !AnalyticsManager.trackingEnabled) {
        return;
      }
      if (take() case final event?) _safeEmit(event);
    } catch (_) {
      // Unavailable preferences must never delay sync.
    }
  }

  void clearUserData() {
    _accountEpoch++;
    _drops.clear();
    _totalDrops = 0;
  }

  /// Only anomalous passes emit: backlog beyond one minute's poll budget,
  /// transient/throttle results, or missing jobs awaiting confirmation.
  /// Routine success, nonterminal status and budget-only wakes stay silent.
  void reconcilePass({
    required int backlogJobs,
    required int polledJobs,
    required int transientJobs,
    required int throttledJobs,
    int missingConfirmationJobs = 0,
  }) {
    if (polledJobs == 0) return;
    if (backlogJobs <= SyncJobPoller.maxRequestsPerMinute &&
        transientJobs == 0 &&
        throttledJobs == 0 &&
        missingConfirmationJobs == 0) return;
    _safeEmit(WalReconcilePollSummary(
      backlogJobs: backlogJobs,
      polledJobs: polledJobs,
      transientJobs: transientJobs,
      throttledJobs: throttledJobs,
      missingConfirmationJobs: missingConfirmationJobs,
      locallyDeferredJobs: backlogJobs - polledJobs,
    ));
  }

  void _safeEmit(RegisteredEvent event) {
    try {
      _emit(event);
    } catch (_) {
      // Observability must never change capture, custody, or polling.
    }
  }
}
