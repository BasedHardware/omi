// Derives the two capture-stall conditions on-device and keeps the state that
// outlives a process: the progress clock and the per-day record the daily event
// reads (SCA-6567). Nothing here starts a timer, a wakeup, a poll or a request;
// it only runs when a caller hands it a fresh observation.

import 'dart:async';
import 'dart:collection';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/capture_stall_day_record.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Which queue has stopped moving. The wire value is the enum name.
enum CaptureStallKind {
  phone,
  device;

  static CaptureStallKind? fromWire(String? wire) => switch (wire) {
        'phone' => phone,
        'device' => device,
        _ => null,
      };
}

/// Where `capture-stall-nudge-v1` puts this install. `off` is today's behaviour.
enum CaptureStallVariant { live, shadow, off }

/// The flag store's answer for this install. [resolved] is false when no store
/// answered and the default decided: such an install is never a measured one.
class CaptureStallTreatment {
  const CaptureStallTreatment(this.variant, {required this.resolved});

  final CaptureStallVariant variant;
  final bool resolved;

  /// Value for `capture_stall_variant`: `unresolved` keeps a flagless install out
  /// of the shadow read.
  String get wire => resolved ? variant.name : 'unresolved';
}

/// One flag, three states, read from the flag store already on the device. The
/// store holds one variant per key, so a rule that exists but does not admit
/// this account is the non-live remainder of a ramp and stays in `shadow`; no
/// answer at all (no rule, tracking off, unreadable) is the default-on case.
/// A failed or unreadable read keeps the last variant the store did answer.
class CaptureStallNudgePolicy {
  static const String variantFlag = 'capture-stall-nudge-v1';

  @visibleForTesting
  static CaptureStallTreatment? lastResolved;

  static int _lastResolvedEpoch = -1;

  static Future<CaptureStallTreatment> treatment() async {
    final epoch = AnalyticsManager.identityEpoch;
    final previous = _lastResolvedEpoch == epoch ? lastResolved : null;
    final answer =
        await AnalyticsManager().resolvedFeatureFlagVariant(variantFlag, notAdmitted: CaptureStallVariant.shadow.name);
    final variant = CaptureStallVariant.values.where((v) => v.name == answer).firstOrNull;
    if (variant != null) {
      final treatment = CaptureStallTreatment(variant, resolved: true);
      lastResolved = treatment;
      _lastResolvedEpoch = epoch;
      return treatment;
    }
    return previous ?? const CaptureStallTreatment(CaptureStallVariant.live, resolved: false);
  }
}

/// A phone-queue row, with the fields whose change is forward progress.
class CaptureStallPhoneCandidate {
  const CaptureStallPhoneCandidate({required this.id, required this.status, required this.retryCount});

  final String id;
  final String status;
  final int retryCount;
}

/// Audio still on a capture device: its length and how far the drain reached.
class CaptureStallDeviceWal {
  const CaptureStallDeviceWal({required this.id, required this.seconds, required this.storageOffset});

  final String id;
  final int seconds;
  final int storageOffset;
}

/// What one evaluation may look at. Every field is state the app already holds
/// after a sync-cycle, foreground or connection-change refresh.
class CaptureStallObservation {
  const CaptureStallObservation({
    required this.phoneCandidates,
    required this.phonePendingSeconds,
    required this.phoneHasNetwork,
    required this.onDevice,
    required this.captureDeviceConnected,
  });

  /// Phone-queue rows still moving toward an upload (`_isUploadStallCandidate`).
  final List<CaptureStallPhoneCandidate> phoneCandidates;

  /// Kept-audio seconds across [phoneCandidates].
  final int phonePendingSeconds;

  /// Whether the phone has a network path at all.
  final bool phoneHasNetwork;

  /// Audio still on the capture device (`missingWalsOnDevice`).
  final List<CaptureStallDeviceWal> onDevice;

  /// Kept-audio seconds still on the capture device.
  int get onDeviceSeconds => onDevice.fold<int>(0, (sum, wal) => sum + (wal.seconds > 0 ? wal.seconds : 0));

  /// Whether a capture device is connected. A disconnected device with audio on
  /// it is not a stall: the audio is safe there.
  final bool captureDeviceConnected;
}

/// A condition that is firing: threshold met, zero forward progress for the
/// stall floor.
class CaptureStallReading {
  const CaptureStallReading({required this.since, required this.pendingSeconds});

  /// When the stall was declared; stable while it keeps firing.
  final DateTime since;

  /// Audio the stall holds.
  final int pendingSeconds;
}

enum _QueueStatus { firing, cleared, unobserved }

/// Key-value storage for the progress clock and the day records.
abstract class CaptureStallStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> removeWhere(bool Function(String key) predicate);
}

class _PreferencesCaptureStallStore implements CaptureStallStore {
  const _PreferencesCaptureStallStore();

  static Future<SharedPreferences?> _preferences() async {
    try {
      return await SharedPreferences.getInstance();
    } catch (_) {
      return null;
    }
  }

  @override
  Future<String?> read(String key) async => (await _preferences())?.getString(key);

  @override
  Future<void> write(String key, String value) async => (await _preferences())?.setString(key, value);

  @override
  Future<void> removeWhere(bool Function(String key) predicate) async {
    final preferences = await _preferences();
    if (preferences == null) return;
    for (final key in preferences.getKeys().where(predicate).toList()) {
      await preferences.remove(key);
    }
  }
}

/// The progress clock for one queue: the last observed rows, and when forward
/// progress was last seen. [at] only ever moves forward.
class _ClockTrack {
  _ClockTrack({required this.at, required this.rows});

  int at;
  List<List<Object>> rows;
}

class _QueuedEvaluation {
  _QueuedEvaluation(this.observation, this.treatment, this.completer);

  final CaptureStallObservation observation;
  final CaptureStallTreatment treatment;
  final Completer<Map<CaptureStallKind, CaptureStallReading>> completer;
}

/// The detector itself: one instance per install, shared by the monitor's
/// refreshes and connection changes.
class CaptureStallDetector {
  CaptureStallDetector({
    DateTime Function()? now,
    CaptureStallStore? store,
    bool Function()? recordEnabled,
    int Function()? identityEpoch,
  })  : _now = now ?? DateTime.now,
        _store = store ?? const _PreferencesCaptureStallStore(),
        _recordEnabled = recordEnabled ?? _defaultRecordEnabled,
        _identityEpoch = identityEpoch ?? _defaultIdentityEpoch;

  /// Zero forward progress for this long is a stall. A conservative first
  /// floor above the shipped 2 h monitor, pending an install-level baseline.
  static const Duration stallFloor = Duration(hours: 6);

  static const int phoneMinPendingSeconds = 10 * 60;
  static const int deviceMinPendingSeconds = 30 * 60;

  /// Rows tracked per queue; a longer queue still advances the clock through
  /// upload completions and through the rows it does track.
  static const int maxTrackedRows = 64;

  static const String stateKey = 'capture_stall_state';

  static bool _defaultRecordEnabled() => AnalyticsManager.deviceHealthRecordingEnabled;

  static int _defaultIdentityEpoch() => AnalyticsManager.identityEpoch;

  final DateTime Function() _now;
  final CaptureStallStore _store;
  final bool Function() _recordEnabled;
  final int Function() _identityEpoch;

  Map<CaptureStallKind, _ClockTrack>? _clocks;
  // Open declarations per kind, in epoch milliseconds.
  final Map<CaptureStallKind, int> _declared = {};
  final Map<CaptureStallKind, _QueueStatus> _status = {};
  final Map<String, Map<String, Object?>> _dayRecords = {};
  final Map<String, String> _written = {};
  var _firing = const <CaptureStallKind, CaptureStallReading>{};
  final Queue<_QueuedEvaluation> _queued = Queue();
  bool _evaluating = false;
  Future<void>? _loading;
  Future<void> _writes = Future.value();
  bool _flushing = false;
  bool _flushAgain = false;
  bool _uploadCompleted = false;
  bool _dirty = false;
  // The clock and the rows outlive a process, but time with no observation at
  // all is not evidence: the first evaluation of a process only re-baselines.
  bool _rebaseline = true;
  // Bumped by [forget]: a load or a write pass that began before it stops.
  int _generation = 0;
  int? _loadedEpoch;

  /// The conditions the last evaluation found, with their declaration time.
  Map<CaptureStallKind, CaptureStallReading> get firing => _firing;

  /// Drops in-memory state; the next evaluation reloads what is still this identity's.
  void forget() {
    _generation++;
    _clocks = null;
    _loading = null;
    _declared.clear();
    _status.clear();
    _dayRecords.clear();
    _written.clear();
    _firing = const {};
    _rebaseline = true;
  }

  /// An upload completed since the last evaluation: forward progress for the
  /// phone queue, whichever row it was.
  void noteUploadCompleted() => _uploadCompleted = true;

  /// The reader saw the Home row: marks today's record for every firing condition.
  Future<void> noteShown() async {
    await _ready();
    if (_firing.isEmpty || !_recordEnabled()) return;
    final record = _recordFor(_now());
    if (record['shown'] == true) return;
    record['shown'] = true;
    _flush();
    await _writes;
  }

  /// Resolves when every write an evaluation queued has landed.
  @visibleForTesting
  Future<void> settle() => _writes;

  /// Evaluates both conditions against [observation] and returns what fires.
  /// One evaluation at a time, in call order: a sync refresh and a connection
  /// change can hand over observations at the same moment.
  ///
  /// A call that finds the detector idle runs at once. It must not line up
  /// behind a future an earlier call left behind: a future completes on the
  /// zone it was made in, and callers do not all share one (a widget test
  /// starts a refresh in its fake zone and wakes the sync coordinator in a real
  /// one), so an idle detector that still awaits its last run never returns.
  Future<Map<CaptureStallKind, CaptureStallReading>> evaluate(
    CaptureStallObservation observation,
    CaptureStallTreatment treatment,
  ) {
    if (_evaluating) {
      final completer = Completer<Map<CaptureStallKind, CaptureStallReading>>();
      _queued.add(_QueuedEvaluation(observation, treatment, completer));
      return completer.future;
    }
    return _runEvaluation(observation, treatment);
  }

  Future<Map<CaptureStallKind, CaptureStallReading>> _runEvaluation(
    CaptureStallObservation observation,
    CaptureStallTreatment treatment,
  ) async {
    _evaluating = true;
    try {
      return await _evaluate(observation, treatment);
    } finally {
      _evaluating = false;
      if (_queued.isNotEmpty) {
        final next = _queued.removeFirst();
        unawaited(
          _runEvaluation(next.observation, next.treatment).then(
            next.completer.complete,
            onError: next.completer.completeError,
          ),
        );
      }
    }
  }

  Future<Map<CaptureStallKind, CaptureStallReading>> _evaluate(
    CaptureStallObservation observation,
    CaptureStallTreatment treatment,
  ) async {
    await _ready();
    final now = _now();
    final nowMs = now.millisecondsSinceEpoch;
    final rebaseline = _rebaseline;
    _rebaseline = false;

    final phoneStatus = _phoneStatus(observation);
    final deviceStatus = _deviceStatus(observation);
    final phoneClock = _advance(
      CaptureStallKind.phone,
      reset: phoneStatus != _QueueStatus.firing,
      nowMs: nowMs,
      rows: [
        for (final row in observation.phoneCandidates.take(maxTrackedRows)) [row.id, row.status, row.retryCount],
      ],
      extraProgress: _uploadCompleted,
    );
    final deviceClock = _advance(
      CaptureStallKind.device,
      reset: deviceStatus != _QueueStatus.firing,
      nowMs: nowMs,
      rows: [
        for (final row in observation.onDevice.take(maxTrackedRows)) [row.id, row.seconds, row.storageOffset],
      ],
    );
    _uploadCompleted = false;
    _status[CaptureStallKind.phone] = phoneStatus;
    _status[CaptureStallKind.device] = deviceStatus;

    final next = <CaptureStallKind, CaptureStallReading>{};
    if (rebaseline) {
      // An open declaration stays open: the next evaluation resumes it rather
      // than declaring again.
      _firing = next;
      _dirty = true;
      _flush();
      return next;
    }
    if (phoneStatus == _QueueStatus.firing &&
        observation.phonePendingSeconds >= phoneMinPendingSeconds &&
        nowMs - phoneClock >= stallFloor.inMilliseconds) {
      next[CaptureStallKind.phone] = CaptureStallReading(
        since: _declare(CaptureStallKind.phone, nowMs),
        pendingSeconds: observation.phonePendingSeconds,
      );
    }
    if (deviceStatus == _QueueStatus.firing &&
        observation.onDeviceSeconds >= deviceMinPendingSeconds &&
        nowMs - deviceClock >= stallFloor.inMilliseconds) {
      next[CaptureStallKind.device] = CaptureStallReading(
        since: _declare(CaptureStallKind.device, nowMs),
        pendingSeconds: observation.onDeviceSeconds,
      );
    }
    for (final kind in CaptureStallKind.values) {
      if (!next.containsKey(kind)) _declared.remove(kind);
    }
    _firing = next;
    _dirty = true;
    if (_recordEnabled()) _record(now, nowMs, next, treatment);
    _flush();
    return next;
  }

  _QueueStatus _phoneStatus(CaptureStallObservation observation) {
    if (observation.phoneCandidates.isEmpty) return _QueueStatus.cleared;
    return observation.phoneHasNetwork ? _QueueStatus.firing : _QueueStatus.unobserved;
  }

  _QueueStatus _deviceStatus(CaptureStallObservation observation) {
    if (!observation.captureDeviceConnected) return _QueueStatus.unobserved;
    return observation.onDevice.isEmpty ? _QueueStatus.cleared : _QueueStatus.firing;
  }

  /// Moves one queue's clock. A reset (queue empty, or no path to move it) starts
  /// the clock now, so a queue that reappears owes a full floor of stillness.
  /// Otherwise the clock advances only on observed forward progress: a tracked
  /// row changed status, shrank, had its drain reach further, or left the queue.
  int _advance(
    CaptureStallKind kind, {
    required bool reset,
    required int nowMs,
    required List<List<Object>> rows,
    bool extraProgress = false,
  }) {
    final previous = _clocks![kind]!;
    if (reset || rows.isEmpty) {
      _clocks![kind] = _ClockTrack(at: nowMs, rows: const []);
      return nowMs;
    }
    final currentById = {for (final row in rows) row[0]: row};
    var progressed = extraProgress || previous.rows.isEmpty;
    if (!progressed) {
      for (final prior in previous.rows) {
        final current = currentById[prior[0]];
        if (current == null) {
          progressed = true;
          break;
        }
        progressed = switch (kind) {
          CaptureStallKind.phone => current[1] != prior[1] || current[2] != prior[2],
          CaptureStallKind.device => (current[1] as int) < (prior[1] as int) || (current[2] as int) > (prior[2] as int),
        };
        if (progressed) break;
      }
    }
    final at = progressed ? nowMs : previous.at;
    _clocks![kind] = _ClockTrack(at: at, rows: rows);
    return at;
  }

  DateTime _declare(CaptureStallKind kind, int nowMs) => DateTime.fromMillisecondsSinceEpoch(_declared[kind] ??= nowMs);

  // ---- day records -------------------------------------------------------

  Map<String, Object?> _recordFor(DateTime moment) {
    final key = CaptureStallDayRecord.dayKey(moment);
    return _dayRecords[key] ??= {CaptureStallDayRecord.epochKey: _identityEpoch(), 'kinds': <String, Object?>{}};
  }

  /// Keeps today's record and every open declaration's record up to date:
  /// today gets the variant and anything firing; each open record learns
  /// whether its stall cleared, or was still holding 24 h after it began.
  void _record(
    DateTime now,
    int nowMs,
    Map<CaptureStallKind, CaptureStallReading> firing,
    CaptureStallTreatment treatment,
  ) {
    final today = _recordFor(now);
    today['variant'] = treatment.wire;
    final todayKinds = today['kinds'] as Map<String, Object?>;
    for (final entry in firing.entries) {
      final since = entry.value.since.millisecondsSinceEpoch;
      final open = todayKinds[entry.key.name];
      if (open is! Map || open['since'] != since) {
        todayKinds[entry.key.name] = <String, Object?>{'since': since};
      }
    }
    for (final record in _dayRecords.values) {
      final kinds = record['kinds'];
      if (kinds is! Map) continue;
      for (final kind in CaptureStallKind.values) {
        final entry = kinds[kind.name];
        if (entry is! Map) continue;
        final since = entry['since'];
        if (since is! int) continue;
        // Only the declaration this entry holds says how that stall ended: a
        // later one on the same queue is another stall.
        if (firing[kind]?.since.millisecondsSinceEpoch == since) {
          if (nowMs - since >= CaptureStallDayRecord.clearanceWindow.inMilliseconds) {
            entry['still_24h'] = true;
            record['held_late'] = true;
          }
        } else if (_status[kind] == _QueueStatus.cleared) {
          final clearedAt = entry.putIfAbsent('cleared_at', () => nowMs);
          if (clearedAt - since >= CaptureStallDayRecord.clearanceWindow.inMilliseconds) {
            record['held_late'] = true;
          }
        }
      }
    }
  }

  /// The state an evaluation may use: loaded, and this identity's. A retired
  /// identity's clock and records are dropped and loaded again, never reused.
  Future<void> _ready() async {
    if (_clocks != null && _loadedEpoch == _identityEpoch()) return;
    while (true) {
      final generation = _generation;
      await _load();
      if (generation != _generation) continue;
      if (_loadedEpoch == _identityEpoch()) return;
      forget();
    }
  }

  /// Loads this identity's clock, open declarations and the day records that
  /// can still change. An unreadable state starts every clock now.
  Future<void> _load() {
    return _loading ??= () async {
      final generation = _generation;
      final epoch = _identityEpoch();
      final now = _now();
      var clocks = {
        for (final kind in CaptureStallKind.values) kind: _ClockTrack(at: now.millisecondsSinceEpoch, rows: const []),
      };
      try {
        final raw = await _store.read(stateKey);
        if (generation != _generation) return;
        final state = raw == null ? null : jsonDecode(raw);
        if (state is Map && state[CaptureStallDayRecord.epochKey] == epoch) {
          clocks = {
            for (final kind in CaptureStallKind.values) kind: _trackFrom(state[kind.name]) ?? clocks[kind]!,
          };
          final declared = state['declared'];
          if (declared is Map) {
            for (final entry in declared.entries) {
              final kind = CaptureStallKind.fromWire(entry.key);
              if (kind != null && entry.value is int) _declared[kind] = entry.value as int;
            }
          }
        }
        // The daily event reads a day after it ends, so the last week's records
        // can still learn how their stall ended; today's survives a restart.
        for (var daysAgo = 0; daysAgo < CaptureStallDayRecord.keepDays; daysAgo++) {
          final key = CaptureStallDayRecord.dayKey(DateTime(now.year, now.month, now.day - daysAgo));
          final raw = await _store.read(key);
          if (generation != _generation) return;
          if (raw == null) continue;
          final record = jsonDecode(raw);
          if (record is Map<String, Object?> &&
              record[CaptureStallDayRecord.epochKey] == epoch &&
              record['kinds'] is Map) {
            _dayRecords[key] = record;
            _written[key] = jsonEncode(record);
          }
        }
      } catch (_) {
        // Unreadable state starts every clock now: never a stall by itself.
      }
      if (generation != _generation) return;
      _loadedEpoch = epoch;
      _clocks = clocks;
      await _prune();
    }();
  }

  /// Day records live as long as the daily event's catch-up window.
  Future<void> _prune() async {
    final now = _now();
    const prefix = CaptureStallDayRecord.dayKeyPrefix;
    final cutoff =
        CaptureStallDayRecord.dayKey(DateTime(now.year, now.month, now.day - CaptureStallDayRecord.keepDays));
    try {
      await _store.removeWhere((key) {
        if (!key.startsWith(prefix)) return false;
        return key.substring(prefix.length).compareTo(cutoff.substring(prefix.length)) < 0;
      });
    } catch (_) {
      // A failed prune leaves an old key behind; nothing reads it.
    }
  }

  _ClockTrack? _trackFrom(Object? value) {
    if (value is! Map || value['at'] is! int || value['rows'] is! List) return null;
    return _ClockTrack(
      at: value['at'] as int,
      rows: [
        for (final row in value['rows'] as List)
          if (row is List && row.length == 3) [row[0], row[1], row[2]],
      ],
    );
  }

  String _stateJson() => jsonEncode({
        CaptureStallDayRecord.epochKey: _identityEpoch(),
        for (final kind in CaptureStallKind.values) kind.name: {'at': _clocks![kind]!.at, 'rows': _clocks![kind]!.rows},
        'declared': {for (final entry in _declared.entries) entry.key.name: entry.value},
      });

  /// Serialises writes with no timer: one write pass in flight, and one more
  /// for whatever changed while it ran.
  void _flush() {
    if (_flushing) {
      _flushAgain = true;
      return;
    }
    _flushing = true;
    final generation = _generation;
    _writes = _writes.catchError((Object _) {}).then((_) async {
      try {
        do {
          if (_stale(generation)) break;
          _flushAgain = false;
          if (_dirty && _clocks != null) {
            _dirty = false;
            final state = _stateJson();
            if (state != _written[stateKey]) {
              await _store.write(stateKey, state);
              _written[stateKey] = state;
            }
          }
          for (final key in _dayRecords.keys.toList()) {
            if (_stale(generation)) break;
            final record = _dayRecords[key];
            if (record == null) continue;
            final json = jsonEncode(record);
            if (json == _written[key]) continue;
            await _store.write(key, json);
            _written[key] = json;
          }
        } while (_flushAgain);
      } catch (_) {
        // Storage is best effort: the in-memory clock still holds this session.
      } finally {
        _flushing = false;
      }
      if (_stale(generation)) forget();
      // A change that arrived while this pass was stepping aside is not lost.
      if (_flushAgain) _flush();
    });
  }

  /// Whether a pass began before a [forget], or under an identity since retired.
  bool _stale(int generation) => generation != _generation || _loadedEpoch != _identityEpoch();
}
