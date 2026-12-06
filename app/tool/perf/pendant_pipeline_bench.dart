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
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../integration_test/perf/simulated_pendant_transport.dart';
import '../../test/support/capture/virtual_capture_time.dart';
import 'power_gym_metrics.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const rate = int.fromEnvironment('OMI_POWER_GYM_RATE', defaultValue: 100);
  const seconds = int.fromEnvironment('OMI_POWER_GYM_SECONDS', defaultValue: 60);
  const pcm = bool.fromEnvironment('OMI_POWER_GYM_PCM');
  const warmup = int.fromEnvironment('OMI_POWER_GYM_WARMUP_SECONDS', defaultValue: 10);
  const timeoutSeconds = (seconds + warmup + 60) < 100 ? 100 : (seconds + warmup + 60);
  test('compressed pendant pipeline', () async {
    if (warmup > 0) {
      await runPendantBenchmark(packetsPerSecond: rate, seconds: warmup, pcm: pcm);
    }
    final observation = GymObservation(const bool.fromEnvironment('OMI_POWER_GYM_OBSERVE'));
    final result = await runPendantBenchmark(
      packetsPerSecond: rate,
      seconds: seconds,
      pcm: pcm,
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
  Future<void> Function()? beforeWork,
}) async {
  if (seconds <= 0 || packetsPerSecond < 1 || packetsPerSecond > 1000) {
    throw ArgumentError('seconds must be positive and packet rate must be between 1 and 1000');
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
  final wal = LocalWalSyncImpl(
    _WalListener(),
    now: time.now,
    periodic: scheduler.periodic,
    orphanForeground: () => false,
    freeDiskBytes: () async => 1 << 40,
  );
  final originalDirectorySync = LiveWalReceipt.syncDirectoryForTesting;
  LiveWalReceipt.syncDirectoryForTesting = gymSyncDirectory;
  LiveWalReceipt.resetDirectorySyncCircuitForTesting();
  try {
    SharedPreferences.setMockInitialValues({'uid': owner, 'devLogsToFileEnabled': false});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    PathProviderPlatform.instance = _BenchPaths(temp.path);
    await WalFileManager.init();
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
      await wal.stop();
      final index = await WalFileManager.loadWals();
      await captureRecordingInventory(
          documents: temp.path, memoryBuckets: {}, phoneSeconds: seconds, currentOwner: owner);
      final metrics = counters.finish();
      final frames = index.fold<int>(0, (sum, row) => sum + row.totalFrames);
      if (frames != admitted || admitted != packetsPerSecond * seconds) {
        throw StateError(
            'WAL verification failed: ${packetsPerSecond * seconds} sent, $admitted accepted, $frames indexed');
      }
      final files = {
        for (final file in temp.listSync().whereType<File>()) file.uri.pathSegments.last: file.lengthSync()
      };
      final walBytes = index.fold<int>(0, (total, row) => total + (files[row.filePath] ?? 0));
      if (walBytes != payloadBytes + 4 * frames) throw StateError('WAL byte count does not match the captured payload');
      return {
        ...metrics,
        'codec': codec.name,
        'simulated_seconds': seconds,
        'packets_per_second': packetsPerSecond,
        'packets_delivered': admitted,
        'bytes_ingested': payloadBytes,
        'bytes_written_disk': files.values.fold<int>(0, (sum, bytes) => sum + bytes),
        'wal_audio_bytes': walBytes,
        'wal_frames': frames,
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
