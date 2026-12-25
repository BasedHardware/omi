// When this phone transcribed with the user's own provider instead of Omi.
// Capture settings are erased at sign-out; these periods are not.
part of 'preferences.dart';

/// Recordings are matched by the time they were made, so audio with no row in the index at the
/// time (still on the pendant, or in a native file) is covered as well. On-device transcription is
/// not a period: its recordings carry `onDeviceOnly`. A phone that never used an own provider has
/// no periods.
abstract final class OwnProviderPeriods {
  static const key = 'ownProviderPeriods';

  /// Start and end in epoch seconds. Only the last period can be open (no end).
  static List<(int, int?)> _periods = const [];

  static bool get isEmpty => _periods.isEmpty;

  static bool covers(int start, int seconds) =>
      _periods.any((p) => start + (seconds > 0 ? seconds : 1) > p.$1 && start < (p.$2 ?? start + 1));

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

  static Future<void> _begin(int start) => _open ? Future.value() : _store([..._periods, (start, null)]);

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
