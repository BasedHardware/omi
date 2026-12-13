import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:mcumgr_flutter/mcumgr_flutter.dart' as mcumgr;
import 'package:mcumgr_flutter/models/firmware_upgrade_mode.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/firmware_mixin.dart';
import 'package:omi/pages/home/firmware_update.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/firmware_install_verification.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../support/surface_render.dart';

class _TestEnv implements EnvFields {
  const _TestEnv();
  @override
  String get apiBaseUrl => 'http://firmware.test/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _NoConnectivity extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];
  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

class _FakeLogger extends mcumgr.FirmwareUpdateLogger {
  final _controller = StreamController<mcumgr.McuLogMessage>.broadcast();
  @override
  Stream<mcumgr.McuLogMessage> get logMessageStream => _controller.stream;
  @override
  Future<List<mcumgr.McuLogMessage>> readLogs({bool clearLogs = false}) async => const [];
  @override
  Future<void> clearLogs() async {}
  void close() {
    if (!_controller.isClosed) _controller.close();
  }
}

class _FakeUpdateManager extends mcumgr.FirmwareUpdateManager {
  final Future<List<mcumgr.ImageSlot>?> Function() onReadImageList;
  final Future<void> Function(
    _FakeUpdateManager manager,
    List<mcumgr.Image> images,
    mcumgr.FirmwareUpgradeConfiguration configuration,
  ) onUpdate;

  final _logger = _FakeLogger();
  final _progressController = StreamController<mcumgr.ProgressUpdate>.broadcast();
  StreamController<mcumgr.FirmwareUpgradeState>? _stateController;

  int readImageListCalls = 0;
  int updateCalls = 0;
  int killCalls = 0;
  mcumgr.FirmwareUpgradeConfiguration? lastConfiguration;

  _FakeUpdateManager({
    required this.onReadImageList,
    required this.onUpdate,
  });

  @override
  mcumgr.FirmwareUpdateLogger get logger => _logger;

  @override
  Stream<mcumgr.ProgressUpdate> get progressStream => _progressController.stream;

  @override
  Stream<bool>? get updateInProgressStream => const Stream.empty();

  @override
  Stream<mcumgr.FirmwareUpgradeState>? get updateStateStream => _stateController?.stream;

  @override
  Stream<mcumgr.FirmwareUpgradeState> setup() {
    _stateController?.close();
    _stateController = StreamController<mcumgr.FirmwareUpgradeState>.broadcast();
    return _stateController!.stream;
  }

  void emitState(mcumgr.FirmwareUpgradeState state) {
    if (_stateController != null && !_stateController!.isClosed) {
      _stateController!.add(state);
    }
  }

  void emitError(Object error) {
    if (_stateController != null && !_stateController!.isClosed) {
      _stateController!.addError(error);
    }
  }

  void emitProgress(int bytesSent, int imageSize) {
    if (!_progressController.isClosed) {
      _progressController.add(mcumgr.ProgressUpdate(bytesSent, imageSize, DateTime.now()));
    }
  }

  @override
  Future<List<mcumgr.ImageSlot>?> readImageList() async {
    readImageListCalls++;
    return onReadImageList();
  }

  @override
  Future<void> update(
    List<mcumgr.Image> images, {
    mcumgr.FirmwareUpgradeConfiguration configuration = const mcumgr.FirmwareUpgradeConfiguration(),
  }) async {
    updateCalls++;
    lastConfiguration = configuration;
    await onUpdate(this, images, configuration);
  }

  @override
  Future<void> updateWithImageData({
    required Uint8List imageData,
    Uint8List? hash,
    mcumgr.FirmwareUpgradeConfiguration? configuration,
  }) async {}

  @override
  Future<void> pause() async {}

  @override
  Future<void> resume() async {}

  @override
  Future<void> cancel() async {}

  @override
  Future<bool> inProgress() async => false;

  @override
  Future<bool> isPaused() async => false;

  @override
  Future<void> kill() async {
    killCalls++;
    if (_stateController != null && !_stateController!.isClosed) {
      await _stateController!.close();
    }
    if (!_progressController.isClosed) {
      await _progressController.close();
    }
    _logger.close();
  }
}

class _FakeUpdateManagerFactory extends mcumgr.UpdateManagerFactory {
  final _FakeUpdateManager Function(int index, String deviceId) builder;
  final List<_FakeUpdateManager> created = [];
  final List<String> keys = [];

  _FakeUpdateManagerFactory(this.builder);

  @override
  Future<mcumgr.FirmwareUpdateManager> getUpdateManager(String deviceId) async {
    final manager = builder(created.length, deviceId);
    created.add(manager);
    keys.add(deviceId);
    return manager;
  }
}

/// startMCUDfu returns once a transfer is in flight: let the fake manager's
/// stream events, and any retry on a fresh manager, run to their end.
Future<void> _settled(Future<void> update) async {
  await update;
  await Future<void>.delayed(const Duration(milliseconds: 50));
}

/// An SMP image list as a pendant answers it.
final _imageList = [
  mcumgr.ImageSlot(
    image: 0,
    slot: 0,
    version: '3.0.21',
    hash: Uint8List(32),
    bootable: true,
    pending: false,
    confirmed: true,
    active: true,
    permanent: false,
  ),
];

class _TestDeviceProvider extends DeviceProvider {
  final _revisions = StreamController<FirmwareRevisionObservation>.broadcast(sync: true);
  int prepareCalls = 0;
  int resetCalls = 0;
  VoidCallback? onReset;

  _TestDeviceProvider({int batteryLevel = 80}) {
    this.batteryLevel = batteryLevel;
  }

  @override
  Stream<FirmwareRevisionObservation> get firmwareRevisions => _revisions.stream;

  void emitFirmwareRevision(String deviceId, String version) {
    _revisions.add((deviceId: deviceId, version: version));
  }

  /// Completes when the app's link has been released (the handoff).
  Future<void> handoff = Future.value();

  @override
  Future<void> prepareDFU() async {
    prepareCalls++;
    await handoff;
  }

  @override
  void setOnFirmwareUpdatePage(bool value) {}

  @override
  void setFirmwareUpdateInProgress(bool value) {}

  @override
  void resetFirmwareUpdateState() {
    resetCalls++;
    onReset?.call();
  }

  @override
  void dispose() {
    _revisions.close();
    super.dispose();
  }
}

class _MixinHarness extends StatefulWidget {
  final String? offeredVersion;
  const _MixinHarness({super.key, this.offeredVersion});

  @override
  State<_MixinHarness> createState() => _MixinHarnessState();
}

class _MixinHarnessState extends State<_MixinHarness> with FirmwareMixin<_MixinHarness> {
  @override
  void initState() {
    super.initState();
    if (widget.offeredVersion != null) {
      latestFirmwareDetails = {'version': widget.offeredVersion, 'is_legacy_secure_dfu': false};
    }
  }

  @override
  Widget build(BuildContext context) => const SizedBox.shrink();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final en = lookupAppLocalizations(const Locale('en'));

  late Directory tempDir;
  late File fakeZipFile;

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _NoConnectivity();
    await ServiceManager.init();
    Env.init(const _TestEnv());
    Env.overrideApiBaseUrl('http://firmware.test/');
    PlatformManager.initializeForLocalHarness();
    PackageInfo.setMockInitialValues(
      appName: 'Omi',
      packageName: 'com.friend.ios.dev',
      version: '9.0.0',
      buildNumber: '9999',
      buildSignature: '',
    );
    tempDir = await Directory.systemTemp.createTemp('omi_dfu_admission_test_');
    fakeZipFile = File('${tempDir.path}/firmware.zip');
    await fakeZipFile.writeAsBytes(Uint8List.fromList([0x50, 0x4b, 0x03, 0x04]));
  });

  tearDownAll(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    if (await tempDir.exists()) await tempDir.delete(recursive: true);
  });

  tearDown(() {
    debugMcuUpdateManagerFactory = null;
    debugProcessMcuZipFile = null;
    debugMcuSmpRetryDelays = null;
    debugMcuSmpReadinessTimeout = null;
    debugLatestFirmwareLookup = null;
  });

  BtDevice cv1Device({String version = '3.0.21'}) => BtDevice(
        id: 'fixture-pendant',
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -50,
        modelNumber: 'Omi CV 1',
        firmwareRevision: version,
      );

  group('needsPostUpgradePairingGuidance', () {
    test('returns true only when CV1 crosses from < 3.0.25 into >= 3.0.25', () {
      final cv1 = cv1Device(version: '3.0.21');
      final nonCv1 = BtDevice(
        id: 'dk2',
        name: 'Omi DevKit 2',
        type: DeviceType.omi,
        rssi: -50,
        modelNumber: 'Omi DevKit 2',
        firmwareRevision: '2.0.10',
      );

      expect(
        needsPostUpgradePairingGuidance(device: cv1, fromVersion: '3.0.21', targetVersion: '3.0.25'),
        isTrue,
      );
      expect(
        needsPostUpgradePairingGuidance(device: cv1, fromVersion: '3.0.21', targetVersion: 'v3.0.26'),
        isTrue,
      );
      expect(
        needsPostUpgradePairingGuidance(device: cv1, fromVersion: '3.0.25', targetVersion: '3.0.26'),
        isFalse,
      );
      expect(
        needsPostUpgradePairingGuidance(device: cv1, fromVersion: '3.0.25', targetVersion: '3.0.21'),
        isFalse,
      );
      expect(
        needsPostUpgradePairingGuidance(device: nonCv1, fromVersion: '2.0.10', targetVersion: '3.0.25'),
        isFalse,
      );
    });
  });

  group('MCU DFU SMP admission and retry', () {
    testWidgets('retries transient SMP readiness failures before upload and pins confirmOnly mode', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async {
            if (index < 2) {
              throw Exception('Insufficient encryption during SMP CCC subscription');
            }
            return _imageList;
          },
          onUpdate: (manager, images, config) async {
            scheduleMicrotask(() {
              manager.emitState(mcumgr.FirmwareUpgradeState.validate);
              manager.emitState(mcumgr.FirmwareUpgradeState.upload);
              manager.emitState(mcumgr.FirmwareUpgradeState.confirm);
              manager.emitState(mcumgr.FirmwareUpgradeState.reset);
              manager.emitState(mcumgr.FirmwareUpgradeState.success);
            });
          },
        );
      });

      debugMcuUpdateManagerFactory = factory;
      debugProcessMcuZipFile = (_) async => [
            mcumgr.Image(image: 0, data: Uint8List.fromList([1, 2, 3]))
          ];
      debugMcuSmpRetryDelays = const [Duration.zero, Duration.zero, Duration.zero];

      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final key = GlobalKey<_MixinHarnessState>();
      await tester.pumpWidget(
        ChangeNotifierProvider<DeviceProvider>.value(
          value: provider,
          child: MaterialApp(home: _MixinHarness(key: key, offeredVersion: '3.0.25')),
        ),
      );

      final state = key.currentState!;
      final device = cv1Device(version: '3.0.21');
      await tester.runAsync(() async {
        await _settled(state.startMCUDfu(device, zipFilePath: fakeZipFile.path));
      });
      await tester.pump();

      expect(factory.created.length, 3);
      expect(factory.created[0].readImageListCalls, 1);
      expect(factory.created[0].updateCalls, 0);
      expect(factory.created[0].killCalls, greaterThanOrEqualTo(1));
      expect(factory.created[1].readImageListCalls, 1);
      expect(factory.created[1].updateCalls, 0);
      expect(factory.created[1].killCalls, greaterThanOrEqualTo(1));
      expect(factory.created[2].readImageListCalls, 1);
      expect(factory.created[2].updateCalls, 1);
      expect(factory.created[2].lastConfiguration?.firmwareUpgradeMode, FirmwareUpgradeMode.confirmOnly);
      // Settings hold the bond, identity and app settings: an update never erases them.
      expect(factory.created[2].lastConfiguration?.eraseAppSettings, isFalse);
      // Each attempt has its own native manager, so its events stay its own.
      expect(factory.keys.toSet().length, 3);
      expect(factory.keys.every((k) => k.startsWith('${device.id}#')), isTrue);
      expect(state.isVerifying, isTrue);
      expect(state.awaitingPostUpgradePairing, isTrue);
      expect(state.updateFailure, isNull);

      provider.emitFirmwareRevision(device.id, '3.0.25');
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
      await tester.pump();
      expect(state.isInstalled, isTrue);
      expect(state.isVerifying, isFalse);
      expect(state.awaitingPostUpgradePairing, isFalse);
    });

    testWidgets('retries pre-upload SMP stream errors on a fresh manager', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => _imageList,
          onUpdate: (manager, images, config) async {
            scheduleMicrotask(() {
              if (index == 0) {
                manager.emitState(mcumgr.FirmwareUpgradeState.validate);
                manager.emitError(const mcumgr.McuUpdateFailure(
                    'SMP notification setup failed', mcumgr.FirmwareUpgradeState.validate));
              } else {
                manager.emitState(mcumgr.FirmwareUpgradeState.upload);
                manager.emitState(mcumgr.FirmwareUpgradeState.success);
              }
            });
          },
        );
      });

      debugMcuUpdateManagerFactory = factory;
      debugProcessMcuZipFile = (_) async => [
            mcumgr.Image(image: 0, data: Uint8List.fromList([1, 2, 3]))
          ];
      debugMcuSmpRetryDelays = const [Duration.zero, Duration.zero];

      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final key = GlobalKey<_MixinHarnessState>();
      await tester.pumpWidget(
        ChangeNotifierProvider<DeviceProvider>.value(
          value: provider,
          child: MaterialApp(home: _MixinHarness(key: key, offeredVersion: '3.0.26')),
        ),
      );

      final state = key.currentState!;
      final device = cv1Device(version: '3.0.25');
      await tester.runAsync(() async {
        await _settled(state.startMCUDfu(device, zipFilePath: fakeZipFile.path));
      });
      await tester.pump();

      expect(factory.created.length, 2);
      expect(factory.created[0].killCalls, greaterThanOrEqualTo(1));
      expect(factory.created[1].readImageListCalls, 1);
      expect(factory.created[1].updateCalls, 1);
      expect(state.isVerifying, isTrue);
      expect(state.awaitingPostUpgradePairing, isFalse);
      expect(state.updateFailure, isNull);

      provider.emitFirmwareRevision(device.id, '3.0.26');
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
      await tester.pump();
      expect(state.isInstalled, isTrue);
    });

    testWidgets('does not retry after upload has started', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => _imageList,
          onUpdate: (manager, images, config) async {
            scheduleMicrotask(() {
              manager.emitState(mcumgr.FirmwareUpgradeState.upload);
              manager.emitProgress(512, 4096);
              manager.emitError(
                  const mcumgr.McuUpdateFailure('link dropped mid-upload', mcumgr.FirmwareUpgradeState.upload));
            });
          },
        );
      });

      debugMcuUpdateManagerFactory = factory;
      debugProcessMcuZipFile = (_) async => [
            mcumgr.Image(image: 0, data: Uint8List.fromList([1, 2, 3]))
          ];
      debugMcuSmpRetryDelays = const [Duration.zero, Duration.zero];

      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final key = GlobalKey<_MixinHarnessState>();
      await tester.pumpWidget(
        ChangeNotifierProvider<DeviceProvider>.value(
          value: provider,
          child: MaterialApp(home: _MixinHarness(key: key, offeredVersion: '3.0.25')),
        ),
      );

      final state = key.currentState!;
      await tester.runAsync(() async {
        await _settled(state.startMCUDfu(cv1Device(version: '3.0.21'), zipFilePath: fakeZipFile.path));
      });
      await tester.pump();

      expect(factory.created.length, 1);
      expect(state.updateFailure, FirmwareUpdateFailure.install);
      expect(state.isInstalling, isFalse);
      expect(state.isVerifying, isFalse);
    });

    testWidgets('fails cleanly after exhausting SMP readiness retries', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => throw Exception('SMP unauthorized'),
          onUpdate: (manager, images, config) async {},
        );
      });

      debugMcuUpdateManagerFactory = factory;
      debugProcessMcuZipFile = (_) async => [
            mcumgr.Image(image: 0, data: Uint8List.fromList([1, 2, 3]))
          ];
      debugMcuSmpRetryDelays = const [Duration.zero, Duration.zero];

      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final key = GlobalKey<_MixinHarnessState>();
      await tester.pumpWidget(
        ChangeNotifierProvider<DeviceProvider>.value(
          value: provider,
          child: MaterialApp(home: _MixinHarness(key: key, offeredVersion: '3.0.25')),
        ),
      );

      final state = key.currentState!;
      await tester.runAsync(() async {
        await _settled(state.startMCUDfu(cv1Device(version: '3.0.21'), zipFilePath: fakeZipFile.path));
      });
      await tester.pump();

      expect(factory.created.length, 3);
      for (final manager in factory.created) {
        expect(manager.updateCalls, 0);
        expect(manager.killCalls, greaterThanOrEqualTo(1));
      }
      expect(state.updateFailure, FirmwareUpdateFailure.install);
      expect(state.isInstalling, isFalse);
    });

    Future<_MixinHarnessState> pumpHarness(WidgetTester tester, _TestDeviceProvider provider) async {
      final key = GlobalKey<_MixinHarnessState>();
      await tester.pumpWidget(
        ChangeNotifierProvider<DeviceProvider>.value(
          value: provider,
          child: MaterialApp(home: _MixinHarness(key: key, offeredVersion: '3.0.25')),
        ),
      );
      return key.currentState!;
    }

    void useImages() {
      debugProcessMcuZipFile = (_) async => [
            mcumgr.Image(image: 0, data: Uint8List.fromList([1, 2, 3]))
          ];
      debugMcuSmpRetryDelays = const [Duration.zero, Duration.zero];
    }

    testWidgets('a missing or empty image list is not readiness', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => index == 0
              ? null
              : index == 1
                  ? const <mcumgr.ImageSlot>[]
                  : _imageList,
          onUpdate: (manager, images, config) async {
            scheduleMicrotask(() => manager.emitState(mcumgr.FirmwareUpgradeState.success));
          },
        );
      });
      debugMcuUpdateManagerFactory = factory;
      useImages();
      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final state = await pumpHarness(tester, provider);
      await tester.runAsync(() => _settled(state.startMCUDfu(cv1Device(), zipFilePath: fakeZipFile.path)));
      await tester.pump();

      expect(factory.created.length, 3);
      expect(factory.created[0].updateCalls + factory.created[1].updateCalls, 0);
      expect(factory.created[2].updateCalls, 1);
      expect(state.updateFailure, isNull);
    });

    testWidgets('a failure the native side places in upload is not retried, whatever Dart saw', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => _imageList,
          onUpdate: (manager, images, config) async {
            // No state event reached Dart before the failure.
            scheduleMicrotask(() =>
                manager.emitError(const mcumgr.McuUpdateFailure('link dropped', mcumgr.FirmwareUpgradeState.upload)));
          },
        );
      });
      debugMcuUpdateManagerFactory = factory;
      useImages();
      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final state = await pumpHarness(tester, provider);
      await tester.runAsync(() => _settled(state.startMCUDfu(cv1Device(), zipFilePath: fakeZipFile.path)));
      await tester.pump();

      expect(factory.created.length, 1);
      expect(state.updateFailure, FirmwareUpdateFailure.install);
    });

    testWidgets('a failure without a native state is not retried', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => _imageList,
          onUpdate: (manager, images, config) async {
            scheduleMicrotask(() {
              manager.emitState(mcumgr.FirmwareUpgradeState.validate);
              manager.emitError('SMP setup failed');
            });
          },
        );
      });
      debugMcuUpdateManagerFactory = factory;
      useImages();
      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final state = await pumpHarness(tester, provider);
      await tester.runAsync(() => _settled(state.startMCUDfu(cv1Device(), zipFilePath: fakeZipFile.path)));
      await tester.pump();

      expect(factory.created.length, 1);
      expect(state.updateFailure, FirmwareUpdateFailure.install);
    });

    testWidgets('the update starts once the app has released the link, not after a timer', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => _imageList,
          onUpdate: (manager, images, config) async {
            scheduleMicrotask(() => manager.emitState(mcumgr.FirmwareUpgradeState.success));
          },
        );
      });
      debugMcuUpdateManagerFactory = factory;
      useImages();
      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final state = await pumpHarness(tester, provider);
      await tester.runAsync(() async {
        final released = Completer<void>();
        provider.handoff = released.future;
        final update = state.startMCUDfu(cv1Device(), zipFilePath: fakeZipFile.path);
        await Future<void>.delayed(const Duration(milliseconds: 50));
        expect(factory.created, isEmpty); // the app still holds the link
        released.complete();
        final started = DateTime.now();
        while (factory.created.isEmpty && DateTime.now().difference(started) < const Duration(milliseconds: 500)) {
          await Future<void>.delayed(const Duration(milliseconds: 10));
        }
        expect(factory.created.length, 1); // right after the release
        await update;
      });
    });
  });

  group('FirmwareUpdate post-upgrade tap guidance', () {
    testWidgets('shows tap-to-pair guidance before waiting for reconnect on 3.0.21 -> 3.0.25', (tester) async {
      await loadSurfaceRenderFonts();
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      var guidanceVisibleWhenResetCalled = false;
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => _imageList,
          onUpdate: (manager, images, config) async {
            scheduleMicrotask(() {
              manager.emitState(mcumgr.FirmwareUpgradeState.upload);
              manager.emitState(mcumgr.FirmwareUpgradeState.success);
            });
          },
        );
      });

      debugMcuUpdateManagerFactory = factory;
      debugProcessMcuZipFile = (_) async => [
            mcumgr.Image(image: 0, data: Uint8List.fromList([1, 2, 3]))
          ];
      debugMcuSmpRetryDelays = const [Duration.zero];
      debugLatestFirmwareLookup = ({
        required String deviceModelNumber,
        required String firmwareRevision,
        required String hardwareRevision,
        required String manufacturerName,
        String? serialNumber,
      }) async =>
          http.Response(
            jsonEncode({
              'version': '3.0.25',
              'min_version': '2.0.0',
              'draft': false,
              'zip_url': 'http://firmware.test/omi.zip',
              'is_legacy_secure_dfu': false,
              'ota_update_steps': const <String>[],
            }),
            200,
          );

      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final previousPalette = OmiColors.active;
      OmiColors.active = OmiColors.forBrightness(Brightness.dark);
      addTearDown(() => OmiColors.active = previousPalette);

      final device = cv1Device(version: '3.0.21');
      await tester.pumpWidget(
        ChangeNotifierProvider<DeviceProvider>.value(
          value: provider,
          child: MaterialApp(
            locale: const Locale('en'),
            theme: buildOmiTheme(brightness: Brightness.dark),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: FirmwareUpdate(device: device),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('firmware_update_start')), findsOneWidget);

      final firmwareState = tester.state<FirmwareMixin<FirmwareUpdate>>(find.byType(FirmwareUpdate));
      provider.onReset = () {
        guidanceVisibleWhenResetCalled = firmwareState.isVerifying && firmwareState.awaitingPostUpgradePairing;
      };

      await tester.runAsync(() async {
        await _settled(firmwareState.startMCUDfu(device, zipFilePath: fakeZipFile.path));
      });
      await tester.pump();

      expect(guidanceVisibleWhenResetCalled, isTrue);
      expect(find.byKey(const Key('firmware_post_upgrade_pairing_guidance')), findsOneWidget);
      expect(find.text(en.firmwarePostUpgradePairingGuidance), findsOneWidget);
      expect(find.text(en.firmwareVerifyingInstallation), findsOneWidget);
      await writeSurfaceRender(tester, 'firmware-pairing-guidance');

      provider.emitFirmwareRevision(device.id, '3.0.25');
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('firmware_post_upgrade_pairing_guidance')), findsNothing);
      expect(find.text(en.firmwareUpdated), findsOneWidget);
    });

    testWidgets('omits tap-to-pair guidance when already upgrading from bonded >= 3.0.25', (tester) async {
      final factory = _FakeUpdateManagerFactory((index, _) {
        return _FakeUpdateManager(
          onReadImageList: () async => _imageList,
          onUpdate: (manager, images, config) async {
            scheduleMicrotask(() {
              manager.emitState(mcumgr.FirmwareUpgradeState.upload);
              manager.emitState(mcumgr.FirmwareUpgradeState.success);
            });
          },
        );
      });

      debugMcuUpdateManagerFactory = factory;
      debugProcessMcuZipFile = (_) async => [
            mcumgr.Image(image: 0, data: Uint8List.fromList([1, 2, 3]))
          ];
      debugMcuSmpRetryDelays = const [Duration.zero];
      debugLatestFirmwareLookup = ({
        required String deviceModelNumber,
        required String firmwareRevision,
        required String hardwareRevision,
        required String manufacturerName,
        String? serialNumber,
      }) async =>
          http.Response(
            jsonEncode({
              'version': '3.0.26',
              'min_version': '2.0.0',
              'draft': false,
              'zip_url': 'http://firmware.test/omi.zip',
              'is_legacy_secure_dfu': false,
              'ota_update_steps': const <String>[],
            }),
            200,
          );

      final provider = _TestDeviceProvider();
      addTearDown(provider.dispose);
      final previousPalette = OmiColors.active;
      OmiColors.active = OmiColors.forBrightness(Brightness.dark);
      addTearDown(() => OmiColors.active = previousPalette);

      final device = cv1Device(version: '3.0.25');
      await tester.pumpWidget(
        ChangeNotifierProvider<DeviceProvider>.value(
          value: provider,
          child: MaterialApp(
            locale: const Locale('en'),
            theme: buildOmiTheme(brightness: Brightness.dark),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: FirmwareUpdate(device: device),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('firmware_update_start')), findsOneWidget);

      final firmwareState = tester.state<FirmwareMixin<FirmwareUpdate>>(find.byType(FirmwareUpdate));
      await tester.runAsync(() async {
        await _settled(firmwareState.startMCUDfu(device, zipFilePath: fakeZipFile.path));
      });
      await tester.pump();

      expect(find.text(en.firmwareVerifyingInstallation), findsOneWidget);
      expect(find.byKey(const Key('firmware_post_upgrade_pairing_guidance')), findsNothing);

      provider.emitFirmwareRevision(device.id, '3.0.26');
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
      await tester.pumpAndSettle();
      expect(find.text(en.firmwareUpdated), findsOneWidget);
    });
  });
}
