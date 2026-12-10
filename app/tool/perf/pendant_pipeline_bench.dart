// This file is a flutter test entry point outside the test/ directory.
// ignore_for_file: invalid_use_of_visible_for_testing_member

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/audio_sources/ble_device_source.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../integration_test/perf/heavy_fixture.dart';
import '../../integration_test/perf/simulated_pendant_transport.dart';
import '../../test/support/capture/virtual_capture_time.dart';
import 'power_gym_metrics.dart';

const _benchPendingBacklogCount = 6;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const rate = int.fromEnvironment('OMI_POWER_GYM_RATE', defaultValue: 100);
  const seconds = int.fromEnvironment('OMI_POWER_GYM_SECONDS', defaultValue: 60);
  const pcm = bool.fromEnvironment('OMI_POWER_GYM_PCM');
  const warmup = int.fromEnvironment('OMI_POWER_GYM_WARMUP_SECONDS', defaultValue: 10);
  const walHistory = int.fromEnvironment('OMI_POWER_GYM_WAL_HISTORY', defaultValue: 0);
  const timeoutSeconds = (seconds + warmup + 60) < 100 ? 100 : (seconds + warmup + 60);
  test('compressed pendant pipeline', () async {
    if (warmup > 0) {
      await runPendantBenchmark(
        packetsPerSecond: rate,
        seconds: warmup,
        pcm: pcm,
        walHistoryCount: walHistory,
      );
    }
    final observation = GymObservation(const bool.fromEnvironment('OMI_POWER_GYM_OBSERVE'));
    final result = await runPendantBenchmark(
      packetsPerSecond: rate,
      seconds: seconds,
      pcm: pcm,
      walHistoryCount: walHistory,
      beforeWork: observation.start,
    );
    result['warmup_seconds'] = warmup;
    await observation.report('OMI_POWER_BENCH', result, out: const String.fromEnvironment('OMI_POWER_GYM_OUT'));
  }, timeout: const Timeout(Duration(seconds: timeoutSeconds)));
}

Future<Map<String, Object?>> runPendantBenchmark({
  required int packetsPerSecond,
  required int seconds,
  bool pcm = false,
  int walHistoryCount = 0,
  Future<void> Function()? beforeWork,
}) async {
  if (seconds <= 0 || packetsPerSecond < 1 || packetsPerSecond > 1000) {
    throw ArgumentError('seconds must be positive and packet rate must be between 1 and 1000');
  }
  if (walHistoryCount < 0 || walHistoryCount > 80000) {
    throw ArgumentError('walHistoryCount must be between 0 and 80000');
  }
  final temp = await Directory.systemTemp.createTemp('omi-pendant-bench-');
  final originalPaths = PathProviderPlatform.instance;
  final device = virtualPendant();
  final transport = SimulatedPendantTransport(device.id, packetsPerSecond: packetsPerSecond, manual: true, pcm: pcm);
  final previousOverride = DeviceConnectionFactory.debugTransportOverride;
  DeviceConnectionFactory.debugTransportOverride = (device) => transport;
  final pendant = DeviceConnectionFactory.create(device)!;
  DeviceConnectionFactory.debugTransportOverride = previousOverride;
  final time = VirtualClock(DateTime.utc(2026));
  final scheduler = ManualScheduler(clock: time);
  const owner = 'virtual-pendant-bench';
  var uploadBatches = 0;
  final recordingWaits = RecordingWaitDeferrals(time.now);
  final uploadGate = SyncUploadGate(
    limiter: SyncRateLimiter.instance..clear(),
    clock: time.now,
    recordingWaits: recordingWaits,
    fairUseStatusLoader: () async => const {'stage': 'none'},
    uploader: (
      files, {
      onUploadProgress,
      conversationId,
      captureEvidence,
      recordingSessionId,
      audioStartSeconds,
      audioEndSeconds,
      claimLiveCapture = false,
      geolocation,
    }) async =>
        UploadFilesResult.queued('bench-job-${++uploadBatches}'),
  );
  final wal = LocalWalSyncImpl(
    _WalListener(),
    now: time.now,
    periodic: scheduler.periodic,
    orphanForeground: () => false,
    freeDiskBytes: () async => 1 << 40,
    uploadGate: uploadGate,
    deltaIndexAllowed: () async => true,
  );
  final originalDirectorySync = LiveWalReceipt.syncDirectoryForTesting;
  LiveWalReceipt.syncDirectoryForTesting = gymSyncDirectory;
  LiveWalReceipt.resetDirectorySyncCircuitForTesting();
  try {
    SharedPreferences.setMockInitialValues({'uid': owner, 'devLogsToFileEnabled': false});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    PathProviderPlatform.instance = _BenchPaths(temp.path);
    await WalFileManager.init();
    final seeded = walHistoryCount > 0
        ? await seedPowerGymWalHistory(
            syncedCount: walHistoryCount,
            pendingBacklogCount: _benchPendingBacklogCount,
            ownerUid: owner,
            deviceId: device.id,
            deviceModel: device.modelNumber,
            referenceTime: time.now(),
          )
        : (
            syncedCount: 0,
            pendingCount: 0,
            seededIds: const <String>{},
            seededAudioBytes: 0,
          );
    if (walHistoryCount > 0) {
      await WalCoverageWaits(
        DateTime.now,
        (key) => SharedPreferencesUtil().getString(key),
        (key, value) => SharedPreferencesUtil().saveString(key, value),
      ).remember(
        owner,
        const [
          {'name': 'audio_omi_opus_16000_1_fs60_bench_sentinel.bin', 'sha256': '00000000'},
        ],
        'bench-coverage-sentinel',
        null,
        600,
      );
      await recordingWaits.defer({'group:bench-deferred-sentinel'}, 120);
    }
    await pendant.connect();
    final codec = pcm ? BleAudioCodec.pcm16 : await pendant.getAudioCodec();
    final source = BleDeviceSource(codec: codec, deviceId: device.id, deviceModel: device.modelNumber);
    int admitted = 0;
    int payloadBytes = 0;
    void ingest(List<int> packet) {
      for (final frame in source.processBytes(packet)) {
        wal.onFrameCaptured(frame);
        if (wal.lastFrameAccepted) {
          admitted++;
          payloadBytes += frame.payload.length;
        }
      }
    }

    wal.start();
    await wal.walReady;
    await wal.configureDeviceAudio(codec, device.id, device);
    final listener = await pendant.getBleAudioBytesListener(onAudioBytesReceived: ingest);
    if (listener == null) throw StateError('Omi audio subscription failed');
    try {
      await beforeWork?.call();
      final counters = GymCounters();
      final computeAtStart = offUiIsolateWorkerCompletions;
      var elapsedMicros = 0;
      for (var n = 0; n < packetsPerSecond * seconds; n++) {
        transport.emitPacket();
        final nextMicros = (n + 1) * 1000000 ~/ packetsPerSecond;
        scheduler.elapse(Duration(microseconds: nextMicros - elapsedMicros));
        elapsedMicros = nextMicros;
        if ((n + 1) % packetsPerSecond == 0) await scheduler.waitForCallbackIo();
      }
      await wal.finalizeCurrentSession();
      if (walHistoryCount > 0) {
        await wal.syncAll();
      }
      await wal.stop();
      final index = await WalFileManager.loadWals();
      await captureRecordingInventory(
          documents: temp.path, memoryBuckets: {}, phoneSeconds: seconds, currentOwner: owner);
      final metrics = counters.finish();
      final seededSurvived = index.where((row) => seeded.seededIds.contains(row.id)).length;
      if (seededSurvived != seeded.syncedCount + seeded.pendingCount) {
        throw StateError(
            'Seeded WAL history verification failed: expected ${seeded.syncedCount + seeded.pendingCount}, found $seededSurvived');
      }
      if (walHistoryCount > 0 && uploadBatches < 3) {
        throw StateError('Expected seeded pending backlog to exercise sync batches, got $uploadBatches');
      }
      final captured = index.where((row) => !seeded.seededIds.contains(row.id)).toList();
      final frames = captured.fold<int>(0, (sum, row) => sum + row.totalFrames);
      if (frames != admitted || admitted != packetsPerSecond * seconds) {
        throw StateError(
            'WAL verification failed: ${packetsPerSecond * seconds} sent, $admitted accepted, $frames indexed');
      }
      final files = {
        for (final file in temp.listSync().whereType<File>()) file.uri.pathSegments.last: file.lengthSync()
      };
      final walBytes = captured.fold<int>(0, (total, row) => total + (files[row.filePath] ?? 0));
      if (walBytes != payloadBytes + 4 * frames) throw StateError('WAL byte count does not match the captured payload');
      final diskBytes = files.values.fold<int>(0, (sum, bytes) => sum + bytes) - seeded.seededAudioBytes;
      return {
        ...metrics,
        'codec': codec.name,
        'simulated_seconds': seconds,
        'packets_per_second': packetsPerSecond,
        'packets_delivered': admitted,
        'bytes_ingested': payloadBytes,
        'bytes_written_disk': diskBytes,
        'wal_audio_bytes': walBytes,
        'wal_frames': frames,
        'wal_history_count': walHistoryCount,
        'wal_pending_backlog_count': seeded.pendingCount,
        'wal_upload_batches': uploadBatches,
        'isolate_spawns': null,
        'compute_calls': offUiIsolateWorkerCompletions - computeAtStart,
        'compute_counter_source': 'completed_off_ui_isolate',
        'gc_count': null,
        'gc_ms': null,
        'alloc_bytes': null,
      };
    } finally {
      await listener.cancel();
    }
  } finally {
    try {
      await wal.stop();
      final workerFuture = wal.indexWorkerForTesting;
      if (workerFuture != null) {
        try {
          (await workerFuture).close();
        } catch (_) {}
      }
    } finally {
      try {
        await pendant.disconnect();
        await transport.dispose();
      } finally {
        LiveWalReceipt.syncDirectoryForTesting = originalDirectorySync;
        PathProviderPlatform.instance = originalPaths;
        await temp.delete(recursive: true);
      }
    }
  }
}

class _BenchPaths extends PathProviderPlatform {
  _BenchPaths(this.root);
  final String root;
  @override
  Future<String?> getApplicationDocumentsPath() async => root;
  @override
  Future<String?> getApplicationSupportPath() async => root;
  @override
  Future<String?> getTemporaryPath() async => root;
}

class _WalListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}
