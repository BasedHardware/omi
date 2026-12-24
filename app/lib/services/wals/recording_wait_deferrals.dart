import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'package:omi/services/experiments/wal_temporary_503_retry.dart';

import 'package:crypto/crypto.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/recording_park_preferences.dart';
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
  static const _prefKey = recordingWaitsKey;

  /// The wait length stored on a park whose refusal is known, or already confirmed by a check. Any other
  /// length on a park without an account hold came from a build that kept no reason. It lives in the wait
  /// tuple because older builds read it and sign-out keeps it.
  static const _answeredPark = 31;
  static const parkChecksPerBatch = 10;
  static const parkChecksPerDay = 100;
  static const parkCheckGap = Duration(minutes: 15);
  static const parkCheckErrorGap = Duration(hours: 1);
  static const _parkCheckDay = Duration(hours: 24);

  final DateTime Function() _now;
  final SharedPreferencesUtil? _prefs;
  final _random = Random();

  /// Files a 503 refused past 72 hours: moved to the daily retry, or parked when the switch is off.
  void Function(int files, {required bool parked})? onExpired503;
  final Map<String, ({int deadlineMs, int baseSeconds, int firstMs})> _waits = {};
  // Keep the persisted wait tuples readable by clients that predate daily probes.
  final Set<String> _daily = {};
  // Keep only bounded, in-process explanations. No new fields in the upload ledger.
  final _reportedParks = <String, String>{};

  int? Function()? observationEpoch;
  int? _reasonEpoch;

  void _noteReason(String id, String? reason) {
    final epoch = observationEpoch?.call();
    if (_reasonEpoch != epoch) _reportedParks.clear();
    _reasonEpoch = epoch;
    if (epoch == null) return;
    if (_reportedParks.length >= 256) _reportedParks.clear();
    _reportedParks.remove(id);
    if (reason == 'own_key' || reason == 'privacy' || reason == 'account_disabled' || reason == 'temporary_503') {
      _reportedParks[id] = reason!;
    }
  }

  Map<String, String> parkReasons(String owner) => _owner == owner &&
          _ownerSession == _prefs?.accountSession &&
          _reasonEpoch != null &&
          _reasonEpoch == observationEpoch?.call()
      ? Map.of(_reportedParks)
      : const {};

  // Files the server held for the monthly allowance and then failed. An accepted resend clears the
  // wait but not this, so a second failure waits a day too.
  final Set<String> _failedHolds = {};
  // Keep the original -1 deadline for older clients. A missing, malformed
  // or unrecognised tag never turns a permanent park into a retry.
  final Map<String, ({String fingerprint, int nextMs})> _accountHolds = {};

  /// When each batch of checks was reserved, and how many recordings it covered. The last 24 hours only.
  List<({int ms, int count})> _parkChecks = [];
  int _nextParkCheckMs = 0;
  String? _enabledOwner;
  int _revision = 0;
  int get accountRevision => _revision;

  bool confirmAccountSync(String owner, bool enabled) {
    _loadOwner();
    if (owner != _owner || owner.isEmpty || (enabled && owner == _enabledOwner)) return false;
    _revision++;
    _enabledOwner = enabled ? owner : null;
    return enabled && _accountHolds.isNotEmpty;
  }

  bool canResume(String owner, int revision) {
    _loadOwner();
    return owner == _enabledOwner && owner == _owner && _revision == revision;
  }

  bool _due(String id) =>
      _enabledOwner != null &&
      _accountHolds.containsKey(id) &&
      _accountHolds[id]!.nextMs <= _now().millisecondsSinceEpoch;

  /// Reserve a bounded metadata check. Keep the actual park until an upload
  /// succeeds, including across timeouts, account changes and process restarts.
  Future<bool> reserveAccountCheck(Map<String, String> fingerprints) async {
    _loadOwner();
    final next = _now().add(const Duration(minutes: 15)).millisecondsSinceEpoch;
    var matched = fingerprints.isNotEmpty;
    for (final entry in fingerprints.entries) {
      final id = _storageKey(entry.key);
      final hold = _accountHolds[id];
      if (hold == null || !_due(id)) return false;
      _accountHolds[id] = (fingerprint: hold.fingerprint, nextMs: next);
      if (entry.value != hold.fingerprint) matched = false;
    }
    await _save();
    return matched;
  }

  int _maxDeadlineMs = 0;
  bool _hasParked = false;
  String? _owner;
  int? _ownerSession;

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

  /// Parked for a reason this ledger knows, or one a check confirmed.
  bool isExplainedPark(String? key) => isParked(key) && !isUnexplainedPark(key);

  /// Parked by a build that stored no reason, and not asked about yet.
  bool isUnexplainedPark(String? key) {
    if (!isParked(key)) return false;
    final id = _storageKey(key!);
    return !_accountHolds.containsKey(id) && _waits[id]!.baseSeconds != _answeredPark;
  }

  /// How many recordings may be asked about now. Zero until this account's cloud sync is confirmed on.
  int get parkCheckAllowance {
    _loadOwner();
    if (!_hasParked || _enabledOwner == null || _enabledOwner != _owner) return 0;
    final now = _now().millisecondsSinceEpoch;
    if (_parkChecks.any((batch) => batch.ms > now) || _nextParkCheckMs - now > _parkCheckDay.inMilliseconds) {
      // The clock moved back. Earlier checks still count, for a day from now, and can never block for longer.
      _parkChecks = [for (final batch in _parkChecks) (ms: min(batch.ms, now), count: batch.count)];
      _nextParkCheckMs = min(_nextParkCheckMs, now + parkCheckGap.inMilliseconds);
      unawaited(_save());
    }
    if (now < _nextParkCheckMs) return 0;
    final spent = _recentParkChecks(now).fold(0, (sum, batch) => sum + batch.count);
    return max(0, min(parkChecksPerBatch, parkChecksPerDay - spent));
  }

  Iterable<({int ms, int count})> _recentParkChecks(int now) =>
      _parkChecks.where((batch) => now - batch.ms < _parkCheckDay.inMilliseconds);

  /// Spend the allowance before the first request, so an app killed midway cannot ask without limit.
  /// Zero [recordings] means nothing is left to ask about: look again tomorrow.
  /// False when it could not be stored: then nothing may be asked.
  Future<bool> reserveParkChecks(int recordings) async {
    _loadOwner();
    final now = _now().millisecondsSinceEpoch;
    _parkChecks = [..._recentParkChecks(now), if (recordings > 0) (ms: now, count: recordings)];
    _nextParkCheckMs = now + (recordings == 0 ? _parkCheckDay : parkCheckGap).inMilliseconds;
    return _save();
  }

  /// Record one recording's answer in memory; [finishParkChecks] writes the batch. An allowed file joins the
  /// daily retry and is due now. A refused file stays parked and is not asked about again.
  /// Returns the number of files answered.
  int answerParkCheck(Set<String> keys, {required bool allowed}) {
    final now = _now().millisecondsSinceEpoch;
    var files = 0;
    for (final key in keys.where(isUnexplainedPark).toList()) {
      final id = _storageKey(key);
      final first = min(now, _waits[id]!.firstMs);
      if (allowed) _daily.add(id);
      _waits[id] = allowed
          ? (deadlineMs: now, baseSeconds: _maxBaseSeconds, firstMs: first)
          : (deadlineMs: _parked, baseSeconds: _answeredPark, firstMs: first);
      files++;
    }
    return files;
  }

  Future<void> finishParkChecks({required bool failed}) async {
    if (failed) _nextParkCheckMs = _now().add(parkCheckErrorGap).millisecondsSinceEpoch;
    _recomputeMaxDeadline();
    await _save();
  }

  void _markAnswered(String id) {
    final wait = _waits[id]!;
    _waits[id] = (deadlineMs: _parked, baseSeconds: _answeredPark, firstMs: wait.firstMs);
  }

  bool blocksRecovery(String? key) => (isParked(key) || isDailyProbe(key)) && isWaiting(key);

  /// The server refused this file and only a daily probe asks again, due or not.
  bool isDailyProbe(String? key) {
    if (key == null) return false;
    _loadOwner();
    return _daily.isNotEmpty && _daily.contains(_storageKey(key));
  }

  bool isWaiting(String? key) {
    if (key == null) return false;
    _loadOwner();
    if (_waits.isEmpty) return false;
    final now = _now().millisecondsSinceEpoch;
    if (!_hasParked && now >= _maxDeadlineMs) return false;
    final id = _storageKey(key);
    final deadline = _waits[id]?.deadlineMs;
    if (deadline == _parked) return !_due(id);
    return deadline != null && deadline > now && deadline - now <= _maxBaseSeconds * 1000;
  }

  // While a response is in flight the next login can already be using this
  // ledger. A late refusal belongs only to the original account.
  RecordingWaitDeferrals _forOwner(String owner) {
    final prefs = _prefs;
    final target = prefs == null || owner == prefs.uid ? this : RecordingWaitDeferrals(_now, persist: true);
    target._loadOwner(owner);
    return target;
  }

  /// Persist a refusal and any available proof in one write. Never reopen the
  /// file here. A missed digest or a prior permanent refusal keeps the park.
  Future<void> parkRefusal(String owner, Set<String> keys, {Map<String, String>? fingerprints, String? reason}) async {
    if (keys.isEmpty) return;
    final target = _forOwner(owner);
    final now = _now().millisecondsSinceEpoch;
    for (final key in keys) {
      final id = _storageKey(key);
      target._noteReason(id, reason);
      if (fingerprints == null) target._accountHolds.remove(id);
      if (target._waits[id]?.deadlineMs == _parked) {
        if (!target._accountHolds.containsKey(id)) target._markAnswered(id);
        continue;
      }
      target._daily.remove(id);
      target._waits[id] = (deadlineMs: _parked, baseSeconds: defaultWaitSeconds, firstMs: now);
      if (fingerprints?[key] case final fingerprint?) {
        target._accountHolds[id] = (fingerprint: fingerprint, nextMs: 0);
      } else {
        target._markAnswered(id);
      }
    }
    target._recomputeMaxDeadline();
    await target._save();
  }

  /// Only a fresh refusal after 72 hours parks a file. Time spent offline
  /// alone must never strand a WAL. While [WalTemporary503Retry] is on, a late
  /// 503 moves the file to the daily retry instead: the phone can hold the only
  /// copy. [park] always parks. A group hold never parks unsent siblings.
  Future<void> defer(Set<String> keys, int? retryAfterSeconds,
      {int? recordingWaitSeconds, bool park = false, bool allowDailyRetry = false}) async {
    if (keys.isEmpty) return;
    _loadOwner();
    // Once every submitted file is on a daily probe, renewing the shared
    // deadline would let the first batch starve the rest of the recording.
    final dailyProbe = _daily.isNotEmpty &&
        keys.any((key) => key.startsWith('wal:')) &&
        keys.every((key) => key.startsWith('group:') || _daily.contains(_storageKey(key)));
    final now = _now().millisecondsSinceEpoch;
    final seconds = max(retryAfterSeconds ?? 0, recordingWaitSeconds ?? 0);
    final hint = seconds <= 0 ? defaultWaitSeconds : min(seconds, _maxBaseSeconds);
    final retry503 = WalTemporary503Retry.enabled;
    var expired503 = 0;
    for (final key in keys) {
      if (dailyProbe && key.startsWith('group:')) continue;
      final id = _storageKey(key);
      final previous = _waits[id];
      if (previous != null && previous.deadlineMs == _parked) {
        final hold = _accountHolds[id];
        if (hold == null) continue;
        if (park && !allowDailyRetry) {
          // A permanent refusal revokes the exception, never the park.
          _accountHolds.remove(id);
          _markAnswered(id);
        } else {
          // A generic 409 adds daily pacing to the permission check. A 503
          // cannot convert that check into an unconditional upload either.
          final delay = park || previous.baseSeconds == _maxBaseSeconds ? _maxBaseSeconds : hint;
          _waits[id] = (deadlineMs: _parked, baseSeconds: delay, firstMs: previous.firstMs);
          _accountHolds[id] = (fingerprint: hold.fingerprint, nextMs: max(hold.nextMs, now + delay * 1000));
        }
        continue;
      }
      final first = min(now, previous?.firstMs ?? now);
      final terminal = key.startsWith('wal:') && (park || now - first >= _parkAfter.inMilliseconds);
      // A temporary 503 on a probe must not turn its old firstMs into a
      // permanent refusal. Explicit privacy and BYOK parks still win.
      if (terminal && !park && !allowDailyRetry && !_daily.contains(id)) expired503++;
      if ((terminal && (allowDailyRetry || (retry503 && !park))) || (!park && _daily.contains(id))) {
        _daily.add(id);
        _waits[id] = (deadlineMs: now + _maxBaseSeconds * 1000, baseSeconds: _maxBaseSeconds, firstMs: first);
        continue;
      }
      _daily.remove(id);
      if (terminal && !park) _noteReason(id, 'temporary_503');
      final base = min(_maxBaseSeconds, max(hint, (previous?.baseSeconds ?? 0) * 2));
      final jitter = base >= maxServerWaitSeconds ? 0 : min(_maxBaseSeconds - base, base ~/ 4);
      _waits[id] = (
        deadlineMs: terminal ? _parked : now + (base + _random.nextInt(jitter + 1)) * 1000,
        baseSeconds: terminal ? _answeredPark : base,
        firstMs: first,
      );
    }
    _recomputeMaxDeadline();
    await _save();
    if (expired503 > 0) onExpired503?.call(expired503, parked: !retry503);
  }

  bool failedHold(String? key) {
    if (key == null) return false;
    _loadOwner();
    return _failedHolds.isNotEmpty && _failedHolds.contains(_storageKey(key));
  }

  Future<void> deferFailedHold(String? key) async {
    if (key == null) return;
    _loadOwner();
    _failedHolds.add(_storageKey(key));
    await defer({key}, null, park: true, allowDailyRetry: true);
  }

  Future<void> settleFailedHold(String? key) async {
    if (!failedHold(key)) return;
    _failedHolds.remove(_storageKey(key!));
    await _save();
  }

  Future<void> clear(Set<String> keys) async {
    if (keys.isEmpty) return;
    _loadOwner();
    if (_waits.isEmpty) return;
    var changed = false;
    for (final key in keys) {
      final id = _storageKey(key);
      _daily.remove(id);
      _accountHolds.remove(id);
      _reportedParks.remove(id);
      if (_waits.remove(id) != null) changed = true;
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
    _hasParked = _waits.values.any((wait) => wait.deadlineMs == _parked);
  }

  String _ownerKey(String owner) => '$_prefKey.${_storageKey(owner)}';

  void _loadOwner([String? requestedOwner]) {
    final prefs = _prefs;
    if (prefs == null) return;
    final owner = requestedOwner ?? prefs.uid;
    if (_owner == owner && _ownerSession == prefs.accountSession) return;
    _ownerSession = prefs.accountSession;
    _owner = owner;
    _revision++;
    _enabledOwner = null;
    _parkChecks = [];
    _nextParkCheckMs = 0;
    _accountHolds.clear();
    _waits.clear();
    _reportedParks.clear();
    _daily.clear();
    _failedHolds.clear();
    _maxDeadlineMs = 0;
    _hasParked = false;
    if (owner.isEmpty) return;
    final saved = prefs.getString(_ownerKey(owner));
    final raw = saved.isEmpty ? prefs.getString(_prefKey) : saved;
    if (raw.isEmpty) return;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return;
      if (decoded.containsKey('owner') ? decoded['owner'] != owner : decoded['ownerHash'] != _storageKey(owner)) return;
      final failedHolds = decoded['failedHolds'];
      if (failedHolds is List) _failedHolds.addAll(failedHolds.whereType<String>());
      final waits = decoded['waits'];
      if (waits is! Map<String, dynamic>) return;
      final now = _now().millisecondsSinceEpoch;
      for (final entry in waits.entries) {
        final value = entry.value;
        if (value is List && (value.length == 2 || value.length == 3) && value.every((v) => v is int)) {
          final deadline = value[0] as int;
          final base = value[1] as int;
          final first = value.length == 3 ? value[2] as int : now;
          if (base > 0 &&
              base <= _maxBaseSeconds &&
              (deadline == _parked ||
                  first > 0 && first <= now && deadline > 0 && deadline - now <= _maxBaseSeconds * 1000)) {
            _waits[entry.key] = (deadlineMs: deadline, baseSeconds: base, firstMs: first);
            if (deadline == _parked) _hasParked = true;
            if (deadline > _maxDeadlineMs) _maxDeadlineMs = deadline;
          }
        }
      }
      final holds = decoded['accountDisabled'];
      if (holds is Map<String, dynamic>) {
        for (final entry in holds.entries) {
          if (_waits[entry.key]?.deadlineMs != _parked) continue;
          if (entry.value case [String fingerprint, int nextMs]
              when nextMs >= 0 && RegExp(r'^[a-f0-9]{64}$').hasMatch(fingerprint)) {
            _accountHolds[entry.key] = (fingerprint: fingerprint, nextMs: nextMs);
          }
        }
      }
      if (decoded['parkChecks'] case [int nextMs, ...final batches]) {
        _nextParkCheckMs = nextMs;
        _parkChecks = [
          for (final batch in batches)
            if (batch case [int ms, int count] when count > 0) (ms: ms, count: count),
        ];
      }
      final daily = decoded['daily'];
      if (daily is List) _daily.addAll(daily.whereType<String>().where(_waits.containsKey));
    } on FormatException {
      // Corrupt pacing metadata expires independently of the audio ledger.
    }
  }

  /// Whether the ledger reached storage.
  Future<bool> _save() async {
    final prefs = _prefs;
    final owner = _owner;
    if (prefs == null || owner == null || owner.isEmpty) return false;
    try {
      return await prefs.saveString(
        _ownerKey(owner),
        jsonEncode({
          if (owner == prefs.uid) 'owner': owner else 'ownerHash': _storageKey(owner),
          if (_daily.isNotEmpty) 'daily': _daily.toList(),
          if (_nextParkCheckMs > 0)
            'parkChecks': [
              _nextParkCheckMs,
              for (final batch in _parkChecks) [batch.ms, batch.count],
            ],
          if (_accountHolds.isNotEmpty)
            'accountDisabled': {
              for (final entry in _accountHolds.entries) entry.key: [entry.value.fingerprint, entry.value.nextMs],
            },
          'waits': {
            for (final entry in _waits.entries)
              entry.key: [entry.value.deadlineMs, entry.value.baseSeconds, entry.value.firstMs]
          },
          if (_failedHolds.isNotEmpty) 'failedHolds': _failedHolds.toList(),
        }),
      );
    } catch (_) {
      // Keep pacing in memory when storage is unavailable.
      return false;
    }
  }
}
