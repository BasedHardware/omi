// Shares a recording's original files exactly as they are on disk, so audio Omi cannot decode or
// upload still leaves the phone. Read-only: no decoding, no ledger write, the files stay in place.
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:path/path.dart' as p;
import 'package:share_plus/share_plus.dart';

import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/share_sheet.dart';

/// Whether [wal] names a file on this phone. The file itself is checked when it is exported.
bool canExportRawAudio(Wal wal) =>
    (wal.storage == WalStorage.disk || wal.storage == WalStorage.mem) && (wal.filePath?.isNotEmpty ?? false);

@visibleForTesting
Future<void> Function(ShareParams params) shareRawAudio = _share;

Future<void> _share(ShareParams params) async => SharePlus.instance.share(params);

/// Opens the share sheet with the original file of each of [wals]. False when any of them has no
/// bytes on this phone: a partial recording is never passed off as the whole one.
Future<bool> exportRawAudio(Iterable<Wal> wals) async {
  final paths = <String>{};
  for (final wal in wals) {
    final path = canExportRawAudio(wal) ? await Wal.getFilePath(wal.filePath) : null;
    if (path == null) return false;
    final file = File(path);
    if (!await file.exists() || await file.length() == 0) return false;
    paths.add(path);
  }
  if (paths.isEmpty) return false;
  await shareRawAudio(ShareParams(
    files: [for (final path in paths) XFile(path, mimeType: 'application/octet-stream', name: p.basename(path))],
    sharePositionOrigin: shareSheetOrigin(),
  ));
  return true;
}
