// Check Android device and account history before importing earlier recordings.
// The intake also checks the current sign-in and the recording timestamps.
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/recording_park_preferences.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:package_info_plus/package_info_plus.dart';

/// A conflicting trace vetoes an inference. Absence alone never identifies a speaker.
Future<bool> androidRecordingHistory(Directory dir, String uid) async {
  final prefs = SharedPreferencesUtil.rawPreferences;
  if (prefs == null) return false;
  final digest = sha256.convert(utf8.encode(uid)).toString();
  final waits = <String>[];
  for (final key in prefs.getKeys().where(isRecordingWaitsKey)) {
    if (key != recordingWaitsKey && key != '$recordingWaitsKey.$digest') return false;
    final raw = prefs.getString(key);
    if (raw == null) return false;
    waits.add(raw);
  }
  // The normal pairing getters can quarantine malformed settings. An
  // ownership check must leave them untouched, including after sign-out.
  final devices = <String>[];
  if (prefs.containsKey(SharedPreferencesUtil.pairedDeviceReceiptsKey)) {
    final device = prefs.getString('btDevice');
    if (device != null) devices.add(device);
    devices.addAll(prefs.getStringList('btDevices') ?? const []);
  }
  final input = _SavedHistory(uid, digest, waits, devices);
  final ids = waits.isEmpty && devices.isEmpty
      ? <String>{}
      : await offUiIsolate(input.check, size: 1, threshold: 0, debugName: 'recording_history');
  if (ids == null || !SharedPreferencesUtil().recordingHistoryMatches(uid, ids)) return false;
  return await recordingFolderMatches(dir, uid) && await WalFileManager.hasOnlyRecordingOwner(uid);
}

/// A clock correction can put another account's files after this sign-in.
/// Check the receipts before inferring ownership from timestamps on either platform.
Future<bool> recordingFolderMatches(Directory dir, String uid) async {
  final digest = sha256.convert(utf8.encode(uid)).toString();
  final inbox = '.capture-$digest';
  Future<bool> sameOwner(File file) async {
    if (await FileSystemEntity.type(file.path, followLinks: false) != FileSystemEntityType.file ||
        await file.length() > 4096) {
      return false;
    }
    final data = jsonDecode(await file.readAsString());
    return data is Map && data['uid'] == uid;
  }

  await for (final entry in dir.list(followLinks: false)) {
    final name = entry.path.substring(dir.path.length + 1);
    if (name.startsWith('.capture-')) {
      if (entry is! Directory || name != inbox || !await sameOwner(File('${entry.path}/.owner.json'))) return false;
    } else if (name == '.last-capture-directory') {
      if (entry is! File || await entry.length() > 128 || await entry.readAsString() != inbox) return false;
    } else if (name.endsWith('.owner.json') || name.endsWith('.park.json')) {
      if (entry is! File || !await sameOwner(entry)) return false;
    } else if (name == 'omibatch_owners.json') {
      if (entry is! File) return false;
      final raw = await entry.readAsString();
      final owners = _Owners(raw, uid);
      final matches = await offUiIsolate(owners.matches, size: raw.length, threshold: 16 * 1024);
      if (!matches) return false;
    }
  }
  return true;
}

Future<int?> androidFirstInstallMs() async => (await PackageInfo.fromPlatform()).installTime?.millisecondsSinceEpoch;

final class _Owners {
  const _Owners(this.raw, this.uid);
  final String raw, uid;
  bool matches() {
    final map = jsonDecode(raw);
    return map is Map &&
        map.isNotEmpty &&
        map.entries.every((e) => e.key is String && (e.key as String).isNotEmpty && e.value == uid);
  }
}

final class _SavedHistory {
  const _SavedHistory(this.uid, this.digest, this.waits, this.devices);
  final String uid, digest;
  final List<String> waits, devices;

  Set<String>? check() {
    for (final raw in waits) {
      final data = jsonDecode(raw);
      if (data is! Map || data['waits'] is! Map) return null;
      if (!data.containsKey('owner') && !data.containsKey('ownerHash')) return null;
      if (data.containsKey('owner') && data['owner'] != uid) return null;
      if (data.containsKey('ownerHash') && data['ownerHash'] != digest) return null;
    }
    final ids = <String>{};
    for (final raw in devices) {
      final data = jsonDecode(raw);
      final id = data is Map ? data['id'] : null;
      if (id is! String || id.trim().isEmpty) return null;
      ids.add(id);
    }
    return ids;
  }
}
