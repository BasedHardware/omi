// Sends kept copies of already transcribed recordings again, where the server asks for their sound (`audio_resend`).
//
// Outside custody: it only reads files the ledger has already released, on Wi-Fi, with battery to spare, after the
// normal uploads. It changes no row, deletes nothing, and never offers audio its owner keeps on the phone. Whatever ends
// a turn (another account, a cancel, a storage clear, the switch, no Wi-Fi) also ends an upload on its way. The server
// stores a stretch only when these files decode to exactly the sound it once transcribed.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show compute;
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/backend/http/api/audio_resend.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/backlog_pacing.dart' show PhoneThermalLevel, phoneThermalLevel;
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/audio_resend_match.dart';
import 'package:omi/utils/debug_log_manager.dart';

/// The ledger, as far as this may touch it.
abstract interface class ResendLedger {
  /// The owner's released copies that overlap one of [spans] (seconds). Stops early, with any answer, once not [current].
  Future<List<ResendFile>> copies(String owner, List<({int start, int end})> spans, bool Function() current);

  /// Whether a normal upload is on its way.
  bool get uploading;
  void lease(Iterable<String> walIds);
  void release(Iterable<String> walIds);
}

class AudioResend {
  AudioResend({
    AudioResendApi api = const AudioResendApi(),
    bool Function()? enabled,
    Future<bool> Function()? phoneReady,
    bool Function()? foreground,
    DateTime Function()? now,
    Duration watchEvery = const Duration(seconds: 1),
    Duration uploadLimit = const Duration(minutes: 4),
  })  : _api = api,
        _watchEvery = watchEvery,
        _uploadLimit = uploadLimit,
        _enabled = enabled ?? _flag,
        _phoneReady = phoneReady ?? wifiAndBattery,
        _foreground = foreground ?? (() => WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed),
        _now = now ?? DateTime.now;

  /// Replaceable, so tests see that an upload pass starts a turn.
  static AudioResend instance = AudioResend();

  static const flag = 'audio_resend';

  /// Sound sent in one UTC day, by the length of the files.
  static const maxSecondsPerDay = 4 * 3600;

  /// The most pages one account can have.
  static const maxPages = 100;

  static const minBattery = 50;

  static const _pause = Duration(minutes: 15);

  final AudioResendApi _api;
  final bool Function() _enabled;
  final Future<bool> Function() _phoneReady;
  final bool Function() _foreground;
  final DateTime Function() _now;
  final Duration _watchEvery;

  /// Shorter than what the HTTP client gives up after: that would leave the files being read.
  final Duration _uploadLimit;

  /// While a stretch is on its way its files are open. A storage clear waits for that.
  bool get sending => _sending;
  bool _sending = false;

  bool _running = false;
  DateTime? _quietUntil;
  ({String key, List<ResendStretch> stretches})? _plan;

  static bool _flag() => AnalyticsManager().isBooleanFeatureEnabledCached(flag);

  /// One turn after a normal upload pass, for as long as uploads are [allowed]. Returns at once when there is nothing to
  /// do, and never throws.
  Future<void> run(ResendLedger ledger, {required bool Function() allowed}) async {
    final owner = SharedPreferencesUtil().uid;
    final session = SharedPreferencesUtil().accountSession;
    if (_running || owner.isEmpty || !_enabled()) return;
    final quietUntil = _quietUntil;
    if (quietUntil != null && _now().isBefore(quietUntil)) return;
    bool current() => session == SharedPreferencesUtil().accountSession && owner == SharedPreferencesUtil().uid;
    _running = true;
    try {
      await _turn(ledger, owner, () => current() && _enabled() && allowed() && !SyncRateLimiter.instance.isLimited);
    } catch (error) {
      _quiet();
      DebugLogManager.logWarning('Audio resend stopped', {'error': '${error.runtimeType}'});
    } finally {
      _running = false;
    }
  }

  Future<void> _turn(ResendLedger ledger, String owner, bool Function() current) async {
    final day = _Day.read(owner, _now().toUtc());
    if (day.done || !current() || !await _phoneReady()) return;
    if (_plan?.key != day.key) {
      _plan = null;
      // Older copies are looked up in the whole history, which nothing may do behind a locked screen.
      if (!_foreground()) return;
      final stretches = await _look(ledger, owner, day, current);
      if (stretches == null) return;
      _plan = (key: day.key, stretches: stretches);
    }
    final answers = <String, int>{};
    try {
      for (final stretch in _plan!.stretches) {
        if (day.tried.contains(stretch.window.id)) continue;
        if (day.seconds + stretch.seconds > maxSecondsPerDay) break;
        if (!current() || !await _phoneReady() || !current()) return;
        // Normal uploads go first. The pass that sends them starts the next turn.
        if (ledger.uploading) return;
        // On disk before the files leave: whatever happens next, this stretch waits for another day.
        day.tried.add(stretch.window.id);
        day.seconds += stretch.seconds;
        if (!await day.save()) return;
        final result = await _send(ledger, stretch, current);
        final name =
            switch (result) { ApiSuccess(:final data) => data.name, ApiFailure(:final problem) => problem.kind.name };
        answers.update(name, (count) => count + 1, ifAbsent: () => 1);
        if (result is ApiFailure<AudioResendAnswer> && await _stops(result.problem, day)) return;
        if (result is ApiSuccess<AudioResendAnswer> && result.data == AudioResendAnswer.later) {
          // It may be true of every stretch, cloud sync that was turned off for one. The next list says.
          _plan = null;
          return _quiet();
        }
      }
      await day.finish();
    } finally {
      if (answers.isNotEmpty) DebugLogManager.logEvent('audio_resend', answers);
    }
  }

  Future<ApiResult<AudioResendAnswer>> _send(
      ResendLedger ledger, ResendStretch stretch, bool Function() current) async {
    final ids = [for (final file in stretch.files) file.walId];
    final files = [for (final file in stretch.files) File(file.path)];
    ledger.lease(ids);
    _sending = true;
    final abort = Completer<void>();
    final watch = _watch(abort, current);
    try {
      for (final file in files) {
        // Deleted since the list was made. The others wait for another day.
        if (!await file.exists()) return const ApiFailure(ApiProblem(ApiProblemKind.rejected));
      }
      return await _api.send(stretch.window.id, files, current, abort.future);
    } finally {
      watch.cancel();
      _sending = false;
      ledger.release(ids);
    }
  }

  /// Completes [abort] as soon as this upload may no longer go on, or takes too long.
  Timer _watch(Completer<void> abort, bool Function() current) {
    final time = Stopwatch()..start();
    var asking = false;
    return Timer.periodic(_watchEvery, (_) async {
      if (abort.isCompleted) return;
      if (!current() || time.elapsed >= _uploadLimit) return abort.complete();
      if (asking) return;
      asking = true;
      final ready = await _phoneReady();
      asking = false;
      if (!ready && !abort.isCompleted) abort.complete();
    });
  }

  /// Every page the server has, matched to this phone's copies. Null when this turn has to stop.
  Future<List<ResendStretch>?> _look(ResendLedger ledger, String owner, _Day day, bool Function() current) async {
    final found = <ResendStretch>[];
    for (int? page = 0; page != null && page < maxPages;) {
      final listed = await _api.list(page, current);
      if (listed is ApiFailure<AudioResendPage>) {
        if (!await _stops(listed.problem, day)) _quiet();
        return null;
      }
      final (:windows, :next) = (listed as ApiSuccess<AudioResendPage>).data;
      if (windows.isNotEmpty) {
        bool going() => current() && _foreground();
        final copies = await ledger.copies(owner, resendSpans(windows), going);
        if (!going()) return null;
        final matched = await compute(matchResend, (windows, copies));
        // Counted before anything is sent, so the server knows what a phone still has. Only a count: a miss is fine.
        await _api.held(page, matched.length, matched.fold(0, (sum, stretch) => sum + stretch.heldSeconds), current);
        found.addAll(matched.where((stretch) => stretch.fits));
      }
      page = next != null && next > page ? next : null;
      if (!current() || !_foreground()) return null;
    }
    return found;
  }

  /// Whether [problem] ends the turn. A refusal of one stretch does not.
  Future<bool> _stops(ApiProblem problem, _Day day) async {
    switch (problem.kind) {
      case ApiProblemKind.notFound || ApiProblemKind.forbidden:
        await day.finish();
        return true;
      case ApiProblemKind.rejected || ApiProblemKind.unprocessable:
        return false;
      default:
        _quiet(problem.retryAfter);
        return true;
    }
  }

  void _quiet([Duration? wait]) => _quietUntil = _now().add(wait != null && wait > _pause ? wait : _pause);

  /// Wi-Fi, and charging or half full, not saving power and not hot. Anything unreadable is a no.
  @visibleForTesting
  static Future<bool> wifiAndBattery() async {
    try {
      if (!(await Connectivity().checkConnectivity()).contains(ConnectivityResult.wifi)) return false;
      final phone = await const MethodChannel('com.omi/phone_battery').invokeMapMethod<String, Object?>('read');
      if (phone == null || phone['os_battery_saver'] != false) return false;
      if (phoneThermalLevel(phone['thermal_state']) == PhoneThermalLevel.serious) return false;
      final level = phone['battery_level'];
      return phone['battery_charging'] == true || (level is num && level >= minBattery);
    } catch (_) {
      return false;
    }
  }
}

/// What one account did today (UTC, like the server's own count). Kept for each account of this phone, also after it
/// signed out, under a digest of its id.
class _Day {
  _Day._(this._account, this._date, this._others, this.tried, this.seconds, this.done);

  factory _Day.read(String owner, DateTime now) {
    final account = sha256.convert(utf8.encode(owner)).toString().substring(0, 16);
    String date(DateTime at) => at.toIso8601String().substring(0, 10);
    // A day ahead: the phone's clock was set back. What it did then still counts.
    final days = {date(now), date(now.add(const Duration(days: 1)))};
    final saved = <String, Object?>{};
    try {
      final all = jsonDecode(SharedPreferencesUtil().getString(SharedPreferencesUtil.audioResendDaysKey));
      if (all is Map<String, Object?>) {
        saved.addEntries(
            all.entries.where((entry) => entry.value is Map && days.contains((entry.value as Map)['date'])));
      }
    } on FormatException {
      // Nothing saved yet, or not ours to repair: today starts again, and the server has its own limits.
    }
    final mine = saved.remove(account);
    if (mine case {'date': final String at, 'tried': final List<Object?> tried, 'seconds': final int seconds}) {
      return _Day._(account, at, saved, tried.whereType<String>().toSet(), seconds, mine['done'] == true);
    }
    return _Day._(account, days.first, saved, {}, 0, false);
  }

  final String _account;
  final String _date;
  final Map<String, Object?> _others;
  final Set<String> tried;
  int seconds;
  bool done;

  String get key => '$_date/$_account';

  Future<bool> save() => SharedPreferencesUtil().saveString(
      SharedPreferencesUtil.audioResendDaysKey,
      jsonEncode({
        ..._others,
        _account: {'date': _date, 'tried': tried.toList(), 'seconds': seconds, 'done': done},
      }));

  Future<void> finish() async {
    done = true;
    await save();
  }
}

/// The phone's own ledger, read through the paths local playback uses.
class PhoneResendLedger implements ResendLedger {
  const PhoneResendLedger(this._ledger);
  final LocalWalSyncImpl _ledger;

  /// A released copy the server once received. Never audio kept on this phone, held for its owner or made here.
  static bool resendable(Wal wal, String owner) =>
      wal.ownerUid == owner &&
      wal.storage == WalStorage.disk &&
      (wal.status == WalStatus.synced || wal.status == WalStatus.uploaded) &&
      !wal.isSyncing &&
      !wal.onDeviceOnly &&
      wal.capturedOnDeviceOnly != true &&
      wal.onDeviceConversation == null &&
      !wal.holdForUser &&
      !wal.playbackCopy &&
      (wal.filePath?.endsWith('.bin') ?? false);

  @override
  bool get uploading => _ledger.hasUploadInFlight;

  @override
  Future<List<ResendFile>> copies(String owner, List<({int start, int end})> spans, bool Function() current) async {
    if (spans.isEmpty) return const [];
    final rows = <Wal>[
      for (final wal in await _ledger.getAllWals())
        if (wal.timerStart < spans.last.end && wal.timerStart + wal.seconds > spans.first.start) wal,
    ];
    for (final span in _ledger.hasColdHistory ? spans : const <({int start, int end})>[]) {
      if (!current()) return const [];
      rows.addAll(await _ledger.coldPlaybackCandidates(null, owner, startSeconds: span.start, endSeconds: span.end));
    }
    final kept = rows.where((wal) => resendable(wal, owner)).toList();
    if (kept.isEmpty) return const [];
    // Every file sits in one folder, so one lookup names them all.
    final folder = File((await Wal.getFilePath(kept.first.filePath))!).parent.path;
    return [
      for (final wal in kept)
        (walId: wal.id, path: '$folder/${wal.fileBasename}', start: wal.timerStart, seconds: wal.seconds),
    ];
  }

  @override
  void lease(Iterable<String> walIds) => _ledger.leasePlayback(walIds);

  @override
  void release(Iterable<String> walIds) => _ledger.releasePlayback(walIds);
}
