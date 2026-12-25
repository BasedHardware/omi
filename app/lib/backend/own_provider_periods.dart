// When this phone transcribed with the user's own provider instead of Omi.
// Capture settings are erased at sign-out; these periods are not.
part of 'preferences.dart';

/// A recording gets its mark from here when it is saved on the phone ([stamp]). Rows saved before
/// marks existed are matched by time ([covers]). On-device transcription is not a period: its
/// recordings carry `onDeviceOnly`. A phone that never used an own provider has no periods.
abstract final class OwnProviderPeriods {
  static const key = 'ownProviderPeriods';

  /// Start and end in epoch seconds. Only the last period can be open (no end).
  static List<(int, int?)> _periods = const [];

  static bool get isEmpty => _periods.isEmpty;

  /// An own provider is the choice now.
  static bool get isOpen => _periods.isNotEmpty && _periods.last.$2 == null;

  /// While the last period is open its start says nothing: the phone clock can have been corrected.
  static bool covers(int start, int seconds) =>
      _periods.any((p) => p.$2 == null || start + (seconds > 0 ? seconds : 1) > p.$1 && start < p.$2!);

  /// The end of the last period for sound saved now. An end in the future was written while the
  /// phone clock ran ahead: the period is over since this app run noticed it, at the latest.
  static int? get _end {
    final end = _periods.last.$2;
    return end == null || end <= _nowSeconds() + 1 ? end : _endNoticed ??= _nowSeconds();
  }

  static int? _endNoticed;

  /// The mark for a recording saved now: 0 when Omi transcribed, else when it was recorded. The
  /// phone dated it itself, unless it comes from the storage of [pendant]. That clock can be wrong:
  /// until the pendant was seen empty, only a date after the last period makes sound Omi's.
  static int stamp(int start, int seconds, {String? pendant}) {
    if (isEmpty) return 0;
    final now = _nowSeconds(), end = _end;
    final after = end != null && start >= end && start <= now;
    if (pendant == null) return after || !covers(start, seconds) ? 0 : (start > 0 ? start : 1);
    return after || end != null && _emptied(pendant) >= end + _settle ? 0 : now;
  }

  /// Names the confirmed Syncs of this account since its sign-in: a recording with this number in
  /// `Wal.syncApproval` may go. Erased with the account's settings, so what is left then waits again.
  static int get approval => SharedPreferencesUtil().getInt(_approvalKey);
  static String get _approvalKey => 'ownProviderSyncApproval:${SharedPreferencesUtil().uid}';

  /// The Sync that also named the sound still on the pendant took what was recorded until then.
  static String get _pendantKey => 'ownProviderSyncApprovedUntil:${SharedPreferencesUtil().uid}';

  static int approve({required bool pendant}) {
    final prefs = SharedPreferencesUtil();
    if (approval == 0) unawaited(prefs.saveInt(_approvalKey, DateTime.now().microsecondsSinceEpoch));
    if (pendant) unawaited(prefs.saveInt(_pendantKey, _nowSeconds()));
    return approval;
  }

  /// The approval for sound from the storage of [pendant], or null when no Sync named it.
  static int? pendantApproval(int start, String pendant) {
    final until = SharedPreferencesUtil().getInt(_pendantKey);
    return start > 0 && start <= until && until <= _nowSeconds() && _emptied(pendant) < until + _settle
        ? approval
        : null;
  }

  /// [pendant] has nothing left on it, so all it sends later is recorded from now on, whatever its
  /// clock says. Saved once per period and once per confirmed Sync.
  static void pendantEmpty(String pendant) {
    final prefs = SharedPreferencesUtil();
    final ended = isEmpty ? 0 : _end ?? 0, approved = prefs.getInt(_pendantKey);
    final since = ended > approved ? ended : approved;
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
    _endNoticed = null;
    if (!isEmpty) _end;
    if (!isOpen && _isOwn(prefs.customSttConfig)) await _begin(0);
    await _endIfOmi(prefs);
  }

  static Future<void> _begin(int start) async {
    if (isOpen) return;
    await _store([..._periods, (start, null)]);
  }

  /// Signed out, nobody has chosen Omi yet: the period runs until the next account signs in.
  static Future<void> _endIfOmi(SharedPreferencesUtil prefs) {
    if (!isOpen || prefs.uid.isEmpty || _isOwn(prefs.customSttConfig)) return Future.value();
    final start = _periods.last.$1, end = _nowSeconds() + 1;
    // A start after the end was written while the phone clock ran ahead: the real one is not known.
    return _store([..._periods.take(_periods.length - 1), (start < end ? start : 0, end)]);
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

  static int _nowSeconds() => DateTime.now().millisecondsSinceEpoch ~/ 1000;
}
