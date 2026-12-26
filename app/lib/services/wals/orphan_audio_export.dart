// Audio files on this phone whose owning account cannot be proven (`owner_unknown`), or that no
// recording row lists and recovery no longer takes (`expired`), listed for the phone's one audio
// export (Save All, SCA-8066). David's 2026-12-08 decision for REQ-004: the existing export saves
// all local audio, attributed and owner_unknown, in one export.
//
// Read-only. This takes its own census and never adopts a file, spends the recovery budget, writes
// the dry-run report or reclaim journal, or touches LocalWalSyncImpl's frame cache. Files stay where
// they are with their custody unchanged (CUSTODY.md, "Files classified owner_unknown are retained").

import 'dart:io';

import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/watch_recording_receipt.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/utils/batch_recording.dart';
import 'package:omi/utils/logger.dart';

/// One file with no recording row to export: its absolute path, what its name says about the
/// audio, its size when the census read it, and whether a record on this phone names the
/// signed-in account for it. Unmatched files are saved only after the reader confirms.
class OrphanAudioExportFile {
  const OrphanAudioExportFile({required this.path, required this.info, this.bytes, this.matchesAccount = false});

  final String path;
  final BatchRecordingInfo info;
  final int? bytes;
  final bool matchesAccount;
}

/// The owner_unknown files on this phone, files no row lists that are too old for recovery
/// (`expired`), finished native batch recordings nothing adopted, and audio only a quarantined
/// (damaged) WAL index lists, unless that index names another account for it, oldest first. Only the
/// last can match the signed-in account: no record names an owner for the others, and audio file
/// names carry none. Empty when no one is signed in, when the census is incomplete (an incomplete
/// census cannot tell owner_unknown from audio still being written), or when it fails: the export
/// then saves the attributed recordings alone.
Future<List<OrphanAudioExportFile>> ownerUnknownAudioForExport(
  LocalWalSyncImpl phone, {
  Future<RecordingOrphanCensus> Function()? censusOverride,
  DateTime Function() now = DateTime.now,
}) async {
  final uid = SharedPreferencesUtil().uid;
  if (uid.isEmpty) return const [];
  try {
    final RecordingOrphanCensus census;
    if (censusOverride != null) {
      census = await censusOverride();
    } else {
      final documents = await getApplicationDocumentsDirectory();
      final prefs = await SharedPreferences.getInstance();
      final preferences = RecordingInventoryPreferences.capture(prefs.getKeys(), prefs.get);
      // No frameCache and no dryRunObservation: nothing this pass learns is written anywhere.
      census = await captureRecordingCensus(
        documents: documents.path,
        memoryBuckets: phone.recordingInventorySnapshot,
        phoneSeconds: now().millisecondsSinceEpoch ~/ 1000,
        currentOwner: uid,
        additionalDirectories: preferences.directories,
        legacyFiles: preferences.files,
        legacyJobs: preferences.jobs,
        corruptLegacyJobs: preferences.corruptJobs,
        legacyPreferencesComplete: preferences.complete,
      );
    }
    if (!census.complete || census.summary['memory_snapshot_available'] != true) return const [];
    final files = <OrphanAudioExportFile>[];
    await LegacyRecordingOwners.judge(census, await getApplicationDocumentsDirectory());
    // A native recording kept back for another account, or for nobody, is not this account's to save.
    Future<bool> mine(String path, BatchRecordingInfo info) async {
      final file = File(path), name = p.basename(path);
      if (!name.startsWith('audio_omibatch')) return true;
      if (info.isWatch) return await watchRecordingOwner(file.parent, name) == uid;
      final owners = await LegacyRecordingOwners.read(file.parent);
      return await owners.resolve(file, name, uid, timerStart: info.timerStart) == uid;
    }

    for (final file in census.orphans) {
      if ((file.classification == 'owner_unknown' || file.classification == 'expired') && file.info != null) {
        files.add(OrphanAudioExportFile(path: file.filePath, info: file.info!, bytes: file.bytes));
        continue;
      }
      // The classifier calls every native batch file (`audio_omibatch*`, `audio_omimobilebatch*`)
      // `working` by name, before parsing it, so a finished batch recording intake never adopted
      // lands there too. Take the finished ones (`.bin`, not `.part`/`.torn`) whose name parses;
      // one still being written exports what it holds so far.
      if (file.classification == 'working' && file.filePath.endsWith('.bin')) {
        final info = BatchRecordingInfo.fromFileName(p.basename(file.filePath));
        if (info != null && await mine(file.filePath, info)) {
          files.add(OrphanAudioExportFile(path: file.filePath, info: info, bytes: file.bytes));
        }
      }
    }
    // No recording row shows these: the index that listed them was set aside as damaged. Only
    // finished files whose name says how to decode them; never another account's.
    for (final file in census.quarantinedIndexAudio) {
      if (file.namesAnotherAccount) continue;
      final info = BatchRecordingInfo.fromFileName(p.basename(file.filePath));
      if (info != null && (file.namesThisAccount && !info.isWatch || await mine(file.filePath, info))) {
        files.add(OrphanAudioExportFile(
            path: file.filePath, info: info, bytes: file.bytes, matchesAccount: file.namesThisAccount));
      }
    }
    return files..sort((a, b) => a.info.timerStart.compareTo(b.info.timerStart));
  } catch (e) {
    Logger.error('Audio export: owner_unknown census failed: $e');
    return const [];
  }
}
