import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/foundation.dart' show compute, defaultTargetPlatform, TargetPlatform;
import 'package:flutter/services.dart' show PlatformException;
import 'package:flutter/widgets.dart';

import 'package:flutter_archive/flutter_archive.dart';
import 'package:http/http.dart' as http;
import 'package:mcumgr_flutter/mcumgr_flutter.dart' as mcumgr;
import 'package:mcumgr_flutter/models/firmware_upgrade_mode.dart';
import 'package:nordic_dfu/nordic_dfu.dart';
import 'package:path_provider/path_provider.dart';
import 'package:provider/provider.dart';
import 'package:uuid/uuid.dart';
import 'package:version/version.dart';

import 'package:omi/backend/http/api/device.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/analytics/firmware_update_telemetry.dart';
import 'package:omi/utils/firmware_archive.dart';
import 'package:omi/utils/firmware_update_build_policy.dart';
import 'package:omi/utils/firmware_install_verification.dart';
import 'package:omi/utils/firmware_update_hold.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/manifest/manifest.dart';

/// First CV1 firmware version requiring an encrypted, bonded BLE link.
final Version omiCv1SecureLinkMinVersion = Version(3, 0, 28);

const List<Duration> _defaultMcuSmpRetryDelays = [
  Duration(milliseconds: 500),
  Duration(seconds: 1),
  Duration(milliseconds: 1500),
];
const Duration _defaultMcuSmpReadinessTimeout = Duration(seconds: 15);

/// Attempt numbers for update manager keys ("<device>#<attempt>"): each native
/// attempt has its own manager and events, unique for the process.
int _mcuAttemptSerial = 0;

/// Why an Omi firmware update stopped, so the page can say what happened and what to do.
enum FirmwareUpdateFailure {
  /// The firmware file could not be downloaded (network).
  download,

  /// iOS confirmed the radio is off before starting the transfer.
  bluetoothOff,

  /// The device did not accept the update (connection lost, device rejected it).
  install,
  notInstalled,
  noReconnect,
}

/// Tests replace the latest-firmware request's response; production asks the server.
@visibleForTesting
Future<http.Response?> Function({
  required String deviceModelNumber,
  required String firmwareRevision,
  required String hardwareRevision,
  required String manufacturerName,
  String? serialNumber,
})? debugLatestFirmwareLookup;

@visibleForTesting
mcumgr.UpdateManagerFactory? debugMcuUpdateManagerFactory;

@visibleForTesting
Future<List<mcumgr.Image>> Function(Uint8List zipFileData)? debugProcessMcuZipFile;

@visibleForTesting
List<Duration>? debugMcuSmpRetryDelays;

@visibleForTesting
Duration? debugMcuSmpReadinessTimeout;

/// The `not_installed` failure copy. CV1 sees its support wording only on rollback and developer
/// flash; the update page holds the release instead ([FirmwareUpdateHold]).
bool isOmiCv1Device(BtDevice? device) =>
    device != null &&
    device.type == DeviceType.omi &&
    DeviceUtils.isOmiCv1(modelNumber: device.modelNumber, deviceName: device.name);

Version? _tryParseFirmwareVersion(String? raw) {
  if (raw == null) return null;
  var normalized = raw.trim();
  if (normalized.isEmpty) return null;
  if (normalized.startsWith('v') || normalized.startsWith('V')) {
    normalized = normalized.substring(1).trim();
  }
  try {
    return Version.parse(normalized);
  } catch (_) {
    return null;
  }
}

/// Whether post-upgrade verification crosses into encrypted-link CV1 firmware
/// for the first time: the phone then asks to pair once.
bool needsPostUpgradePairingGuidance({
  required BtDevice? device,
  required String? fromVersion,
  required String? targetVersion,
}) {
  if (!isOmiCv1Device(device)) return false;
  final from = _tryParseFirmwareVersion(fromVersion);
  final target = _tryParseFirmwareVersion(targetVersion);
  if (from == null || target == null) return false;
  return from < omiCv1SecureLinkMinVersion && target >= omiCv1SecureLinkMinVersion;
}

String firmwareNotInstalledMessage(AppLocalizations l10n, BtDevice? device, String observedVersion) {
  final cv1 = isOmiCv1Device(device);
  return cv1
      ? l10n.firmwareUpdateNotInstalledCv1Message(observedVersion)
      : l10n.firmwareUpdateNotInstalledMessage(observedVersion);
}

mixin FirmwareMixin<T extends StatefulWidget> on State<T> {
  FirmwareUpdateBuildPolicy get firmwareUpdatePolicy => FirmwareUpdateBuildPolicy.current;

  Map latestFirmwareDetails = {};
  bool isDownloading = false;
  bool isDownloaded = false;
  int downloadProgress = 0;
  bool isInstalling = false;
  bool isInstalled = false;
  bool isVerifying = false;
  bool awaitingPostUpgradePairing = false;
  String? observedFirmwareVersion;
  int installProgress = 0;
  bool isLegacySecureDFU = true;
  List<String> otaUpdateSteps = [];

  /// Set when the last attempt failed; cleared when a new attempt starts. The page shows a failed
  /// state with the cause, Try Again and Contact Support instead of silently resetting.
  FirmwareUpdateFailure? updateFailure;

  /// The offered release uploaded but this pendant kept its firmware, so it is held for this device
  /// and the page presents the current firmware as the newest it supports.
  bool isHeldRelease = false;

  /// Whether an upload that does not install holds the release for this device. Forward updates
  /// only: a rollback that does not install must not hold the forward release.
  bool get holdsReleaseNotInstalled => false;

  void _fail(FirmwareUpdateFailure failure) {
    if (!mounted) return;
    setState(() {
      isDownloading = false;
      isInstalling = false;
      isVerifying = false;
      awaitingPostUpgradePairing = false;
      updateFailure = failure;
    });
    Provider.of<DeviceProvider>(context, listen: false).resetFirmwareUpdateState();
  }

  /// Clears a previous failure before retrying.
  void clearFirmwareFailure() {
    if (updateFailure == null) return;
    setState(() => updateFailure = null);
  }

  late final mcumgr.UpdateManagerFactory? managerFactory = firmwareUpdatePolicy.allowsOmiFirmwareUpdate
      ? (debugMcuUpdateManagerFactory ?? mcumgr.FirmwareUpdateManagerFactory())
      : null;
  mcumgr.FirmwareUpdateManager? _mcuUpdateManager;
  final _mcuSubscriptions = <StreamSubscription<dynamic>>[];
  Future<void>? _mcuCleanup;
  FirmwareUpdateTelemetry? _firmwareTelemetry;

  @visibleForTesting
  Future<void> waitBeforeMcuRetry() => Future<void>.delayed(const Duration(milliseconds: 300));

  @visibleForTesting
  FirmwareUpdateTelemetry createFirmwareTelemetry(BtDevice device, String protocol) =>
      FirmwareUpdateTelemetry.start(device: device, protocol: protocol);

  void _startFirmwareTelemetry(BtDevice device, String protocol) {
    final current = Provider.of<DeviceProvider>(context, listen: false).pairedDevice;
    _firmwareTelemetry = createFirmwareTelemetry(current?.id == device.id ? current! : device, protocol);
  }

  /// Process ZIP file and return firmware image list
  Future<List<mcumgr.Image>> processZipFile(Uint8List zipFileData) async {
    // Create temporary directory
    final prefix = 'firmware_${const Uuid().v4()}';
    final systemTempDir = await getTemporaryDirectory();
    final tempDir = Directory('${systemTempDir.path}/$prefix');
    await tempDir.create();

    try {
      // Write ZIP data to temporary file
      final firmwareFile = File('${tempDir.path}/firmware.zip');
      await firmwareFile.writeAsBytes(zipFileData);

      // Create destination directory for extraction
      final destinationDir = Directory('${tempDir.path}/firmware');
      await destinationDir.create();

      // Extract ZIP file
      await ZipFile.extractToDirectory(zipFile: firmwareFile, destinationDir: destinationDir);

      // Read and parse manifest.json
      final manifestFile = File('${destinationDir.path}/manifest.json');
      final manifestString = await manifestFile.readAsString();
      final manifestJson = json.decode(manifestString);
      final manifest = Manifest.fromJson(manifestJson);

      // Process firmware files
      final List<mcumgr.Image> firmwareImages = [];
      for (final file in manifest.files) {
        final firmwareFile = File('${destinationDir.path}/${file.file}');
        final firmwareFileData = await firmwareFile.readAsBytes();
        final image = mcumgr.Image(image: file.image, data: firmwareFileData);
        firmwareImages.add(image);
      }

      return firmwareImages;
    } catch (e) {
      throw Exception('Failed to process ZIP file: $e');
    } finally {
      // Cleanup: Delete temporary directory
      await tempDir.delete(recursive: true);
    }
  }

  Future<void> startDfu(BtDevice btDevice, {bool fileInAssets = false, String? zipFilePath}) async {
    if (!firmwareUpdatePolicy.allowsOmiFirmwareUpdate) {
      Logger.debug('Omi firmware updates are unavailable in the Ray-Ban DAT build');
      return;
    }
    if (isLegacySecureDFU) {
      return startLegacyDfu(btDevice, fileInAssets: fileInAssets, zipFilePath: zipFilePath);
    }
    return startMCUDfu(btDevice, fileInAssets: fileInAssets, zipFilePath: zipFilePath);
  }

  @visibleForTesting
  Duration get mcuCleanupTimeout => const Duration(seconds: 5);

  Future<void> _awaitMcuCleanup(String message) => killMcuUpdateManager().timeout(mcuCleanupTimeout, onTimeout: () {
        Logger.debug(message);
      });

  Future<void> killMcuUpdateManager() {
    final manager = _mcuUpdateManager;
    if (manager == null) return _mcuCleanup ?? Future<void>.value();
    _mcuUpdateManager = null;
    final subscriptions = List.of(_mcuSubscriptions);
    _mcuSubscriptions.clear();
    late final Future<void> cleanup;
    cleanup = _releaseMcuManager(manager, subscriptions).whenComplete(() {
      if (identical(_mcuCleanup, cleanup)) _mcuCleanup = null;
    });
    return _mcuCleanup = cleanup;
  }

  Future<void> _releaseMcuManager(
    mcumgr.FirmwareUpdateManager manager,
    List<StreamSubscription<dynamic>> subscriptions,
  ) async {
    try {
      try {
        await Future.wait(subscriptions.map((subscription) => subscription.cancel()));
      } finally {
        await manager.kill();
      }
    } catch (e) {
      Logger.debug('Error releasing update manager: $e');
    }
  }

  Future<bool> _prepareDfu(FirmwareUpdateTelemetry attempt, String targetId) async {
    final provider = Provider.of<DeviceProvider>(context, listen: false);
    try {
      // Wait for the disconnect call and keep the settling delay for asynchronous radio teardown.
      await Future.wait([
        provider.prepareDFU(targetId).timeout(mcuCleanupTimeout),
        Future<void>.delayed(const Duration(seconds: 2)),
      ]);
      return mounted && identical(attempt, _firmwareTelemetry);
    } catch (error) {
      Logger.debug('DFU disconnect failed: $error');
      attempt.failed(failureClass: 'disconnected');
      final off = mounted && defaultTargetPlatform == TargetPlatform.iOS && await _isBluetoothOff();
      if (identical(attempt, _firmwareTelemetry)) {
        _fail(off ? FirmwareUpdateFailure.bluetoothOff : FirmwareUpdateFailure.install);
      }
      return false;
    }
  }

  // The iOS plugin can return an unusable manager after reporting a powered-off radio.
  // An accessory grant can still work without app-wide authorization.
  Future<bool> _isBluetoothOff() async {
    try {
      return await BleHostApi().getBluetoothState().timeout(const Duration(seconds: 1)) == 'off';
    } catch (error) {
      recordFallback(ApiFallbackEvent(
        reason: error is TimeoutException ? ApiFallbackReason.timeout : ApiFallbackReason.error,
        outcome: ApiFallbackOutcome.degraded,
      ));
      return false;
    }
  }

  Future<void> _failMcu(FirmwareUpdateTelemetry attempt, String classification) async {
    attempt.failed(failureClass: classification);
    await _awaitMcuCleanup('DFU manager cleanup timed out after failure');
    if (identical(attempt, _firmwareTelemetry)) _fail(FirmwareUpdateFailure.install);
  }

  Future<void> startMCUDfu(BtDevice btDevice, {bool fileInAssets = false, String? zipFilePath}) async {
    if (!firmwareUpdatePolicy.allowsOmiFirmwareUpdate) {
      Logger.debug('MCU firmware updates are unavailable in the Ray-Ban DAT build');
      return;
    }
    if (!mounted || isInstalling) return;
    final target = btDevice.copyWith();
    _startFirmwareTelemetry(target, 'mcumgr');
    final telemetry = _firmwareTelemetry!;
    setState(() {
      isInstalling = true;
      isInstalled = false;
      isVerifying = false;
      awaitingPostUpgradePairing = false;
      observedFirmwareVersion = null;
      updateFailure = null;
    });
    if (!await _prepareDfu(telemetry, target.id)) return;

    String firmwareFile = zipFilePath ?? '${(await getApplicationDocumentsDirectory()).path}/firmware.zip';
    final file = File(firmwareFile);
    if (!await file.exists()) {
      _firmwareTelemetry?.failed(failureClass: 'firmware_file_missing');
      Logger.debug('Firmware file not found: $firmwareFile');
      _fail(FirmwareUpdateFailure.download);
      return;
    }
    final Uint8List bytes;
    try {
      bytes = await file.readAsBytes();
    } catch (e) {
      _firmwareTelemetry?.failed(failureClass: 'firmware_file_missing');
      _fail(FirmwareUpdateFailure.download);
      return;
    }

    // CV1: confirm before reset, so the updater need not reconnect after the pendant
    // reboots, and keep its settings: they hold the pairing, the identity and the
    // user's choices. Its loader overwrites the old image either way.
    final cv1 = isOmiCv1Device(target);
    final configuration = mcumgr.FirmwareUpgradeConfiguration(
      estimatedSwapTime: Duration.zero,
      eraseAppSettings: !cv1,
      pipelineDepth: 1,
      firmwareUpgradeMode: cv1 ? FirmwareUpgradeMode.confirmOnly : FirmwareUpgradeMode.testAndConfirm,
    );

    final List<mcumgr.Image> images;
    try {
      // Read the archive once, however many attempts follow. A corrupt download (e.g. a
      // captive-portal page saved as the zip) throws here; it must end in the failed state, not an
      // installing spinner with back blocked.
      final zipProcessor = debugProcessMcuZipFile;
      images = zipProcessor != null ? await zipProcessor(bytes) : await processZipFile(bytes);
    } catch (e) {
      telemetry.failed(failureClass: 'native_dfu_error');
      Logger.debug('update preparation failed: $e');
      _fail(FirmwareUpdateFailure.install);
      return;
    }

    await _runMcuDfuAttempts(target, images, configuration, telemetry, firstAttempt: 0);
  }

  /// Runs update attempts from [firstAttempt]. Returns once an attempt is transferring (its stream
  /// callbacks then own the outcome, including a retry of a failure before any image data was sent)
  /// or the update has failed.
  Future<void> _runMcuDfuAttempts(
    BtDevice target,
    List<mcumgr.Image> images,
    mcumgr.FirmwareUpgradeConfiguration configuration,
    FirmwareUpdateTelemetry telemetry, {
    required int firstAttempt,
    bool missingHandleRetried = false,
  }) async {
    final retryDelays = debugMcuSmpRetryDelays ?? _defaultMcuSmpRetryDelays;
    final readinessTimeout = debugMcuSmpReadinessTimeout ?? _defaultMcuSmpReadinessTimeout;
    final maxAttempts = retryDelays.length + 1;

    Future<void> failPreparation(Object error) {
      Logger.debug('update preparation failed: $error');
      return _failMcu(telemetry, 'native_dfu_error');
    }

    for (var attempt = firstAttempt; attempt < maxAttempts; attempt++) {
      await _awaitMcuCleanup('DFU manager cleanup timed out before starting update');
      if (!mounted) return;
      if (defaultTargetPlatform == TargetPlatform.iOS) {
        final off = await _isBluetoothOff();
        if (!mounted || !identical(telemetry, _firmwareTelemetry)) return;
        if (off) {
          telemetry.failed(failureClass: 'disconnected');
          _fail(FirmwareUpdateFailure.bluetoothOff);
          return;
        }
      }
      final mcumgr.FirmwareUpdateManager manager;
      try {
        // Each attempt gets its own native manager, so nothing an earlier
        // attempt reports reaches this one.
        manager = await managerFactory!.getUpdateManager('${target.id}#${++_mcuAttemptSerial}');
      } catch (e) {
        await failPreparation(e);
        return;
      }
      if (!mounted) {
        await _releaseMcuManager(manager, []);
        return;
      }
      _mcuUpdateManager = manager;
      try {
        // The pendant answers SMP on this link only once it is encrypted and
        // admitted: a real image list is the proof, not just a reply.
        final slots = await manager.readImageList().timeout(readinessTimeout);
        if (slots == null || slots.isEmpty) throw StateError('no image list from the pendant');
      } catch (e) {
        Logger.debug('SMP readiness check attempt ${attempt + 1}/$maxAttempts failed: $e');
        if (attempt + 1 < maxAttempts && mounted) {
          await _awaitMcuCleanup('DFU manager cleanup timed out before retrying update');
          final delay = retryDelays[attempt];
          if (delay > Duration.zero) await Future.delayed(delay);
          continue;
        }
        await failPreparation(e);
        return;
      }
      if (!mounted) {
        await killMcuUpdateManager();
        return;
      }

      // The stream reports every stage (validate, upload, test, reset, confirm) and ends in success;
      // a failure arrives as a stream error, and a cancel closes the stream without success.
      var transportFinished = false;
      var transportAdvanced = false;
      var bytesSent = false;
      var lastState = mcumgr.FirmwareUpgradeState.none;
      String failureClass(mcumgr.FirmwareUpgradeState state) => switch (state) {
            mcumgr.FirmwareUpgradeState.upload => 'upload_error',
            mcumgr.FirmwareUpgradeState.test ||
            mcumgr.FirmwareUpgradeState.reset ||
            mcumgr.FirmwareUpgradeState.confirm =>
              'mark_error',
            _ => 'native_dfu_error',
          };

      bool isActive() => mounted && identical(_mcuUpdateManager, manager) && !transportFinished;

      Future<void> failTransport(String classification, [Object? error]) async {
        if (!isActive()) return;
        transportFinished = true;
        if (error != null) Logger.debug('update error (attempt ${attempt + 1}/$maxAttempts): $error');
        await _failMcu(telemetry, classification);
      }

      _mcuSubscriptions.add(manager.setup().listen(
        (state) {
          if (!isActive()) return;
          lastState = state;
          transportAdvanced |= state != mcumgr.FirmwareUpgradeState.none;
          Logger.debug('update state: $state');
          if (state == mcumgr.FirmwareUpgradeState.test || state == mcumgr.FirmwareUpgradeState.reset) {
            telemetry.uploadFinished();
          }
          // Entering confirm means the test mark and reset stages have completed.
          if (state == mcumgr.FirmwareUpgradeState.confirm) telemetry.installRequested();
          if (state != mcumgr.FirmwareUpgradeState.success) return;
          transportFinished = true;
          telemetry.uploadFinished();
          telemetry.installRequested();
          unawaited(_verifyInstallation(target));
        },
        onError: (Object error) {
          if (!isActive()) return;
          // Only the native side knows where it failed: retry, on a fresh manager, only when it
          // says no image data was sent yet.
          final failedIn = error is mcumgr.McuUpdateFailure ? error.state : null;
          final beforeUpload = error is mcumgr.McuUpdateFailure && error.beforeUpload && !bytesSent;
          if (!beforeUpload || attempt + 1 >= maxAttempts) {
            failTransport(failureClass(failedIn ?? lastState), error);
            return;
          }
          transportFinished = true;
          Logger.debug('update error before upload (attempt ${attempt + 1}/$maxAttempts): $error');
          unawaited(() async {
            await _awaitMcuCleanup('DFU manager cleanup timed out before retrying update');
            final delay = retryDelays[attempt];
            if (delay > Duration.zero) await Future.delayed(delay);
            if (!mounted || !isInstalling) return;
            await _runMcuDfuAttempts(
              target,
              images,
              configuration,
              telemetry,
              firstAttempt: attempt + 1,
              missingHandleRetried: missingHandleRetried,
            );
          }());
        },
        onDone: () => failTransport('native_dfu_error'),
      ));

      _mcuSubscriptions.add(manager.progressStream.listen((progress) {
        if (!isActive()) return;
        transportAdvanced = true;
        if (progress.bytesSent > 0) bytesSent = true;
        Logger.debug('progress: $progress');
        setState(() {
          installProgress = (progress.bytesSent / progress.imageSize * 100).round();
        });
      }));

      _mcuSubscriptions.add(manager.logger.logMessageStream.where((log) => log.level.rawValue > 1).listen(
            (log) => Logger.debug('dfu log: ${log.message}'),
            onError: (Object error) => Logger.debug('dfu log stream error: $error'),
          ));

      try {
        await manager.update(images, configuration: configuration);
        return;
      } catch (error) {
        if (!isActive()) return;
        // The plugin can return a Dart handle after native initialization failed.
        final canRetry = !missingHandleRetried &&
            attempt + 1 < maxAttempts &&
            error is PlatformException &&
            error.code == 'UpdateManagerDoesNotExist' &&
            !transportAdvanced;
        if (!canRetry) {
          await failTransport(failureClass(lastState), error);
          return;
        }
        missingHandleRetried = true;
        await _awaitMcuCleanup('DFU manager cleanup timed out before retrying update');
        if (!mounted) return;
        await waitBeforeMcuRetry();
      }
    }
  }

  Future<void> startLegacyDfu(BtDevice btDevice, {bool fileInAssets = false, String? zipFilePath}) async {
    if (!firmwareUpdatePolicy.allowsOmiFirmwareUpdate) {
      Logger.debug('Legacy firmware updates are unavailable in the Ray-Ban DAT build');
      return;
    }
    final target = btDevice.copyWith();
    _startFirmwareTelemetry(target, 'nordic_dfu');
    setState(() {
      isInstalling = true;
      isInstalled = false;
      isVerifying = false;
      awaitingPostUpgradePairing = false;
      observedFirmwareVersion = null;
      updateFailure = null;
    });
    if (!await _prepareDfu(_firmwareTelemetry!, target.id)) return;
    String firmwareFile = zipFilePath ?? '${(await getApplicationDocumentsDirectory()).path}/firmware.zip';
    if (!fileInAssets && !await File(firmwareFile).exists()) {
      _firmwareTelemetry?.failed(failureClass: 'firmware_file_missing');
      _fail(FirmwareUpdateFailure.download);
      return;
    }
    NordicDfu dfu = NordicDfu();
    var dfuFinished = false;
    try {
      await dfu.startDfu(
        target.id,
        firmwareFile,
        fileInAsset: fileInAssets,
        numberOfPackets: 8,
        enableUnsafeExperimentalButtonlessServiceInSecureDfu: true,
        iosSpecialParameter: const IosSpecialParameter(
          packetReceiptNotificationParameter: 8,
          forceScanningForNewAddressInLegacyDfu: true,
          connectionTimeout: 60,
        ),
        androidSpecialParameter:
            const AndroidSpecialParameter(packetReceiptNotificationsEnabled: true, rebootTime: 1000),
        onProgressChanged: (deviceAddress, percent, speed, avgSpeed, currentPart, partsTotal) {
          if (percent >= 100 && currentPart == partsTotal) _firmwareTelemetry?.uploadFinished();
          Logger.debug('deviceAddress: $deviceAddress, percent: $percent');
          if (!mounted) return;
          setState(() {
            installProgress = percent.toInt();
          });
        },
        onError: (deviceAddress, error, errorType, message) {
          if (dfuFinished) return;
          dfuFinished = true;
          _firmwareTelemetry?.failed(failureClass: 'native_dfu_error');
          Logger.debug('deviceAddress: $deviceAddress, error: $error, errorType: $errorType, message: $message');
          _fail(FirmwareUpdateFailure.install);
        },
        onDeviceConnecting: (deviceAddress) => Logger.debug('deviceAddress: $deviceAddress, onDeviceConnecting'),
        onDeviceConnected: (deviceAddress) => Logger.debug('deviceAddress: $deviceAddress, onDeviceConnected'),
        onDfuProcessStarting: (deviceAddress) => Logger.debug('deviceAddress: $deviceAddress, onDfuProcessStarting'),
        onDfuProcessStarted: (deviceAddress) => Logger.debug('deviceAddress: $deviceAddress, onDfuProcessStarted'),
        onEnablingDfuMode: (deviceAddress) => Logger.debug('deviceAddress: $deviceAddress, onEnablingDfuMode'),
        onFirmwareValidating: (deviceAddress) => Logger.debug('address: $deviceAddress, onFirmwareValidating'),
        onDfuCompleted: (deviceAddress) {
          if (dfuFinished) return;
          dfuFinished = true;
          _firmwareTelemetry?.uploadFinished();
          // Nordic exposes the activate/reset completion as one callback.
          _firmwareTelemetry?.installRequested();
          unawaited(_verifyInstallation(target));
        },
      );
    } catch (e) {
      if (dfuFinished) return;
      _firmwareTelemetry?.failed(failureClass: 'native_dfu_error');
      Logger.debug('Legacy DFU failed: $e');
      _fail(FirmwareUpdateFailure.install);
    }
  }

  /// Reconnects to a pendant that has to pair again after the update, then confirms the version it runs.
  Future<void> reconnectToVerify(BtDevice device) async {
    if (isVerifying) return;
    clearFirmwareFailure();
    final provider = context.read<DeviceProvider>();
    final verification = _verifyInstallation(device);
    await provider.scanAndConnectToDevice();
    await verification;
  }

  Future<void> _verifyInstallation(BtDevice device) async {
    final attempt = _firmwareTelemetry;
    if (attempt == null || !mounted || isVerifying) return;
    final provider = Provider.of<DeviceProvider>(context, listen: false);
    final offeredVersion = latestFirmwareDetails['version']?.toString();
    final needsPairing = needsPostUpgradePairingGuidance(
      device: device,
      fromVersion: attempt.fromVersion,
      targetVersion: offeredVersion,
    );
    setState(() {
      isVerifying = true;
      awaitingPostUpgradePairing = needsPairing;
    });
    // Subscribe before resuming the existing native reconnect path. The stream
    // contains fresh DIS reads only, never the persisted pre-update revision.
    final verification = verifyFirmwareInstallation(
      observations: provider.firmwareRevisions,
      deviceId: device.id,
      fromVersion: attempt.fromVersion,
      targetVersion: offeredVersion,
    );
    // Killing the DFU owner must not extend the verification deadline.
    await _awaitMcuCleanup('DFU manager cleanup timed out; resuming reconnect verification');
    provider.resetFirmwareUpdateState();
    final result = await verification;
    switch (result.outcome) {
      case FirmwareInstallOutcome.installed:
        attempt.completed(observedVersion: result.observedVersion!);
      case FirmwareInstallOutcome.notInstalled:
        attempt.failed(failureClass: 'not_installed');
      case FirmwareInstallOutcome.noReconnect:
        attempt.failed(failureClass: 'no_reconnect');
    }
    final targetVersion = offeredVersion ?? '';
    final held = result.outcome == FirmwareInstallOutcome.notInstalled &&
        holdsReleaseNotInstalled &&
        isOmiCv1Device(device) &&
        targetVersion.isNotEmpty;
    final holds = await FirmwareUpdateHold.load();
    if (held) {
      await holds.hold(deviceId: device.id, version: targetVersion);
    } else if (result.outcome == FirmwareInstallOutcome.installed) {
      await holds.clear(device.id);
    }
    if (!mounted) return;
    setState(() {
      isVerifying = false;
      awaitingPostUpgradePairing = false;
      isInstalling = false;
      observedFirmwareVersion = result.observedVersion;
      isInstalled = result.outcome == FirmwareInstallOutcome.installed;
      isHeldRelease = held;
      updateFailure = held
          ? null
          : switch (result.outcome) {
              FirmwareInstallOutcome.installed => null,
              FirmwareInstallOutcome.notInstalled => FirmwareUpdateFailure.notInstalled,
              FirmwareInstallOutcome.noReconnect => FirmwareUpdateFailure.noReconnect,
            };
    });
    if (held) onReleaseHeld();
  }

  /// Called after an update that did not install was recorded as held for this device.
  void onReleaseHeld() {}

  /// Returns false when the check itself failed (no answer): the caller shows an error state, never
  /// "up to date".
  Future<bool> getLatestVersion({
    required String deviceModelNumber,
    required String firmwareRevision,
    required String hardwareRevision,
    required String manufacturerName,
    String? serialNumber,
    String? deviceId,
    String? bootloaderSha256,
  }) async {
    // Only CV1 reads the server's "nothing newer" answer as an outcome; other devices keep the failed check.
    final noNewerAsUpToDate = isCv1FirmwareModel(deviceModelNumber);
    final debugLookup = debugLatestFirmwareLookup;
    final details = debugLookup != null
        ? latestFirmwareAnswer(
            await debugLookup(
              deviceModelNumber: deviceModelNumber,
              firmwareRevision: firmwareRevision,
              hardwareRevision: hardwareRevision,
              manufacturerName: manufacturerName,
              serialNumber: serialNumber,
            ),
            noNewerAsUpToDate: noNewerAsUpToDate)
        : await getLatestFirmwareVersion(
            deviceModelNumber: deviceModelNumber,
            firmwareRevision: firmwareRevision,
            hardwareRevision: hardwareRevision,
            manufacturerName: manufacturerName,
            serialNumber: serialNumber,
            deviceId: deviceId,
            bootloaderSha256: bootloaderSha256,
            noNewerAsUpToDate: noNewerAsUpToDate,
          );
    latestFirmwareDetails = details ?? {};
    if (details == null) return false;
    if (latestFirmwareDetails['ota_update_steps'] != null) {
      otaUpdateSteps = List<String>.from(latestFirmwareDetails['ota_update_steps']);
    }
    if (latestFirmwareDetails['is_legacy_secure_dfu'] != null) {
      isLegacySecureDFU = latestFirmwareDetails['is_legacy_secure_dfu'];
    }
    return true;
  }

  /// Returns false when the check itself failed (no answer).
  Future<bool> getStableVersion(
      {required String deviceModelNumber, String? bootloaderSha256, String? serialNumber}) async {
    final details = await getStableFirmwareVersion(
        deviceModelNumber: deviceModelNumber, bootloaderSha256: bootloaderSha256, serialNumber: serialNumber);
    latestFirmwareDetails = details ?? {};
    if (details == null) return false;
    if (latestFirmwareDetails['ota_update_steps'] != null) {
      otaUpdateSteps = List<String>.from(latestFirmwareDetails['ota_update_steps']);
    }
    if (latestFirmwareDetails['is_legacy_secure_dfu'] != null) {
      isLegacySecureDFU = latestFirmwareDetails['is_legacy_secure_dfu'];
    }
    return true;
  }

  Future<({FirmwareUpdateCheck status, String message, String version})> checkFirmwareUpdate(
      {required String currentFirmware}) async {
    return DeviceUtils.checkFirmwareUpdate(
      currentFirmware: currentFirmware,
      latestFirmwareDetails: latestFirmwareDetails,
    );
  }

  /// Stops an unfinished download: the request, its stream and the zip bytes held so far.
  void Function()? _cancelFirmwareDownload;

  @override
  void dispose() {
    _cancelFirmwareDownload?.call();
    super.dispose();
  }

  @visibleForTesting
  Future<http.StreamedResponse> requestFirmwareZip(String url, Future<void> abortTrigger) =>
      makeRawApiCall(method: 'GET', url: url, abortTrigger: abortTrigger);

  /// Downloads the firmware. Returns false (and sets [updateFailure]) when it could not.
  Future<bool> downloadFirmware() async {
    final zipUrl = latestFirmwareDetails['zip_url'];
    if (zipUrl == null) {
      Logger.debug('Error: zip_url is null in latestFirmwareDetails');
      _fail(FirmwareUpdateFailure.download);
      return false;
    }

    setState(() {
      isDownloading = true;
      isDownloaded = false;
      downloadProgress = 0;
      updateFailure = null;
    });

    final abort = Completer<void>();
    final completer = Completer<void>();
    // Cancelled before the response arrives, nothing awaits this; keep that error from going uncaught.
    completer.future.ignore();
    StreamSubscription<List<int>>? subscription;
    List<List<int>> chunks = [];
    void cancel() {
      if (!abort.isCompleted) abort.complete();
      subscription?.cancel().ignore();
      chunks = [];
      if (!completer.isCompleted) completer.completeError(StateError('firmware download cancelled'));
    }

    _cancelFirmwareDownload = cancel;
    try {
      final dir = await getApplicationDocumentsDirectory();
      if (abort.isCompleted) return false;
      final r = await requestFirmwareZip(zipUrl, abort.future);
      // We requested the complete file. A partial response or an error page
      // must never replace firmware.zip or trigger the Bluetooth handoff.
      if (abort.isCompleted || r.statusCode != HttpStatus.ok) {
        r.stream.listen(null).cancel().ignore();
        throw HttpException('Firmware download returned HTTP ${r.statusCode}');
      }
      // Content-Length describes the encoded response. The HTTP client may
      // already have decompressed the stream before delivering these bytes.
      final encoding = r.headers[HttpHeaders.contentEncodingHeader]?.toLowerCase();
      final totalBytes = encoding == null || encoding == 'identity' ? r.contentLength : null;

      int downloaded = 0;

      // The HTTP pool limits the wait for headers. Bound idle time in the
      // response body too, since navigation is locked during this transfer.
      final stream = r.stream.timeout(const Duration(minutes: 1));
      subscription = stream.listen(
        (List<int> chunk) {
          chunks.add(chunk);
          downloaded += chunk.length;
          if (totalBytes != null && totalBytes > 0 && mounted) {
            Logger.debug('downloadPercentage: ${downloaded / totalBytes * 100}');
            setState(() {
              downloadProgress = (downloaded / totalBytes * 100).clamp(0, 100).toInt();
            });
          }
        },
        onError: (Object error) {
          if (!completer.isCompleted) completer.completeError(error);
        },
        onDone: () {
          if (!completer.isCompleted) completer.complete();
        },
      );

      await completer.future;
      if (abort.isCompleted) return false;
      if (downloaded == 0 || (totalBytes != null && totalBytes != downloaded)) {
        throw const HttpException('Incomplete firmware download');
      }
      final bytes = Uint8List(downloaded);
      int offset = 0;
      for (final chunk in chunks) {
        bytes.setRange(offset, offset + chunk.length, chunk);
        offset += chunk.length;
      }
      await compute(
        validateFirmwareArchive,
        (bytes: bytes, legacy: isLegacySecureDFU, android: defaultTargetPlatform == TargetPlatform.android),
      );
      if (!mounted || abort.isCompleted) return false;
      await File('${dir.path}/firmware.zip').writeAsBytes(bytes);
      if (!mounted) return false;
      setState(() {
        isDownloading = false;
        isDownloaded = true;
        downloadProgress = 100;
      });
      return true;
    } catch (e) {
      // Release the page even if the transport is slow to finish cancellation.
      cancel();
      Logger.debug('Download error: $e');
      _fail(FirmwareUpdateFailure.download);
      return false;
    } finally {
      if (identical(_cancelFirmwareDownload, cancel)) _cancelFirmwareDownload = null;
    }
  }
}
