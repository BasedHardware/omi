import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/telemetry/pendant_ring_observer.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/app_channel.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

// SCA-4753 fleet offline-sync backlog snapshot: the mobile half of the
// `POST /v1/telemetry/fleet` contract in `backend/telemetry/fleet_registry.json`.
// One numbers-only summary per installation per UTC hour; no ids or content.

/// Bucket edges; must equal `backend/telemetry/fleet_registry.json` (a test checks).
const fleetBacklogSecondsEdges = <num>[0, 300, 3600, 10800, 21600, 86400, 259200, 604800];
const fleetRingFillEdges = <num>[0, 0.1, 0.5, 0.9, 1];
const fleetRingReadShareEdges = <num>[0, 0.25, 0.5, 0.9, 0.99];
const fleetRingDrainEdges = <num>[0, 10, 30, 60];

/// What one installation holds at one moment, in the Sync details sheet's terms.
///
/// Ages run from the estimated end of a recording (or its upload) to now. An
/// empty queue is 0, so the share over 6 h is a share of reporting
/// installation-hours. A queue holding audio with no plausible time is null:
/// unknown, never 0.
class FleetBacklogSample {
  const FleetBacklogSample({
    required this.onDeviceAudioSeconds,
    required this.onPhoneAudioSeconds,
    required this.awaitingServerAudioSeconds,
    required this.oldestOnPhoneAgeSeconds,
    required this.oldestAwaitingServerAgeSeconds,
  });

  /// [pendantInventoryKnown] is false when no pendant is attached or a ring
  /// pendant has no fresh reading; on-device audio is then unknown.
  factory FleetBacklogSample.fromPending(
    Iterable<Wal> pending, {
    required int nowSeconds,
    required bool pendantInventoryKnown,
    int? ringOnDeviceSeconds,
  }) {
    final amounts = SyncPipelineAmounts.fromPending(pending);
    int? oldestEnd, oldestUpload;
    var phoneRows = 0, uploadedRows = 0;
    for (final w in pending) {
      if (w.status == WalStatus.uploaded) {
        uploadedRows++;
        if (w.uploadedAt > 0 && (oldestUpload == null || w.uploadedAt < oldestUpload)) oldestUpload = w.uploadedAt;
      } else if (w.status == WalStatus.miss && walIsSyncable(w) && !walIsOnDevice(w) && !walIsConversationCopy(w)) {
        phoneRows++;
        if (walTimerStartPlausible(w.timerStart)) {
          final end = w.timerStart + (w.seconds > 0 ? w.seconds : 0);
          if (oldestEnd == null || end < oldestEnd) oldestEnd = end;
        }
      }
    }
    int? age(int count, int? since) {
      if (count == 0) return 0;
      if (since == null) return null;
      final value = nowSeconds - since;
      return value < 0 ? 0 : value;
    }

    return FleetBacklogSample(
      onDeviceAudioSeconds: pendantInventoryKnown ? (ringOnDeviceSeconds ?? amounts.onDeviceSeconds) : null,
      onPhoneAudioSeconds: amounts.waitingOnPhoneSeconds,
      awaitingServerAudioSeconds: amounts.processingSeconds,
      oldestOnPhoneAgeSeconds: age(phoneRows, oldestEnd),
      oldestAwaitingServerAgeSeconds: age(uploadedRows, oldestUpload),
    );
  }

  final int? onDeviceAudioSeconds;
  final int onPhoneAudioSeconds;
  final int awaitingServerAudioSeconds;
  final int? oldestOnPhoneAgeSeconds;
  final int? oldestAwaitingServerAgeSeconds;
}

/// The closed fleet `cohort` label for the SCA-4532 drain holdout.
String fleetRingCohort(String? drainCohort) => switch (drainCohort) {
      'on' => 'on_ge_3_0_20',
      'holdout' => 'holdout_ge_3_0_20',
      _ => 'other',
    };

/// One cumulative histogram holding a single observation.
Map<String, Object> fleetHistogram(String name, List<num> edges, num value, {String? cohort}) => {
      'name': name,
      'buckets': [
        for (final edge in edges) {'le': edge, 'count': value <= edge ? 1 : 0},
        {'le': '+Inf', 'count': 1},
      ],
      if (cohort != null) 'labels': {'cohort': cohort},
    };

/// Builds the `POST /v1/telemetry/fleet` body. Numbers and closed labels only:
/// no ids, content or free text.
Map<String, Object> buildFleetBacklogSummary({
  required FleetBacklogSample backlog,
  required PendantRingHour ring,
  required String cohort,
  required int? shownOnDeviceSeconds,
  required String platform,
  required String channel,
  required String appVersion,
  required DateTime windowStart,
  required DateTime windowEnd,
}) {
  final counters = <Map<String, Object>>[
    {'event': 'Sync Backlog Snapshot', 'outcome': 'observed', 'count': 1},
  ];
  final histograms = <Map<String, Object>>[
    if (backlog.onDeviceAudioSeconds != null)
      fleetHistogram('sync_backlog_on_device_audio_seconds', fleetBacklogSecondsEdges, backlog.onDeviceAudioSeconds!),
    fleetHistogram('sync_backlog_on_phone_audio_seconds', fleetBacklogSecondsEdges, backlog.onPhoneAudioSeconds),
    fleetHistogram(
        'sync_backlog_awaiting_server_audio_seconds', fleetBacklogSecondsEdges, backlog.awaitingServerAudioSeconds),
    if (backlog.oldestOnPhoneAgeSeconds != null)
      fleetHistogram(
          'sync_backlog_oldest_on_phone_age_seconds', fleetBacklogSecondsEdges, backlog.oldestOnPhoneAgeSeconds!),
    if (backlog.oldestAwaitingServerAgeSeconds != null)
      fleetHistogram('sync_backlog_oldest_awaiting_server_age_seconds', fleetBacklogSecondsEdges,
          backlog.oldestAwaitingServerAgeSeconds!),
  ];
  void ringEvent(String event, int count) {
    if (count > 0) {
      counters.add({
        'event': event,
        'outcome': 'observed',
        'count': count,
        'labels': {'cohort': cohort},
      });
    }
  }

  final ringHistograms = <Map<String, Object>>[
    if (ring.fillRatio != null)
      fleetHistogram('pendant_ring_fill_ratio', fleetRingFillEdges, ring.fillRatio!, cohort: cohort),
    if (ring.readShare != null)
      fleetHistogram('pendant_ring_read_share_ratio', fleetRingReadShareEdges, ring.readShare!, cohort: cohort),
    if (ring.netDrainPacketsPerSecond != null)
      fleetHistogram('pendant_ring_net_drain_packets_per_second', fleetRingDrainEdges, ring.netDrainPacketsPerSecond!,
          cohort: cohort),
    if (ring.foregroundBacklogDrainPacketsPerSecond != null)
      fleetHistogram('pendant_ring_fg_backlog_drain_packets_per_second', fleetRingDrainEdges,
          ring.foregroundBacklogDrainPacketsPerSecond!,
          cohort: cohort),
  ];
  // Every ring histogram implies observedRing, so its paired event is present.
  if (ring.observedRing) ringEvent('Pendant Ring Snapshot', 1);
  histograms.addAll(ringHistograms);
  ringEvent('Pendant Ring Dropped Increased', ring.droppedIncreased ? 1 : 0);
  ringEvent('Pendant Ring Full Observed', ring.fullObserved ? 1 : 0);
  ringEvent('Pendant Ring Transfer Started', ring.transfersStarted);
  ringEvent('Pendant Ring Transfer Abandoned', ring.transfersAbandoned);
  ringEvent('Pendant Ring Transfer Completed', ring.transfersCompleted);
  // The sheet said nothing was waiting on the Omi while a fresh reading held unread audio.
  final unread = ring.freshUnreadPackets;
  ringEvent('Pendant Ring Unread Hidden', unread != null && unread > 0 && shownOnDeviceSeconds == 0 ? 1 : 0);
  return {
    'schema_version': 1,
    'platform': platform,
    'build_channel': channel,
    'app_version': appVersion.length > 64 ? appVersion.substring(0, 64) : appVersion,
    'window_start': windowStart.toUtc().toIso8601String(),
    'window_end': windowEnd.toUtc().toIso8601String(),
    'counters': counters,
    'histograms': histograms,
  };
}

/// What the sync provider can tell the snapshot right now.
class FleetBacklogInputs {
  const FleetBacklogInputs({
    required this.pending,
    required this.pendantInventoryKnown,
    this.ringOnDeviceSeconds,
    this.drainCohort,
  });
  final List<Wal> pending;
  final bool pendantInventoryKnown;
  final int? ringOnDeviceSeconds;
  final String? drainCohort;
}

/// Sends one snapshot per installation per UTC hour (SCA-4753).
///
/// The hour is consumed before the request goes out and never replayed, so a
/// retry or an ambiguous response cannot count one installation-hour twice;
/// a lost request is a missing hour, which the reporting count shows. Honors
/// the analytics opt-out. Remote stop: flag `mobile-fleet-backlog-telemetry`
/// disabled stops every channel; the pilot sends from beta builds unless the
/// flag is explicitly enabled.
class FleetBacklogTelemetry {
  FleetBacklogTelemetry({
    DateTime Function()? clock,
    Future<bool?> Function(String key)? readFlag,
    Future<int?> Function(Map<String, Object> body)? send,
    PendantRingObserver? ring,
    String? Function()? platform,
    bool Function()? trackingEnabled,
    String Function()? channel,
  })  : _clock = clock ?? DateTime.now,
        _platform = platform ?? _mobilePlatform,
        _trackingEnabled = trackingEnabled ?? (() => AnalyticsManager.trackingEnabled),
        _channel = channel ?? (() => currentAppChannel() == AppChannel.beta ? 'beta' : 'stable'),
        _readFlag = readFlag ?? _readRemoteFlag,
        _send = send ?? _post,
        _ring = ring ?? PendantRingObserver.instance;

  static final FleetBacklogTelemetry instance = FleetBacklogTelemetry();
  static const flag = 'mobile-fleet-backlog-telemetry';
  static const _hourKey = 'fleet_backlog_snapshot_hour';
  static const checkInterval = Duration(minutes: 10);

  final DateTime Function() _clock;
  final Future<bool?> Function(String key) _readFlag;
  final Future<int?> Function(Map<String, Object> body) _send;
  final PendantRingObserver _ring;
  final String? Function() _platform;
  final bool Function() _trackingEnabled;
  final String Function() _channel;

  static String? _mobilePlatform() => Platform.isIOS ? 'ios' : (Platform.isAndroid ? 'android' : null);

  FleetBacklogInputs? Function()? _source;
  Timer? _timer;
  Future<void>? _inFlight;
  int? _sentHour;

  /// Registers where inputs come from and checks each [checkInterval].
  void attach(FleetBacklogInputs? Function() source) {
    _source = source;
    _timer ??= Timer.periodic(checkInterval, (_) => unawaited(maybeSend()));
  }

  void detach() {
    _source = null;
    _timer?.cancel();
    _timer = null;
    _ring.reset();
  }

  /// Sends this hour's snapshot unless it was already consumed.
  Future<void> maybeSend() => _inFlight ??= _maybeSend().whenComplete(() => _inFlight = null);

  Future<void> _maybeSend() async {
    try {
      if (!_trackingEnabled()) return;
      final platform = _platform();
      if (platform == null) return;
      final inputs = _source?.call();
      if (inputs == null) return;
      final now = _clock().toUtc();
      final hour = now.millisecondsSinceEpoch ~/ Duration.millisecondsPerHour;
      final prefs = await SharedPreferences.getInstance();
      final sent = _sentHour ??= prefs.getInt(_hourKey);
      if (sent != null && sent >= hour) return;
      final channel = _channel();
      final enabled = await _readFlag(flag).timeout(const Duration(seconds: 2), onTimeout: () => null);
      if (enabled == false || (channel != 'beta' && enabled != true)) return;
      final windowStart = DateTime.fromMillisecondsSinceEpoch(hour * Duration.millisecondsPerHour, isUtc: true);
      if (!now.isAfter(windowStart)) return;
      // Consume the hour first: never replay an ambiguously acknowledged window.
      _sentHour = hour;
      await prefs.setInt(_hourKey, hour);
      final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
      final backlog = FleetBacklogSample.fromPending(
        inputs.pending,
        nowSeconds: nowSeconds,
        pendantInventoryKnown: inputs.pendantInventoryKnown,
        ringOnDeviceSeconds: inputs.ringOnDeviceSeconds,
      );
      final body = buildFleetBacklogSummary(
        backlog: backlog,
        ring: _ring.takeHour(),
        cohort: fleetRingCohort(inputs.drainCohort),
        shownOnDeviceSeconds: backlog.onDeviceAudioSeconds,
        platform: platform,
        channel: channel,
        appVersion: _appVersion(),
        windowStart: windowStart,
        windowEnd: now,
      );
      final status = await _send(body);
      if (status != null && status != 200) Logger.debug('FleetBacklogTelemetry: snapshot not accepted ($status)');
    } catch (error) {
      Logger.debug('FleetBacklogTelemetry: snapshot skipped: $error');
    }
  }

  static String _appVersion() {
    try {
      return PlatformManager.instance.appVersion;
    } catch (_) {
      return 'unknown';
    }
  }

  static Future<bool?> _readRemoteFlag(String key) async {
    final auth = AuthService.instance;
    final session = auth.captureSessionSnapshot();
    if (session == null) return null;
    final result = await const OmiFlagsApi().getClientFlags();
    if (!auth.isSessionSnapshotCurrent(session)) return null;
    if (result case ApiSuccess(:final data)) {
      for (final flag in data) {
        if (flag.key == key && flag.variant == null) return flag.enabled;
      }
    }
    return null;
  }

  /// Returns the HTTP status, 200 on acceptance, or null for a transport failure.
  static Future<int?> _post(Map<String, Object> body) async {
    final result = await executeApi<void>(
      request: ApiRequest(url: '${Env.apiBaseUrl}v1/telemetry/fleet', method: 'POST', body: jsonEncode(body)),
      decode: (_) {},
      retries: 0,
      retryServerErrors: false,
    );
    return switch (result) {
      ApiSuccess() => 200,
      ApiFailure(:final problem) => problem.statusCode,
    };
  }
}
