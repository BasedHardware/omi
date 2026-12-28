import 'dart:convert';
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/connectivity_service.dart';
import 'package:omi/utils/off_ui_isolate.dart';

import 'native_custody_diagnostics.dart';

typedef RecordingSignIn = ({int auth, int issued, bool Function() current});

/// One fresh server clock per directory pass. No cached bearer or preference
/// timestamp can establish a sign-in across an upgrade.
Future<RecordingSignIn?> freshRecordingSignIn(String uid) async {
  try {
    final auth = AuthService.instance;
    final session = auth.cachedAccountSession;
    if (session == null || session.ownerUid != uid) return null;
    final user = auth.getFirebaseUser() as User?;
    if (user == null || user.uid != uid) return null;
    final token = await user.getIdTokenResult(true).timeout(const Duration(seconds: 5));
    final claims = token.claims;
    final signedIn = claims?['auth_time'], issued = claims?['iat'];
    if (claims?['sub'] != uid || signedIn is! int || issued is! int || signedIn <= 0 || issued < signedIn) {
      return null;
    }
    return (auth: signedIn, issued: issued, current: () => auth.isSessionSnapshotCurrent(session));
  } catch (_) {
    return null; // Retry at the next intake, including after offline startup.
  }
}

// Only deferrals survive a scan. Never reuse a successful admission or a token.
typedef RecordingRetryClock = ({int session, int reconnections, int elapsed});

class LegacyRecordingOwners {
  @visibleForTesting
  static Future<RecordingSignIn?> Function(String)? signInForTesting;

  @visibleForTesting
  static RecordingRetryClock? retryClockForTesting;

  static final _elapsed = Stopwatch()..start();
  static final _waiting = <String, ({(DateTime, DateTime, int) file, int until})>{};
  static (String, int, int)? _window;

  static RecordingRetryClock? _clock(String uid) {
    if (signInForTesting != null) return retryClockForTesting ?? (session: 0, reconnections: 0, elapsed: 0);
    try {
      final session = AuthService.instance.cachedAccountSession;
      if (session == null || session.ownerUid != uid) return null;
      return (
        session: session.generation,
        reconnections: ConnectivityService().reconnections,
        elapsed: _elapsed.elapsed.inSeconds
      );
    } catch (_) {
      return null;
    }
  }

  // This instance belongs to a single directory scan, including a failed refresh.
  Future<RecordingSignIn?>? _login;
  int? _received;
  (String, int, int)? _scanWindow;
  static final _native = RegExp(r'^audio_omibatch(overflow|limitless|phone(auto)?)?_(opus|pcm16|pcm8|aac|lc3)_');

  LegacyRecordingOwners(this.stamps, this.corruptModified);
  final Map<String, String> stamps;
  final DateTime? corruptModified;
  static Future<LegacyRecordingOwners> read(Directory dir) async {
    final file = File('${dir.path}/omibatch_owners.json');
    if (!await file.exists()) return LegacyRecordingOwners({}, null);
    final modified = (await file.stat()).modified;
    try {
      final raw = await file.readAsString();
      final stamps = await offUiIsolate(() => Map<String, String>.from(jsonDecode(raw) as Map),
          size: raw.length, threshold: 16 * 1024);
      return LegacyRecordingOwners(stamps, null);
    } catch (_) {
      return LegacyRecordingOwners({}, modified);
    }
  }

  Future<String?> resolve(File file, String name, String uid, {required int timerStart}) async {
    if (corruptModified != null) {
      if (!await file.exists()) {
        nativeCustodyObserved(NativeCustodyObservedOutcome.legacyOwnersDeferred);
        return null;
      }
      // Native timestamp is creation time; also require newer file metadata.
      final modified = (await file.stat()).modified;
      if (timerStart * 1000 <= corruptModified!.millisecondsSinceEpoch || !modified.isAfter(corruptModified!)) {
        nativeCustodyObserved(NativeCustodyObservedOutcome.legacyOwnersDeferred);
        return null;
      }
    }
    final stamped = stamps[name];
    if (stamped != null) return stamped.trim().isEmpty || stamped == 'legacy' ? null : stamped;
    if (!_native.hasMatch(name) || uid.isEmpty || uid == 'legacy' || SharedPreferencesUtil().uid != uid) return null;
    final stat = await file.stat();
    if (stat.type != FileSystemEntityType.file) return null;
    final clock = _clock(uid);
    if (clock == null) return null;
    final window = (uid, clock.session, clock.reconnections);
    if ((_scanWindow ??= window) != window) return null;
    if (window != _window) {
      _window = window;
      _waiting.clear();
    }
    final signature = (stat.changed, stat.modified, stat.size);
    final wait = _waiting[file.path];
    if (wait != null && wait.file == signature && clock.elapsed < wait.until) return null;
    final login = await (_login ??= (signInForTesting ?? freshRecordingSignIn)(uid));
    final received = _received ??= DateTime.now().millisecondsSinceEpoch ~/ 1000;
    if (window != _window || SharedPreferencesUtil().uid != uid) return null;
    if (login != null) {
      // Android names the file at open using the phone clock. Translate the
      // server boundary once at token receipt, allowing for whole seconds.
      final offset = received - login.issued;
      final modified = stat.modified.millisecondsSinceEpoch ~/ 1000;
      // Limitless uses the pendant clock. Never move its boundary earlier.
      final correction = name.startsWith('audio_omibatchlimitless_') && offset < 0 ? 0 : offset;
      if (offset.abs() <= 300 &&
          modified >= timerStart &&
          modified <= DateTime.now().millisecondsSinceEpoch ~/ 1000 &&
          timerStart > login.auth + correction + 1) {
        final latest = await file.stat();
        if (latest.type != FileSystemEntityType.file ||
            (latest.changed, latest.modified, latest.size) != signature ||
            !login.current() ||
            SharedPreferencesUtil().uid != uid) {
          return null;
        }
        _waiting.remove(file.path);
        return uid;
      }
    }
    _waiting.remove(file.path);
    if (_waiting.length >= 4096) _waiting.remove(_waiting.keys.first);
    final delay = login == null ? const Duration(minutes: 5) : const Duration(hours: 3);
    _waiting[file.path] = (file: signature, until: clock.elapsed + delay.inSeconds);
    return null;
  }
}
