// Stores LittleFS download positions after the corresponding WAL is durable.
// Each position is scoped to the signed-in owner and a firmware file identity.
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/wal.dart';

typedef StorageDownloadPosition = ({int offset, int skipFrames, int frames, String packetDigest});

/// LittleFS uses the recording timestamp as its filename. The list position
/// changes when another file is deleted, so it cannot be a restart key.
class StorageDownloadCheckpoint {
  static Future<File?> forWal(Wal wal) async {
    final owner = SharedPreferencesUtil().uid;
    // Multiple unsynchronized firmware filenames can be listed as timestamp 0.
    if (owner.isEmpty || wal.timerStart <= 0) return null;
    final key = sha256.convert(utf8.encode(jsonEncode([owner, wal.device, wal.timerStart, wal.storageTotalBytes])));
    final dir = await getApplicationDocumentsDirectory();
    return File('${dir.path}/littlefs_checkpoints/$key.json');
  }

  static Future<StorageDownloadPosition?> read(File? file, int totalBytes) async {
    if (file == null || !await file.exists()) return null;
    try {
      final data = jsonDecode(await file.readAsString());
      if (data case [int offset, int skipFrames, int frames, String packetDigest]
          when offset >= 0 && offset < totalBytes && skipFrames > 0 && frames >= skipFrames) {
        return (offset: offset, skipFrames: skipFrames, frames: frames, packetDigest: packetDigest);
      }
    } on FormatException {
      // An unreadable checkpoint cannot justify skipping device bytes.
    }
    return null;
  }

  static Future<void> write(File file, StorageDownloadPosition position) async {
    await file.parent.create(recursive: true);
    final temp = File('${file.path}.tmp');
    await temp.writeAsString(jsonEncode([position.offset, position.skipFrames, position.frames, position.packetDigest]),
        flush: true);
    await temp.rename(file.path);
  }
}
