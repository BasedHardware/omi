import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/widgets.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/sync_backlog_fleet_gate.dart';
import 'package:omi/services/telemetry/foreground_poll.dart';
import 'package:omi/services/telemetry/phone_resource_observations.dart';
import 'package:omi/services/telemetry/ring_fleet_observations.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_syncs.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/app_channel.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// Telemetry has its own lifecycle, budget and payload. Capture and sync never
/// wait for a flag, a telemetry request or a telemetry disk write.
class SyncBacklogFleet with WidgetsBindingObserver {
  SyncBacklogFleet(this._syncs, this._connectionFor);

  static const _hourMillis = Duration.millisecondsPerHour;
  final WalSyncs _syncs;
  final DeviceConnection? Function(String) _connectionFor;
  OmiDeviceConnection? _ring;
  int? _ringSession;
  late final ForegroundPoll _poll = ForegroundPoll(
    const Duration(seconds: 30),
    () => unawaited(_tick()),
    tickOnArm: true,
  );
  Timer? _backlogRefresh;
  bool _busy = false;
  int _run = 0;
  FleetInstallationHour? _installationHour;
  FleetInstallationHour? _resourcePeriod;
  FleetInstallationHour? _storageObservation;
  FleetInstallationHour? _uploadFilesDay;

  void start() {
    if (_poll.active || !(Platform.isIOS || Platform.isAndroid)) return;
    WidgetsBinding.instance.addObserver(this);
    AnalyticsManager.trackingConsent.addListener(_consentChanged);
    _consentChanged();
    _poll.start();
  }

  void stop() {
    if (!_poll.active) return;
    _poll.stop();
    _run++;
    WidgetsBinding.instance.removeObserver(this);
    AnalyticsManager.trackingConsent.removeListener(_consentChanged);
    _clearRing();
  }

  void _consentChanged() {
    if (!AnalyticsManager.trackingEnabled) {
      _run++;
      _clearRing();
      SyncUploadGate.instance.eraseUploadCounts();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!_poll.active) return;
    _poll.onLifecycle(state);
    if (state == AppLifecycleState.resumed) return;
    _run++;
    _backlogRefresh?.cancel();
    _backlogRefresh = null;
    _ring?.fleetRing?.foregroundBacklogChanged(false);
  }

  void _clearRing() {
    _backlogRefresh?.cancel();
    _backlogRefresh = null;
    _ring?.fleetRing = null;
    _ring = null;
    _ringSession = null;
  }

  void onWalUpdated() {
    if (ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState)) return;
    if (_ring?.fleetRing == null || _backlogRefresh != null) return;
    _backlogRefresh = Timer(const Duration(seconds: 2), () {
      _backlogRefresh = null;
      unawaited(_updateRingBacklog());
    });
  }

  Future<void> _updateRingBacklog() async {
    if (ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState)) return;
    final observations = _ring?.fleetRing;
    final phone = _syncs.phone;
    final generation = phone.sessionGeneration;
    if (observations == null || _ringSession != generation || !phone.fleetInventoryReady) return;
    final rows = await phone.getAllWals();
    if (!identical(observations, _ring?.fleetRing) || generation != phone.sessionGeneration) return;
    final present = WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
        rows.any((wal) => wal.status == WalStatus.miss && wal.countsAsPendingWork());
    observations.foregroundBacklogChanged(present);
  }

  Future<void> _tick() async {
    if (_busy || !_poll.active || ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState)) return;
    unawaited(PhoneResourceObservations.instance.sample());
    _busy = true;
    final run = _run;
    try {
      final auth = AuthService.instance;
      final session = auth.captureSessionSnapshot();
      final base = Env.apiBaseUrl;
      if (session == null ||
          base == null ||
          !shouldHonorRequestedOmiAuth(
            requested: true,
            customBackendActive: Env.hasApiBaseUrlOverride,
            url: base,
          ) ||
          !SyncBacklogFleetGate.cached) {
        _clearRing();
        return;
      }
      final phone = _syncs.phone;
      final generation = phone.sessionGeneration;
      bool current() =>
          run == _run &&
          AnalyticsManager.trackingEnabled &&
          auth.isSessionSnapshotCurrent(session) &&
          generation == phone.sessionGeneration &&
          phone.fleetInventoryReady;
      if (!current()) return;
      if (_ringSession != generation) _clearRing();
      final ringId = _syncs.fleetRingDeviceId;
      final connection = ringId == null ? null : _connectionFor(ringId);
      final ring =
          connection is OmiDeviceConnection && connection.status == DeviceConnectionState.connected ? connection : null;
      if (!identical(ring, _ring)) {
        _clearRing();
        _ring = ring;
        _ringSession = generation;
      }
      final newObserver = ring != null && ring.fleetRing == null;
      if (ring != null) {
        ring.fleetRing ??= RingFleetObservations();
        await _updateRingBacklog();
      }

      // Give a newly attached passive observer one tick to see existing INFO.
      if (newObserver || !current() || WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed) return;
      final now = DateTime.now().toUtc();
      final hour = now.millisecondsSinceEpoch ~/ _hourMillis;
      if (now.year < 2024) return;
      final installationHour = _installationHour ??= FleetInstallationHour(await getApplicationSupportDirectory());
      if (!await installationHour.available(hour)) return;
      // Reuse the flag store. A failed refresh closes the pilot for this send.
      if (!await SyncBacklogFleetGate.refresh() || !current()) {
        _clearRing();
        return;
      }
      final token = await auth.getIdToken();
      if (token == null || token.isEmpty || !current()) return;
      final rows = await phone.getAllWals();
      if (!current()) return;
      final resources = PhoneResourceObservations.instance;
      try {
        await resources.ensureLoaded();
        await resources.refreshStorage();
      } catch (_) {
        // A resource inventory failure must not suppress the hourly backlog.
      }
      if (!current()) return;
      final capturedAt = DateTime.now().toUtc();
      if (capturedAt.millisecondsSinceEpoch ~/ _hourMillis != hour) return;
      final start = DateTime.fromMillisecondsSinceEpoch(
        hour * _hourMillis,
        isUtc: true,
      );
      if (!capturedAt.isAfter(start)) return;
      final values = phoneBacklogSnapshot(rows, capturedAt);
      final capturedRing = identical(ring, _ring) ? ring?.fleetRing?.take() : null;
      if (capturedRing != null && ring!.status == DeviceConnectionState.connected) {
        final info = capturedRing.info;
        final codec = ring.fleetRingCodec;
        final frames = codec == null || info.packetSize != RingProtocol.recordSize
            ? null
            : RingProtocol.audioPayloadBytes ~/ (codec.getFramesLengthInBytes() + 1);
        if (info.unreadPackets == 0) {
          values['on_device_audio_seconds'] = 0;
        } else if (codec != null && frames != null && frames > 0) {
          values['on_device_audio_seconds'] = info.unreadPackets * frames / codec.getFramesPerSecond();
        }
        if (info.packetSize > 0) values['on_device_bytes'] = info.unreadPackets * info.packetSize;
        values['ring'] = {
          ...capturedRing.values,
          'drain_cohort': _syncs.drainCohort ?? 'none',
          'fw_band': 'ge_3_0_20',
        };
      }
      final platform = PlatformManager.instance;
      final build = platform.appBuild;
      final root = base.endsWith('/') ? base : '$base/';
      final uri = Uri.parse('${root}v1/telemetry/fleet');
      final request = http.Request('POST', uri)
        ..followRedirects = false
        ..headers.addAll({
          HttpHeaders.authorizationHeader: 'Bearer $token',
          HttpHeaders.contentTypeHeader: 'application/json',
          'X-App-Build': build,
        });

      // Reserve only for an admitted beacon, before an ambiguous POST.
      if (!await installationHour.reserve(hour)) return;
      if (!current() || !SyncBacklogFleetGate.cached) return;
      final epoch = hour ~/ 12;
      final end = epoch * 12 * _hourMillis;
      try {
        final support = await getApplicationSupportDirectory();
        if (!current() || !SyncBacklogFleetGate.cached) return;
        final summary = summarizePhoneResources(resources.intervals(end - 12 * _hourMillis, end));
        final period = _resourcePeriod ??= FleetInstallationHour(support, name: 'phone_resource_half_day');
        if (summary.isNotEmpty && await period.reserve(epoch)) values.addAll(summary);
        // Inventory retries independently from interval delivery when its bounded scan fails.
        final time = capturedAt.millisecondsSinceEpoch;
        final storage = resources.storageSince(time - 86400000, time);
        final stamp = _storageObservation ??= FleetInstallationHour(support, name: 'phone_resource_storage_ms');
        if (storage.isNotEmpty && current() && await stamp.reserve(storage['observed_ms'] as int)) {
          final bytes =
              storage.entries.where((e) => e.key.endsWith('_bytes')).fold<int>(0, (n, e) => n + (e.value as int));
          values['phone_app_files_mib'] = bytes / (1 << 20);
        }
      } catch (_) {
        // Keep the eligible backlog and any resource families already reserved.
      }
      Future<void> Function()? filesDelivered;
      try {
        // Once a day per installation, so the server's totals count phones and not open hours.
        final day =
            _uploadFilesDay ??= FleetInstallationHour(await getApplicationSupportDirectory(), name: 'upload_files_day');
        if (current() && await day.reserve(hour ~/ 24) && current()) {
          final files = uploadFileCounts(rows, capturedAt, SyncUploadGate.instance.uploadCounts);
          values['upload_files'] = files.counts;
          filesDelivered = files.delivered;
        }
      } catch (_) {
        // Keep the eligible backlog.
      }
      if (!current() || !SyncBacklogFleetGate.cached) return;
      request.body = jsonEncode({
        'schema_version': 1,
        'platform': Platform.isIOS ? 'ios' : 'android',
        'build_channel': currentAppChannel() == AppChannel.beta ? 'beta' : 'stable',
        'app_version': platform.appVersion,
        'window_start': start.toIso8601String(),
        'window_end': capturedAt.toIso8601String(),
        'counters': [],
        'histograms': [],
        'sync_backlog': values,
      });
      final client = http.Client();
      try {
        final response = await client.send(request).timeout(const Duration(seconds: 10));
        // Any other answer, or none, keeps the refusals for the next day's report.
        if (response.statusCode ~/ 100 == 2) await filesDelivered?.call();
      } finally {
        client.close();
      }
    } catch (_) {
      // Best-effort observation. The next eligible installation-hour sends
      // fresh data and never replays a potentially accepted request.
    } finally {
      _busy = false;
    }
  }
}

/// An installation-wide UTC hour, persisted before POST. If the response is
/// ambiguous or the process restarts, the reserved hour stays consumed.
@visibleForTesting
class FleetInstallationHour {
  FleetInstallationHour(Directory support, {String name = 'sync-backlog-fleet-hour'})
      : _marker = File('${support.path}/$name');

  final File _marker;
  int? _lastReserved;
  bool _writing = false;

  Future<bool> available(int hour) async {
    _lastReserved ??= await _marker.exists() ? int.parse(await _marker.readAsString()) : 0;
    return hour > _lastReserved!;
  }

  Future<bool> reserve(int hour) async {
    if (_writing) return false;
    _writing = true;
    try {
      if (!await available(hour)) return false;
      final pending = File('${_marker.path}.pending');
      await pending.writeAsString('$hour', flush: true);
      await pending.rename(_marker.path);
      _lastReserved = hour;
      return true;
    } finally {
      _writing = false;
    }
  }
}

/// Includes known-empty queues and omits totals or ages that cannot be determined.
/// Awaiting-server means the phone still observes a job.
@visibleForTesting
Map<String, Object> phoneBacklogSnapshot(List<Wal> rows, DateTime now) {
  final seconds = now.millisecondsSinceEpoch ~/ 1000;
  final pending = rows.where(
    (wal) => !walIsOnDevice(wal) && wal.countsAsPendingWork(nowSeconds: seconds),
  );
  int? phone = 0, server = 0;
  int? oldestPhone = 0, oldestServer = 0;
  for (final wal in pending) {
    final audio = wal.seconds;
    if (wal.status == WalStatus.uploaded) {
      server = server == null || audio < 0 ? null : server + audio;
      oldestServer = _oldestAge(oldestServer, wal.uploadedAt, seconds);
    } else {
      phone = phone == null || audio < 0 ? null : phone + audio;
      final validClock = audio >= 0 && wal.clockRun == null && walTimerStartPlausible(wal.timerStart);
      oldestPhone = _oldestAge(
        oldestPhone,
        validClock ? wal.timerStart + audio : 0,
        seconds,
      );
    }
  }
  return {
    if (phone != null) 'on_phone_audio_seconds': phone,
    if (server != null) 'awaiting_server_audio_seconds': server,
    if (oldestPhone != null) 'oldest_on_phone_age_seconds': oldestPhone,
    if (oldestServer != null) 'oldest_awaiting_server_age_seconds': oldestServer,
  };
}

/// Files on this phone that are stopped, given up on or refused, by registered state; `{}` when there are none.
/// The ledger keeps every row the server never confirmed in memory, so [rows] has all of them.
@visibleForTesting
({Map<String, int> counts, Future<void> Function() delivered}) uploadFileCounts(
  List<Wal> rows,
  DateTime now,
  ({Map<String, int> counts, Future<void> Function() delivered}) Function(
    Iterable<String?> filePaths,
    Iterable<String?> exhausted,
  ) read,
) {
  final files = [
    for (final wal in rows)
      if (!wal.onDeviceOnly && !walIsOnDevice(wal)) wal,
  ];
  final waiting = files.where((wal) => wal.status == WalStatus.miss);
  final report = read(
    waiting.map((wal) => wal.filePath),
    waiting.where((wal) => wal.retryCount >= walMaxAutoRetries).map((wal) => wal.filePath),
  );
  final counts = Map.of(report.counts);
  for (final wal in files) {
    final state = switch (wal.status) {
      WalStatus.outsideRecoveryWindow => 'too_old',
      WalStatus.unsupportedAudio => 'unsupported_audio',
      WalStatus.corrupted => 'unreadable',
      WalStatus.uploadRejected =>
        _refusalWillRetry(wal, now.millisecondsSinceEpoch ~/ 1000) ? 'rejected_retrying' : 'rejected_final',
      _ => null,
    };
    if (state != null) counts[state] = (counts[state] ?? 0) + 1;
  }
  return (
    counts: counts.map((state, files) => MapEntry(state, min(files, maxReportedUploadFiles))),
    delivered: report.delivered,
  );
}

/// Whether [Wal.refusalRetryDue] is true now or at the row's next daily or weekly turn.
bool _refusalWillRetry(Wal wal, int now) =>
    wal.refusalRetryDue(now) ||
    const [86400, 7 * 86400].any((interval) {
      final at = wal.uploadRefusalLastAttemptAt + interval;
      return at > now && wal.refusalRetryDue(at);
    });

/// The server refuses a summary with a larger count.
@visibleForTesting
const maxReportedUploadFiles = 100000;

int? _oldestAge(int? oldest, int timestamp, int now) {
  if (oldest == null || !walTimerStartPlausible(timestamp) || timestamp > now) return null;
  final age = now - timestamp;
  return oldest > age ? oldest : age;
}
