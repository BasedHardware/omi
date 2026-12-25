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

  static bool covers(int start, int seconds) =>
      _periods.any((p) => start + (seconds > 0 ? seconds : 1) > p.$1 && start < (p.$2 ?? start + 1));

  /// The last Sync the user confirmed, which covers everything recorded until then. Erased with the
  /// account's settings at sign-out, so what is left then waits again.
  static int get approvedUntil => SharedPreferencesUtil().getInt(_approvedKey);
  static String get _approvedKey => 'ownProviderSyncApprovedUntil:${SharedPreferencesUtil().uid}';
  static void approveRecorded() => unawaited(SharedPreferencesUtil().saveInt(_approvedKey, _nowSeconds()));

  /// The mark for a recording saved now: 0 when Omi transcribed, else when it was recorded. The
  /// phone dated it itself, unless it comes from the storage of [pendant]. That clock can be wrong,
  /// so what cannot be Omi's for sure counts as the own provider's.
  static int stamp(int start, int seconds, {String? pendant}) {
    if (isEmpty) return 0;
    if (pendant == null) return !covers(start, seconds) ? 0 : (start > 0 ? start : 1);
    final now = _nowSeconds();
    final emptied = SharedPreferencesUtil().getInt(_emptiedKey(pendant));
    if (!_open && emptied >= _periods.last.$2! + _settle) return 0;
    if (!_open && start > 0 && start <= now && !covers(start, seconds)) return 0;
    final approved = approvedUntil;
    return start > 0 && start <= approved && emptied < approved + _settle ? approved : now;
  }

  /// [pendant] has nothing left on it, so all it sends later is recorded from now on, whatever its
  /// clock says. Saved once per period and once per confirmed Sync.
  static void pendantEmpty(String pendant) {
    if (isEmpty) return;
    final ended = _periods.last.$2 ?? 0, approved = approvedUntil;
    final since = ended > approved ? ended : approved;
    final prefs = SharedPreferencesUtil();
    if (since == 0 || _nowSeconds() < since + _settle || prefs.getInt(_emptiedKey(pendant)) >= since + _settle) return;
    unawaited(prefs.saveInt(_emptiedKey(pendant), _nowSeconds()));
  }

  static String _emptiedKey(String pendant) => 'ownProviderPendantEmptied:$pendant';

  /// The last packets of a recording reach the pendant's storage with a delay.
  static const _settle = 60;

  static bool _isOwn(CustomSttConfig config) => config.isEnabled && config.provider != SttProvider.onDeviceWhisper;

  static bool get _open => _periods.isNotEmpty && _periods.last.$2 == null;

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
    if (!_open && _isOwn(prefs.customSttConfig)) await _begin(0);
    await _endIfOmi(prefs);
  }

  static Future<void> _begin(int start) async {
    if (_open) return;
    await _store([..._periods, (start, null)]);
  }

  /// Signed out, nobody has chosen Omi yet: the period runs until the next account signs in.
  static Future<void> _endIfOmi(SharedPreferencesUtil prefs) {
    if (!_open || prefs.uid.isEmpty || _isOwn(prefs.customSttConfig)) return Future.value();
    return _store([..._periods.take(_periods.length - 1), (_periods.last.$1, _nowSeconds() + 1)]);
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
