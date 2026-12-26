// The paused-pendant experiment (product/experiments/paused-pendant-reminder.md): a connected pendant
// that has been paused for 12 hours gets one phone notification and a Resume button on Home's paused
// row. Half of the assigned accounts get both, half keep today's app. Nothing here ever resumes.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/server_experiments.dart';
import 'package:omi/services/notifications/notification_service.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// One enrolled pause. It is kept until the pendant records again, so a phone recording that borrows
/// and restores the pause, or an app restart, is still the same pause and never earns a second reminder.
typedef _Pause = ({String uid, String arm, int enrolledAt, bool notified, bool ended});

class PausedPendantReminder {
  PausedPendantReminder({
    String Function()? arm,
    Future<bool> Function()? notificationsAllowed,
    Future<bool> Function(bool Function() current)? post,
    void Function()? withdraw,
    bool Function()? Function()? session,
    void Function(RegisteredEvent event)? emit,
  })  : _arm = arm ?? _assignedArm,
        _notificationsAllowed = notificationsAllowed ?? _allowed,
        _post = post ?? _postNotification,
        _withdraw = withdraw ?? _withdrawNotification,
        _session = session ?? _signedInSession,
        _emit = emit ?? const TypedEvents().emit;

  static PausedPendantReminder instance = PausedPendantReminder();

  /// Assigned by the server, once per account (`ServerExperiments`).
  static const enabledFlag = 'paused-pendant-reminder';
  static const testArm = 'test';
  static const controlArm = 'control';

  static const wait = Duration(hours: 12);

  /// No pause is enrolled from this moment on, whatever the server rule says.
  static final endsAt = DateTime.utc(2027, 1, 31);

  /// Its own id: the low-battery alert uses the default one and would replace it.
  static const notificationId = 12012;
  static const notificationType = 'paused_pendant_reminder';

  /// The tap opens the Home tab.
  static const payload = {'navigate_to': '/conversations', 'type': notificationType};

  static const _storeKey = 'pausedPendantReminder';

  final String Function() _arm;
  final Future<bool> Function() _notificationsAllowed;
  final Future<bool> Function(bool Function() current) _post;
  final void Function() _withdraw;

  /// Whether the session of this moment is still the current one; null while there is none.
  final bool Function()? Function() _session;
  final void Function(RegisteredEvent event) _emit;
  final _prefs = SharedPreferencesUtil();

  /// Whether Home's paused row offers Resume: this pause is enrolled in the test arm.
  bool get offersResume {
    final pause = _read();
    return pause != null && !pause.ended && pause.arm == testArm && !_prefs.doubleTapPausesMuting;
  }

  /// Call when the app is awake, the pendant is connected and paused. [pausedSince] is when this phone
  /// first knew of the pause, so it can only be too recent. True when this call enrolled the pause.
  bool check({required DateTime? pausedSince, required DateTime now}) {
    // Someone who pauses with the button records on demand: a long pause is their choice.
    if (_prefs.uid.isEmpty || _prefs.doubleTapPausesMuting) return false;
    if (pausedSince == null || now.difference(pausedSince) < wait) return false;
    final current = _session();
    if (current == null) return false;
    var pause = _read();
    Future<void>? enrolling;
    if (pause == null || pause.ended) {
      if (!now.isBefore(endsAt)) return false;
      final arm = _arm();
      if (arm != testArm && arm != controlArm) return false;
      pause = (uid: _prefs.uid, arm: arm, enrolledAt: now.millisecondsSinceEpoch, notified: false, ended: false);
      _write(pause);
      enrolling = _reportEnrolled(arm, now.difference(pausedSince), current);
    }
    // The arm is read again so that switching the experiment off also stops a reminder still waiting.
    if (pause.arm == testArm && !pause.notified && !SyncHealthWatchdog.isQuietHours(now) && _arm() == testArm) {
      unawaited(_notify(pause, current, after: enrolling));
    }
    return enrolling != null;
  }

  /// The pendant was resumed, by anyone and from anywhere.
  void pauseEnded({bool onHome = false}) {
    final pause = _read();
    if (pause == null || pause.ended) return;
    _write(_with(pause, ended: true));
    if (pause.notified) _withdraw();
    _emit(PausedOmiReminderResumed(
      arm: PausedOmiReminderResumedArm.values.byName(pause.arm),
      notified: pause.notified,
      onHome: onHome,
    ));
  }

  /// Pendant audio reached the phone.
  void audioArrived(DateTime now) {
    final pause = _read();
    if (pause == null || !pause.ended) return;
    unawaited(_prefs.remove(_storeKey));
    _emit(PausedOmiReminderRecorded(
      arm: PausedOmiReminderRecordedArm.values.byName(pause.arm),
      hoursSinceEnrolled: now.difference(DateTime.fromMillisecondsSinceEpoch(pause.enrolledAt)).inHours,
    ));
  }

  /// Call when the session may have changed. A reminder ends with its session.
  void sessionChanged() {
    if (_read() == null || _session() == null) _withdraw();
  }

  void tapped() => _emit(const PausedOmiReminderTapped());

  Future<void> _reportEnrolled(String arm, Duration paused, bool Function() current) async {
    final allowed = await _notificationsAllowed();
    if (!current()) return;
    _emit(PausedOmiReminderEnrolled(
      arm: PausedOmiReminderEnrolledArm.values.byName(arm),
      hoursPaused: paused.inHours,
      notificationsAllowed: allowed,
    ));
  }

  /// Marked before it is posted: a crash in between costs the reminder, never sends a second one.
  Future<void> _notify(_Pause pause, bool Function() current, {Future<void>? after}) async {
    _write(_with(pause, notified: true));
    await after;
    final posted = await _post(current);
    if (!current()) {
      if (posted) _withdraw();
      return;
    }
    final stored = _read();
    final same = stored != null && stored.enrolledAt == pause.enrolledAt;
    if (!posted) {
      // Notifications are off for Omi, so nothing was shown. Allowed later, this pause may still have its one.
      if (same) _write(_with(stored, notified: false));
      return;
    }
    if (!same || stored.ended) _withdraw();
    _emit(const PausedOmiReminderNotified());
  }

  static _Pause _with(_Pause pause, {bool? notified, bool? ended}) => (
        uid: pause.uid,
        arm: pause.arm,
        enrolledAt: pause.enrolledAt,
        notified: notified ?? pause.notified,
        ended: ended ?? pause.ended,
      );

  _Pause? _read() {
    final raw = _prefs.getString(_storeKey);
    if (raw.isEmpty) return null;
    try {
      final map = jsonDecode(raw) as Map<String, dynamic>;
      if (map['uid'] != _prefs.uid) return null;
      return (
        uid: map['uid'] as String,
        arm: map['arm'] as String,
        enrolledAt: map['enrolled_at'] as int,
        notified: map['notified'] as bool,
        ended: map['ended'] as bool,
      );
    } catch (_) {
      return null;
    }
  }

  void _write(_Pause pause) => unawaited(_prefs.saveString(
      _storeKey,
      jsonEncode({
        'uid': pause.uid,
        'arm': pause.arm,
        'enrolled_at': pause.enrolledAt,
        'notified': pause.notified,
        'ended': pause.ended,
      })));

  static String _assignedArm() =>
      ServerExperiments.instance.arm(enabledFlag, fallback: '', known: const {testArm, controlArm});

  static Future<bool> _allowed() => NotificationService.instance.hasNotificationPermissions();

  static bool Function()? _signedInSession() {
    final session = AuthService.instance.cachedAccountSession;
    return session == null ? null : () => AuthService.instance.isSessionSnapshotCurrent(session);
  }

  static Future<bool> _postNotification(bool Function() current) => NotificationService.instance.createNotification(
        title: globalNavigatorKey.currentContext?.l10n.omiStillPaused ?? 'Omi is still paused',
        notificationId: notificationId,
        payload: payload,
        canPost: current,
      );

  static void _withdrawNotification() => NotificationService.instance.clearNotification(notificationId);

  @visibleForTesting
  static void resetForTesting() => instance = PausedPendantReminder();
}
