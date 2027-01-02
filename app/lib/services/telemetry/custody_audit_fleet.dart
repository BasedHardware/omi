// Owns the content-free counts of how the audio-receipt audit judged recordings in the
// custody release cohort. Counting must never delay, change or block a WAL release.

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/env/env.dart';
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
/// again and again. Counts live in memory and leave them only when the server
/// accepted them: a lost answer can count twice, but a failed request cannot
/// hide a disagreement. A killed app loses what it had not sent; rows still
/// pending are judged, and counted, again at the next start.
abstract final class CustodyAuditFleet {
  static const _interval = Duration(minutes: 15);
  // The server admits 12 requests an hour for an account.
  static const _urgentInterval = Duration(minutes: 6);

  static Expando<Set<CustodyAuditOutcome>> _seen = Expando();
  static final Map<CustodyAuditOutcome, int> _counts = {};
  static DateTime? _since;
  static DateTime? _lastAttempt;
  static bool _sending = false;
  static bool _watchingConsent = false;
  static Timer? _deferred;

  static Future<bool> Function(Map<String, Object> body) send = _post;

  static void note(Object wal, CustodyAuditOutcome outcome, {DateTime? now}) {
    if (!AnalyticsManager.trackingEnabled) return;
    if (!(_seen[wal] ??= {}).add(outcome)) return;
    if (!_watchingConsent) {
      _watchingConsent = true;
      AnalyticsManager.trackingConsent.addListener(_dropOnOptOut);
    }
    _since ??= now ?? clock.now();
    _counts[outcome] = (_counts[outcome] ?? 0) + 1;
  }

  /// What was counted before an opt-out must not go out after a later opt-in.
  static void _dropOnOptOut() {
    if (AnalyticsManager.trackingConsent.value) return;
    _deferred?.cancel();
    _counts.clear();
    _since = null;
  }

  /// Runs at the end of a custody pass. A disagreement goes out sooner than the
  /// routine counts. Counts held back by the interval go out when it ends, since
  /// a settled recording may bring no further pass.
  static Future<void> flush({DateTime? now}) async {
    if (!AnalyticsManager.trackingEnabled || _sending || _counts.isEmpty) return;
    _deferred?.cancel();
    final at = now ?? clock.now();
    final urgent =
        _counts.containsKey(CustodyAuditOutcome.disagree) || _counts.containsKey(CustodyAuditOutcome.digestMismatch);
    final last = _lastAttempt;
    if (last != null) {
      final wait = (urgent ? _urgentInterval : _interval) - at.difference(last).abs();
      if (wait > Duration.zero) {
        _deferred = Timer(wait, () => unawaited(flush()));
        return;
      }
    }
    _sending = true;
    var accepted = false;
    _lastAttempt = at;
    final sent = Map.of(_counts);
    // The server takes a window of at most an hour.
    final earliest = at.subtract(const Duration(hours: 1)), latest = at.subtract(const Duration(seconds: 1));
    var start = _since ?? latest;
    if (start.isBefore(earliest)) start = earliest;
    if (start.isAfter(latest)) start = latest;
    try {
      accepted = await send({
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
      if (!accepted) return;
      for (final MapEntry(:key, :value) in sent.entries) {
        final left = (_counts[key] ?? 0) - value;
        left > 0 ? _counts[key] = left : _counts.remove(key);
      }
      _since = _counts.isEmpty ? null : at;
    } catch (_) {
      // Kept for the next pass. Telemetry never reaches custody.
    } finally {
      _sending = false;
      // Counted while the request was open. Empty counts make this a no-op.
      if (accepted) unawaited(flush(now: now));
    }
  }

  static Future<bool> _post(Map<String, Object> body) async {
    if (Platform.environment['FLUTTER_TEST'] == 'true' || !(Platform.isIOS || Platform.isAndroid)) return false;
    final base = Env.apiBaseUrl;
    if (base == null || base.isEmpty) return false;
    final root = base.endsWith('/') ? base : '$base/';
    final result = await executeApi<void>(
      request: ApiRequest(url: '${root}v1/telemetry/fleet', method: 'POST', body: jsonEncode(body)),
      decode: (_) {},
    );
    return result is ApiSuccess<void>;
  }

  @visibleForTesting
  static void resetForTests() {
    _deferred?.cancel();
    _seen = Expando();
    _counts.clear();
    _since = null;
    _lastAttempt = null;
    _sending = false;
    send = _post;
  }
}
