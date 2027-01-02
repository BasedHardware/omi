// Owns the content-free counts of how the audio-receipt audit judged recordings in the
// custody release cohort. Counting must never delay, change or block a WAL release.

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/experiments/client_refactor_flags.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/app_channel.dart';
import 'package:omi/utils/platform/platform_manager.dart';

enum CustodyAuditOutcome {
  agree('agree'),
  disagree('disagree'),
  digestMismatch('digest_mismatch'),
  unknown('unknown'),
  released('released');

  const CustodyAuditOutcome(this.wire);
  final String wire;
}

/// Counts how the audio-receipt audit judged whole recordings, for the phones
/// `custody_durable_audio_release` admits. Counts only, sent to the fleet
/// beacon; never PostHog. Custody never waits for this and never reads it.
///
/// Each WAL object counts once per outcome, because passes judge a pending row
/// again and again. Persist only the aggregate and its send deadlines. A lost
/// answer can count twice, but a failed request must not hide a disagreement.
abstract final class CustodyAuditFleet {
  static const _interval = Duration(minutes: 15);
  // The server admits 12 requests an hour for an account.
  static const _urgentInterval = Duration(minutes: 6);

  static Expando<Set<CustodyAuditOutcome>> _seen = Expando();
  static final Map<CustodyAuditOutcome, int> _counts = {};
  static DateTime? _since;
  static DateTime? _lastAttempt;
  static bool _sending = false;
  static const _key = 'custodyAuditFleetV1';
  static int? _epoch;
  static DateTime? _retryAt;
  static bool _saveQueued = false;
  static Timer? _deferred;

  static Future<ApiResult<void>?> Function(Map<String, Object> body) send = _post;

  // Analytics keeps the same epoch on a same-account restart and retires it
  // on sign-out or consent changes. Never mix two sessions in one request.
  static bool _load() {
    final owner = AnalyticsManager.currentIdentity;
    if (!AnalyticsManager.trackingEnabled || owner == null || owner.isEmpty) return false;
    if (_epoch == AnalyticsManager.identityEpoch) return true;
    _reset();
    _epoch = AnalyticsManager.identityEpoch;
    final raw = SharedPreferencesUtil().getString(_key);
    if (raw.isEmpty) return true;
    try {
      final saved = jsonDecode(raw) as Map;
      if (saved['owner'] != owner || saved['epoch'] != _epoch) return true;
      _since = DateTime.tryParse(saved['since'] ?? '');
      _lastAttempt = DateTime.tryParse(saved['last'] ?? '');
      _retryAt = DateTime.tryParse(saved['retry'] ?? '');
      for (final outcome in CustodyAuditOutcome.values) {
        final count = saved[outcome.wire];
        if (count is int && count > 0) _counts[outcome] = count;
      }
    } catch (_) {
      // A corrupt telemetry preference must not block custody.
    }
    return true;
  }

  static void _save() {
    _saveQueued = false;
    final data = jsonEncode({
      'owner': AnalyticsManager.currentIdentity,
      'epoch': _epoch,
      'since': _since?.toUtc().toIso8601String(),
      'last': _lastAttempt?.toUtc().toIso8601String(),
      'retry': _retryAt?.toUtc().toIso8601String(),
      for (final entry in _counts.entries) entry.key.wire: entry.value,
    });
    unawaited(SharedPreferencesUtil().saveString(_key, data).catchError((_) => false));
  }

  static void note(Object wal, CustodyAuditOutcome outcome, {DateTime? now}) {
    if (!_load() || !(_seen[wal] ??= {}).add(outcome)) return;
    _since ??= now ?? clock.now();
    _counts[outcome] = (_counts[outcome] ?? 0) + 1;
    // Coalesce a pass over many rows, including passes that fail before flush.
    if (_saveQueued) return;
    _saveQueued = true;
    scheduleMicrotask(() {
      if (_saveQueued && _epoch == AnalyticsManager.identityEpoch) _save();
    });
  }

  /// Also erase a previous process's counts before its first custody pass.
  static void onConsentChanged() {
    if (AnalyticsManager.trackingEnabled) return;
    _reset();
    unawaited(SharedPreferencesUtil().remove(_key).catchError((_) => false));
  }

  /// Runs at the end of a custody pass. A disagreement goes out sooner than the
  /// routine counts. Counts held back by the interval go out when it ends, since
  /// a settled recording may bring no further pass.
  static Future<void> flush({DateTime? now}) async {
    if (!_load() || _sending || _counts.isEmpty) return;
    final epoch = _epoch;
    _deferred?.cancel();
    final at = now ?? clock.now();
    final urgent =
        _counts.containsKey(CustodyAuditOutcome.disagree) || _counts.containsKey(CustodyAuditOutcome.digestMismatch);
    final last = _lastAttempt;
    var wait = last == null ? Duration.zero : (urgent ? _urgentInterval : _interval) - at.difference(last).abs();
    final retry = _retryAt?.difference(at);
    if (retry != null && retry > wait) wait = retry;
    if (wait > Duration.zero) {
      _deferred = Timer(wait, () async {
        if (epoch == AnalyticsManager.identityEpoch && await ClientRefactorFlags.custodyRelease()) {
          await flush();
        }
      });
      return;
    }
    _sending = true;
    var accepted = false;
    _lastAttempt = at;
    _retryAt = null;
    _save();
    final sent = Map.of(_counts);
    // The server takes a window of at most an hour.
    final earliest = at.subtract(const Duration(hours: 1)), latest = at.subtract(const Duration(seconds: 1));
    var start = _since ?? latest;
    if (start.isBefore(earliest)) start = earliest;
    if (start.isAfter(latest)) start = latest;
    try {
      final result = await send({
        'schema_version': 1,
        'platform': Platform.isIOS ? 'ios' : 'android',
        'build_channel': currentAppChannel() == AppChannel.beta ? 'beta' : 'stable',
        'app_version': PlatformManager.instance.appVersion,
        'window_start': start.toUtc().toIso8601String(),
        'window_end': at.toUtc().toIso8601String(),
        'counters': [
          for (final MapEntry(:key, :value) in sent.entries)
            {'event': 'WAL Custody Audit', 'outcome': key.wire, 'count': value},
        ],
        'histograms': const <Object>[],
      });
      if (epoch != _epoch || epoch != AnalyticsManager.identityEpoch) return;
      if (result is ApiFailure<void>) {
        final problem = result.problem;
        if ((problem.statusCode == 429 || problem.statusCode == 503) && problem.retryAfter != null) {
          _retryAt = (now ?? clock.now()).add(problem.retryAfter!);
          _save();
        }
        return;
      }
      if (result == null) return;
      accepted = true;
      for (final MapEntry(:key, :value) in sent.entries) {
        final left = (_counts[key] ?? 0) - value;
        left > 0 ? _counts[key] = left : _counts.remove(key);
      }
      _since = _counts.isEmpty ? null : at;
      _save();
    } catch (_) {
      // Kept for the next pass. Telemetry never reaches custody.
    } finally {
      if (epoch == _epoch && epoch == AnalyticsManager.identityEpoch) {
        _sending = false;
        // Includes rows counted while this request was open.
        if (accepted || _retryAt != null) unawaited(flush(now: now));
      }
    }
  }

  static Future<ApiResult<void>?> _post(Map<String, Object> body) async {
    if (Platform.environment['FLUTTER_TEST'] == 'true' || !(Platform.isIOS || Platform.isAndroid)) return null;
    final base = Env.apiBaseUrl;
    if (base == null || base.isEmpty) return null;
    final root = base.endsWith('/') ? base : '$base/';
    return executeApi<void>(
      request: ApiRequest(url: '${root}v1/telemetry/fleet', method: 'POST', body: jsonEncode(body)),
      decode: (_) {},
    );
  }

  static void _reset() {
    _epoch = null;
    _saveQueued = false;
    _retryAt = null;
    _deferred?.cancel();
    _counts.clear();
    _since = null;
    _lastAttempt = null;
    _sending = false;
  }

  @visibleForTesting
  static void resetForTests() {
    _reset();
    _seen = Expando();
    send = _post;
  }
}
