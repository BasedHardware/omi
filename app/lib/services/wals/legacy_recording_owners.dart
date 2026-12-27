import 'dart:convert';
import 'dart:io';
import 'package:omi/utils/off_ui_isolate.dart';
import 'native_custody_diagnostics.dart';
import 'native_recording_sign_in.dart';

class LegacyRecordingOwners {
  LegacyRecordingOwners(this.stamps, this.corruptModified, {NativeRecordingSignIn? signIn})
      : _signIn = signIn ?? NativeRecordingSignIn();
  final NativeRecordingSignIn _signIn;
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

  /// An indexed file may have been moved or restored. Only an exact receipt
  /// may associate such a row with an account.
  Future<String?> resolve(File file, String name, String uid, {required int timerStart, bool indexed = false}) async {
    String? hold(NativeWithheldReason reason) {
      if (!indexed) withheld.add(name, reason);
      return null;
    }

    final stamped = stamps[name];
    final receipt = File('${file.path}.owner.json');
    try {
      if (await FileSystemEntity.type('${file.path}.hold', followLinks: false) != FileSystemEntityType.notFound) {
        return hold(NativeWithheldReason.unknownOwner);
      }
      final kind = await FileSystemEntity.type(receipt.path, followLinks: false);
      if (kind != FileSystemEntityType.notFound) {
        if (kind != FileSystemEntityType.file || await receipt.length() > 4096) {
          return hold(NativeWithheldReason.corruptMarker);
        }
        final data = jsonDecode(await receipt.readAsString());
        if (data is! Map || data['uid'] is! String) return hold(NativeWithheldReason.corruptMarker);
        if (stamped != null && data['uid'] != stamped) return hold(NativeWithheldReason.corruptMarker);
        return data['uid'] == uid && uid.isNotEmpty && uid != 'legacy' ? uid : hold(NativeWithheldReason.otherOwner);
      }
      if (stamped != null) {
        return stamped.trim().isEmpty || stamped == 'legacy' ? hold(NativeWithheldReason.unknownOwner) : stamped;
      }
      if (corruptModified != null) {
        nativeCustodyObserved(NativeCustodyObservedOutcome.legacyOwnersDeferred);
        return hold(NativeWithheldReason.corruptMarker);
      }
      if (indexed || !RegExp(r'^audio_omibatch(overflow|phone(auto)?)?_(opus|pcm16|pcm8|aac|lc3)_').hasMatch(name)) {
        return hold(NativeWithheldReason.unknownOwner);
      }
      final reason = await _signIn.check(file, uid, timerStart);
      if (reason != null) return hold(reason);
      // An exclusive reservation prevents a background worker from replacing a
      // decision. A competing scan can pick the winner up on the next pass.
      await receipt.create(exclusive: true);
      await receipt.writeAsString(jsonEncode({'uid': uid}), flush: true);
      return _signIn.current(uid) ? uid : null;
    } on FileSystemException {
      return hold(NativeWithheldReason.unknownOwner);
    } on FormatException {
      return hold(NativeWithheldReason.corruptMarker);
    }
  }
}
