import 'dart:convert';
import 'dart:math';

import 'package:omi/backend/preferences.dart';

/// Paces the automatic re-posts of a recording file the server refused with a 4xx this build has
/// no handling for (`isUnrecognisedUploadRefusal`). The WAL ledger still owns the audio: the file
/// stays `miss`, on disk and in the queue, and is posted again for good at the capped cadence.
/// Nothing here refuses, hides or deletes audio, and a deliberate single-recording upload is
/// never held by it.
///
/// Each file waits on its own. The first wait is the server's `Retry-After`, or [initialSeconds]
/// without one; every refusal that answers a post made after the wait ran out doubles it, up to
/// [maxSeconds]. An accepted upload clears the file's entry.
class UploadRefusalBackoff {
  UploadRefusalBackoff(this._now, {bool persist = false}) : _prefs = persist ? SharedPreferencesUtil() : null;

  static const initialSeconds = 15 * 60;
  static const maxSeconds = 6 * 60 * 60;

  /// A shorter `Retry-After` would re-post faster than the transfer coordinator's own retries.
  static const minHintSeconds = 30;

  /// How long a wait that has run out is remembered, so a phone that was off or offline
  /// resumes at the wait it had reached instead of starting again.
  static const _memorySeconds = 24 * 60 * 60;
  static const _maxEntries = 500;
  static const _prefKey = 'uploadRefusalBackoffV1';

  final DateTime Function() _now;
  final SharedPreferencesUtil? _prefs;
  final Map<String, ({int untilSeconds, int waitSeconds})> _waits = {};
  int _maxUntilSeconds = 0;
  String? _owner;

  int get _nowSeconds => _now().millisecondsSinceEpoch ~/ 1000;

  /// The file's name: the ledger stores it bare, the upload sends it with its directory.
  static String? _key(String? filePath) {
    if (filePath == null || filePath.isEmpty) return null;
    final slash = filePath.lastIndexOf('/');
    return slash < 0 ? filePath : filePath.substring(slash + 1);
  }

  /// A deadline further away than the longest wait comes from a clock that moved back.
  static bool _holds(({int untilSeconds, int waitSeconds}) wait, int now) =>
      wait.untilSeconds > now && wait.untilSeconds - now <= maxSeconds;

  static bool _remembered(({int untilSeconds, int waitSeconds}) wait, int now) =>
      wait.waitSeconds > 0 &&
      wait.waitSeconds <= maxSeconds &&
      wait.untilSeconds - now <= maxSeconds &&
      now - wait.untilSeconds <= _memorySeconds;

  /// Whether the automatic drain leaves [filePath] out for now.
  bool holds(String? filePath) {
    _loadOwner();
    if (_waits.isEmpty) return false;
    final now = _nowSeconds;
    if (now >= _maxUntilSeconds) return false;
    final wait = _waits[_key(filePath)];
    return wait != null && _holds(wait, now);
  }

  /// The wait [filePath] last reached, in seconds; null when it has none.
  int? waitSeconds(String? filePath) {
    _loadOwner();
    return _waits[_key(filePath)]?.waitSeconds;
  }

  /// Records one refusal of [filePaths]. A file still inside its wait (a deliberate retry) keeps it.
  Future<void> defer(Iterable<String> filePaths, {int? retryAfterSeconds}) async {
    _loadOwner();
    final now = _nowSeconds;
    _waits.removeWhere((_, wait) => !_remembered(wait, now));
    final first =
        retryAfterSeconds != null && retryAfterSeconds > 0 ? max(minHintSeconds, retryAfterSeconds) : initialSeconds;
    var changed = false;
    for (final filePath in filePaths) {
      final key = _key(filePath);
      if (key == null) continue;
      final previous = _waits[key];
      if (previous != null && _holds(previous, now)) continue;
      final seconds = min(maxSeconds, max(first, (previous?.waitSeconds ?? 0) * 2));
      _waits[key] = (untilSeconds: now + seconds, waitSeconds: seconds);
      changed = true;
    }
    if (!changed) return;
    if (_waits.length > _maxEntries) {
      // Dropping the entries due soonest only forgets how long they had waited.
      final bySoonest = _waits.keys.toList()
        ..sort((a, b) => _waits[a]!.untilSeconds.compareTo(_waits[b]!.untilSeconds));
      bySoonest.take(_waits.length - _maxEntries).forEach(_waits.remove);
    }
    _recomputeMaxUntil();
    await _save();
  }

  /// The server accepted [filePaths]: their next refusal starts from the first wait again.
  Future<void> clear(Iterable<String> filePaths) async {
    _loadOwner();
    if (_waits.isEmpty) return;
    var changed = false;
    for (final filePath in filePaths) {
      if (_waits.remove(_key(filePath)) != null) changed = true;
    }
    if (!changed) return;
    _recomputeMaxUntil();
    await _save();
  }

  void _recomputeMaxUntil() =>
      _maxUntilSeconds = _waits.values.fold(0, (latest, wait) => max(latest, wait.untilSeconds));

  void _loadOwner() {
    final prefs = _prefs;
    if (prefs == null) return;
    final owner = prefs.uid;
    if (_owner == owner) return;
    _owner = owner;
    _waits.clear();
    _maxUntilSeconds = 0;
    if (owner.isEmpty) return;
    final raw = prefs.getString(_prefKey);
    if (raw.isEmpty) return;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map || decoded['owner'] != owner) return;
      final waits = decoded['waits'];
      if (waits is! Map<String, dynamic>) return;
      final now = _nowSeconds;
      for (final entry in waits.entries) {
        final value = entry.value;
        if (value is! List || value.length != 2 || value[0] is! int || value[1] is! int) continue;
        final wait = (untilSeconds: value[0] as int, waitSeconds: value[1] as int);
        if (_remembered(wait, now)) _waits[entry.key] = wait;
      }
      _recomputeMaxUntil();
    } on FormatException {
      // Corrupt pacing metadata is dropped; the audio ledger does not depend on it.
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
            for (final entry in _waits.entries) entry.key: [entry.value.untilSeconds, entry.value.waitSeconds],
          },
        }),
      );
    } catch (_) {
      // Keep pacing in memory when storage is unavailable.
    }
  }
}
