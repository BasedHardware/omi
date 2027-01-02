// Provides each native writer with a directory identified before capture.
// Sealed recordings enter the shared ledger through a durable account receipt.
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:path/path.dart' as path;
import 'package:path_provider/path_provider.dart';
import 'package:uuid/uuid.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/native_batch_geolocation.dart';
import 'package:omi/services/capture/watch_recording_receipt.dart';
import 'package:omi/utils/batch_recording.dart';

import 'legacy_recording_owners.dart';
import 'native_custody_diagnostics.dart';

String _inbox(Directory documents, String uid) =>
    path.join(documents.path, '.capture-${sha256.convert(utf8.encode(uid))}');

Future<bool> _regular(String file) async =>
    await FileSystemEntity.type(file, followLinks: false) == FileSystemEntityType.file;

Future<bool> _ownsInbox(Directory inbox, String uid) async {
  if (await FileSystemEntity.type(inbox.path, followLinks: false) != FileSystemEntityType.directory) return false;
  final file = File(path.join(inbox.path, '.owner.json'));
  if (!await _regular(file.path) || await file.length() > 4096) return false;
  try {
    final data = jsonDecode(await file.readAsString());
    return data is Map && data['uid'] == uid;
  } on FormatException {
    return false;
  }
}

Future<void> _prepare(Directory inbox, String uid) async {
  if (!await inbox.exists()) {
    final pending = await inbox.parent.createTemp('.prepare-');
    await File(path.join(pending.path, '.owner.json')).writeAsString(jsonEncode({'uid': uid}), flush: true);
    try {
      await pending.rename(inbox.path);
    } on FileSystemException {
      if (!await inbox.exists()) rethrow;
      await pending.delete(recursive: true);
    }
  }
  if (!await _ownsInbox(inbox, uid)) throw const FileSystemException('Recording directory unavailable');
}

/// When the previous writer has not sealed its file, it could append across a
/// change of account. Keep the bytes, even if it finalizes after the switch.
Future<void> _holdOpenFiles(Directory documents, Directory next) async {
  final last = File(path.join(documents.path, '.last-capture-directory'));
  if (await _regular(last.path)) {
    final previous = await last.readAsString();
    if (previous != path.basename(next.path) && RegExp(r'^\.capture-[a-f0-9]{64}$').hasMatch(previous)) {
      final old = Directory(path.join(documents.path, previous));
      if (await FileSystemEntity.type(old.path, followLinks: false) == FileSystemEntityType.directory) {
        await for (final file in old.list(followLinks: false)) {
          if (file is File && file.path.endsWith('.bin.part')) {
            await File('${file.path.substring(0, file.path.length - 5)}.hold').create();
          }
        }
      }
    }
  }
  final pending = File('${last.path}.${const Uuid().v4()}');
  await pending.writeAsString(path.basename(next.path), flush: true);
  await pending.rename(last.path);
}

// Serialize route changes, including writes to the previous-inbox pointer.
Future<void> _route = Future.value();

/// Completes when every directory change requested so far has finished.
@visibleForTesting
Future<void> get nativeRecordingDirectoryIdle => _route;

Future<Directory> configureNativeRecordingDirectory() {
  final prefs = SharedPreferencesUtil();
  final uid = prefs.uid, session = prefs.accountSession;
  final change = _route.then((_) => _configure(uid, session));
  _route = change.then<void>((_) {}, onError: (Object _) {});
  return change;
}

/// Native writers open their .part and finalize it in the directory supplied at
/// capture. Neither the wall clock nor the account at discovery determines ownership.
Future<Directory> _configure(String uid, int session) async {
  final prefs = SharedPreferencesUtil();
  final documents = await getApplicationDocumentsDirectory();
  final directory = Directory(_inbox(documents, uid));
  if (uid.isEmpty || uid == 'legacy' || prefs.accountSession != session || prefs.uid != uid) return directory;
  await _prepare(directory, uid);
  bool current() => prefs.accountSession == session && prefs.uid == uid;
  if (current() && prefs.getString('batchAudioDir') != directory.path) {
    if (SharedPreferencesUtil.rawPreferences?.containsKey(originalBatchDirectoryKey) == false) {
      if (!await prefs.saveString(originalBatchDirectoryKey, prefs.getString('batchAudioDir'))) {
        throw StateError('Original recording directory unavailable');
      }
    }
    if (!current()) return directory;
    await _holdOpenFiles(documents, directory);
    if (!current()) return directory;
    // Request a new file before admitting the first packet of the new route.
    if (!await prefs.saveBool('batchCutRequested', true)) throw StateError('Recording boundary unavailable');
    if (current() && !await prefs.saveString('batchAudioDir', directory.path)) {
      throw StateError('Recording directory unavailable');
    }
  }
  return directory;
}

/// Restore the native route after iOS moves the app container. Preserve the
/// original directory for the separate upgrade decision on older loose files.
Future<void> repairNativeRecordingDirectory(Directory documents, String uid) async {
  final prefs = SharedPreferencesUtil();
  final configured = prefs.getString('batchAudioDir');
  if (uid.isEmpty || uid != prefs.uid || configured.isEmpty || configured == _inbox(documents, uid)) return;
  if (configured != documents.path) nativeCustodyObserved(NativeCustodyObservedOutcome.directoryMismatch);
  await configureNativeRecordingDirectory();
}

Future<bool> _held(File file) async =>
    await FileSystemEntity.type('${file.path}.hold', followLinks: false) != FileSystemEntityType.notFound;

bool _batch(BatchRecordingInfo info) => const {
      batchRecordingDevice,
      limitlessBatchRecordingDevice,
      phoneBatchRecordingDevice,
      phoneBatchAutoRecordingDevice,
      'omibatchoverflow',
    }.contains(info.marker);

/// Writer failures have no sealed file to move into Documents.
Stream<File> nativeInboxLosses(Directory documents, String uid) async* {
  final directory = Directory(_inbox(documents, uid));
  if (!await _ownsInbox(directory, uid)) return;
  await for (final entry in directory.list(followLinks: false)) {
    if (entry is File && entry.path.endsWith('.lost.json')) yield entry;
  }
}

/// Only the returning owner opens this inbox. Publish a receipt before moving
/// the sealed file into the flat WAL store. A crash on either side of the rename
/// leaves the audio in a location that identifies its owner.
Future<void> collectNativeRecordings(Directory documents, String uid, {LegacyRecordingOwners? owners}) async {
  if (uid.isEmpty || uid == 'legacy') return;
  final inbox = _inbox(documents, uid);
  if (!await _ownsInbox(Directory(inbox), uid)) return;
  await for (final entry in Directory(inbox).list(followLinks: false)) {
    if (entry is! File) continue;
    final name = path.basename(entry.path);
    if (!name.startsWith('audio_omibatch') || name.startsWith('audio_omibatchpark')) continue;
    if (name.endsWith('.bin.part')) {
      final sealed = File(entry.path.substring(0, entry.path.length - 5));
      if (await _held(sealed)) owners?.withheld.add(path.basename(sealed.path), NativeWithheldReason.unknownOwner);
      continue;
    }
    if (!name.endsWith('.bin')) continue;
    if (await _held(entry)) {
      owners?.withheld.add(name, NativeWithheldReason.unknownOwner);
      continue;
    }
    final info = BatchRecordingInfo.fromFileName(name);
    if (name.startsWith('audio_omibatchlimitless_') && (info == null || info.timerStart <= 0)) {
      owners?.withheld.add(name, NativeWithheldReason.clock);
      continue;
    }
    if (info == null) continue;
    try {
      if (info.isWatch) {
        // The Watch owns the exact name and its separate receipt.
        await _collectWatch(documents, entry, name, uid);
        continue;
      }
      if (!_batch(info)) continue;
      // The directory identifies who downloaded the file. The pendant may
      // have recorded it earlier. Only intake has the current sign-in check.
      if (info.marker == limitlessBatchRecordingDevice &&
          (owners == null || !await owners.verifyUpgrade(entry, name, uid, info.timerStart, pendantInbox: true))) {
        continue;
      }
      final cut = const Uuid().v4().replaceAll('-', '');
      final destination = File(
        path.join(documents.path, name.replaceFirst('_${info.marker}_', '_${info.marker}_cut${cut}_')),
      );
      final receipt = File('${destination.path}.owner.json');
      if (await FileSystemEntity.type(destination.path, followLinks: false) != FileSystemEntityType.notFound) continue;
      final sidecar = File(nativeBatchGeolocationSidecarPath(entry.path));
      final location = File(nativeBatchGeolocationSidecarPath(destination.path));
      final hasLocation = await _regular(sidecar.path);
      await receipt.create(exclusive: true);
      try {
        await receipt.writeAsString(jsonEncode({'uid': uid}), flush: true);
        if (hasLocation) await sidecar.copy(location.path);
        await entry.rename(destination.path);
      } on FileSystemException {
        // The UUID reservation belongs only to this attempt.
        if (await _regular(location.path)) await location.delete();
        await receipt.delete();
        rethrow;
      }
      if (hasLocation) await sidecar.delete();
    } on PathNotFoundException {
      // A simultaneous background scan can have claimed the sealed file.
      if (await entry.exists()) rethrow;
    }
  }
}

Future<void> _collectWatch(Directory documents, File entry, String name, String uid) async {
  final target = File(path.join(documents.path, name));
  if (await target.exists() || await watchRecordingOwner(entry.parent, name) != uid) return;
  final receipts = Directory(path.join(documents.path, '.watch-receipts'));
  await receipts.create();
  final source = File(path.join(entry.parent.path, '.watch-receipts', name));
  final destination = File(path.join(receipts.path, name));
  if (!await destination.exists()) await source.copy(destination.path);
  if (await watchRecordingOwner(documents, name) == uid) await entry.rename(target.path);
}

Future<void> _removeRegular(String file) async {
  if (await _regular(file)) await File(file).delete();
}

/// The native writer may have stopped before publishing the final name.
Future<void> _removeLocations(String audio) async {
  final location = nativeBatchGeolocationSidecarPath(audio);
  await _removeRegular(location);
  await _removeRegular('$location.part');
}

/// A Watch transfer has its own receipt even in an account directory.
Future<File?> _watchReceipt(Directory dir, String name, String uid) async {
  final folder = path.join(dir.path, '.watch-receipts');
  if (await FileSystemEntity.type(folder, followLinks: false) != FileSystemEntityType.directory) return null;
  final receipt = File(path.join(folder, name));
  if (!await _regular(receipt.path) || await watchRecordingOwner(dir, name) != uid) return null;
  return receipt;
}

/// Unindexed audio needs a matching receipt. Only a verified account directory
/// can establish ownership of an interrupted batch without a per-file receipt.
Future<int> purgeNativeRecordings(Set<String> owners,
    {required bool Function() current, required Future<bool> Function(String) unindexed}) async {
  var removed = 0;
  try {
    final docs = await getApplicationDocumentsDirectory();
    final receipts = await LegacyRecordingOwners.read(docs);
    for (final uid in owners) {
      if (uid.isEmpty || uid == 'legacy') continue;
      final inbox = Directory(_inbox(docs, uid));
      final dirs = [if (await _ownsInbox(inbox, uid)) inbox, docs];
      for (final dir in dirs) {
        await for (final entry in dir.list(followLinks: false)) {
          if (!current()) return removed;
          if (entry is! File) continue;
          final partial = dir == inbox && entry.path.endsWith('.bin.part');
          final finalPath = partial ? entry.path.substring(0, entry.path.length - 5) : entry.path;
          final name = path.basename(finalPath);
          if (!name.startsWith('audio_omibatch')) continue;
          final info = BatchRecordingInfo.fromFileName(name);
          if (info == null || (!_batch(info) && !info.isWatch)) continue;
          // Pending pendant downloads have no proven owner, even before the first scan.
          if (dir == inbox && info.marker == limitlessBatchRecordingDevice) continue;
          File? receipt;
          if (info.isWatch) {
            if (partial) continue;
            receipt = await _watchReceipt(dir, name, uid);
            if (receipt == null) continue;
          } else if (dir == docs) {
            // indexed:true requires an existing receipt or legacy stamp. Sign-in
            // and clock evidence alone must never authorize erasure.
            if (await receipts.resolve(entry, name, uid, timerStart: info.timerStart, indexed: true) != uid) continue;
            receipt = File('${entry.path}.owner.json');
          }
          if (dir == docs && !await unindexed(name)) continue;
          if (await _held(File(finalPath)) || (partial && await _held(entry))) continue;
          if (!current()) return removed;
          await entry.delete();
          removed++;
          if (receipt != null) await _removeRegular(receipt.path);
          await _removeLocations(entry.path);
          if (partial && !await File(finalPath).exists()) await _removeLocations(finalPath);
        }
      }
    }
  } on FileSystemException {
    // Files still in the inbox can be retried at the next load.
  }
  return removed;
}
