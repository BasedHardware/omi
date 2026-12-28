// Loads frozen AndroidBackgroundBatchJournal handover fixtures produced by the
// live Kotlin writer (app/test/fixtures/android_background_batch_journal/handover_fixtures.json)
// so Flutter recovery and SQLite tests exercise real writer output rather than hand-built JSON.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

class AndroidHandoverFixtureCase {
  AndroidHandoverFixtureCase({
    required this.id,
    required this.audioFilename,
    required this.journalFilename,
    required this.rawAudioBytes,
    required this.expectedCompleteAudioBytes,
    required this.expectedCompleteFrames,
    required this.expectedCompleteBytes,
    required this.expectedTornBytes,
    required this.journalJson,
  });

  final String id;
  final String audioFilename;
  final String journalFilename;
  final Uint8List rawAudioBytes;
  final Uint8List expectedCompleteAudioBytes;
  final int expectedCompleteFrames;
  final int expectedCompleteBytes;
  final int expectedTornBytes;
  final Map<String, dynamic> journalJson;

  String get ownerUid => journalJson['owner_uid'] as String;
  String get recordingSessionId => journalJson['recording_session_id'] as String;
  String get codecName => journalJson['codec'] as String;
  int get frameSize => journalJson['frame_size'] as int;
  String? get jobId => (journalJson['job_id'] ?? journalJson['syncJobId']) as String?;
  int get uploadedAt => (journalJson['uploaded_at'] as int?) ?? 0;

  /// Writes the frozen writer audio and `.batch-journal` sidecar into [directory].
  Future<({File audio, File journal})> writeTo(Directory directory, {Map<String, dynamic>? journalOverrides}) async {
    final audio = File('${directory.path}/$audioFilename');
    final journal = File('${directory.path}/$journalFilename');
    await audio.writeAsBytes(rawAudioBytes, flush: true);
    final payload = Map<String, dynamic>.from(journalJson);
    if (journalOverrides != null) {
      payload.addAll(journalOverrides);
    }
    await journal.writeAsString(jsonEncode(payload), flush: true);
    return (audio: audio, journal: journal);
  }

  /// Writes only the `.batch-journal` sidecar (for stale-sidecar replay tests).
  Future<File> writeSidecarOnly(Directory directory, {Map<String, dynamic>? journalOverrides}) async {
    final journal = File('${directory.path}/$journalFilename');
    final payload = Map<String, dynamic>.from(journalJson);
    if (journalOverrides != null) {
      payload.addAll(journalOverrides);
    }
    await journal.writeAsString(jsonEncode(payload), flush: true);
    return journal;
  }
}

Map<String, AndroidHandoverFixtureCase> loadAndroidHandoverFixtures() {
  const relative = 'test/fixtures/android_background_batch_journal/handover_fixtures.json';
  var file = File(relative);
  if (!file.existsSync()) {
    file = File('app/$relative');
  }
  if (!file.existsSync()) {
    throw StateError('Missing frozen Android handover fixture at $relative (cwd=${Directory.current.path})');
  }
  final root = jsonDecode(file.readAsStringSync()) as Map<String, dynamic>;
  final cases = root['cases'] as Map<String, dynamic>;
  return {
    for (final entry in cases.entries) entry.key: _parseCase(entry.key, Map<String, dynamic>.from(entry.value as Map)),
  };
}

AndroidHandoverFixtureCase _parseCase(String id, Map<String, dynamic> raw) {
  return AndroidHandoverFixtureCase(
    id: id,
    audioFilename: raw['audio_filename'] as String,
    journalFilename: raw['journal_filename'] as String,
    rawAudioBytes: base64Decode(raw['audio_base64'] as String),
    expectedCompleteAudioBytes: base64Decode(raw['expected_complete_audio_base64'] as String),
    expectedCompleteFrames: raw['expected_complete_frames'] as int,
    expectedCompleteBytes: raw['expected_complete_bytes'] as int,
    expectedTornBytes: raw['expected_torn_bytes'] as int,
    journalJson: Map<String, dynamic>.from(raw['journal'] as Map),
  );
}
