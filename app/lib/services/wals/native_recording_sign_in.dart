// Checks sign-in and filesystem evidence for recordings from older installs.
// A fresh server timestamp bounds the clock check for each intake pass.
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/batch_recording.dart';
import 'android_recording_history.dart';
import 'native_recording_intake.dart' show countBatchRecordingFrames;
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
    this.firstInstall = androidFirstInstallMs,
    this.history = androidRecordingHistory,
    this.metadata = readAndroidRecordingTimes,
    bool? android,
    bool? ios,
  })  : _android = android ?? Platform.isAndroid,
        _ios = ios ?? Platform.isIOS;

  final bool _android;
  final Future<int?> Function() firstInstall;
  final Future<bool> Function(Directory, String) history;
  final AndroidRecordingTimes? Function(File) metadata;
  bool Function(String)? queueMatches;
  Future<bool>? _history;
  Future<bool>? _folderMatches;
  Future<int?>? _installed;

  final bool _ios;

  // iOS can move the same Documents directory during an app update. Only
  // substitute the data-container UUID. The fresh device-bound sign-in and
  // the directory and file creation times below are still required.
  static final _container = RegExp(
    r'/Containers/Data/Application/[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}/Documents$',
  );

  bool _sameDocuments(String original, String current) {
    if (original == current) return true;
    if (!_ios) return false;
    String? root(String path) {
      final match = _container.firstMatch(path);
      return match == null ? null : path.substring(0, match.start).replaceFirst(RegExp(r'^/private/var/'), '/var/');
    }

    final previous = root(original);
    return previous != null && previous == root(current);
  }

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

  Future<NativeWithheldReason?> check(File file, String uid, int phoneStart, {bool pendantInbox = false}) async {
    final prefs = SharedPreferencesUtil();
    final original = prefs.getString(originalBatchDirectoryKey, defaultValue: prefs.getString('batchAudioDir'));
    final directoryMatches = pendantInbox
        ? file.parent.path == prefs.getString('batchAudioDir')
        : _sameDocuments(original, file.parent.path);
    if (!directoryMatches || !current(uid)) return NativeWithheldReason.unverifiedDevice;
    final login = await (_login ??= read(uid));
    if (login == null || !login.current() || !current(uid)) return NativeWithheldReason.missingAuthTime;
    final folder =
        pendantInbox ? await containerCreation(file.parent) : await (_directoryTime ??= containerCreation(file.parent));
    final birth = await creation(file);
    if (_android && birth == null) {
      return _withoutBirth(file, uid, phoneStart, login);
    }
    if (folder == null || birth == null || birth < folder) return NativeWithheldReason.unverifiedDevice;
    // Limitless supplies a pendant timestamp. Its download starts on this
    // phone at file creation, irrespective of when the pendant recorded it.
    final limitless = file.uri.pathSegments.last.startsWith('audio_omibatchlimitless_');
    final start = limitless ? birth : phoneStart;
    if (start < folder) return NativeWithheldReason.unverifiedDevice;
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
    if (limitless) {
      // The pendant keeps its recordings across an account change, so the
      // recording itself must also follow this sign-in.
      if (phoneStart > birth + 300) return NativeWithheldReason.clock;
      if (phoneStart < login.auth) return NativeWithheldReason.beforeSignIn;
      if (phoneStart <= login.auth + 600) return NativeWithheldReason.withinTenMinutes;
    }
    if (!pendantInbox) {
      try {
        if (!await (_folderMatches ??= recordingFolderMatches(file.parent, uid))) {
          return NativeWithheldReason.unknownOwner;
        }
      } on FileSystemException {
        return NativeWithheldReason.unverifiedDevice;
      } on FormatException {
        return NativeWithheldReason.corruptMarker;
      }
    }
    if (!login.current() || !current(uid)) return NativeWithheldReason.missingAuthTime;
    return null;
  }

  // This applies only to old Android root files without a recording receipt.
  // Inspect the original before any truncation or move can change its ctime.
  Future<NativeWithheldReason?> _withoutBirth(File file, String uid, int start, RecordingSignIn login) async {
    const blocked = NativeWithheldReason.unverifiedDevice;
    try {
      final name = file.uri.pathSegments.last;
      final target = name.endsWith('.part') ? name.substring(0, name.length - 5) : name;
      if (!RegExp(r'^audio_omibatch(overflow|phone(auto)?)?_(opus|pcm16|pcm8|aac|lc3)_').hasMatch(target)) {
        return blocked;
      }
      final info = BatchRecordingInfo.fromFileName(target);
      if (info == null || info.timerStart != start || info.sampleRate <= 0 || info.frameSize <= 0) return blocked;
      final before = metadata(file);
      if (before == null || before.size <= 0) return blocked;
      final installed = await (_installed ??= firstInstall());
      final nowUs = now().microsecondsSinceEpoch;
      final nowMs = nowUs ~/ 1000;
      if (installed == null || installed <= 0 || installed > nowMs || start <= installed ~/ 1000) return blocked;
      if (start < login.auth) return NativeWithheldReason.beforeSignIn;
      if (start <= login.auth + 600) return NativeWithheldReason.withinTenMinutes;
      const second = 1000000000;
      if ((nowMs ~/ 1000 - login.issued).abs() > 300 ||
          start > nowMs ~/ 1000 ||
          before.modifiedNs ~/ second < start ||
          before.modifiedNs > nowUs * 1000 ||
          (before.changedNs - before.modifiedNs).abs() > 300 * second) {
        return NativeWithheldReason.clock;
      }
      if (!await (_history ??= history(file.parent, uid))) return NativeWithheldReason.unknownOwner;
      final frames = await countBatchRecordingFrames(file.path);
      if (frames <= 0 || metadata(file) != before) return blocked;
      // Subtract the epoch before comparing durations. Converting the full
      // timestamp to double rounds a boundary violation back into the window.
      if (info.frameSize > info.sampleRate || info.sampleRate > 384000) return blocked;
      final samples = frames * info.frameSize;
      final durationNs =
          (samples ~/ info.sampleRate) * second + (samples % info.sampleRate) * second ~/ info.sampleRate;
      if (before.modifiedNs - start * second - 300 * second > durationNs) return NativeWithheldReason.clock;
      if (!current(uid) || !login.current()) return NativeWithheldReason.missingAuthTime;
      if (queueMatches?.call(uid) != true) return NativeWithheldReason.unknownOwner;
      return null;
    } catch (_) {
      // Includes old Android without statx, unreadable history and damaged metadata.
      return blocked;
    }
  }
}
