import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

enum PhoneBatterySamplingTrigger {
  lifecycleForeground('lifecycle_foreground'),
  lifecycleBackground('lifecycle_background'),
  timerForeground('timer_foreground');

  const PhoneBatterySamplingTrigger(this.wireName);
  final String wireName;
}

/// Phone snapshots only. Reuses the foreground timer and lifecycle callbacks.
/// The locally stored baseline belongs to one identity on this installation;
/// it survives upgrades, but never consent or identity changes. No native
/// subscriptions are opened. Unsupported thermal/charging coverage stays null.
///
/// Power telemetry v2 (SCA-7048) is additive and default-on behind the
/// [powerTelemetryV2PreferenceKey] kill switch: `interval_*` app-attributed
/// counter deltas on the unchanged `Phone Battery Sample` schema, and the iOS
/// `MetricKit Daily Power` event. Both pass the same consent and identity fences.
class PhoneBatterySampleTelemetry with WidgetsBindingObserver {
  PhoneBatterySampleTelemetry({
    Future<Map<String, Object?>?> Function()? readBattery,
    Future<String?> Function()? readBuild,
    Future<SharedPreferences> Function()? preferences,
    ValueListenable<bool>? trackingConsent,
    ValueListenable<int>? identityChanges,
    String? Function()? identity,
    ({String source, String mode}) Function()? captureContext,
    void Function(String, Map<String, dynamic>)? emit,
    DateTime Function()? now,
    int Function()? monotonicMs,
    bool? supported,
    bool Function()? powerTelemetryV2Enabled,
    Future<List<Object?>?> Function()? readMetricKitPayloads,
    Future<List<Object?>?> Function()? readMetricKitDiagnostics,
    Future<void> Function(String method, [Object? argument])? metricKitControl,
  })  : _readBattery = readBattery ?? (() => _channel.invokeMapMethod<String, Object?>('read')),
        _readBuild = readBuild ?? (() async => (await PackageInfo.fromPlatform()).buildNumber),
        _preferences = preferences ?? SharedPreferences.getInstance,
        _consent = trackingConsent ?? AnalyticsManager.trackingConsent,
        _identityChanges = identityChanges ?? AnalyticsManager.identityChanges,
        _identity = identity ?? (() => AnalyticsManager.currentIdentity),
        _captureContext = captureContext ?? (() => (source: 'unknown', mode: 'unknown')),
        _emit = emit ?? ((name, properties) => PlatformManager.instance.analytics.track(name, properties: properties)),
        _now = now ?? DateTime.now,
        _monotonicMs = monotonicMs ?? _elapsedClock(),
        _supported = supported ?? (Platform.isAndroid || Platform.isIOS),
        _powerTelemetryV2Override = powerTelemetryV2Enabled,
        _readMetricKitPayloads =
            readMetricKitPayloads ?? (() => _channel.invokeListMethod<Object?>('takeMetricKitPayloads')),
        _readMetricKitDiagnostics =
            readMetricKitDiagnostics ?? (() => _channel.invokeListMethod<Object?>('takeMetricKitDiagnostics')),
        _metricKitControl = metricKitControl ?? ((method, [argument]) => _channel.invokeMethod<void>(method, argument));

  bool get _usesAndroidElapsed => defaultTargetPlatform == TargetPlatform.android;

  int _snapshotElapsed(Map<String, Object?>? battery) {
    if (!_usesAndroidElapsed) return _monotonicMs();
    final elapsed = battery?['elapsed_realtime_ms'];
    if (elapsed is! int || elapsed < 0) throw StateError('Android elapsed clock unavailable');
    return elapsed;
  }

  static int Function() _elapsedClock() {
    final clock = Stopwatch()..start();
    return () => clock.elapsedMilliseconds;
  }

  static const clockSkewTolerance = Duration(seconds: 90);
  static const eventName = 'Phone Battery Sample';
  static const _channel = MethodChannel('com.omi/phone_battery');
  static const lastSampleKey = 'phone_battery_last_sample_ms';
  static const snapshotKey = 'phone_battery_previous_snapshot_v2';
  static const buildFirstRunKey = 'phone_battery_build_first_run_v2';
  static const powerTelemetryV2PreferenceKey = 'power_telemetry_v2_enabled';
  static const metricKitEventName = 'MetricKit Daily Power';
  static const metricKitDiagnosticEventName = 'MetricKit Diagnostic';
  static const metricKitMaxPayloads = 3;
  static const metricKitMaxDiagnostics = 5;
  // Fence of the settled identity that owns the native MetricKit queue.
  static const metricKitOwnerKey = 'power_metrickit_owner_v1';
  static const metricKitLastEmitKey = 'power_metrickit_last_emit_v1';
  static const metricKitMinInterval = Duration(hours: 24);
  static const metricKitFields = [
    'cpu_time_ms',
    'cellular_up_bytes',
    'cellular_down_bytes',
    'wifi_up_bytes',
    'wifi_down_bytes',
    'fg_time_ms',
    'bg_time_ms',
    'bg_audio_time_ms',
    'bg_location_time_ms',
    'disk_write_bytes',
  ];
  static const metricKitExitFields = [
    'exit_fg_normal',
    'exit_fg_memory_limit',
    'exit_fg_bad_access',
    'exit_fg_abnormal',
    'exit_fg_illegal_instruction',
    'exit_fg_watchdog',
    'exit_bg_normal',
    'exit_bg_memory_limit',
    'exit_bg_bad_access',
    'exit_bg_abnormal',
    'exit_bg_illegal_instruction',
    'exit_bg_watchdog',
    'exit_bg_cpu_limit',
    'exit_bg_memory_pressure',
    'exit_bg_suspended_locked_file',
    'exit_bg_assertion_timeout',
  ];
  static const metricKitDiagnosticKinds = {
    'crash',
    'hang',
    'cpu_exception',
    'disk_write_exception',
    'app_launch',
  };
  static const _metricKitDiagnosticNonNegativeIntFields = [
    'hang_duration_ms',
    'cpu_time_ms',
    'sampled_time_ms',
    'disk_write_bytes',
    'launch_duration_ms',
    'top_offset',
  ];
  static const _metricKitDiagnosticSignedIntFields = [
    'exception_type',
    'exception_code',
    'signal',
  ];
  static const _metricKitDiagnosticBoundedStringFields = {
    'app_version': 32,
    'app_build': 32,
    'os_version': 48,
    'termination_namespace': 32,
    'termination_code': 24,
    'top_binary': 64,
    'top_uuid': 40,
  };
  static const _metricKitDiagnosticBoolFields = [
    'is_testflight',
    'low_power_mode',
  ];
  // MetricKit windows are ~24h; anything longer or reversed is not a daily payload.
  static const _metricKitMaxWindowMs = 2 * Duration.millisecondsPerDay;
  // One random token per Dart process: a counter persisted by another process is
  // never differenced against this one (process CPU time restarts at zero).
  static final String _processToken = Random.secure().nextInt(1 << 32).toRadixString(16);
  static const minimumInterval = Duration(minutes: 5);
  static const foregroundInterval = Duration(minutes: 15);
  final Future<Map<String, Object?>?> Function() _readBattery;
  final Future<String?> Function() _readBuild;
  final Future<SharedPreferences> Function() _preferences;
  final ValueListenable<bool> _consent;
  final ValueListenable<int> _identityChanges;
  final String? Function() _identity;
  final ({String source, String mode}) Function() _captureContext;
  final void Function(String, Map<String, dynamic>) _emit;
  final DateTime Function() _now;
  final int Function() _monotonicMs;
  final bool _supported;
  final bool Function()? _powerTelemetryV2Override;
  final Future<List<Object?>?> Function() _readMetricKitPayloads;
  final Future<List<Object?>?> Function() _readMetricKitDiagnostics;
  final Future<void> Function(String method, [Object? argument]) _metricKitControl;
  Future<void> _metricKitSync = Future.value();
  bool _metricKitInFlight = false;
  SharedPreferences? _prefs;
  Map<String, dynamic>? _previous;
  Future<void>? _writes;
  Future<void> _clockTransitions = Future.value();
  Timer? _timer;
  bool _started = false;
  bool _disposed = false;
  bool _inFlight = false;
  bool _backgrounded = true;
  bool _persistedConsent = true;
  bool _identityChanged = false;
  int _generation = 0;
  int _consentGeneration = 0;
  int? _foregroundSinceMs;
  int _foregroundMs = 0;
  bool _foregroundCoverage = false;
  bool _intervalClockInvalid = false;
  int _clockInvalidGeneration = 0;
  int? _clockWallMs;
  int? _clockElapsedMs;
  int? _chargingObservedAtMs;
  AppLifecycleState _state = AppLifecycleState.detached;

  @visibleForTesting
  bool get hasForegroundTimer => _timer?.isActive ?? false;

  String? get _identityFence {
    final identity = _identity();
    return identity == null || identity.isEmpty ? null : sha256.convert(utf8.encode(identity)).toString();
  }

  static Map<String, dynamic>? _record(String? raw) {
    try {
      final decoded = raw == null ? null : jsonDecode(raw);
      return decoded is Map<String, dynamic> ? decoded : null;
    } catch (_) {
      return null;
    }
  }

  Future<String?> _observedBuild() async {
    try {
      final build = await _readBuild();
      return build == null || build.isEmpty || build == 'unknown' ? null : build;
    } catch (_) {
      return null;
    }
  }

  Future<void> start() async {
    if (_started || _disposed || !_supported) return;
    _started = true;
    _state = WidgetsBinding.instance.lifecycleState ?? AppLifecycleState.detached;
    WidgetsBinding.instance.addObserver(this);
    _consent.addListener(_onConsentChanged);
    _identityChanges.addListener(_onIdentityChanged);
    try {
      _prefs = await _preferences();
      if (_disposed) return;
      _persistedConsent =
          _consentGeneration > 0 ? _consent.value : (_prefs!.getBool('product_analytics_enabled') ?? true);
      final previous = _record(_prefs!.getString(snapshotKey));
      if (!_enabled || _generation > 0) {
        await _clearBaseline();
      } else if (previous != null) {
        if (_identityFence == null || previous['identity'] != _identityFence) {
          _identityChanged = true;
          await _clearBaseline();
        } else if (previous['at_ms'] is int &&
            previous['level'] is int &&
            (previous['level'] as int) >= 0 &&
            (previous['level'] as int) <= 100 &&
            previous['charging'] is bool) {
          _previous = previous;
        }
      }
      // Persist the observed build's first run even when a battery read fails.
      if (_enabled) {
        unawaited(_observeBuild(await _observedBuild(), _now().millisecondsSinceEpoch).catchError((Object _) => null));
      }
      _syncMetricKit(identityEvent: false);
      if (!_disposed) didChangeAppLifecycleState(_state);
    } catch (_) {
      debugPrint('Phone battery telemetry: preferences/build unavailable');
    }
  }

  bool get _enabled => !_disposed && _prefs != null && _consent.value && _persistedConsent;

  /// Kill switch for the additive v2 properties and MetricKit event. Default on;
  /// remote config or support can write `false` to the preference to stop both.
  bool get powerTelemetryV2Enabled {
    try {
      return _powerTelemetryV2Override?.call() ?? _prefs?.getBool(powerTelemetryV2PreferenceKey) ?? true;
    } catch (_) {
      return false;
    }
  }

  static int? _counter(Object? value) => value is int && value >= 0 ? value : null;

  /// Non-negative delta of a cumulative counter, or null when either endpoint is
  /// unknown, the epochs differ, or the counter went backwards. Never negative.
  static int? _delta(Object? previous, Object? current, {required bool sameEpoch}) {
    final before = _counter(previous);
    final after = _counter(current);
    if (!sameEpoch || before == null || after == null || after < before) return null;
    return after - before;
  }

  Map<String, Object?> _intervalCounters(
    Map<String, dynamic>? previous,
    Map<String, Object?>? battery, {
    required bool charging,
    required bool chargingObserved,
  }) {
    if (!powerTelemetryV2Enabled || battery == null) return const {};
    final boot = _counter(battery['boot_count']);
    final elapsed = _counter(battery['elapsed_realtime_ms']);
    final previousElapsed = _counter(previous?['elapsed_ms']);
    // Per-boot counters (charge counter, UID traffic) compare only within one boot.
    final sameBoot = previous != null &&
        boot != null &&
        previous['boot'] == boot &&
        (elapsed == null || previousElapsed == null || elapsed >= previousElapsed);
    final sameProcess = previous != null && previous['process'] == _processToken;
    final dischargeOnly = previous?['charging'] == false && !charging && !chargingObserved;
    // Two discharging endpoints do not rule out a charge in between. The native
    // plug/unplug observer must have covered the whole interval (registered at or
    // before the previous read, in this process) and seen no charge since it.
    final coverageSince = _counter(battery['charging_coverage_since_elapsed_ms']);
    final lastChargingElapsed = _counter(battery['last_charging_elapsed_ms']);
    final hasChargingCoverage = battery['charging_coverage_known'] == true &&
        coverageSince != null &&
        previousElapsed != null &&
        coverageSince <= previousElapsed;
    final chargingDuringGap =
        lastChargingElapsed != null && (previousElapsed == null || lastChargingElapsed >= previousElapsed);
    return {
      if (battery['charge_counter_uah'] is int)
        'interval_charge_uah_drop': () {
          final before = _counter(previous?['charge_uah']);
          final after = _counter(battery['charge_counter_uah']);
          if (!sameBoot ||
              !sameProcess ||
              !hasChargingCoverage ||
              chargingDuringGap ||
              !dischargeOnly ||
              before == null ||
              after == null ||
              after > before) {
            return null;
          }
          return before - after;
        }(),
      if (battery['app_cpu_ms'] is int)
        'interval_app_cpu_ms': _delta(previous?['cpu_ms'], battery['app_cpu_ms'], sameEpoch: sameProcess),
      if (battery['app_uid_tx_bytes'] is int)
        'interval_app_tx_bytes': _delta(previous?['tx_bytes'], battery['app_uid_tx_bytes'], sameEpoch: sameBoot),
      if (battery['app_uid_rx_bytes'] is int)
        'interval_app_rx_bytes': _delta(previous?['rx_bytes'], battery['app_uid_rx_bytes'], sameEpoch: sameBoot),
    };
  }

  static Map<String, Object?> _counterBaseline(Map<String, Object?>? battery) => {
        'process': _processToken,
        'boot': _counter(battery?['boot_count']),
        'elapsed_ms': _counter(battery?['elapsed_realtime_ms']),
        'charge_uah': _counter(battery?['charge_counter_uah']),
        'cpu_ms': _counter(battery?['app_cpu_ms']),
        'tx_bytes': _counter(battery?['app_uid_tx_bytes']),
        'rx_bytes': _counter(battery?['app_uid_rx_bytes']),
      };

  /// Validates one native MetricKit summary. Unknown keys are dropped; any
  /// malformed field rejects the whole payload rather than emitting a guess.
  static Map<String, Object?>? metricKitProperties(Object? raw) {
    if (raw is! Map) return null;
    final start = raw['window_start_ms'];
    final end = raw['window_end_ms'];
    if (start is! int || end is! int || start <= 0 || end <= start || end - start > _metricKitMaxWindowMs) {
      return null;
    }
    final properties = <String, Object?>{'schema_version': 1, 'window_start_ms': start, 'window_end_ms': end};
    for (final field in metricKitFields) {
      final value = raw[field];
      if (value == null) {
        properties[field] = null;
      } else if (value is int && value >= 0) {
        properties[field] = value;
      } else {
        return null;
      }
    }
    for (final field in metricKitExitFields) {
      if (!raw.containsKey(field) || raw[field] == null) continue;
      final value = raw[field];
      if (value is int && value >= 0) {
        properties[field] = value;
      } else {
        return null;
      }
    }
    return properties;
  }

  /// Validates one native MetricKit diagnostic summary against a strict allow-list.
  /// Unknown keys are dropped; malformed required or optional fields reject the item.
  static Map<String, Object?>? metricKitDiagnosticProperties(Object? raw) {
    if (raw is! Map) return null;
    final kind = raw['kind'];
    final start = raw['window_start_ms'];
    final end = raw['window_end_ms'];
    if (kind is! String ||
        !metricKitDiagnosticKinds.contains(kind) ||
        start is! int ||
        end is! int ||
        start <= 0 ||
        end < start ||
        end - start > _metricKitMaxWindowMs) {
      return null;
    }
    final properties = <String, Object?>{
      'schema_version': 1,
      'kind': kind,
      'window_start_ms': start,
      'window_end_ms': end,
    };
    for (final field in _metricKitDiagnosticNonNegativeIntFields) {
      if (!raw.containsKey(field) || raw[field] == null) continue;
      final value = raw[field];
      if (value is int && value >= 0) {
        properties[field] = value;
      } else {
        return null;
      }
    }
    for (final field in _metricKitDiagnosticSignedIntFields) {
      if (!raw.containsKey(field) || raw[field] == null) continue;
      final value = raw[field];
      if (value is int) {
        properties[field] = value;
      } else {
        return null;
      }
    }
    for (final entry in _metricKitDiagnosticBoundedStringFields.entries) {
      if (!raw.containsKey(entry.key) || raw[entry.key] == null) continue;
      final value = raw[entry.key];
      if (value is String && value.isNotEmpty && value.length <= entry.value) {
        properties[entry.key] = value;
      } else {
        return null;
      }
    }
    for (final field in _metricKitDiagnosticBoolFields) {
      if (!raw.containsKey(field) || raw[field] == null) continue;
      final value = raw[field];
      if (value is bool) {
        properties[field] = value;
      } else {
        return null;
      }
    }
    if (raw.containsKey('frames') && raw['frames'] != null) {
      final rawFrames = raw['frames'];
      if (rawFrames is! List) return null;
      final frames = <String>[];
      for (final frame in rawFrames.take(12)) {
        if (frame is! String || frame.isEmpty || frame.length > 96) return null;
        frames.add(frame);
      }
      if (frames.isNotEmpty) properties['frames'] = frames;
    }
    return properties;
  }

  bool get _metricKitAllowed => _consent.value && _persistedConsent && !_disposed && powerTelemetryV2Enabled;

  /// Keeps the native queue inside one consent and account boundary. Collection
  /// is off (and the queue empty) without consent or with the kill switch off.
  /// The queue belongs to the persisted owner fence: a different settled identity
  /// clears it before anything is drained, and so does signing out. A same-account
  /// relaunch keeps payloads MetricKit delivered before Dart started.
  void _syncMetricKit({required bool identityEvent}) {
    if (defaultTargetPlatform != TargetPlatform.iOS || !_started) return;
    final prefs = _prefs;
    final allowed = prefs != null && _metricKitAllowed;
    final consentOff = !_consent.value || !_persistedConsent;
    final fence = _identityFence;
    _metricKitSync = _metricKitSync.then((_) async {
      try {
        if (consentOff || (prefs != null && !allowed)) {
          await _metricKitControl('setMetricKitCollection', false);
          await prefs?.remove(metricKitOwnerKey);
          return;
        }
        if (prefs == null) {
          if (identityEvent) await _metricKitControl('clearMetricKitPayloads');
          return;
        }
        await _metricKitControl('setMetricKitCollection', true);
        if (fence == null) {
          if (identityEvent) {
            await _metricKitControl('clearMetricKitPayloads');
            await prefs.remove(metricKitOwnerKey);
          }
          return;
        }
        if (prefs.getString(metricKitOwnerKey) != fence) {
          await _metricKitControl('clearMetricKitPayloads');
          await prefs.setString(metricKitOwnerKey, fence);
        }
      } on MissingPluginException {
        // A host without the MetricKit bridge has no queue.
      } catch (_) {
        debugPrint('Phone battery telemetry: MetricKit gate unavailable');
      }
    });
  }

  Future<void> _drainMetricKit() async {
    if (_metricKitInFlight || defaultTargetPlatform != TargetPlatform.iOS) return;
    _metricKitInFlight = true;
    try {
      await _metricKitSync;
      if (!_enabled || !_metricKitAllowed || _identityFence == null) return;
      final generation = _generation;
      final identity = _identityFence;
      if (_prefs!.getString(metricKitOwnerKey) != identity) return;
      final payloads = await _readMetricKitPayloads();
      final diagnostics = await _readMetricKitDiagnostics();
      // Payloads taken under a changed identity or withdrawn consent are dropped, never re-attributed.
      if (!_enabled || !_metricKitAllowed || generation != _generation || identity != _identityFence) return;
      if (_prefs!.getString(metricKitOwnerKey) != identity) return;
      if (payloads != null && payloads.isNotEmpty) {
        Map<String, Object?>? newest;
        for (final raw in payloads.take(metricKitMaxPayloads)) {
          final properties = metricKitProperties(raw);
          if (properties == null) continue;
          if (newest == null || (properties['window_end_ms'] as int) > (newest['window_end_ms'] as int)) {
            newest = properties;
          }
        }
        if (newest != null) {
          // At most one daily event per 24h, and never a window at or before the last one sent.
          final nowMs = _now().millisecondsSinceEpoch;
          final last = _record(_prefs!.getString(metricKitLastEmitKey));
          final lastAt = last?['at_ms'];
          final lastWindow = last?['window_end_ms'];
          final windowAllowed = lastWindow is! int || (newest['window_end_ms'] as int) > lastWindow;
          final intervalAllowed =
              lastAt is! int || nowMs - lastAt < 0 || nowMs - lastAt >= metricKitMinInterval.inMilliseconds;
          if (windowAllowed && intervalAllowed) {
            if (await _prefs!.setString(
              metricKitLastEmitKey,
              jsonEncode({'at_ms': nowMs, 'window_end_ms': newest['window_end_ms']}),
            )) {
              if (_enabled && _metricKitAllowed && generation == _generation && identity == _identityFence) {
                _emit(metricKitEventName, newest);
              }
            }
          }
        }
      }
      if (diagnostics != null && diagnostics.isNotEmpty) {
        for (final raw in diagnostics.take(metricKitMaxDiagnostics)) {
          if (!_enabled || !_metricKitAllowed || generation != _generation || identity != _identityFence) return;
          final properties = metricKitDiagnosticProperties(raw);
          if (properties == null) continue;
          _emit(metricKitDiagnosticEventName, properties);
        }
      }
    } on MissingPluginException {
      // A host without the MetricKit bridge has nothing to drain.
    } catch (_) {
      debugPrint('Phone battery telemetry: MetricKit payloads unavailable');
    } finally {
      _metricKitInFlight = false;
    }
  }

  Future<void> _write(Future<void> Function() action) {
    final next = _writes == null ? action() : _writes!.then((_) => action());
    _writes = next.catchError((Object _) {});
    return next;
  }

  Future<void> _clearBaseline() => _write(() async {
        final prefs = _prefs;
        if (prefs == null) return;
        await prefs.remove(snapshotKey);
        await prefs.remove(lastSampleKey);
      });

  void _invalidateBaseline({required bool identityChanged}) {
    _generation++;
    _previous = null;
    _identityChanged = identityChanged;
    _foregroundCoverage = false;
    _foregroundMs = 0;
    _intervalClockInvalid = false;
    _clockWallMs = _usesAndroidElapsed ? null : _now().millisecondsSinceEpoch;
    _clockElapsedMs = _usesAndroidElapsed ? null : _monotonicMs();
    _foregroundSinceMs = _state == AppLifecycleState.resumed ? _clockElapsedMs : null;
    _chargingObservedAtMs = null;
    unawaited(
      _clearBaseline().catchError((Object _) {
        debugPrint('Phone battery telemetry: baseline cleanup unavailable');
      }),
    );
  }

  void _onIdentityChanged() {
    _invalidateBaseline(identityChanged: true);
    _syncMetricKit(identityEvent: true);
  }

  void _onConsentChanged() {
    _consentGeneration++;
    _persistedConsent = _consent.value;
    _invalidateBaseline(identityChanged: false);
    _syncMetricKit(identityEvent: false);
    _updateTimer();
  }

  void _updateTimer() {
    _timer?.cancel();
    _timer = null;
    if (!_enabled || _state != AppLifecycleState.resumed) return;
    _timer = Timer.periodic(foregroundInterval, (_) {
      if (!_enabled || _state != AppLifecycleState.resumed) {
        _timer?.cancel();
        _timer = null;
        return;
      }
      unawaited(_sample(PhoneBatterySamplingTrigger.timerForeground));
    });
  }

  // Observe every transition, including background spans. Wall time is only
  // trustworthy when it agrees with the continuously running elapsed clock.
  void _observeClocks(int wallMs, int elapsedMs) {
    final priorWall = _clockWallMs;
    final priorElapsed = _clockElapsedMs;
    if (priorWall != null && priorElapsed != null) {
      final wallDelta = wallMs - priorWall;
      final elapsedDelta = elapsedMs - priorElapsed;
      if (wallDelta < 0 || elapsedDelta < 0 || (wallDelta - elapsedDelta).abs() > clockSkewTolerance.inMilliseconds) {
        _intervalClockInvalid = true;
        _clockInvalidGeneration++;
      }
      if (_foregroundSinceMs != null && elapsedDelta >= 0) {
        _foregroundMs += elapsedDelta;
      }
    }
    _clockWallMs = wallMs;
    _clockElapsedMs = elapsedMs;
    if (_foregroundSinceMs != null) _foregroundSinceMs = elapsedMs;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (_usesAndroidElapsed && _enabled) {
      // Android Stopwatch excludes suspend. Read the existing snapshot even for
      // throttled transitions so a wall-clock rollback cannot hide between samples.
      final generation = _generation;
      final observation = () async {
        try {
          final battery = await _readBattery();
          return (wall: _now().millisecondsSinceEpoch, elapsed: _snapshotElapsed(battery));
        } catch (_) {
          return null;
        }
      }();
      _clockTransitions = _clockTransitions.then((_) async {
        try {
          final clock = await observation;
          if (_disposed || generation != _generation) return;
          if (clock == null) throw StateError('Android elapsed clock unavailable');
          _observeClocks(clock.wall, clock.elapsed);
          _foregroundSinceMs = state == AppLifecycleState.resumed ? clock.elapsed : null;
        } catch (_) {
          // Never substitute the suspend-exclusive Stopwatch for a missing read.
          if (_disposed || generation != _generation) return;
          _intervalClockInvalid = true;
          _clockInvalidGeneration++;
          _clockWallMs = null;
          _clockElapsedMs = null;
          _foregroundSinceMs = null;
        }
      });
    } else if (!_usesAndroidElapsed) {
      final atMs = _now().millisecondsSinceEpoch;
      final elapsedMs = _monotonicMs();
      _observeClocks(atMs, elapsedMs);
      _foregroundSinceMs = state == AppLifecycleState.resumed ? elapsedMs : null;
    }
    _state = state;
    _updateTimer();
    if (_prefs == null) return;
    if (state == AppLifecycleState.resumed) {
      _syncMetricKit(identityEvent: false);
      unawaited(_drainMetricKit());
      if (!_backgrounded) return;
      _backgrounded = false;
      unawaited(_sample(PhoneBatterySamplingTrigger.lifecycleForeground));
    } else if (state == AppLifecycleState.hidden || state == AppLifecycleState.paused) {
      if (_backgrounded) return;
      _backgrounded = true;
      unawaited(_sample(PhoneBatterySamplingTrigger.lifecycleBackground));
    }
  }

  /// May be called by an already delivered *phone* charging callback. Endpoints
  /// never call this. No callback observed means null, never continuous coverage.
  void recordPassiveCharging(bool charging) {
    if (_enabled && charging && _previous != null) _chargingObservedAtMs = _now().millisecondsSinceEpoch;
  }

  static String? _thermalState(Object? value) => const {
        'nominal',
        'fair',
        'serious',
        'critical',
        'none',
        'light',
        'moderate',
        'severe',
        'emergency',
        'shutdown',
      }.contains(value)
          ? value as String
          : null;

  Future<double?> _observeBuild(String? build, int atMs) async {
    if (build == null || build.isEmpty || build == 'unknown') return null;
    double? seconds;
    await _write(() async {
      final old = _record(_prefs!.getString(buildFirstRunKey));
      final first = old?['build'] == build && old?['first_ms'] is int ? old!['first_ms'] as int : atMs;
      // A high-water mark keeps age monotone even across wall-clock rollback.
      final priorHigh = old?['build'] == build && old?['high_ms'] is int ? old!['high_ms'] as int : first;
      final high = atMs > priorHigh ? atMs : priorHigh;
      if (!await _prefs!.setString(
        buildFirstRunKey,
        jsonEncode({'build': build, 'first_ms': first, 'high_ms': high}),
      )) {
        return;
      }
      seconds = (high - first) / 1000.0;
    });
    return seconds;
  }

  Future<void> _sample(PhoneBatterySamplingTrigger trigger) async {
    if (!_enabled || _inFlight) return;
    _inFlight = true;
    final generation = _generation;
    final identity = _identityFence;
    try {
      await _clockTransitions;
      if (!_enabled || generation != _generation || identity != _identityFence) return;
      final throttleMs = _prefs!.getInt(lastSampleKey);
      final throttleElapsed = throttleMs == null ? null : _now().millisecondsSinceEpoch - throttleMs;
      // Preserve the original five-minute throttle, including backwards jumps.
      if (throttleElapsed != null && throttleElapsed < minimumInterval.inMilliseconds) return;
      final build = await _observedBuild();
      final battery = await _readBattery();
      final atMs = _now().millisecondsSinceEpoch;
      if (!_enabled || generation != _generation || identity != _identityFence) return;
      final level = battery?['battery_level'];
      final charging = battery?['battery_charging'];
      if (level is! int || level < 0 || level > 100 || charging is! bool) {
        debugPrint('Phone battery telemetry: battery snapshot unknown');
        return;
      }
      final previous = _previous;
      final previousMs = previous?['at_ms'] as int?;
      final elapsedMs = previousMs == null ? null : atMs - previousMs;
      final referenceMs = _snapshotElapsed(battery);
      _observeClocks(atMs, referenceMs);
      if (_usesAndroidElapsed) {
        _foregroundSinceMs = _state == AppLifecycleState.resumed ? referenceMs : null;
      }
      final clockGenerationAtSample = _clockInvalidGeneration;
      final clockInvalid = elapsedMs != null && (elapsedMs <= 0 || _intervalClockInvalid);
      final validity = _identityChanged
          ? 'identity_changed'
          : previous == null
              ? 'no_baseline'
              : clockInvalid
                  ? 'clock_invalid'
                  : build == null || previous['build'] == null
                      ? 'no_baseline'
                      : previous['build'] == build
                          ? 'same_build'
                          : 'build_changed';
      final foregroundMsAtSample = _foregroundMs;
      final foregroundSeconds =
          previous != null && _foregroundCoverage && !clockInvalid ? _foregroundMs / 1000.0 : null;
      final chargingObserved = previousMs != null &&
          _chargingObservedAtMs != null &&
          _chargingObservedAtMs! > previousMs &&
          _chargingObservedAtMs! < atMs;
      final capture = _captureContext();
      final lifecycle = _state.name;
      final buildAge = await _observeBuild(build, atMs);
      final intervalCounters = _intervalCounters(
        previous,
        battery,
        charging: charging,
        chargingObserved: chargingObserved,
      );
      final next = {
        'identity': identity,
        'at_ms': atMs,
        'level': level,
        'charging': charging,
        'build': build,
        ..._counterBaseline(battery),
      };
      var persisted = false;
      await _write(() async {
        if (!_enabled || generation != _generation || identity != _identityFence) return;
        if (identity != null && !await _prefs!.setString(snapshotKey, jsonEncode(next))) return;
        persisted = await _prefs!.setInt(lastSampleKey, atMs);
      });
      if (!persisted || !_enabled || generation != _generation || identity != _identityFence) return;
      _emit(eventName, {
        'schema_version': 2,
        'battery_level': level,
        'battery_charging': charging,
        if (throttleMs != null && atMs >= throttleMs) 'seconds_since_previous_sample': (atMs - throttleMs) / 1000.0,
        'sampling_trigger': trigger.wireName,
        if (battery?['os_battery_saver'] is bool) 'os_battery_saver': battery!['os_battery_saver'],
        'battery_sample_at_ms': atMs,
        'previous_battery_sample_at_ms': previousMs,
        'previous_battery_level': previous?['level'],
        'previous_battery_charging': previous?['charging'],
        'previous_battery_observation_build': previous?['build'],
        'battery_interval_seconds': elapsedMs != null && elapsedMs > 0 ? elapsedMs / 1000.0 : null,
        'battery_interval_validity': validity,
        'battery_observation_build': build,
        'foreground_seconds_in_interval': foregroundSeconds,
        'app_lifecycle': lifecycle,
        'capture_source': capture.source,
        'capture_mode': capture.mode,
        'seconds_since_build_first_run': buildAge,
        'thermal_state': _thermalState(battery?['thermal_state']),
        'charging_observed_in_interval': chargingObserved ? true : null,
        ...intervalCounters,
      });
      _previous = identity == null ? null : next;
      _identityChanged = false;
      // Retain lifecycle/callback observations arriving while persistence awaits.
      _foregroundMs -= foregroundMsAtSample;
      _intervalClockInvalid = _clockInvalidGeneration != clockGenerationAtSample;
      _foregroundCoverage = true;
      if (_chargingObservedAtMs != null && _chargingObservedAtMs! <= atMs) _chargingObservedAtMs = null;
    } catch (_) {
      debugPrint('Phone battery telemetry: sample unavailable');
    } finally {
      _inFlight = false;
    }
  }

  void dispose() {
    _disposed = true;
    _timer?.cancel();
    _timer = null;
    if (_started) {
      WidgetsBinding.instance.removeObserver(this);
      _consent.removeListener(_onConsentChanged);
      _identityChanges.removeListener(_onIdentityChanged);
    }
  }
}
