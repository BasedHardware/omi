// When this phone transcribed with the user's own provider, or itself, instead of Omi.
// Capture settings are erased at sign-out; these periods are not.
part of 'preferences.dart';

/// A recording gets its mark from here when it is saved on the phone ([stamp]). Rows saved before
/// marks existed are matched by time ([covers]). On-device transcription is not such a period: its
/// recordings carry `onDeviceOnly`. Only its end is kept, for sound still on a pendant
/// ([keepsOnPhone]) and for files without that flag ([stampNative]). Once another sign-in follows,
/// it is a period without length. A phone that never used either has neither.
abstract final class OwnProviderPeriods {
  static const key = 'ownProviderPeriods';

  /// Start and end in epoch seconds. Only the last period can be open (no end).
  static List<(int, int?)> _periods = const [];

  static bool get isEmpty => _periods.isEmpty;

  /// An own provider is the choice now.
  static bool get isOpen => _periods.isNotEmpty && _periods.last.$2 == null;

  static const phoneKey = 'phoneSttEnded';

  /// On-device transcription: null when it was never the choice, 0 while it is, else when the same
  /// account ended it.
  static int? _phoneEnded;
  static bool get onPhone => _phoneEnded == 0;

  /// While the last period is open its start says nothing: the phone clock can have been corrected.
  /// A period from 0 was the choice before marks existed: it covers those rows whatever their date.
  static bool covers(int start, int seconds) =>
      _periods.any((p) => p.$2 == null || p.$1 == 0 || start + (seconds > 0 ? seconds : 1) > p.$1 && start < p.$2!);

  /// The end of the last period for sound saved now.
  static int? get _end => switch (_periods.last.$2) { final end? => _past(end), null => null };

  /// An end in the future was written while the phone clock ran ahead: the period is over since this
  /// app run noticed it, at the latest.
  static int _past(int end) => end <= _nowSeconds() + 1 ? end : _endNoticed ??= _nowSeconds();

  static int? _endNoticed;

  /// The mark for a recording saved now: 0 when Omi transcribed, else when it was recorded. The
  /// phone dated it itself, unless it comes from the storage of [pendant]. That clock can be wrong:
  /// until the pendant was seen empty, only a date well after the last period makes sound Omi's.
  static int stamp(int start, int seconds, {String? pendant}) {
    if (isEmpty) return 0;
    final end = _end;
    if (pendant != null) return end != null && _recordedAfter(end, start, pendant) ? 0 : _nowSeconds();
    final after = end != null && start >= end && start <= _nowSeconds();
    return after || !covers(start, seconds) ? 0 : (start > 0 ? start : 1);
  }

  /// The mark for a file that native code saved (a watch copy, an old batch file): it does not say
  /// that the phone transcribed then. When that began is not known, so all from before its end waits.
  static int stampNative(int start, int seconds) {
    final mark = stamp(start, seconds);
    final phone = switch (_phoneEnded) {
      null => _periods.any((p) => p.$1 == p.$2 && start < p.$2!),
      0 => true,
      final ended => start < _past(ended),
    };
    return mark == 0 && phone ? max(start, 1) : mark;
  }

  static bool _recordedAfter(int end, int start, String pendant) =>
      start >= end + _clockMargin && start <= _nowSeconds() || _emptied(pendant) >= end + _settle;

  /// The phone clock can have been behind at the end of the period, and the pendant's ahead.
  static const _clockMargin = 86400;

  /// Sound from the storage of [pendant] that was, or may have been, recorded while this phone
  /// transcribed: it stays phone-only like all sound from that time.
  static bool keepsOnPhone(int start, String pendant) => switch (_phoneEnded) {
        null => false,
        0 => true,
        final ended => !_recordedAfter(_past(ended), start, pendant),
      };

  /// Names the confirmed Syncs of this account since its sign-in: a recording with this number in
  /// `Wal.syncApproval` may go. Erased with the account's settings, so what is left then waits again.
  static int get approval => SharedPreferencesUtil().getInt(_approvalKey);
  static String get _approvalKey => 'ownProviderSyncApproval:${SharedPreferencesUtil().uid}';

  /// The last Sync that also named the sound still on the pendant: its approval, the time, and what has
  /// passed since whatever the phone clock says. Not saved: after a restart the rest asks again.
  static (int, int, Stopwatch)? _pendantYes;

  static int approve({required bool pendant}) {
    final prefs = SharedPreferencesUtil();
    if (approval == 0) unawaited(prefs.saveInt(_approvalKey, DateTime.now().microsecondsSinceEpoch));
    if (pendant) _pendantYes = (approval, _nowSeconds(), clock.stopwatch()..start());
    return approval;
  }

  /// The approval for sound from the storage of [pendant], or null when no Sync named it. It lasts
  /// for that download only, and ends when the phone clock was set back: its date is wrong then.
  static int? pendantApproval(int start, String pendant) {
    if (_pendantYes case (final given, final until, final since)) {
      final passed = _nowSeconds() - until;
      if (passed < since.elapsed.inSeconds - _settle || passed >= _downloadWindow) _pendantYes = null;
      final named = start > 0 && start <= until && _emptied(pendant) < until + _settle;
      return _pendantYes != null && named && given == approval ? given : null;
    }
    return null;
  }

  static const _downloadWindow = 2 * 3600;

  /// [pendant] has nothing left on it, so all it sends later is recorded from now on, whatever its
  /// clock says. Saved once per period and once per confirmed Sync.
  static void pendantEmpty(String pendant) {
    final prefs = SharedPreferencesUtil();
    final since = [if (!isEmpty) _end ?? 0, _past(_phoneEnded ?? 0), _pendantYes?.$2 ?? 0].reduce(max);
    if (since == 0 || _nowSeconds() < since + _settle || _emptied(pendant) >= since + _settle) return;
    unawaited(prefs.saveInt(_emptiedKey(pendant), _nowSeconds()));
  }

  static int _emptied(String pendant) => SharedPreferencesUtil().getInt(_emptiedKey(pendant));

  static String _emptiedKey(String pendant) => 'ownProviderPendantEmptied:$pendant';

  /// The last packets of a recording reach the pendant's storage with a delay.
  static const _settle = 60;

  static bool _isOwn(CustomSttConfig config) => config.isEnabled && config.provider != SttProvider.onDeviceWhisper;

  /// At launch. A choice made before periods existed has no known start, so it covers everything
  /// recorded so far; an unreadable value does too.
  static Future<void> _load(SharedPreferencesUtil prefs) async {
    final raw = SharedPreferencesUtil._preferences?.get(key);
    try {
      _periods = raw == null
          ? const []
          : [for (final p in jsonDecode(raw as String) as List) ((p as List)[0] as int, p[1] as int?)];
    } catch (_) {
      _periods = const [(0, null)];
    }
    _phoneEnded = SharedPreferencesUtil._preferences?.get(phoneKey) as int?;
    _endNoticed = null;
    _pendantYes = null;
    if (!isEmpty) _end;
    _past(_phoneEnded ?? 0);
    await _follow(prefs, start: 0);
  }

  /// [config] becomes the choice.
  static Future<void> _begin(CustomSttConfig config, int start) async {
    if (config.provider == SttProvider.onDeviceWhisper) return _storePhone(0);
    if (_isOwn(config) && !isOpen) await _store([..._periods, (start, null)]);
  }

  /// Brings the periods in line with the saved choice. Signed out, nobody has chosen Omi yet: a
  /// period runs until the next account signs in ([signIn]).
  static Future<void> _follow(SharedPreferencesUtil prefs,
      {int? start, bool sameAccount = false, bool signIn = false}) async {
    // Whoever ended on-device transcription before the sign-out, its sound is not this sign-in's.
    if (_phoneEnded case final ended? when signIn && ended > 0) {
      final kept = _addPhoneEnd(ended);
      await _storePhone(null);
      await kept;
    }
    final config = prefs.customSttConfig, now = _nowSeconds();
    final begun = _begin(config, start ?? now);
    if (prefs.uid.isNotEmpty) await _endUnless(config, now, sameAccount: sameAccount);
    await begun;
  }

  static Future<void> _endUnless(CustomSttConfig config, int now, {required bool sameAccount}) async {
    final end = now + 1;
    if (onPhone && config.provider != SttProvider.onDeviceWhisper) {
      _endNoticed = now + 1;
      // After a sign-in it is not clear whose sound the pendant still has. Transcribed here, its text
      // would go to this account, so it waits like sound from an own provider's period.
      final ended = sameAccount ? null : _addPhoneEnd(end);
      await _storePhone(sameAccount ? end : null);
      await ended;
    }
    if (!isOpen || _isOwn(config)) return;
    _endNoticed = now + 1;
    final start = _periods.last.$1;
    // A start after the end was written while the phone clock ran ahead: the real one is not known.
    await _store([..._periods.take(_periods.length - 1), (start < end ? start : 0, end)]);
  }

  /// The end of on-device transcription as a period, before one that is open or ended later.
  static Future<void> _addPhoneEnd(int end) {
    final later = _periods.isNotEmpty && (_periods.last.$2 ?? end + 1) > end ? 1 : 0;
    final at = _periods.length - later;
    return _store([..._periods.take(at), (end, end), ..._periods.skip(at)]);
  }

  static Future<void> _storePhone(int? ended) async {
    if (_phoneEnded == ended) return;
    _phoneEnded = ended;
    try {
      final prefs = SharedPreferencesUtil._preferences;
      await (ended == null ? prefs?.remove(phoneKey) : prefs?.setInt(phoneKey, ended));
    } catch (e) {
      Logger.debug('End of on-device transcription not saved: $e');
    }
  }

  /// Takes effect at once. If the write is lost, the next launch derives the period again.
  static Future<void> _store(List<(int, int?)> periods) async {
    _periods = periods;
    try {
      await SharedPreferencesUtil._preferences?.setString(
          key,
          jsonEncode([
            for (final p in periods) [p.$1, p.$2]
          ]));
    } catch (e) {
      Logger.debug('Own provider periods not saved: $e');
    }
  }

  static int _nowSeconds() => clock.now().millisecondsSinceEpoch ~/ 1000;
}
