import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:omi/backend/preferences.dart';
import 'package:path/path.dart' as path;

/// Paces repeat custody probes for one recording. The WAL ledger owns audio and
/// acknowledgment. This state only controls when the gate can send another POST.
class RecordingWaitDeferrals {
  RecordingWaitDeferrals(this._now, {bool persist = false}) : _prefs = persist ? SharedPreferencesUtil() : null;

  static const defaultWaitSeconds = 30;
  static const _maxLocalWaitSeconds = 300;
  static const maxServerWaitSeconds = 1800;
  static const _dailyRetrySeconds = Duration.secondsPerDay;
  static const _maxBaseSeconds = 240; // Leave room for jitter even at the cap.
  static const _streakRetention = Duration(minutes: 30);
  static const _prefKey = 'recordingCustodyWaitsV2';

  final DateTime Function() _now;
  final SharedPreferencesUtil? _prefs;
  final _random = Random();
  final Map<String, ({int deadlineMs, int baseSeconds})> _waits = {};
  int _maxDeadlineMs = 0;
  String? _owner;

  static final _storageKeys = <String, String>{};

  static String? key({String? recordingGroup, String? filePath}) {
    if (recordingGroup != null) return 'group:$recordingGroup';
    // The server can resolve a recording using its audio interval. Keep that
    // fallback local to the WALs sent in the refusal, without pausing imports.
    if (filePath != null && filePath.isNotEmpty) return 'wal:${path.basename(filePath)}';
    return null;
  }

  // An upload group can include location. Keep raw group identity out of prefs.
  static String _storageKey(String key) {
    final known = _storageKeys[key];
    if (known != null) return known;
    if (_storageKeys.length >= 8192) _storageKeys.clear();
    return _storageKeys[key] = sha256.convert(utf8.encode(key)).toString();
  }

  bool get hasActiveWaits {
    _loadOwner();
    return _waits.isNotEmpty && _now().millisecondsSinceEpoch < _maxDeadlineMs;
  }

  bool isWaiting(String? key) {
    if (key == null) return false;
    _loadOwner();
    if (_waits.isEmpty) return false;
    final now = _now().millisecondsSinceEpoch;
    if (now >= _maxDeadlineMs) return false;
    final wait = _waits[_storageKey(key)];
    return wait != null && wait.deadlineMs > now && _validDeadline(wait.deadlineMs, wait.baseSeconds, now);
  }

  // A daily wait covers only files in the refused request, even in a shared recording.
  bool isDailyRetryWaiting(String? filePath) {
    final fileKey = key(filePath: filePath);
    return fileKey != null && isWaiting(fileKey) && _waits[_storageKey(fileKey)]?.baseSeconds == _dailyRetrySeconds;
  }

  Future<void> deferDailyRetry(Iterable<String> paths) {
    _loadOwner();
    final now = _now().millisecondsSinceEpoch;
    _waits.removeWhere((_, wait) => !_validDeadline(wait.deadlineMs, wait.baseSeconds, now));
    final deadline = now + _dailyRetrySeconds * 1000;
    for (final path in paths) {
      final fileKey = key(filePath: path);
      if (fileKey != null) _waits[_storageKey(fileKey)] = (deadlineMs: deadline, baseSeconds: _dailyRetrySeconds);
    }
    _recomputeMaxDeadline();
    return _save();
  }

  Future<void> defer(Set<String> keys, int? retryAfterSeconds, {int? recordingWaitSeconds}) async {
    if (keys.isEmpty) return;
    _loadOwner();
    final now = _now().millisecondsSinceEpoch;
    _waits.removeWhere((_, wait) => !_validDeadline(wait.deadlineMs, wait.baseSeconds, now));
    final seconds = recordingWaitSeconds ?? retryAfterSeconds;
    final hintLimit = recordingWaitSeconds != null ? maxServerWaitSeconds : _maxLocalWaitSeconds;
    final hint = (seconds == null || seconds <= 0) ? defaultWaitSeconds : min(seconds, hintLimit);
    final storageKeys = keys.map(_storageKey).toList();
    final previousBase = storageKeys.fold(0, (base, key) => max(base, _waits[key]?.baseSeconds ?? 0));
    final base = max(hint, min(_maxBaseSeconds, previousBase * 2));
    // A long server hint is already above the local backoff and jitter window.
    final jitter = min(max(_maxLocalWaitSeconds, hint) - base, max(1, base ~/ 4));
    final deadline = now + (base + _random.nextInt(jitter + 1)) * 1000;
    for (final key in storageKeys) {
      _waits[key] = (deadlineMs: deadline, baseSeconds: base);
    }
    _recomputeMaxDeadline();
    await _save();
  }

  Future<void> clear(Set<String> keys) async {
    if (keys.isEmpty) return;
    _loadOwner();
    if (_waits.isEmpty) return;
    var changed = false;
    for (final key in keys) {
      if (_waits.remove(_storageKey(key)) != null) changed = true;
    }
    if (changed) {
      _recomputeMaxDeadline();
      await _save();
    }
  }

  void _recomputeMaxDeadline() {
    var maxDeadline = 0;
    for (final wait in _waits.values) {
      if (wait.deadlineMs > maxDeadline) maxDeadline = wait.deadlineMs;
    }
    _maxDeadlineMs = maxDeadline;
  }

  bool _validDeadline(int deadline, int base, int now) {
    // An expired daily wait must not inflate the backoff of a later 503.
    if (base == _dailyRetrySeconds) return deadline > now && deadline - now <= _dailyRetrySeconds * 1000;
    return deadline >= now - _streakRetention.inMilliseconds &&
        deadline - now <= max(_maxLocalWaitSeconds, base) * 1000;
  }

  void _loadOwner() {
    final prefs = _prefs;
    if (prefs == null) return;
    final owner = prefs.uid;
    if (_owner == owner) return;
    _owner = owner;
    _waits.clear();
    _maxDeadlineMs = 0;
    if (owner.isEmpty) return;
    final raw = prefs.getString(_prefKey);
    if (raw.isEmpty) return;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map || decoded['owner'] != owner) return;
      final waits = decoded['waits'];
      if (waits is! Map<String, dynamic>) return;
      final now = _now().millisecondsSinceEpoch;
      for (final entry in waits.entries) {
        final value = entry.value;
        if (value is List && value.length == 2 && value[0] is int && value[1] is int) {
          final deadline = value[0] as int;
          final base = value[1] as int;
          if (base > 0 &&
              (base <= maxServerWaitSeconds || base == _dailyRetrySeconds) &&
              _validDeadline(deadline, base, now)) {
            _waits[entry.key] = (deadlineMs: deadline, baseSeconds: base);
            if (deadline > _maxDeadlineMs) _maxDeadlineMs = deadline;
          }
        }
      }
    } on FormatException {
      // Corrupt pacing metadata expires independently of the audio ledger.
    }
  }

  Future<void> _save() async {
    final prefs = _prefs;
    final owner = _owner;
    if (prefs == null || owner == null || owner.isEmpty) return;
    try {
      await prefs.saveString(
        _prefKey,
        jsonEncode({
          'owner': owner,
          'waits': {
            for (final entry in _waits.entries) entry.key: [entry.value.deadlineMs, entry.value.baseSeconds]
          },
        }),
      );
    } catch (_) {
      // Keep pacing in memory when storage is unavailable.
    }
  }
}
