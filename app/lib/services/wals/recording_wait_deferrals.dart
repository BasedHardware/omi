import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:omi/backend/preferences.dart';
import 'package:path/path.dart' as path;

/// Paces repeat custody probes for one recording. The WAL ledger owns audio and
/// acknowledgment. This state only controls when the gate can send another POST.
class RecordingWaitDeferrals {
  RecordingWaitDeferrals(this._now, {bool persist = false}) : _prefs = persist ? SharedPreferencesUtil() : null;

  static const defaultWaitSeconds = 30;
  static const maxServerWaitSeconds = 1800;
  static const _maxBaseSeconds = 24 * 60 * 60;
  static const _parkAfter = Duration(hours: 72);
  static const _parked = -1;
  static const _prefKey = 'recordingCustodyWaitsV2';

  final DateTime Function() _now;
  final SharedPreferencesUtil? _prefs;
  final _random = Random();
  final Map<String, _Wait> _waits = {};
  int _maxDeadlineMs = 0;
  bool _hasParked = false;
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
    return _hasParked || _now().millisecondsSinceEpoch < _maxDeadlineMs;
  }

  bool isParked(String? key) {
    if (key == null) return false;
    _loadOwner();
    return _hasParked && _waits[_storageKey(key)]?.deadlineMs == _parked;
  }

  /// Ticks when parks change or an owner's saved waits finish loading for [loadedParked].
  final parkRevision = ValueNotifier<int>(0);
  String? _warming;

  /// For builds: answers from the signed-in owner's already loaded waits, or null while they
  /// load off the frame (a large map off this isolate). The gate's own reads still load in line.
  bool? loadedParked(String? key) {
    final prefs = _prefs;
    if (prefs != null && _owner != prefs.uid) {
      _warm(prefs);
      return null;
    }
    return isParked(key);
  }

  void _warm(SharedPreferencesUtil prefs) {
    final owner = prefs.uid;
    if (owner.isEmpty) return _install(owner, null);
    if (_warming == owner) return;
    _warming = owner;
    final raw = _savedRaw(prefs, owner);
    final now = _now().millisecondsSinceEpoch;
    final pending =
        raw.length > 16 * 1024 ? _decodeOff(raw, owner, now) : Future.microtask(() => _decode(raw, owner, now));
    unawaited(pending.then((waits) {
      if (_warming == owner) _warming = null;
      // The gate loaded in line meanwhile, or the account changed: its own state stands.
      if (_owner == owner || prefs.uid != owner) return;
      _install(owner, waits);
      parkRevision.value++;
    }, onError: (_) {
      if (_warming == owner) _warming = null;
    }));
  }

  static Future<Map<String, _Wait>?> _decodeOff(String raw, String owner, int now) =>
      compute(_decodeMessage, (raw: raw, owner: owner, now: now));

  static Map<String, _Wait>? _decodeMessage(({String raw, String owner, int now}) m) => _decode(m.raw, m.owner, m.now);

  bool isWaiting(String? key) {
    if (key == null) return false;
    _loadOwner();
    if (_waits.isEmpty) return false;
    final now = _now().millisecondsSinceEpoch;
    if (!_hasParked && now >= _maxDeadlineMs) return false;
    final deadline = _waits[_storageKey(key)]?.deadlineMs;
    return deadline != null && (deadline == _parked || deadline > now && deadline - now <= _maxBaseSeconds * 1000);
  }

  /// Only a fresh refusal after 72 hours parks a file. Time spent offline
  /// alone must never strand a WAL. A group hold never parks unsent siblings.
  Future<void> defer(Set<String> keys, int? retryAfterSeconds, {int? recordingWaitSeconds, bool park = false}) async {
    if (keys.isEmpty) return;
    _loadOwner();
    final now = _now().millisecondsSinceEpoch;
    final seconds = max(retryAfterSeconds ?? 0, recordingWaitSeconds ?? 0);
    final hint = seconds <= 0 ? defaultWaitSeconds : min(seconds, _maxBaseSeconds);
    for (final key in keys) {
      final id = _storageKey(key);
      final previous = _waits[id];
      final first = min(now, previous?.firstMs ?? now);
      final base = min(_maxBaseSeconds, max(hint, (previous?.baseSeconds ?? 0) * 2));
      final jitter = base >= maxServerWaitSeconds ? 0 : min(_maxBaseSeconds - base, base ~/ 4);
      final parked = !key.startsWith('group:') && (park || now - first >= _parkAfter.inMilliseconds);
      _waits[id] = (
        deadlineMs: parked ? _parked : now + (base + _random.nextInt(jitter + 1)) * 1000,
        baseSeconds: base,
        firstMs: first,
      );
    }
    _recomputeMaxDeadline();
    if (_hasParked) parkRevision.value++;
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
      final hadParked = _hasParked;
      _recomputeMaxDeadline();
      if (hadParked) parkRevision.value++;
      await _save();
    }
  }

  void _recomputeMaxDeadline() {
    var maxDeadline = 0;
    for (final wait in _waits.values) {
      if (wait.deadlineMs > maxDeadline) maxDeadline = wait.deadlineMs;
    }
    _maxDeadlineMs = maxDeadline;
    _hasParked = _waits.values.any((wait) => wait.deadlineMs == _parked);
  }

  String _ownerKey(String owner) => '$_prefKey.${_storageKey(owner)}';

  void _loadOwner() {
    final prefs = _prefs;
    if (prefs == null) return;
    final owner = prefs.uid;
    if (_owner == owner) return;
    _install(owner, owner.isEmpty ? null : _decode(_savedRaw(prefs, owner), owner, _now().millisecondsSinceEpoch));
  }

  String _savedRaw(SharedPreferencesUtil prefs, String owner) {
    final saved = prefs.getString(_ownerKey(owner));
    return saved.isEmpty ? prefs.getString(_prefKey) : saved;
  }

  void _install(String owner, Map<String, _Wait>? waits) {
    _owner = owner;
    _waits
      ..clear()
      ..addAll(waits ?? const {});
    _recomputeMaxDeadline();
  }

  static Map<String, _Wait>? _decode(String raw, String owner, int now) {
    if (raw.isEmpty) return null;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map || decoded['owner'] != owner) return null;
      final waits = decoded['waits'];
      if (waits is! Map<String, dynamic>) return null;
      final result = <String, _Wait>{};
      for (final entry in waits.entries) {
        final value = entry.value;
        if (value is List && (value.length == 2 || value.length == 3) && value.every((v) => v is int)) {
          final deadline = value[0] as int;
          final base = value[1] as int;
          final first = value.length == 3 ? value[2] as int : now;
          if (base > 0 &&
              base <= _maxBaseSeconds &&
              first > 0 &&
              first <= now &&
              (deadline == _parked || deadline > 0 && deadline - now <= _maxBaseSeconds * 1000)) {
            result[entry.key] = (deadlineMs: deadline, baseSeconds: base, firstMs: first);
          }
        }
      }
      return result;
    } on FormatException {
      // Corrupt pacing metadata expires independently of the audio ledger.
      return null;
    }
  }

  Future<void> _save() async {
    final prefs = _prefs;
    final owner = _owner;
    if (prefs == null || owner == null || owner.isEmpty) return;
    try {
      await prefs.saveString(
        _ownerKey(owner),
        jsonEncode({
          'owner': owner,
          'waits': {
            for (final entry in _waits.entries)
              entry.key: [entry.value.deadlineMs, entry.value.baseSeconds, entry.value.firstMs]
          },
        }),
      );
    } catch (_) {
      // Keep pacing in memory when storage is unavailable.
    }
  }
}

typedef _Wait = ({int deadlineMs, int baseSeconds, int firstMs});
