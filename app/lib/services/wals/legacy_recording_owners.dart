import 'dart:convert';
import 'dart:ffi';
import 'dart:io';

import 'package:ffi/ffi.dart';
import 'package:uuid/uuid.dart';

import 'package:omi/utils/off_ui_isolate.dart';

import 'android_recording_publication.dart';
import 'native_custody_diagnostics.dart';
import 'native_recording_intake.dart' show finishInterruptedPublication;
import 'native_recording_sign_in.dart';

// A plain File.rename can replace another scan's winner.
final _renameExclusive = DynamicLibrary.process().lookupFunction<Int32 Function(Pointer<Utf8>, Pointer<Utf8>, Uint32),
    int Function(Pointer<Utf8>, Pointer<Utf8>, int)>('renamex_np');

Future<bool> publishNativeFile(File source, File destination, {String? verifiedOwner}) async {
  if (!Platform.isIOS && !Platform.isMacOS) {
    return publishAndroidRecording(source, destination, verifiedOwner: verifiedOwner);
  }
  try {
    return using((arena) {
      final from = source.path.toNativeUtf8(allocator: arena), to = destination.path.toNativeUtf8(allocator: arena);
      const renameExcl = 0x04;
      return _renameExclusive(from, to, renameExcl) == 0;
    });
  } on ArgumentError {
    return false;
  }
}

class LegacyRecordingOwners {
  LegacyRecordingOwners(this.stamps, this.corruptModified, {NativeRecordingSignIn? signIn})
      : _signIn = signIn ?? NativeRecordingSignIn();
  final NativeRecordingSignIn _signIn;
  set queueMatches(bool Function(String) matches) => _signIn.queueMatches = matches;
  final withheld = NativeWithheldCounts();
  final Map<String, String> stamps;
  final DateTime? corruptModified;
  static Future<LegacyRecordingOwners> read(Directory dir) async {
    final file = File('${dir.path}/omibatch_owners.json');
    final type = await FileSystemEntity.type(file.path, followLinks: false);
    if (type == FileSystemEntityType.notFound) return LegacyRecordingOwners({}, null);
    if (type != FileSystemEntityType.file) return LegacyRecordingOwners({}, DateTime.now());
    final modified = (await file.stat()).modified;
    try {
      final raw = await file.readAsString();
      final stamps = await offUiIsolate(
        () => Map<String, String>.from(jsonDecode(raw) as Map),
        size: raw.length,
        threshold: 16 * 1024,
      );
      return LegacyRecordingOwners(stamps, null);
    } catch (_) {
      return LegacyRecordingOwners({}, modified);
    }
  }

  Future<bool> verifyUpgrade(File file, String name, String uid, int timerStart, {bool pendantInbox = false}) async {
    final reason = await _signIn.check(file, uid, timerStart, pendantInbox: pendantInbox);
    if (reason == null) return true;
    withheld.add(name, reason);
    return false;
  }

  /// An indexed file may have been moved or restored. Only an exact receipt
  /// may associate such a row with an account.
  Future<String?> resolve(File file, String name, String uid, {required int timerStart, bool indexed = false}) async {
    String? hold(NativeWithheldReason reason) {
      if (!indexed) {
        withheld.add(name, reason,
            publishing: reason == NativeWithheldReason.unknownOwner && recordingPublicationActive(file.path));
      }
      return null;
    }

    final stamped = stamps[name];
    final receipt = File('${file.path}.owner.json');
    try {
      final held =
          await FileSystemEntity.type('${file.path}.hold', followLinks: false) != FileSystemEntityType.notFound;
      if (held && (indexed || recordingPublicationActive(file.path))) return hold(NativeWithheldReason.unknownOwner);
      final kind = await FileSystemEntity.type(receipt.path, followLinks: false);
      if (kind != FileSystemEntityType.notFound) {
        if (kind != FileSystemEntityType.file || await receipt.length() > 4096) {
          return hold(NativeWithheldReason.corruptMarker);
        }
        final data = jsonDecode(await receipt.readAsString());
        if (data is! Map || data['uid'] is! String) return hold(NativeWithheldReason.corruptMarker);
        if (stamped != null && data['uid'] != stamped) return hold(NativeWithheldReason.corruptMarker);
        if (data['uid'] != uid || uid.isEmpty || uid == 'legacy') return hold(NativeWithheldReason.otherOwner);
        if (held && (!await finishInterruptedPublication(file) || !_signIn.current(uid))) {
          return hold(NativeWithheldReason.unknownOwner);
        }
        return uid;
      }
      if (held) return hold(NativeWithheldReason.unknownOwner);
      if (stamped != null) {
        return stamped.trim().isEmpty || stamped == 'legacy' ? hold(NativeWithheldReason.unknownOwner) : stamped;
      }
      if (corruptModified != null) {
        nativeCustodyObserved(NativeCustodyObservedOutcome.legacyOwnersDeferred);
        return hold(NativeWithheldReason.corruptMarker);
      }
      if (indexed ||
          !RegExp(r'^audio_omibatch(overflow|limitless|phone(auto)?)?_(opus|pcm16|pcm8|aac|lc3)_').hasMatch(name)) {
        return hold(NativeWithheldReason.unknownOwner);
      }
      if (!await verifyUpgrade(file, name, uid, timerStart)) return null;
      final pending = File('${receipt.path}.${const Uuid().v4()}.tmp');
      try {
        await pending.writeAsString(jsonEncode({'uid': uid}), flush: true);
        if (await FileSystemEntity.type('${file.path}.hold', followLinks: false) != FileSystemEntityType.notFound ||
            !_signIn.current(uid) ||
            !await publishNativeFile(pending, receipt)) {
          return hold(NativeWithheldReason.unknownOwner);
        }
      } finally {
        if (await pending.exists()) await pending.delete();
      }
      return _signIn.current(uid) ? uid : null;
    } on FileSystemException {
      return hold(NativeWithheldReason.unknownOwner);
    } on FormatException {
      return hold(NativeWithheldReason.corruptMarker);
    }
  }
}
