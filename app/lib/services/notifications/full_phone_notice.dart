// Rechecks storage before posting a background recording alert.
// Owns the shared notification slot and each kind’s device-wide daily limit.
import 'dart:async';

import 'package:flutter/widgets.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/ui/format/speaker_names.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

class FullPhoneNotice {
  FullPhoneNotice({
    DateTime Function()? now,
    AppLifecycleState? Function()? lifecycle,
    Future<bool> Function(String, String, Future<bool> Function())? show,
    Future<void> Function(int)? clear,
  })  : _now = now ?? DateTime.now,
        _lifecycle = lifecycle ?? (() => WidgetsBinding.instance.lifecycleState),
        _show = show ?? _showNotification,
        _clear = clear ?? _clearNotification;

  static FullPhoneNotice instance = FullPhoneNotice();

  static const notificationId = 15502;
  static const payload = {'navigate_to': '/offline-sync'};
  static const interval = Duration(days: 1);
  static const pausedAfter = Duration(minutes: 1);
  static const retryAfter = Duration(minutes: 10);
  static const _maxFrameGap = Duration(seconds: 2);

  final DateTime Function() _now;
  final AppLifecycleState? Function() _lifecycle;
  final Future<bool> Function(String, String, Future<bool> Function()) _show;
  final Future<void> Function(int) _clear;
  final _triedAt = <FullPhoneNoticeKind, DateTime>{};
  FullPhoneNoticeKind? _active;
  DateTime? _refusedSince;
  DateTime? _lastRefusal;
  Object? _capture;
  bool _microphone = false;
  int _revision = 0;
  Future<void>? _posting;

  // A previous process can leave a notification behind. Never reset the daily limits here.
  void reset({bool restarting = false}) {
    _refusedSince = _lastRefusal = null;
    _capture = null;
    _revision++;
    if (_active != null || restarting) _serialize(() => _clear(notificationId));
    _active = null;
  }

  void onLiveRecovery() {
    if (!_microphone) onFrameAccepted();
  }

  void onFrameAccepted() {
    if (_lastRefusal != null || _active == FullPhoneNoticeKind.recordingPaused) reset();
  }

  void onRecordingSaved({required bool low, required Future<bool> Function() stillLow}) {
    onFrameAccepted();
    if (!low) {
      reset();
    } else {
      _tell(FullPhoneNoticeKind.almostFull, stillLow);
    }
  }

  void onSoundRefused({
    required Object capture,
    required bool microphone,
    required Future<bool> Function() stillBlocked,
  }) {
    final now = _now();
    final gap = _lastRefusal == null ? null : now.difference(_lastRefusal!);
    if (gap != null && (gap.isNegative || gap > _maxFrameGap || capture != _capture)) reset();
    _capture = capture;
    _microphone = microphone;
    _lastRefusal = now;
    final since = _refusedSince ??= now;
    if (microphone || now.difference(since) >= pausedAfter) {
      _tell(FullPhoneNoticeKind.recordingPaused, () async {
        if (!await stillBlocked()) return false;
        final last = _lastRefusal;
        return microphone || (last != null && _now().difference(last) <= _maxFrameGap);
      });
    }
  }

  bool get _background => switch (_lifecycle()) {
        AppLifecycleState.hidden || AppLifecycleState.paused || AppLifecycleState.detached => true,
        _ => false,
      };

  void _tell(FullPhoneNoticeKind kind, Future<bool> Function() recheck) {
    final prefs = SharedPreferencesUtil();
    if (!_background || !prefs.syncAlertsEnabled || prefs.uid.isEmpty) return;
    final now = _now();
    final sent = prefs.getInt(kind.shownAtKey);
    if (sent > 0 && now.millisecondsSinceEpoch - sent < interval.inMilliseconds) return;
    final tried = _triedAt[kind];
    if (tried != null && now.difference(tried) < retryAfter) return;
    _triedAt[kind] = now;
    final owner = prefs.uid;
    final revision = ++_revision;
    bool current() => revision == _revision && _background && prefs.uid == owner && prefs.syncAlertsEnabled;
    // Serialize the shared id so cancellation of a late post cannot remove its replacement.
    _serialize(() => _send(kind, current, recheck));
  }

  void _serialize(Future<void> Function() operation) {
    final task = _posting = _posting?.then((_) => operation()) ?? operation();
    unawaited(task.whenComplete(() {
      if (identical(_posting, task)) _posting = null;
    }));
  }

  Future<void> _send(FullPhoneNoticeKind kind, bool Function() current, Future<bool> Function() recheck) async {
    try {
      if (!current()) return;
      final l10n = globalNavigatorKey.currentContext?.l10n ?? SpeakerNames.contextFreeL10n();
      final (title, body) = textFor(kind, l10n);
      if (!await _show(title, body, () async => current() && await recheck() && current())) return;
      if (!current()) {
        await _clear(notificationId);
        return;
      }
      _active = kind;
      await SharedPreferencesUtil().saveInt(kind.shownAtKey, _now().millisecondsSinceEpoch);
    } catch (e) {
      Logger.debug('FullPhoneNotice: ${kind.name} not shown: ${e.runtimeType}');
    }
  }

  static (String, String) textFor(FullPhoneNoticeKind kind, AppLocalizations l10n) => switch (kind) {
        FullPhoneNoticeKind.almostFull => (l10n.phoneStorageAlmostFull, l10n.phoneStorageAlmostFullBody),
        FullPhoneNoticeKind.recordingPaused => (l10n.phoneStorageCannotSave, l10n.phoneStorageCannotSaveBody),
      };

  static Future<bool> _showNotification(String title, String body, Future<bool> Function() valid) =>
      NotificationService.instance.createNotification(
        title: title,
        body: body,
        notificationId: notificationId,
        payload: payload,
        beforePost: valid,
      );

  static Future<void> _clearNotification(int id) => NotificationService.instance.clearNotification(id);
}

enum FullPhoneNoticeKind {
  almostFull('fullPhoneNoticeAlmostFullAt'),
  recordingPaused('fullPhoneNoticePausedAt');

  const FullPhoneNoticeKind(this.shownAtKey);
  final String shownAtKey;
}
