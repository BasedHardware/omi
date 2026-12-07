import 'dart:async';
import 'dart:developer' as developer;
import 'dart:io';
import 'dart:ui' show FramePhase;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/conversation_api_contract.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/flavors.dart';
import 'package:omi/pages/conversations/conversations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/capture_composition.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/capture_session_owner.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/capture/recording_lifecycle_telemetry.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/telemetry/phone_resource_observations.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_transfer_keep_alive.dart';
import 'package:omi/services/wals/wal_service.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../tool/perf/power_gym_metrics.dart';
import 'heavy_binding.dart';
import 'heavy_fixture.dart';
import 'heavy_fixture_server.dart';
import 'heavy_frame_collector.dart';
import 'production_shell.dart';
import 'simulated_pendant_transport.dart';

const scenarios = {'pendant_recording_home_fg', 'pendant_recording_bg', 'idle_connected_bg'};

void main() {
  final binding = HeavyProfileBinding();
  testWidgets('virtual pendant power gym', (tester) async {
    final previousErrorBuilder = ErrorWidget.builder;
    addTearDown(() => ErrorWidget.builder = previousErrorBuilder);
    const scenario = String.fromEnvironment('OMI_POWER_GYM_SCENARIO', defaultValue: 'pendant_recording_home_fg');
    const seconds = int.fromEnvironment('OMI_POWER_GYM_SECONDS', defaultValue: 120);
    const rate = int.fromEnvironment('OMI_POWER_GYM_RATE', defaultValue: 100);
    const walHistory = int.fromEnvironment('OMI_POWER_GYM_WAL_HISTORY', defaultValue: 0);
    const proxy = String.fromEnvironment('OMI_POWER_RADIO_PROXY_URL');
    const port = int.fromEnvironment('OMI_POWER_GYM_FIXTURE_PORT');
    expect(
        kDebugMode && scenarios.contains(scenario) && seconds >= 4 && walHistory >= 0 && walHistory <= 80000, isTrue);
    const background = scenario != 'pendant_recording_home_fg';
    const active = scenario != 'idle_connected_bg';

    F.env = Environment.dev;
    Env.init(DevGymEnv());
    final directory = await isolateHeavyStorage(retainForInspection: false);
    final fixture = HeavyFixtureServer(port: port, pendantGym: true);
    final oldOverrides = HttpOverrides.current;
    final oldDirectorySync = LiveWalReceipt.syncDirectoryForTesting;
    // Native durability channels only admit the real app Documents path.
    // Fsync the fixture-owned directory through the existing test seam.
    LiveWalReceipt.syncDirectoryForTesting = gymSyncDirectory;
    final device = virtualPendant();
    final pendant = SimulatedPendantTransport(device.id, packetsPerSecond: rate, active: false);
    final frames = <FrameTiming>[];
    var opened = 0;
    var closed = 0;
    void onFrames(List<FrameTiming> batch) => frames.addAll(
          batch.where((frame) {
            final start = frame.timestampInMicroseconds(FramePhase.buildStart);
            return opened != 0 && start >= opened && (closed == 0 || start < closed);
          }),
        );
    addTearDown(() async {
      SchedulerBinding.instance.removeTimingsCallback(onFrames);
      await pendant.dispose();
      DeviceConnectionFactory.debugTransportOverride = null;
      await fixture.stop();
      SharedPreferencesUtil.capturePolicyBridgeForTesting = null;
      Env.clearApiBaseUrlOverrideForTesting();
      HttpOverrides.global = oldOverrides;
      LiveWalReceipt.syncDirectoryForTesting = oldDirectorySync;
      await directory.delete(recursive: true);
    });
    await fixture.start();
    final relay = Uri.parse(proxy.isEmpty ? fixture.baseUrl! : proxy);
    expect(
      relay.scheme == 'http' &&
          InternetAddress.tryParse(relay.host)?.isLoopback == true &&
          relay.hasPort &&
          relay.userInfo.isEmpty &&
          !relay.hasFragment &&
          !relay.hasQuery &&
          (relay.path.isEmpty || relay.path == '/'),
      isTrue,
      reason: 'gym API must be an explicit loopback HTTP authority',
    );
    final api = relay.replace(path: '/');
    Env.overrideApiBaseUrl(api.toString());
    HttpOverrides.global = _GymHttp(api);
    await seedHeavyPreferences();
    SharedPreferencesUtil().companionAssociationPrompted = true;
    // Store only the virtual accessory. DeviceService reconnects it through the
    // ordinary saved-device lookup and factory without scanning.
    SharedPreferencesUtil().btDevice = device;
    if (walHistory > 0) {
      await seedPowerGymWalHistory(
        syncedCount: walHistory,
        ownerUid: heavyFixtureUid,
        deviceId: device.id,
        deviceModel: device.modelNumber,
        referenceTime: DateTime.now(),
      );
    }
    PlatformManager.initializeForLocalHarness(deviceIdHash: 'power-gym-device');
    await ServiceManager.init();
    final services = ServiceManager.instance();
    DeviceConnectionFactory.debugTransportOverride = (candidate) =>
        candidate.id == device.id ? pendant : throw StateError('gym attempted to open a physical transport');
    final wal = services.wal as WalService;
    // Shared device and WAL services, without the production auth/startup boot.
    services.device.start();
    wal.start();
    addTearDown(services.deinit);
    await wal.syncs.phone.walReady;

    final capture = composeCaptureProvider(CaptureDependencies(
      wal: wal,
      auth: CaptureAuthBoundary(
        isSignedIn: () => true,
        refreshIdToken: () async => null,
        expireDeletedAccountSession: () async {},
      ),
      connectivity:
          CaptureConnectivityBoundary(initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
      now: DateTime.now,
      scheduling: const WallClockCaptureScheduling(),
      preferences: SharedPreferencesUtil(),
      ble: const _GymBle(),
      openSocket: services.socket.conversation,
      openConversationSocket: services.socket.conversation,
      owner: CaptureSessionOwner(
        coordinator: RecordingTransferCoordinator.instance,
        startForeground: () async {},
        stopForeground: () async {},
      ),
      location: ConversationLocationCapture(isLocationServiceEnabled: () async => false),
      localSegments: LocalSegmentStore.appSupport(),
      codec: (id) async => (await services.device.ensureConnection(id))!.getAudioCodec(),
      refreshConversation: () async {},
      telemetry: RecordingLifecycleTelemetry(emitter: (_, __) {}, identityEpoch: () => 0),
      ensureDeviceConnection: services.device.ensureConnection,
    ));
    final lifecycle = AppLifecycleListener(onStateChange: capture.onAppLifecycleChanged);
    addTearDown(lifecycle.dispose);
    final deviceProvider = DeviceProvider();
    final recordings = LocalRecordingsProvider(ledger: wal.syncs.phone);
    // Reuse the provider's normal upload path on a scripted trigger; the native
    // keep-alive foreground service has no counterpart in this virtual run.
    final sync = SyncProvider(
      walService: wal,
      startBackgroundSync: false,
      keepAlive: SyncTransferKeepAlive(start: () async {}, stop: () async {}),
    );
    addTearDown(() {
      deviceProvider.dispose();
      sync.dispose();
      recordings.dispose();
      capture.dispose();
    });
    deviceProvider.bindProviders(capture, recordings);
    final conversations = createProductionConversationProvider(isSignedIn: () => true);
    addTearDown(conversations.dispose);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider.value(value: conversations),
        ChangeNotifierProvider.value(value: capture),
        ChangeNotifierProvider.value(value: deviceProvider),
        ChangeNotifierProvider.value(value: recordings),
        ChangeNotifierProvider.value(value: sync),
        ChangeNotifierProvider(create: (_) => HomeProvider()),
        ChangeNotifierProvider(create: (_) => AppProvider()),
      ],
      child: const PerfProductionShell(page: Scaffold(body: ConversationsPage())),
    ));
    await sync.initialized;
    // Idle uses the same device provider, without its auto-start capture wire.
    if (!active) deviceProvider.captureProvider = null;
    final ready = Completer<void>();
    deviceProvider.onDeviceConnected = (_) {
      if (!ready.isCompleted) ready.complete();
    };
    final connection = await services.device.ensureConnection(device.id, force: true);
    expect(connection?.transport, same(pendant));
    await ready.future.timeout(const Duration(seconds: 20));
    expect(deviceProvider.isConnected, isTrue);
    if (active) expect(pendant.hasAudioListener, isTrue);
    await _until(() => !conversations.isLoadingConversations && conversations.conversations.isNotEmpty);

    final observation = GymObservation(const bool.fromEnvironment('OMI_POWER_GYM_OBSERVE'));
    await observation.start();
    if (background) {
      binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    }
    expect(binding.lifecycleState, background ? AppLifecycleState.paused : AppLifecycleState.resumed);
    final wall = Stopwatch()..start();
    final startEpoch = DateTime.now().microsecondsSinceEpoch / 1e6;
    opened = developer.Timeline.now;
    SchedulerBinding.instance.addTimingsCallback(onFrames);
    final counts = GymCounters();
    final computeAtStart = offUiIsolateWorkerCompletions;
    final walBytesAtStart = PhoneWorkCounters.walWritten;
    final captureBytesAtStart = PhoneWorkCounters.bleReceived;
    final fixtureBefore = fixture.countsByKind;
    pendant.setActive(active);
    try {
      const midpoint = Duration(milliseconds: seconds * 500);
      await Future<void>.delayed(midpoint);
      if (active) {
        await wal.syncs.phone.finalizeCurrentSession();
        await sync.syncWals().timeout(const Duration(seconds: walHistory > 0 ? 45 : 15));
      }
      final remaining = const Duration(seconds: seconds) - wall.elapsed;
      if (remaining > Duration.zero) await Future<void>.delayed(remaining);
    } finally {
      pendant.setActive(false);
    }
    closed = developer.Timeline.now;
    final elapsed = wall.elapsedMicroseconds / 1e6;
    final metrics = counts.finish()
      ..['compute_calls'] = offUiIsolateWorkerCompletions - computeAtStart
      ..['compute_counter_source'] = 'completed_off_ui_isolate';
    final written = PhoneWorkCounters.walWritten - walBytesAtStart;
    final uploadRequests =
        (fixture.countsByKind['/v2/sync-local-files'] ?? 0) - (fixtureBefore['/v2/sync-local-files'] ?? 0);
    // Engine timings are batched. Drain without pumping and retain only
    // frames whose build started inside the measured window.
    await Future<void>.delayed(const Duration(milliseconds: 1200));
    frames.removeWhere((frame) => frame.timestampInMicroseconds(FramePhase.buildStart) >= closed);
    final timings = _summarizeFrames(frames, elapsed);
    final bundle = <String, Object?>{
      'label': scenario,
      'platform': Platform.operatingSystem,
      'scenario': scenario,
      'duration_s': elapsed,
      'measurement_start_epoch_s': startEpoch,
      'cpu': {'source': 'totals', 'user_ms': metrics['cpu_ms'], 'system_ms': 0},
      'disk': {'source': 'totals', 'bytes_written': written},
      'ble': {'bridge_crossings': 0, 'rssi_reads': 0},
      'unavailable': ['ble', 'wake', if (proxy.isEmpty) 'radio'],
      'frames': timings,
      'process': metrics,
      'pendant': {
        'packets_delivered': pendant.packetsDelivered,
        'bytes_ingested': pendant.audioBytesDelivered,
        'capture_received_bytes': PhoneWorkCounters.bleReceived - captureBytesAtStart,
        'upload_requests': uploadRequests,
        'packets_per_second': rate,
        'wal_history_count': walHistory,
      },
      'wal_history_count': walHistory,
    };
    binding.reportData = {'power_gym': bundle};
    await observation.report('OMI_POWER_SIM', bundle,
        out: const String.fromEnvironment('OMI_POWER_GYM_OUT'), compactMarker: true);
    if (background) {
      binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    }
    if (active) {
      const expectedPackets = seconds * rate;
      expect(pendant.packetsDelivered, closeTo(expectedPackets, expectedPackets * 0.05),
          reason: 'scored windows require comparable virtual BLE work');
    } else {
      expect(pendant.packetsDelivered, 0);
    }
    if (active) {
      expect(written, greaterThan(0), reason: 'virtual transport audio must reach the durable WAL');
      expect(uploadRequests, greaterThan(0), reason: 'active window must exercise WAL sync through the fixture');
    }

    if (active) await capture.stopStreamDeviceRecording();
    await tester.pumpWidget(const SizedBox.shrink());
    // The production MaterialApp builder installs its crash widget globally.
    // Restore the test binding's builder before its invariant check.
    ErrorWidget.builder = previousErrorBuilder;
  }, timeout: const Timeout(Duration(minutes: 20)));
}

Future<void> _until(bool Function() ready) async {
  final clock = Stopwatch()..start();
  while (!ready()) {
    if (clock.elapsed >= const Duration(seconds: 20)) throw StateError('Home fixture did not settle');
    await Future<void>.delayed(const Duration(milliseconds: 50));
  }
}

Map<String, Object?> _summarizeFrames(List<FrameTiming> frames, double seconds) {
  double? p95(Duration Function(FrameTiming) phase) {
    if (frames.isEmpty) return null;
    final times = frames.map((frame) => phase(frame).inMicroseconds).toList()..sort();
    return times[(times.length * 0.95).ceil() - 1] / 1000;
  }

  final totals = frames.map(HeavyFrameCollector.frameTotalUs).toList();
  return {
    'frame_count': frames.length,
    'redraw_fps': frames.length / seconds,
    'ui_stalls_over_100ms': totals.where((us) => us > 100000).length,
    'ui_stalls_over_250ms': totals.where((us) => us > 250000).length,
    'p95_build_ms': p95((frame) => frame.buildDuration),
    'p95_raster_ms': p95((frame) => frame.rasterDuration),
  };
}

class _GymBle implements CaptureBleListeners {
  const _GymBle();
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}
  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _GymHttp extends HttpOverrides {
  _GymHttp(this.api);
  final Uri api;
  @override
  HttpClient createHttpClient(SecurityContext? context) {
    final client = super.createHttpClient(context)..findProxy = (_) => 'DIRECT';
    client.connectionFactory = (uri, proxyHost, proxyPort) {
      if (proxyHost != null || uri.scheme != 'http' || uri.host != api.host || uri.port != api.port) {
        return Future.error(const SocketException('Power gym blocked an off-fixture connection'));
      }
      return Socket.startConnect(uri.host, uri.port);
    };
    return client;
  }
}

class DevGymEnv implements EnvFields {
  @override
  String? get apiBaseUrl => null;
  @override
  String? get posthogApiKey => null;
  @override
  String? get intercomAppId => null;
  @override
  String? get intercomIOSApiKey => null;
  @override
  String? get intercomAndroidApiKey => null;
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool get useWebAuth => false;
  @override
  bool get useAuthCustomToken => false;
}
