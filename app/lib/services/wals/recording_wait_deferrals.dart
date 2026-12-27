import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'package:omi/services/experiments/wal_temporary_503_retry.dart';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/recording_park_preferences.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/services/wals/wal_refusal_recovery.dart';
import 'package:omi/utils/analytics/registry/events.g.dart' show WalRefusalRecoveryDaily;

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

  /// A server that keeps refusing answers about once a second, and every answer wrote the whole map (up to
  /// the size of the backlog). Later transient waits in this window share one write. A process death loses
  /// at most that much pacing: the file is offered once more and paced again. A park, an opt-out or a daily
  /// probe is always written before its call returns.
  static const saveWindow = Duration(seconds: 10);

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
  // Only a general 503 can have its local daily delay shortened by a confirmed Sync.
  // Persist the server deadline separately from the daily schedule and from telemetry.
  final Map<String, int> _manual503After = {};
  // Files the server held for the monthly allowance and then failed. An accepted resend clears the
  // wait but not this, so a second failure waits a day too.
  final Set<String> _failedHolds = {};
  // Counts for the daily event. No wait depends on it.
  final _refusals = WalRefusalRecovery();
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
    if (enabled) releases++;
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

  /// Bumped when a wait ends before its deadline, so rows it held may be sent now.
  int releases = 0;

  int _maxDeadlineMs = 0;
  bool _hasParked = false;
  String? _owner;
  int? _ownerSession;

  // Two generations: a backlog asks for a file and a group key per WAL on every scan, and one map cleared
  // at its cap threw away every key a large backlog needed again, so each scan hashed all of them.
  static const _keyGeneration = 16384;
  static var _storageKeys = <String, String>{};
  static var _olderStorageKeys = <String, String>{};

  /// Keys hashed so far, for tests.
  @visibleForTesting
  static int keyHashesForTesting = 0;

  static String? key({String? recordingGroup, String? filePath}) {
    if (recordingGroup != null) return 'group:$recordingGroup';
    // The server can resolve a recording using its audio interval. Keep that
    // fallback local to the WALs sent in the refusal, without pausing imports.
    if (filePath != null && filePath.isNotEmpty) return 'wal:${WalCoverageWaits.basename(filePath)}';
    return null;
  }

  // An upload group can include location. Keep raw group identity out of prefs.
  static String _storageKey(String key) {
    final known = _storageKeys[key];
    if (known != null) return known;
    if (_storageKeys.length >= _keyGeneration) {
      _olderStorageKeys = _storageKeys;
      _storageKeys = {};
    }
    return _storageKeys[key] = _olderStorageKeys[key] ?? _hash(key);
  }

  static String _hash(String key) {
    keyHashesForTesting++;
    return sha256.convert(utf8.encode(key)).toString();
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

  bool mayRecheck(String? key) =>
      isUnexplainedPark(key) || (isParked(key) && _accountHolds.containsKey(_storageKey(key!)));

  // Only a hash is persisted. Resume after the last inconclusive session, including after a restart.
  String? _unboundCursor;
  void deferUnbound(String session) => _unboundCursor = _storageKey('session:$session');

  Iterable<String> unboundOrder(List<String> sessions) sync* {
    final cursor = _unboundCursor;
    final offset = cursor == null ? 0 : sessions.indexWhere((sid) => _storageKey('session:$sid') == cursor) + 1;
    yield* sessions.skip(offset);
    yield* sessions.take(offset);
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
    if (allowed && files > 0) releases++;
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

  bool canRetry503(String? key) {
    if (key == null || !isDailyProbe(key) || isParked(key) || !WalTemporary503Retry.enabled) return false;
    final after = _manual503After[_storageKey(key)];
    return after != null && _now().millisecondsSinceEpoch >= after;
  }

  Future<void> retry503(Iterable<String?> keys) async {
    _loadOwner();
    if (_manual503After.isEmpty || !WalTemporary503Retry.enabled) return;
    final now = _now().millisecondsSinceEpoch;
    var changed = false;
    for (final key in keys) {
      if (key == null || !canRetry503(key)) continue;
      final id = _storageKey(key);
      final wait = _waits[id]!;
      if (wait.deadlineMs <= now) continue;
      _waits[id] = (deadlineMs: now, baseSeconds: wait.baseSeconds, firstMs: wait.firstMs);
      _manual503After.remove(id);
      releases++;
      changed = true;
    }
    if (changed) {
      _recomputeMaxDeadline();
      await _save();
    }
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

  /// When [key]'s wait can end by itself, in epoch milliseconds. Null when it holds nothing now or only an
  /// event ([releases]) can end it.
  int? waitEndsAt(String? key) {
    if (key == null || !isWaiting(key)) return null;
    final id = _storageKey(key);
    final deadline = _waits[id]!.deadlineMs;
    if (deadline != _parked) return deadline;
    return _enabledOwner == null ? null : _accountHolds[id]?.nextMs;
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
  /// Returns the keys this call parked with no proof, for [attachProof].
  Future<Set<String>> parkRefusal(String owner, Set<String> keys, {Map<String, String>? fingerprints}) async {
    final unproven = <String>{};
    if (keys.isEmpty) return unproven;
    final target = _forOwner(owner);
    final now = _now().millisecondsSinceEpoch;
    // An unwritten change from an earlier failed save is written here too.
    var changed = target._dirty;
    for (final key in keys) {
      final id = _storageKey(key);
      if (fingerprints == null && target._accountHolds.remove(id) != null) changed = true;
      if (target._waits[id]?.deadlineMs == _parked) {
        if (!target._accountHolds.containsKey(id) && target._waits[id]!.baseSeconds != _answeredPark) {
          target._markAnswered(id);
          changed = true;
        }
        continue;
      }
      changed = true;
      target._refusals.forget(id);
      target._daily.remove(id);
      target._manual503After.remove(id);
      target._waits[id] = (deadlineMs: _parked, baseSeconds: defaultWaitSeconds, firstMs: now);
      if (fingerprints?[key] case final fingerprint?) {
        target._accountHolds[id] = (fingerprint: fingerprint, nextMs: 0);
      } else {
        // The refusal is known even if its proof never arrives, so this file is never asked about.
        target._markAnswered(id);
        unproven.add(key);
      }
    }
    if (!changed) return unproven;
    target._recomputeMaxDeadline();
    await target._save();
    return unproven;
  }

  /// Adds the opt-out proof to [parked], the keys [parkRefusal] just returned. Proof takes time to compute and
  /// can fail, so the park is stored first and stays without it. An older park is never given one: it may be
  /// a permanent refusal.
  Future<void> attachProof(String owner, Set<String> parked, Map<String, String> fingerprints) async {
    final target = _forOwner(owner);
    var changed = false;
    for (final key in parked) {
      final id = _storageKey(key);
      final fingerprint = fingerprints[key];
      if (fingerprint == null || target._waits[id]?.deadlineMs != _parked) continue;
      if (target._accountHolds.containsKey(id)) continue;
      target._accountHolds[id] = (fingerprint: fingerprint, nextMs: 0);
      changed = true;
      // Sync was confirmed on while the proof was computed: the row may be checked now.
      if (target._due(id)) target.releases++;
    }
    if (changed) await target._save();
  }

  /// Only a fresh refusal after 72 hours parks a file. Time spent offline
  /// alone must never strand a WAL. While [WalTemporary503Retry] is on, a late
  /// 503 moves the file to the daily retry instead: the phone can hold the only
  /// copy. [park] always parks. A group hold never parks unsent siblings.
  /// [recordingOnly] tells the daily count that the server held this recording and not the account.
  Future<void> defer(Set<String> keys, int? retryAfterSeconds,
      {int? recordingWaitSeconds, bool park = false, bool allowDailyRetry = false, bool recordingOnly = false}) async {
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
    var transientOnly = true;
    for (final key in keys) {
      if (dailyProbe && key.startsWith('group:')) continue;
      final id = _storageKey(key);
      final previous = _waits[id];
      if (previous != null && previous.deadlineMs == _parked) {
        transientOnly = false;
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
      _manual503After.remove(id);
      // Only [park] is a 409. A file on the daily retry without a mark got there by one, or in an older build.
      if (park) {
        _refusals.forget(id);
      } else if (key.startsWith('wal:') && (!_daily.contains(id) || _refusals.has(id))) {
        _refusals.refused(id, recordingOnly: recordingOnly);
      }
      final first = min(now, previous?.firstMs ?? now);
      final terminal = key.startsWith('wal:') && (park || now - first >= _parkAfter.inMilliseconds);
      // A temporary 503 on a probe must not turn its old firstMs into a
      // permanent refusal. Explicit privacy and BYOK parks still win.
      if (terminal && !park && !allowDailyRetry && !_daily.contains(id)) expired503++;
      if ((terminal && (allowDailyRetry || (retry503 && !park))) || (!park && _daily.contains(id))) {
        transientOnly = false;
        if (!recordingOnly && !park && !allowDailyRetry && retry503) {
          _manual503After[id] = now + hint * 1000;
        }
        _daily.add(id);
        _waits[id] = (deadlineMs: now + _maxBaseSeconds * 1000, baseSeconds: _maxBaseSeconds, firstMs: first);
        continue;
      }
      if (_daily.remove(id) || terminal) transientOnly = false;
      final base = min(_maxBaseSeconds, max(hint, (previous?.baseSeconds ?? 0) * 2));
      final jitter = base >= maxServerWaitSeconds ? 0 : min(_maxBaseSeconds - base, base ~/ 4);
      _waits[id] = (
        deadlineMs: terminal ? _parked : now + (base + _random.nextInt(jitter + 1)) * 1000,
        baseSeconds: terminal ? _answeredPark : base,
        firstMs: first,
      );
    }
    _recomputeMaxDeadline();
    await (transientOnly ? _saveTransient() : _save());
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

  /// [accepted] is false when the server left the audio on the phone: the wait is over, the file did not arrive.
  Future<void> clear(Set<String> keys, {bool accepted = true}) async {
    if (keys.isEmpty) return;
    _loadOwner();
    if (_waits.isEmpty) return;
    final consent = _prefs?.getBool('product_analytics_enabled', defaultValue: true) ?? true;
    var changed = false, transientOnly = true;
    for (final key in keys) {
      final id = _storageKey(key);
      if (isWaiting(key)) releases++;
      _manual503After.remove(id);
      final daily = _daily.remove(id), hold = _accountHolds.remove(id);
      if (daily || hold != null) transientOnly = false;
      final wait = _waits.remove(id);
      if (wait != null) changed = true;
      if (wait != null && accepted && consent) {
        _refusals.accepted(id, _now().millisecondsSinceEpoch - wait.firstMs);
      } else {
        _refusals.forget(id);
      }
      if (wait?.deadlineMs == _parked) transientOnly = false;
    }
    if (changed) {
      _recomputeMaxDeadline();
      await (transientOnly ? _saveTransient() : _save());
    }
  }

  /// The daily sums, which start again at zero. Null when no 503 refused a file.
  WalRefusalRecoveryDaily? takeRefusalRecovery() {
    _loadOwner();
    final hadSums = _refusals.hasSums;
    final event = _refusals.take(_now(), _waits);
    if (hadSums) unawaited(_save());
    return event;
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
    releases++;
    // Unwritten transient waits of the previous session are dropped, never written late: sign-out keeps
    // only parks, and a late refusal may already have parked a file in that account's stored row.
    _dirty = false;
    _trailingSave?.cancel();
    _trailingSave = null;
    _savedAt = null;
    _enabledOwner = null;
    _parkChecks = [];
    _unboundCursor = null;
    _nextParkCheckMs = 0;
    _accountHolds.clear();
    _waits.clear();
    _daily.clear();
    _manual503After.clear();
    _failedHolds.clear();
    _refusals.clear();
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
      _refusals.load(decoded, _waits.containsKey);
      if (decoded['unboundCursor'] case final String cursor when RegExp(r'^[a-f0-9]{64}$').hasMatch(cursor)) {
        _unboundCursor = cursor;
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
      if (decoded['manual503After'] case final Map<String, dynamic> deadlines) {
        for (final id in _daily) {
          if (deadlines[id] case final int after when after > 0 && after <= _waits[id]!.deadlineMs) {
            _manual503After[id] = after;
          }
        }
      }
    } on FormatException {
      // Corrupt pacing metadata expires independently of the audio ledger.
    }
  }

  bool _dirty = false;
  DateTime? _savedAt;
  Timer? _trailingSave;

  /// The first transient wait in a while is written at once; the rest of [saveWindow] shares one write.
  Future<void> _saveTransient() async {
    final prefs = _prefs;
    if (prefs == null) return;
    _dirty = true;
    if (_trailingSave != null) return;
    final savedAt = _savedAt;
    final since = savedAt == null ? null : _now().difference(savedAt);
    if (since == null || since.isNegative || since >= saveWindow) {
      await _save();
      return;
    }
    _trailingSave = Timer(saveWindow - since, () {
      _trailingSave = null;
      if (_dirty && _owner == prefs.uid && _ownerSession == prefs.accountSession) unawaited(_save());
    });
  }

  /// Whether the ledger reached storage.
  Future<bool> _save() async {
    final prefs = _prefs;
    final owner = _owner;
    if (prefs == null || owner == null || owner.isEmpty) return false;
    _trailingSave?.cancel();
    _trailingSave = null;
    _savedAt = _now();
    _dirty = false;
    try {
      final saved = await prefs.saveString(
        _ownerKey(owner),
        jsonEncode({
          if (owner == prefs.uid) 'owner': owner else 'ownerHash': _storageKey(owner),
          if (_unboundCursor != null) 'unboundCursor': _unboundCursor,
          if (_daily.isNotEmpty) 'daily': _daily.toList(),
          if (_manual503After.isNotEmpty) 'manual503After': Map.of(_manual503After),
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
          ..._refusals.toJson(),
        }),
      );
      if (!saved && owner == _owner) _dirty = true;
      return saved;
    } catch (_) {
      // Keep pacing in memory when storage is unavailable.
      if (owner == _owner) _dirty = true;
      return false;
    }
  }
}
