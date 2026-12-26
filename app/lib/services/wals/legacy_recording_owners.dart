import 'dart:convert';
import 'dart:io';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'native_custody_diagnostics.dart';

/// Written by native code beside a recording before its first byte (`NativeRecordingOwner`).
const nativeRecordingOwnerSuffix = '.owner.json';

/// Whose recording a native file is: what native code stored beside it, else what the older owners
/// file says, else the signed-in account if this phone shows no trace of another. Never simply the
/// account that found it.
class LegacyRecordingOwners {
  LegacyRecordingOwners(this.stamps, this.corruptModified);
  final Map<String, String> stamps;
  final DateTime? corruptModified;

  /// The signed-in account, once the active records were read and named no other account ([judge]).
  static String? soleAccount;

  /// Recordings that name no owner, waiting for [judge] or kept back by it. They stay on the phone,
  /// for nobody; each is reported once.
  static final Set<String> unowned = {};

  static void forget() {
    soleAccount = null;
    unowned.clear();
  }

  static String? _keepUnowned(String name) {
    if (unowned.add(name)) nativeCustodyObserved(NativeCustodyObservedOutcome.legacyOwnersDeferred);
    return null;
  }

  /// Sets [soleAccount] unless a recording, a pairing or a deleted account here names someone else.
  static Future<void> judge(RecordingOrphanCensus census, Directory dir) async {
    if (!census.noOtherAccount || await anotherAccountIn(dir, census.owner)) return;
    if (SharedPreferencesUtil().uid == census.owner) soleAccount = census.owner;
  }

  /// Whether a pairing, a deleted account or a stamp in [dir] names an account other than the signed-in [uid].
  /// The recording index is not read.
  static Future<bool> anotherAccountIn(Directory dir, String uid) async {
    if (SharedPreferencesUtil().anotherAccountPairedHere) return true;
    if ((await readDeletedAccountUids()).any((deleted) => deleted != uid)) return true;
    await for (final file in dir.list()) {
      if (file is! File || !_stampSuffixes.any(file.path.endsWith)) continue;
      if ((await _uidIn(file) ?? uid) != uid) return true;
    }
    return false;
  }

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
    try {
      for (final suffix in _stampSuffixes) {
        final stamp = File('${file.path}$suffix');
        if (await stamp.exists()) {
          if (await _uidIn(stamp) case final owner?) return owner;
        }
      }
    } on FileSystemException {
      return _keepUnowned(name); // Unreadable for now: the recording waits.
    }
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
    if (stamped != null && stamped.isNotEmpty) return stamped;
    if (!await file.exists()) return null;
    return soleAccount == uid ? uid : _keepUnowned(name);
  }

  static const _stampSuffixes = [nativeRecordingOwnerSuffix, '.park.json'];

  /// Null when the stamp was cut short and names nobody.
  static Future<String?> _uidIn(File stamp) async {
    final raw = await stamp.readAsString();
    try {
      if (jsonDecode(raw) case {'uid': final String uid} when uid.isNotEmpty) return uid;
    } on FormatException catch (_) {}
    return null;
  }
}
