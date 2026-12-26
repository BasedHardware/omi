import 'dart:math';

/// Why a file stopped for good, as far as the phone can know. The server has one answer for a privacy
/// setting and for a deleted recording, so [privacyOrDeleted] is both. No entry means no stored reason.
enum UploadStop {
  syncOff('sync_off'),
  privacyOrDeleted('privacy_or_deleted'),
  ownKey('own_key'),
  age('age'),

  /// The permission check said no. It gives no reason.
  recheckRefused('recheck_refused'),

  /// The permission check got no usable answer. Not a reason: the file still counts as unknown.
  recheckNoAnswer('recheck_no_answer');

  const UploadStop(this.code);
  final String code;

  static UploadStop? parse(Object? code) => values.where((stop) => stop.code == code).firstOrNull;
}

/// Counting only. Nothing here decides when a file is sent, stopped or reopened, and no file key leaves the
/// phone: files are known by the hash [RecordingWaitDeferrals] already stores, and only numbers are sent.
class RecordingUploadCounts {
  /// With this many marks a further file is not counted: forgetting one instead would count it on every retry.
  static const maxFiles = 2048;

  /// The server takes no older recording, so a mark this old belongs to a file that is gone.
  static const _markLifeMs = 60 * Duration.millisecondsPerDay;
  static const _statuses = {400, 409, 413, 422, 429, 500, 502, 503, 504};
  static const _otherStatus = 0;

  /// Every key a refusal is counted under.
  static final refusalStates = {for (final status in _statuses) _state(status), _state(_otherStatus)};
  static String _state(int status) => status == _otherStatus ? 'refused_other' : 'refused_$status';

  final Map<String, UploadStop> stops = {};

  /// For each refused file: when it was first counted, then every status it was counted under. A file counts
  /// once per status, so an earlier 503 never hides a later 413.
  final Map<String, List<int>> _refused = {};

  /// Files counted since the last delivered report.
  final Map<String, int> _unreported = {};

  /// Files the permission check has moved to the daily retry since this account signed in.
  int reopened = 0;

  bool get isEmpty => stops.isEmpty && _refused.isEmpty && _unreported.isEmpty && reopened == 0;

  /// Returns how many of [ids] were not counted under [status] before.
  int addRefusal(Iterable<String> ids, int status, int nowMs) {
    final counted = _statuses.contains(status) ? status : _otherStatus;
    // An outage refuses everything. Keep half the marks for the rare refusals that are about one file.
    final room = status == 429 || status >= 500 ? maxFiles ~/ 2 : maxFiles;
    var added = 0;
    for (final id in ids) {
      var marks = _refused[id];
      if (marks == null) {
        if (_refused.length >= room) continue;
        marks = _refused[id] = [nowMs];
      }
      if (marks.skip(1).contains(counted)) continue;
      marks.add(counted);
      added++;
    }
    if (added > 0) _unreported[_state(counted)] = (_unreported[_state(counted)] ?? 0) + added;
    return added;
  }

  Map<String, int> get unreported => Map.of(_unreported);

  /// The server has [sent]. Files refused since stay for the next report.
  void delivered(Map<String, int> sent) => sent.forEach((key, files) {
        final left = (_unreported[key] ?? 0) - files;
        left > 0 ? _unreported[key] = left : _unreported.remove(key);
      });

  /// The file was accepted. True when something was stored for it.
  bool forget(String id) {
    final stop = stops.remove(id), refused = _refused.remove(id);
    return stop != null || refused != null;
  }

  void clear() {
    stops.clear();
    _refused.clear();
    _unreported.clear();
    reopened = 0;
  }

  Map<String, Object> toJson() => {
        if (stops.isNotEmpty) 'stops': {for (final entry in stops.entries) entry.key: entry.value.code},
        if (_refused.isNotEmpty) 'refused': _refused,
        if (_unreported.isNotEmpty) 'unreported': _unreported,
        if (reopened > 0) 'reopened': reopened,
      };

  void load(Object? json, int nowMs) {
    if (json is! Map) return;
    if (json['stops'] case final Map saved) {
      for (final MapEntry(:key, :value) in saved.entries) {
        if (UploadStop.parse(value) case final stop? when key is String) stops[key] = stop;
      }
    }
    if (json['refused'] case final Map saved) {
      for (final MapEntry(:key, :value) in saved.entries) {
        if (key is! String || value is! List || value.isEmpty || !value.every((mark) => mark is int)) continue;
        if (nowMs - (value.first as int) < _markLifeMs && _refused.length < maxFiles) {
          _refused[key] = List.of(value.cast<int>());
        }
      }
    }
    if (json['unreported'] case final Map saved) {
      for (final MapEntry(:key, :value) in saved.entries) {
        if (refusalStates.contains(key) && value is int && value > 0) _unreported[key as String] = value;
      }
    }
    if (json['reopened'] case final int saved) reopened = max(0, saved);
  }
}
