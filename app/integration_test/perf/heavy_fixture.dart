/// Synthetic heavy-account fixture for the physical-device profile harness
/// (David 2026-10-25: ~6.5k pending WALs, ~2k conversations, long transcripts).
/// No real user data: deterministic generators, synthetic identities only.
///
/// Sizes are knobs so attribution runs can scale one axis:
///   --dart-define=PERF_SIM_CONVERSATIONS=2000 (1..5000)
///   --dart-define=PERF_SIM_WALS=6500 (0..20000)
///   --dart-define=PERF_SIM_WAL_FILES=6500 (files actually written to disk)
library;

import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:path_provider/path_provider.dart';
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'heavy_storage_budget.dart';

int _knob(String name, String raw, int fallback, {required int min, required int max}) {
  if (raw.isEmpty) return fallback;
  final value = int.tryParse(raw);
  if (value == null || value < min || value > max) {
    throw ArgumentError('$name must be $min..$max, got "$raw"');
  }
  return value;
}

const _conversationsDefine = String.fromEnvironment('PERF_SIM_CONVERSATIONS');
const _walsDefine = String.fromEnvironment('PERF_SIM_WALS');
const _walFilesDefine = String.fromEnvironment('PERF_SIM_WAL_FILES');
const _detailSegmentsDefine = String.fromEnvironment('PERF_SIM_DETAIL_SEGMENTS');
const _syncedWalsDefine = String.fromEnvironment('PERF_SIM_SYNCED_WALS');
const heavyUploadMode = String.fromEnvironment('PERF_SIM_UPLOAD', defaultValue: 'refuse');
const heavySemantics = String.fromEnvironment('PERF_HEAVY_SEMANTICS', defaultValue: 'off');
final heavyUploadWalCount =
    _knob('PERF_SIM_UPLOAD_WALS', const String.fromEnvironment('PERF_SIM_UPLOAD_WALS'), 12, min: 1, max: 18);

final heavyConversationCount = _knob('PERF_SIM_CONVERSATIONS', _conversationsDefine, 2000, min: 1, max: 5000);
final heavyWalCount = _knob('PERF_SIM_WALS', _walsDefine, 6500, min: 0, max: 20000);
final heavyWalFileCount = _knob('PERF_SIM_WAL_FILES', _walFilesDefine, 6500, min: 0, max: 20000);

/// Already-synced records on top of the pending backlog, the shape of a long-lived phone (one
/// field index: 71,536 records, 66,222 synced). Default 0 keeps the standard heavy dataset.
final heavySyncedWalCount = _knob('PERF_SIM_SYNCED_WALS', _syncedWalsDefine, 0, min: 0, max: 80000);

/// Every record the WAL index holds: the pending backlog plus synced history.
int get heavyIndexWalCount => heavyWalCount + heavySyncedWalCount;
final heavyDetailSegments = _knob('PERF_SIM_DETAIL_SEGMENTS', _detailSegmentsDefine, 120, min: 1, max: 2000);

const heavyFixtureUid = 'omi-perf-heavy-fixture-uid';
const heavyFixtureEmail = 'perf-fixture@example.invalid';
final heavySeedDate = DateTime.utc(2026, 10, 20, 9);

/// Conversations spaced ~11 minutes apart over ~15 days, so Home's day-group
/// headers exercise grouping over many days. The newest conversation carries
/// the long transcript the detail scenario opens.
ServerConversation heavyConversation(int i) {
  final createdAt = heavySeedDate.subtract(Duration(minutes: 11 * i));
  final segmentCount = i == 0 ? heavyDetailSegments : 60;
  return ServerConversation(
    id: 'perf-heavy-conv-$i',
    createdAt: createdAt,
    structured: Structured(
      'Heavy fixture conversation $i',
      'Deterministic summary $i covering capacity planning, lane assignments and rollout order.',
      emoji: '🧠',
      category: 'other',
    )..actionItems = [for (var j = 0; j < 3; j++) ActionItem('Synthetic next step $j for conversation $i')],
    transcriptSegments: [
      for (var j = 0; j < segmentCount; j++)
        TranscriptSegment(
          id: 'perf-heavy-seg-$i-$j',
          text: 'Deterministic transcript line $j of conversation $i: we discussed the project, '
              'its next steps, capacity, and who owns each lane.',
          speaker: j % 5 == 0 ? 'SPEAKER_01' : 'SPEAKER_00',
          isUser: j % 5 != 0,
          personId: j % 5 == 0 ? 'perf-person-${i % 40}' : null,
          translations: [],
          start: j * 5.0,
          end: j * 5.0 + 4,
        )
    ],
  );
}

/// Seeds the fixture principal, gates, and the heavy conversations cache.
/// The conversations cache is the real cold-start decode path: Home restores
/// the list from SharedPreferences when the server page is empty.
Future<void> seedHeavyPreferences() async {
  FlutterSecureStorage.setMockInitialValues({});
  // Never reconcile a synthetic capture policy into the native dev app.
  SharedPreferencesUtil.capturePolicyBridgeForTesting = (method, arguments) async => 0;
  final conversations = [for (var i = 0; i < heavyConversationCount; i++) heavyConversation(i)];
  SharedPreferences.setMockInitialValues({
    'uid': heavyFixtureUid,
    'email': heavyFixtureEmail,
    'authToken': 'perf-fixture-bearer',
    'tokenExpirationTime': DateTime.now().add(const Duration(hours: 8)).millisecondsSinceEpoch,
    'onboardingCompleted': true,
    'aiConsentGiven': true,
    'permissionsCompleted': true,
    'migratedMemories': false,
    'showDiscardedMemories': false,
    'devLogsToFileEnabled': false,
    'cachedConversations': [for (final conversation in conversations) jsonEncode(conversation.toJson())],
    'cachedConversationsOwner': heavyFixtureUid,
    'cachedPeople': [
      for (var i = 0; i < 40; i++)
        jsonEncode(
            Person(id: 'perf-person-$i', name: 'Fixture person $i', createdAt: heavySeedDate, updatedAt: heavySeedDate)
                .toJson()),
    ],
  });
  await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
}

/// Redirect every Dart documents/support/temp lookup before touching a WAL.
/// A unique run directory keeps even an installed development app's audio safe.
Future<Directory> isolateHeavyStorage({bool retainForInspection = true}) async {
  final root = await getTemporaryDirectory();
  final directory = retainForInspection
      ? await HeavyStorageBudget(Directory('${root.path}/omi-heavy-perf-fixtures-v1')).reserve()
      : await root.createTemp('omi-power-gym-');
  PathProviderPlatform.instance = _HeavyPaths(directory.path);
  return directory;
}

class _HeavyPaths extends PathProviderPlatform {
  _HeavyPaths(this.path);
  final String path;
  @override
  Future<String?> getApplicationDocumentsPath() async => path;
  @override
  Future<String?> getApplicationSupportPath() async => path;
  @override
  Future<String?> getTemporaryPath() async => path;
}

/// Rewrites the WAL index (+ a bounded number of real audio files) so the
/// production WAL service loads ~6.5k pending records and keeps its admission
/// cap engaged — David's heavy-account shape. The index is the real cold-start
/// WAL decode; the files give sync real bytes to chew on.
Future<int> seedHeavyWals() async {
  await WalFileManager.init();
  final documents = await getApplicationDocumentsDirectory();
  // isolateHeavyStorage gives each process a fresh, fixture-only directory.
  final wals = <Wal>[];
  final files = <String, Uint8List>{};
  final payload = _syntheticOpusPayload();
  for (var i = 0; i < heavyWalCount; i++) {
    final timerStart = heavySeedDate.subtract(Duration(minutes: 20 * i)).millisecondsSinceEpoch ~/ 1000;
    final fileName = 'audio_omiperf_${timerStart}_$i.bin';
    Wal? wal;
    if (i < heavyWalFileCount) {
      wal = Wal(
        timerStart: timerStart,
        codec: BleAudioCodec.opus,
        seconds: 5,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone',
        deviceModel: 'Perf fixture',
        ownerUid: heavyFixtureUid,
        filePath: fileName,
        totalFrames: 5 * 100,
      );
      files[fileName] = payload;
    } else {
      // Records without local audio still count toward admission pressure and
      // every list scan; real backlogged phones carry many of both shapes.
      wal = Wal(
        timerStart: timerStart,
        codec: BleAudioCodec.opus,
        seconds: 5,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone',
        deviceModel: 'Perf fixture',
        ownerUid: heavyFixtureUid,
      );
    }
    wals.add(wal);
  }
  for (var i = 0; i < heavySyncedWalCount; i++) {
    // Older than the backlog, uploaded and transcribed long ago; their audio is gone. syncedAt 0 is
    // the legacy stamp the synced-copy retention sweep never removes, which is how a long-lived
    // phone keeps tens of thousands of synced records; a dated stamp would be swept at startup.
    final timerStart =
        heavySeedDate.subtract(Duration(minutes: 20 * (heavyWalCount + i))).millisecondsSinceEpoch ~/ 1000;
    wals.add(Wal(
      timerStart: timerStart,
      codec: BleAudioCodec.opus,
      seconds: 10,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'phone',
      deviceModel: 'Perf fixture',
      ownerUid: heavyFixtureUid,
      syncedAt: 0,
    ));
  }
  for (final entry in files.entries) {
    await File('${documents.path}/${entry.key}').writeAsBytes(entry.value);
  }
  final indexSaved = await WalFileManager.saveWals(wals);
  if (!indexSaved) {
    throw StateError('heavy fixture: WAL index save failed');
  }
  final loaded = await WalFileManager.loadWals();
  if (loaded.length != heavyIndexWalCount) {
    throw StateError('heavy fixture: expected $heavyIndexWalCount WALs, loaded ${loaded.length}');
  }
  return files.length;
}

/// Result of seeding historical WAL rows and an optional pending backlog for
/// the Virtual Pendant Power Gym.
typedef SeededWalHistory = ({
  int syncedCount,
  int pendingCount,
  Set<String> seededIds,
  int seededAudioBytes,
});

String _deterministicCaptureRoot(int index) {
  final hex = index.toRadixString(16).padLeft(12, '0');
  return '11111111-2222-4333-8444-$hex';
}

/// Seeds [syncedCount] realistic historical synced WAL rows (plus optional
/// [pendingBacklogCount] pending disk WALs with audio files) into `wals.json`.
///
/// Even synced rows carry conversation/session/capture-evidence metadata; odd
/// synced rows are id-less device/phone imports so both branches of
/// `recordingGroupKeys` and full-history index scans are exercised. All synced
/// rows use `syncedAt: 0` so startup retention sweeps keep the history intact.
Future<SeededWalHistory> seedPowerGymWalHistory({
  required int syncedCount,
  int pendingBacklogCount = 0,
  required String ownerUid,
  required String deviceId,
  required String deviceModel,
  required DateTime referenceTime,
}) async {
  if (syncedCount < 0 || syncedCount > 80000) {
    throw RangeError.range(syncedCount, 0, 80000, 'syncedCount');
  }
  if (pendingBacklogCount < 0 || pendingBacklogCount > 1000) {
    throw RangeError.range(pendingBacklogCount, 0, 1000, 'pendingBacklogCount');
  }
  if (syncedCount == 0 && pendingBacklogCount == 0) {
    return (
      syncedCount: 0,
      pendingCount: 0,
      seededIds: const <String>{},
      seededAudioBytes: 0,
    );
  }
  await WalFileManager.init();
  final documents = await getApplicationDocumentsDirectory();
  final baseSeconds = referenceTime.millisecondsSinceEpoch ~/ 1000;
  final wals = <Wal>[];
  final seededIds = <String>{};

  for (var i = 0; i < syncedCount; i++) {
    final timerStart = baseSeconds - 7200 - (i + 1) * 300;
    final Wal wal;
    if (i.isEven) {
      final group = i ~/ 4;
      wal = Wal(
        timerStart: timerStart,
        codec: BleAudioCodec.opus,
        seconds: 10,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: deviceId,
        deviceModel: deviceModel,
        deviceType: DeviceType.omi,
        ownerUid: ownerUid,
        filePath: 'audio_omi_opus_16000_1_fs60_${timerStart}_h$i.bin',
        totalFrames: 1000,
        storageTotalBytes: 44000,
        conversationId: 'gym-hist-conv-$group',
        recordingSessionId: 'gym-hist-rec-$group',
        captureRoot: _deterministicCaptureRoot(group + 1),
        sourceFrameStart: (i % 4) * 1000,
        sourceClockEpoch: 0,
        syncedAt: 0,
      );
    } else {
      final isPendant = i % 4 == 1;
      wal = Wal(
        timerStart: timerStart,
        codec: BleAudioCodec.opus,
        seconds: 10,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: isPendant ? deviceId : 'phone',
        deviceModel: isPendant ? deviceModel : 'Perf fixture',
        deviceType: isPendant ? DeviceType.omi : null,
        ownerUid: ownerUid,
        filePath: 'audio_${isPendant ? 'omi' : 'phone'}_opus_16000_1_fs60_${timerStart}_h$i.bin',
        totalFrames: 1000,
        storageTotalBytes: 44000,
        syncedAt: 0,
      );
    }
    wals.add(wal);
    seededIds.add(wal.id);
  }

  var seededAudioBytes = 0;
  if (pendingBacklogCount > 0) {
    final payload = _syntheticOpusPayload();
    for (var i = 0; i < pendingBacklogCount; i++) {
      final group = i ~/ 2;
      final timerStart = baseSeconds - 3600 + i * 60;
      final fileName = 'audio_omi_opus_16000_1_fs60_${timerStart}_p$i.bin';
      await File('${documents.path}/$fileName').writeAsBytes(payload);
      seededAudioBytes += payload.length;
      final wal = Wal(
        timerStart: timerStart,
        codec: BleAudioCodec.opus,
        seconds: 5,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: deviceId,
        deviceModel: deviceModel,
        deviceType: DeviceType.omi,
        ownerUid: ownerUid,
        filePath: fileName,
        totalFrames: 500,
        storageTotalBytes: payload.length,
        recordingSessionId: 'gym-pending-rec-$group',
        captureRoot: _deterministicCaptureRoot(100000 + group),
        sourceFrameStart: (i % 2) * 500,
        sourceClockEpoch: 0,
      );
      wals.add(wal);
      seededIds.add(wal.id);
    }
  }

  final indexSaved = await WalFileManager.saveWals(wals);
  if (!indexSaved) {
    throw StateError('power gym: WAL history index save failed');
  }
  final loaded = await WalFileManager.loadWals();
  if (loaded.length != wals.length) {
    throw StateError('power gym: expected ${wals.length} seeded WALs, loaded ${loaded.length}');
  }
  return (
    syncedCount: syncedCount,
    pendingCount: pendingBacklogCount,
    seededIds: seededIds,
    seededAudioBytes: seededAudioBytes,
  );
}

Uint8List _syntheticOpusPayload() {
  // Valid length-prefixed Opus silence packets, not arbitrary bytes whose
  // first four bytes could advertise gigabytes of payload to a frame reader.
  return encodeWalFrames(List<List<int>>.generate(500, (_) => const [0xf8, 0xff, 0xfe]));
}
