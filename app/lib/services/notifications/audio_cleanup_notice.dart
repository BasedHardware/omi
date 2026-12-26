// A receipt starts the waiting period only after the system accepts a warning
// or the Home row is painted on screen. A failed or unknown result never does.
import 'dart:async';

import 'package:flutter/widgets.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/notifications/full_phone_notice.dart';
import 'package:omi/ui/format/speaker_names.dart';
import 'package:omi/utils/l10n_extensions.dart';

class AudioCleanupNotice {
  AudioCleanupNotice(
      {DateTime Function()? now,
      AppLifecycleState? Function()? lifecycle,
      Future<bool> Function(bool Function())? post})
      : _now = now ?? DateTime.now,
        _lifecycle = lifecycle ?? (() => WidgetsBinding.instance.lifecycleState),
        _post = post ?? _show;

  static AudioCleanupNotice instance = AudioCleanupNotice();
  static const notificationId = 15503;
  static const _day = Duration(days: 1);
  final DateTime Function() _now;
  final AppLifecycleState? Function() _lifecycle;
  final Future<bool> Function(bool Function()) _post;
  final pending = ValueNotifier<String?>(null);
  String? _paintedOwner;
  bool _posting = false;
  bool _saving = false;

  String _key(String owner) => 'audioCleanupWarnedAt:$owner';

  // A notice covers copies already confirmed when shown, for one cleanup day.
  // An old notice cannot unlock future uploads or an intervening account.
  int? warnedThrough() {
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    if (owner.isEmpty || _saving) return null;
    final now = _now().millisecondsSinceEpoch;
    final shown = prefs.getInt(_key(owner));
    final elapsed = now - shown;
    if (shown > 0 && elapsed >= 0 && elapsed < 2 * _day.inMilliseconds) {
      if (elapsed < _day.inMilliseconds) return null;
      pending.value = null;
      return shown ~/ 1000;
    }
    _paintedOwner = null;
    pending.value = owner;
    if (!_posting && _background && prefs.syncAlertsEnabled) unawaited(_notify(owner));
    return null;
  }

  bool get _background => _lifecycle() == AppLifecycleState.paused || _lifecycle() == AppLifecycleState.hidden;

  Future<void> _notify(String owner) async {
    _posting = true;
    final prefs = SharedPreferencesUtil();
    bool current() => pending.value == owner && prefs.uid == owner && prefs.syncAlertsEnabled && _background;
    try {
      final now = _now().millisecondsSinceEpoch;
      const key = 'audioCleanupNoticeAttempt';
      final last = prefs.getInt(key);
      if (last > 0 && now - last < _day.inMilliseconds) return;
      // Do not repeat a post with a lost reply. Home remains available.
      if (!await prefs.saveInt(key, now) || !current()) return;
      if (await _post(current) && current()) await _record(owner);
    } catch (_) {
      // A missing reply is not proof that the warning reached the phone.
    } finally {
      _posting = false;
    }
  }

  Future<void> painted(String owner) async {
    if (_paintedOwner != owner && _lifecycle() == AppLifecycleState.resumed) await _record(owner, inApp: true);
  }

  Future<void> _record(String owner, {bool inApp = false}) async {
    final prefs = SharedPreferencesUtil();
    if (_saving || pending.value != owner || prefs.uid != owner) return;
    _saving = true;
    var saved = false;
    try {
      saved = await prefs.saveInt(_key(owner), _now().millisecondsSinceEpoch);
      if (saved && pending.value == owner) {
        if (inApp) {
          _paintedOwner = owner;
        } else {
          pending.value = null;
        }
      }
    } catch (_) {
      // Keep the in-app fallback available.
    } finally {
      // The shared preferences cache updates optimistically even on a refused write.
      if (!saved) {
        try {
          await prefs.remove(_key(owner));
        } catch (_) {}
      }
      _saving = false;
    }
  }

  static Future<bool> _show(bool Function() current) {
    final l10n = globalNavigatorKey.currentContext?.l10n ?? SpeakerNames.contextFreeL10n();
    return NotificationService.instance.createNotification(
      title: l10n.autoRemoveSyncedCopiesTitle,
      body: l10n.audioCleanupTomorrow,
      notificationId: notificationId,
      payload: FullPhoneNotice.payload,
      canPost: current,
    );
  }
}
