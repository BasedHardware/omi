import 'dart:async';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/retention_tuning.dart';

/// Reminders on this phone are scoped to the signed-in owner. A visit after 30 days
/// creates one new opportunity even when an earlier trial reminder was answered.
class HomeSetupReminder {
  HomeSetupReminder(this.uid);

  final String uid;
  final _prefs = SharedPreferencesUtil();
  String _key(String field) => 'homeSetup:$uid:$field';
  String? _visibleGuide;

  /// Time away from Home after which a visit is a return: 30 days unless the tuning payload says otherwise.
  static Duration get returnAfter => Duration(days: RetentionKnob.setupReminderReturnDays.value);

  bool get voiceAnswered => _prefs.getBool(_key('voiceAnswered'));
  void answerVoice() => unawaited(_prefs.saveBool(_key('voiceAnswered'), true));

  void endPresentation() => _visibleGuide = null;

  void beginVisit(DateTime now) {
    final previous = _prefs.getInt(_key('lastVisit'));
    if (previous > 0 && now.difference(DateTime.fromMillisecondsSinceEpoch(previous)) > returnAfter) {
      unawaited(_prefs.saveInt(_key('returned'), now.millisecondsSinceEpoch));
    }
    recordActivity(now);
  }

  void recordActivity(DateTime now) => unawaited(_prefs.saveInt(_key('lastVisit'), now.millisecondsSinceEpoch));

  String? guideFor(DateTime now, DateTime? trialStart) {
    final returned = _prefs.getInt(_key('returned'));
    final returnAge = now.millisecondsSinceEpoch - returned;
    final returning = returned > 0 && returnAge >= 0 && returnAge < const Duration(days: 1).inMilliseconds;
    final episode = returning
        ? 'return:$returned'
        : trialStart == null
            ? null
            : 'trial:${trialStart.millisecondsSinceEpoch}';
    if (episode == null || _prefs.getString(_key('answered')) == episode) return null;
    final stamp = _stamp(episode, now);
    if (_visibleGuide == stamp) return episode;
    if (_prefs.getString(_key('impression')) == stamp ||
        (returning && _prefs.getInt(_key('returnShown')) == returned)) {
      return null;
    }
    return episode;
  }

  String _stamp(String episode, DateTime now) {
    final day = now.toLocal();
    return '$episode/${day.year}-${day.month}-${day.day}';
  }

  bool isShowing(String episode, DateTime now) => _visibleGuide == _stamp(episode, now);

  void shown(String episode, DateTime now) {
    final stamp = _stamp(episode, now);
    if (_visibleGuide == stamp) return;
    _visibleGuide = stamp;
    unawaited(_prefs.saveString(_key('impression'), stamp));
    if (episode.startsWith('return:')) unawaited(_prefs.saveInt(_key('returnShown'), _prefs.getInt(_key('returned'))));
  }

  void answerGuide(String episode) => unawaited(_prefs.saveString(_key('answered'), episode));
}
