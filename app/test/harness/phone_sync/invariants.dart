// What must hold for every recording on the phone, checked from outside the app: against the files
// on disk and the answers the server gave. CUSTODY.md has the receipt rules.

import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:omi/services/wals/wal.dart';

/// Null when the recording has arrived, or its row tells the person what to do. Otherwise why it is
/// stuck. [kept] is true when the app offers to send it with this month's minutes.
String? stuckReason(Wal wal, {required bool parked, required bool kept}) {
  if (wal.status == WalStatus.uploaded || wal.status == WalStatus.synced) return null;
  if (kept || walDeletionAllowed(wal)) return null;
  return 'stuck: ${wal.syncDisplayState.name} can=${wal.processing.name}'
      ' reason=${wal.uploadRejectionReason} parked=$parked';
}

/// Stuck states that main had when the sweep began to check (2026-12-30), told apart by their cause so
/// that a new way into the same state still fails. The sweep prints them. Delete an entry with its fix.
String? knownStuck(String why, {required Iterable<Object?> replies}) {
  final waiting = why.contains('stuck: waiting can=cloud reason=null');
  if (waiting &&
      why.contains('parked=true') &&
      replies.any((r) => '$r'.startsWith('409 record privacy') || r == '409 record_capture_byok_conflict')) {
    return 'one privacy or BYOK conflict parks the file for good, shown as waiting';
  }
  if (why.contains('stuck: waiting can=phoneBackup') && replies.contains('202 kept_on_device')) {
    return 'a linked recording kept on the phone has no way on, by itself or by hand';
  }
  if (waiting && why.startsWith('live copy') && why.endsWith('parked=false last=409 record_capture_conflict')) {
    return 'the healthy server refuses a copy of a live recording every day, shown as waiting';
  }
  return null;
}

/// Remembers which bytes the server said it stored, and the last bytes seen in each phone file.
class CustodyAudit {
  final _sentWith = <String, Set<String>>{};
  final _stored = <String>{};
  final _onPhone = <String, String>{};

  /// One request row of the stack's log.
  void heard(Map<String, dynamic> row) {
    final digests = {...?(row['digests'] as List?)?.cast<String>()};
    final job = row['job'] as String?;
    if (row['method'] == 'POST') {
      if (row['status'] == 202 && job != null) _sentWith.putIfAbsent(job, () => {}).addAll(digests);
      if (row['status'] == 200 && row['receipt'] == 'stored') _stored.addAll(digests);
    } else if (row['status'] == 200 && row['receipt'] == 'stored' && row['job_status'] == 'completed') {
      _stored.addAll(_sentWith[job] ?? const {});
    }
  }

  /// Reads every known file. Call it before the app gets a chance to delete one.
  void look(Iterable<File> files) {
    for (final file in files) {
      if (file.existsSync()) _onPhone[file.path] = sha256.convert(file.readAsBytesSync()).toString();
    }
  }

  /// The test deleted this file itself.
  void forget(File file) => _onPhone.remove(file.path);

  /// Files that are gone although the server never said it stored those bytes.
  List<String> deletedWithoutProof() => [
        for (final MapEntry(key: path, value: digest) in _onPhone.entries)
          if (!File(path).existsSync() && !_stored.contains(digest))
            'audio deleted without a stored receipt: ${path.split('/').last}',
      ];
}

/// The shortest list of steps, dropping one at a time, for which [fails] still holds.
Future<List<T>> shrink<T>(List<T> steps, Future<bool> Function(List<T>) fails) async {
  var kept = steps;
  for (var i = 0; i < kept.length;) {
    final fewer = [...kept]..removeAt(i);
    if (await fails(fewer)) {
      kept = fewer;
    } else {
      i++;
    }
  }
  return kept;
}
