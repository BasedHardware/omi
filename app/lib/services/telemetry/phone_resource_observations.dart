import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/services/connectivity_service.dart';
import 'package:omi/services/experiments/chunk_diagnostics_gate.dart';
import 'package:omi/services/experiments/resource_release_sample_gate.dart';
import 'package:omi/services/experiments/sync_backlog_fleet_gate.dart';
import 'package:omi/services/telemetry/foreground_poll.dart';
import 'package:omi/services/telemetry/resource_release_sample.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Process-local work counters. A sample takes their difference in one process;
/// a new process never subtracts a baseline saved by an earlier one.
class PhoneWorkCounters {
  static int walWritten = 0;
  static int batchBodyAttempted = 0;
  static int bleReceived = 0;
  static int socketSent = 0;
}

class PhoneResourcePoint {
  final int at;
  final int ticks;
  final int? cpu;
  final int rss;
  final int? level;
  final bool? plugged;
  final bool? hot;
  final List<int> counters;

  PhoneResourcePoint(this.at, this.ticks, this.cpu, this.rss, this.level, this.plugged, this.hot, this.counters);

  Map<String, Object>? intervalTo(PhoneResourcePoint next, String mode) {
    final elapsed = next.at - at;
    if (elapsed <= 0 ||
        elapsed > const Duration(minutes: 20).inMilliseconds ||
        (elapsed - (next.ticks - ticks)).abs() > 5000 ||
        counters.indexed.any((entry) => next.counters[entry.$1] < entry.$2)) {
      return null;
    }
    final cpuStart = cpu;
    final cpuEnd = next.cpu;
    return {
      'start_ms': at,
      'end_ms': next.at,
      'mode': mode,
      if (cpuStart != null && cpuEnd != null && cpuEnd >= cpuStart) 'cpu_ms': cpuEnd - cpuStart,
      'rss_start_bytes': rss,
      'rss_end_bytes': next.rss,
      if (level != null && next.level != null && plugged == false && next.plugged == false && level! >= next.level!)
        'unplugged_endpoint_drop_pp': level! - next.level!,
      if (next.hot != null) 'thermal_elevated': next.hot!,
      for (final (i, key)
          in ['wal_written_bytes', 'batch_body_attempted_bytes', 'ble_bytes', 'websocket_bytes'].indexed)
        key: next.counters[i] - counters[i],
    };
  }
}

/// Bounded observations from existing app wakes. The private report reuses
/// finished intervals; rendering a support screen cannot reset their counters.
class PhoneResourceObservations {
  static final instance = PhoneResourceObservations();
  static const _channel = MethodChannel('com.omi/phone_battery');
  static const _key = 'phone_resource_intervals_v1';
  static const _quarter = Duration(minutes: 15);
  final _clock = Stopwatch()..start();
  final _rows = <Map<String, Object>>[];
  PhoneResourcePoint? _previous;
  bool _previousReportEligible = false;
  final _releaseSampler = ResourceReleaseSampler();
  Object? _captureOwner;
  String _capture = 'idle';
  String? _presentation;
  String? _network;
  String get _mode => _capture != 'idle'
      ? _capture
      : _uploads > 0
          ? 'upload'
          : 'idle';
  int _uploads = 0;
  String? _boundOwner;
  int _generation = 0;
  int _transition = 0;
  int _lastAttempt = -1;
  bool _running = false;
  bool _busy = false;
  bool _loaded = false;
  Future<void>? _loading;
  Future<void>? _storageScan;
  int? _lastScanAttempt;
  int? _storageAt;
  Map<String, int> _storage = {};
  Future<void> _writes = Future.value();

  void start() {
    if (_running || !(Platform.isIOS || Platform.isAndroid)) return;
    _running = true;
    _boundOwner = AnalyticsManager.currentIdentity;
    AnalyticsManager.identityChanges.addListener(_onIdentity);
    AnalyticsManager.trackingConsent.addListener(_invalidate);
  }

  void stop() {
    if (!_running) return;
    _running = false;
    AnalyticsManager.identityChanges.removeListener(_onIdentity);
    AnalyticsManager.trackingConsent.removeListener(_invalidate);
    _reset();
  }

  void _reset() {
    _generation++;
    _releaseSampler.clearEndpoints();
    _previousReportEligible = false;
    _previous = null;
    _presentation = null;
    _lastAttempt = -1;
    _rows.clear();
    _storage = {};
    _storageAt = null;
    _loaded = false;
    _loading = null;
    _storageScan = null;
    _lastScanAttempt = null;
  }

  void _onIdentity() {
    final next = AnalyticsManager.currentIdentity;
    if (_boundOwner == null && next != null) {
      _reset(); // The epoch persisted by AnalyticsManager can survive a cold launch.
    } else {
      _invalidate();
    }
    _boundOwner = next;
  }

  void _invalidate() {
    _reset();
    _enqueue((p) async {
      await p.remove(_key);
    });
  }

  void _enqueue(Future<void> Function(SharedPreferences) action) {
    _writes = _writes.then((_) async => action(await SharedPreferences.getInstance())).catchError((Object _) {});
  }

  void modeChanged(Object owner, String value) {
    if (value == 'idle' && !identical(_captureOwner, owner)) return;
    _captureOwner = value == 'idle' ? null : owner;
    if (_capture == value) return;
    final old = _mode;
    _capture = value;
    _transition++;
    unawaited(sample(boundary: true, precedingMode: old));
  }

  void Function() uploadAttempt(int bytes) {
    final old = _mode;
    _uploads++;
    if (old != _mode) {
      _transition++;
      unawaited(sample(boundary: true, precedingMode: old));
    }
    PhoneWorkCounters.batchBodyAttempted += bytes;
    return () {
      final preceding = _mode;
      _uploads--;
      if (preceding != _mode) {
        _transition++;
        unawaited(sample(boundary: true, precedingMode: preceding));
      }
    };
  }

  bool get _observing => _running && AnalyticsManager.trackingEnabled && AnalyticsManager.settledIdentity.value != null;

  bool get _eligible =>
      _observing &&
      (SyncBacklogFleetGate.cached ||
          AnalyticsManager().isBooleanFeatureEnabledCached(ChunkDiagnosticsGate.enabledFlag));

  Future<void> ensureLoaded() async {
    if (!_eligible || _loaded) return;
    final gen = _generation;
    try {
      await (_loading ??= _load(gen));
    } on Exception {
      // Retry on a later wake while allowing other diagnostics to proceed.
    } finally {
      if (gen == _generation) _loading = null;
    }
  }

  Future<void> _load(int gen) async {
    final owner = AnalyticsManager.settledIdentity.value;
    final epoch = AnalyticsManager.identityEpoch;
    final build = AnalyticsManager.appBuild;
    await _writes;
    final prefs = await SharedPreferences.getInstance();
    if (!_eligible || gen != _generation) return;
    final raw = prefs.getString(_key);
    if (raw != null) {
      try {
        final data = jsonDecode(raw);
        if (data['owner'] == owner && data['epoch'] == epoch && data['build'] == build) {
          _rows.addAll((data['rows'] as List).map((r) => Map<String, Object>.from(r as Map)));
          _storage = Map<String, int>.from(data['storage'] as Map);
          _storageAt = data['storage_at'] as int?;
        }
      } on Object {
        _rows.clear();
        _storage = {};
        _storageAt = null;
      }
    }
    _loaded = true;
  }

  Future<T?> _readNative<T>(Future<T?> Function() read) async {
    try {
      return await read().timeout(const Duration(seconds: 2));
    } on Exception {
      return null;
    }
  }

  Future<void> sample({bool boundary = false, String? precedingMode}) async {
    if (ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState)) return;
    bool canSample() => _eligible || (_observing && ResourceReleaseSampleGate.cached);
    if (!canSample()) {
      _previous = null;
      return;
    }
    final presentation = WidgetsBinding.instance.lifecycleState?.name ?? 'unknown';
    final network = ConnectivityService().observedInterface;
    final tick = _clock.elapsedMilliseconds;
    if (_loaded && presentation == 'resumed') unawaited(refreshStorage());
    if (_busy) {
      if (boundary) _previous = null;
      return;
    }
    if (!boundary &&
        (_loaded || !_eligible) &&
        (_mode == 'idle' || (_lastAttempt >= 0 && tick - _lastAttempt < _quarter.inMilliseconds))) {
      return;
    }
    _busy = true;
    _lastAttempt = tick;
    final gen = _generation;
    final transition = _transition;
    final owner = AnalyticsManager.settledIdentity.value;
    final epoch = AnalyticsManager.identityEpoch;
    bool current() =>
        canSample() &&
        gen == _generation &&
        owner == AnalyticsManager.settledIdentity.value &&
        epoch == AnalyticsManager.identityEpoch;
    final counters = [
      PhoneWorkCounters.walWritten,
      PhoneWorkCounters.batchBodyAttempted,
      PhoneWorkCounters.bleReceived,
      PhoneWorkCounters.socketSent
    ];
    try {
      if (_eligible) {
        await ensureLoaded();
        if (!_loaded) return;
        if (presentation == 'resumed') unawaited(refreshStorage());
      }
      if (!current()) return;
      if (_mode == 'idle' && _previous == null) return;
      final battery = await _readNative(() => _channel.invokeMapMethod<String, Object?>('read'));
      final cpu = battery?['app_cpu_ms'] as int? ?? await _readNative(() => _channel.invokeMethod<int>('cpuMillis'));
      if (!current() || transition != _transition) return;
      final now = DateTime.now().millisecondsSinceEpoch;
      final thermal = battery?['thermal_state'] as String?;
      final next = PhoneResourcePoint(
          now,
          _clock.elapsedMilliseconds,
          cpu,
          ProcessInfo.currentRss,
          battery?['battery_level'] as int?,
          battery?['battery_charging'] as bool?,
          thermal == null ? null : const {'serious', 'critical', 'severe', 'emergency', 'shutdown'}.contains(thermal),
          counters);
      final mode = precedingMode ?? _mode;
      final row = _previous?.intervalTo(next, mode);
      _previous = _mode == 'idle' ? null : next;
      final saveReport = _eligible && _loaded && _previousReportEligible;
      _previousReportEligible = _eligible && _loaded;
      if (row != null) {
        row['app_state'] = presentation == _presentation ? presentation : 'mixed';
        row['network'] = network == _network ? network : 'mixed';
      }
      _presentation = presentation;
      _network = network;
      final admitted = ResourceReleaseSampleGate.cached;
      final build = AnalyticsManager.appBuild;
      const journalKey = 'wal_index_journal';
      final journal = admitted && ReliabilityExperiments.registered.containsKey(journalKey)
          ? (ReliabilityExperiments.enabled(journalKey) ? 'on' : 'off')
          : 'unsupported';
      final sample = _releaseSampler.observe(
        interval: row,
        tick: next.ticks,
        admittedBuild: admitted && build != 'unknown' && build.isNotEmpty ? build : null,
        journal: journal,
      );
      if (sample != null) {
        unawaited(ResourceReleaseSampler.publish(
          sample,
          refresh: ResourceReleaseSampleGate.refresh,
          stillEligible: () => current() && ResourceReleaseSampleGate.cached,
          send: (sample) => AnalyticsManager().track(ResourceReleaseSampler.eventName, properties: sample),
        ));
      }
      if (!saveReport) return;
      if (row != null && mode != 'idle') {
        if (_rows.isNotEmpty && (_rows.last['end_ms'] as int) > (row['start_ms'] as int)) _rows.clear();
        _rows.add(row);
      }
      _rows.removeWhere((r) => now - (r['start_ms'] as int) > const Duration(days: 1).inMilliseconds);
      if (_rows.length > 128) _rows.removeRange(0, _rows.length - 128);
      if (row != null && mode != 'idle') _persist();
    } catch (_) {
      _previous = null;
    } finally {
      _busy = false;
    }
  }

  List<Map<String, Object>> intervals(int since, int until) =>
      !_eligible ? [] : _rows.where((r) => (r['start_ms'] as int) >= since && (r['end_ms'] as int) <= until).toList();

  void _persist() {
    final gen = _generation;
    final data = jsonEncode({
      'owner': AnalyticsManager.settledIdentity.value,
      'epoch': AnalyticsManager.identityEpoch,
      'build': AnalyticsManager.appBuild,
      'rows': _rows,
      'storage': _storage,
      'storage_at': _storageAt
    });
    _enqueue((p) async {
      if (gen == _generation && _eligible) await p.setString(_key, data);
    });
  }

  /// Only app-owned roots. No names or paths are stored. Bound the walk and
  /// omit incomplete totals when a file disappears or the budget expires.
  Future<void> refreshStorage() async {
    if (!_eligible || !_loaded || WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed) return;
    final gen = _generation;
    try {
      await (_storageScan ??= _scanStorage(gen));
    } finally {
      if (gen == _generation) _storageScan = null;
    }
  }

  Future<void> _scanStorage(int gen) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    if (_storageAt != null && now >= _storageAt! && now - _storageAt! < const Duration(days: 1).inMilliseconds) return;
    final tick = _clock.elapsedMilliseconds;
    if (_lastScanAttempt != null && tick - _lastScanAttempt! < const Duration(hours: 1).inMilliseconds) return;
    _lastScanAttempt = tick;
    try {
      final docs = await getApplicationDocumentsDirectory();
      final support = await getApplicationSupportDirectory();
      final cache = await getApplicationCacheDirectory();
      final roots = {docs.path, support.path, cache.path}.toList()..sort();
      final totals = <String, int>{
        'audio_bytes': 0,
        'cache_bytes': 0,
        'model_bytes': 0,
        'database_bytes': 0,
        'other_bytes': 0
      };
      final watch = Stopwatch()..start();
      var entries = 0;
      for (final root in roots) {
        if (roots.any((p) => p != root && root.startsWith('$p/'))) continue;
        await for (final entity in Directory(root).list(recursive: true, followLinks: false)) {
          if (++entries > 10000 || watch.elapsed > const Duration(seconds: 5) || gen != _generation) return;
          if (entity is! File) continue;
          final path = entity.path;
          final name = path.split('/').last;
          final bucket = path.startsWith('${cache.path}/')
              ? 'cache_bytes'
              : path.startsWith('${support.path}/models/')
                  ? 'model_bytes'
                  : name.startsWith('audio_') && name.endsWith('.bin')
                      ? 'audio_bytes'
                      : RegExp(r'\.(db|sqlite|sqlite3)(-wal|-shm)?$').hasMatch(name)
                          ? 'database_bytes'
                          : 'other_bytes';
          totals[bucket] = totals[bucket]! + await entity.length();
        }
      }
      if (_eligible && gen == _generation) {
        _storageAt = DateTime.now().millisecondsSinceEpoch;
        _storage = totals;
        _persist();
      }
    } catch (_) {
      // Unavailable or incomplete; never substitute zero.
    }
  }

  Map<String, Object> storageSince(int since, int until) =>
      _eligible && _storage.isNotEmpty && (_storageAt ?? 0) >= since && _storageAt! <= until
          ? {'observed_ms': _storageAt!, ..._storage}
          : {};
}

/// Rates weight each fully observed interval by its elapsed time. Gaps and
/// unknown battery/CPU intervals have no weight in that metric's denominator.
Map<String, Object> summarizePhoneResources(List<Map<String, Object>> rows) {
  if (rows.isEmpty) return {};
  var observed = 0, cpuTime = 0, cpuCoverage = 0, drop = 0, batteryCoverage = 0;
  var peak = 0, written = 0, batch = 0, socket = 0;
  for (final row in rows) {
    final ms = (row['end_ms'] as int) - (row['start_ms'] as int);
    observed += ms;
    peak = max(peak, max(row['rss_start_bytes'] as int, row['rss_end_bytes'] as int));
    written += row['wal_written_bytes'] as int;
    batch += row['batch_body_attempted_bytes'] as int;
    socket += row['websocket_bytes'] as int;
    if (row['cpu_ms'] case final int cpu) {
      cpuTime += cpu;
      cpuCoverage += ms;
    }
    if (row['unplugged_endpoint_drop_pp'] case final int delta) {
      drop += delta;
      batteryCoverage += ms;
    }
  }
  return {
    'phone_observed_seconds': observed / 1000,
    if (cpuCoverage > 0) 'phone_cpu_seconds_per_hour': 3600 * cpuTime / cpuCoverage,
    'phone_peak_rss_mib': peak / (1 << 20),
    'phone_wal_mib_per_hour': written * 3600000 / observed / (1 << 20),
    'phone_upload_attempt_mib_per_hour': batch * 3600000 / observed / (1 << 20),
    'phone_socket_mib_per_hour': socket * 3600000 / observed / (1 << 20),
    if (batteryCoverage >= 3600000) 'phone_endpoint_drop_pp_per_hour': drop * 3600000 / batteryCoverage,
  };
}
