import 'dart:async';

import 'package:flutter/widgets.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/ui/format/speaker_names.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// Tells the owner that the phone is running out of space while the app is closed. The in-app
/// storage rows cover the open app.
///
/// Each kind shows at most once a day, only when the phone allows Omi's notifications and the
/// recording alerts in Device Settings are on. It goes away once there is space again.
class FullPhoneNotice {
  FullPhoneNotice({
    DateTime Function()? now,
    AppLifecycleState? Function()? lifecycle,
    Future<bool> Function(String title, String body)? show,
    void Function()? clear,
  })  : _now = now ?? DateTime.now,
        _lifecycle = lifecycle ?? (() => WidgetsBinding.instance.lifecycleState),
        _show = show ?? _showNotification,
        _clear = clear ?? _clearNotification;

  static FullPhoneNotice instance = FullPhoneNotice();

  static const notificationId = 15502;
  static const route = '/offline-sync';
  static const interval = Duration(days: 1);

  /// A dropped connection often returns within seconds, so a pendant's sound must stay refused this
  /// long before recording counts as paused.
  static const pausedAfter = Duration(minutes: 1);

  /// How soon a notice the phone did not show (notifications off) may be tried again.
  static const retryAfter = Duration(minutes: 10);

  final DateTime Function() _now;
  final AppLifecycleState? Function() _lifecycle;
  final Future<bool> Function(String title, String body) _show;
  final void Function() _clear;

  final _triedAt = <FullPhoneNoticeKind, DateTime>{};
  bool _shown = false;
  DateTime? _refusedSince;

  /// The phone accepted a recording. [low] is the early warning's own threshold.
  void onRecordingAccepted({required bool low}) {
    _refusedSince = null;
    if (low) {
      _tell(FullPhoneNoticeKind.almostFull);
    } else if (_shown) {
      _shown = false;
      _clear();
    }
  }

  /// The full phone refused sound. [reachesServer] means it is still sent live, so recording goes on.
  void onSoundRefused({required bool reachesServer, required bool microphone}) {
    if (reachesServer) {
      _refusedSince = null;
      return;
    }
    final now = _now();
    final since = _refusedSince ??= now;
    // The first refusal stops the phone's microphone, so no later one follows.
    if (microphone || now.difference(since) >= pausedAfter) _tell(FullPhoneNoticeKind.recordingPaused);
  }

  void _tell(FullPhoneNoticeKind kind) {
    final state = _lifecycle();
    if (state == null || state == AppLifecycleState.resumed || state == AppLifecycleState.inactive) return;
    final preferences = SharedPreferencesUtil();
    if (!preferences.syncAlertsEnabled) return;
    final now = _now();
    if (_within(interval, DateTime.fromMillisecondsSinceEpoch(preferences.getInt(kind.shownAtKey)), now)) return;
    if (_within(retryAfter, _triedAt[kind], now)) return;
    _triedAt[kind] = now;
    unawaited(_send(kind, now));
  }

  /// False when the clock was set back past [at], so a wrong date cannot silence the notice for long.
  static bool _within(Duration window, DateTime? at, DateTime now) =>
      at != null && !now.isBefore(at) && now.difference(at) < window;

  Future<void> _send(FullPhoneNoticeKind kind, DateTime now) async {
    try {
      final l10n = globalNavigatorKey.currentContext?.l10n ?? SpeakerNames.contextFreeL10n();
      final (title, body) = textFor(kind, l10n);
      if (!await _show(title, body)) return;
      _shown = true;
      await SharedPreferencesUtil().saveInt(kind.shownAtKey, now.millisecondsSinceEpoch);
    } catch (e) {
      Logger.debug('FullPhoneNotice: ${kind.name} not shown: ${e.runtimeType}');
    }
  }

  static (String, String) textFor(FullPhoneNoticeKind kind, AppLocalizations l10n) => switch (kind) {
        FullPhoneNoticeKind.almostFull => (l10n.phoneStorageAlmostFull, l10n.phoneStorageAlmostFullBody),
        FullPhoneNoticeKind.recordingPaused => (l10n.capturePhoneStorageFull, l10n.phoneOnlyRecordingPaused),
      };

  static Future<bool> _showNotification(String title, String body) => NotificationService.instance.createNotification(
        title: title,
        body: body,
        notificationId: notificationId,
        payload: const {'navigate_to': route},
      );

  static void _clearNotification() => NotificationService.instance.clearNotification(notificationId);
}

enum FullPhoneNoticeKind {
  almostFull('fullPhoneNoticeAlmostFullAt'),
  recordingPaused('fullPhoneNoticePausedAt');

  const FullPhoneNoticeKind(this.shownAtKey);

  final String shownAtKey;
}
