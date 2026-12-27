// Checks sign-in and filesystem evidence for recordings from older installs.
// A fresh server timestamp bounds the clock check for each intake pass.
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';

import 'native_custody_diagnostics.dart';
import 'native_recording_clock.dart';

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

class NativeRecordingSignIn {
  NativeRecordingSignIn({
    this.read = freshRecordingSignIn,
    this.creation = nativeFileCreatedAt,
    this.containerCreation = nativeDirectoryCreatedAt,
    this.now = DateTime.now,
  });

  final Future<RecordingSignIn?> Function(String uid) read;
  final Future<int?> Function(File file) creation;
  final Future<int?> Function(Directory directory) containerCreation;
  final DateTime Function() now;
  Future<RecordingSignIn?>? _login;
  Future<int?>? _directoryTime;
  final int _session = SharedPreferencesUtil().accountSession;

  bool current(String uid) {
    final prefs = SharedPreferencesUtil();
    return uid.isNotEmpty && uid != 'legacy' && prefs.uid == uid && prefs.accountSession == _session;
  }

  Future<NativeWithheldReason?> check(File file, String uid, int start) async {
    final prefs = SharedPreferencesUtil();
    final original = prefs.getString(originalBatchDirectoryKey, defaultValue: prefs.getString('batchAudioDir'));
    if (original != file.parent.path || !current(uid)) return NativeWithheldReason.unverifiedDevice;
    final login = await (_login ??= read(uid));
    if (login == null || !login.current() || !current(uid)) return NativeWithheldReason.missingAuthTime;
    final folder = await (_directoryTime ??= containerCreation(file.parent));
    final birth = await creation(file);
    if (folder == null || birth == null || birth < folder || start < folder) {
      return NativeWithheldReason.unverifiedDevice;
    }
    final modified = (await file.lastModified()).millisecondsSinceEpoch ~/ 1000;
    final phone = now().millisecondsSinceEpoch ~/ 1000;
    if ((phone - login.issued).abs() > 300 ||
        (start - birth).abs() > 300 ||
        phone < start ||
        phone < birth ||
        phone < modified ||
        modified < birth) {
      return NativeWithheldReason.clock;
    }
    if (start < login.auth || birth < login.auth) return NativeWithheldReason.beforeSignIn;
    if (start <= login.auth + 600 || birth <= login.auth + 600) return NativeWithheldReason.withinTenMinutes;
    if (!login.current() || !current(uid)) return NativeWithheldReason.missingAuthTime;
    return null;
  }
}
