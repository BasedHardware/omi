import 'dart:async';
import 'dart:io';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/widgets.dart';

import 'package:device_info_plus/device_info_plus.dart';
import 'package:flutter_foreground_task/flutter_foreground_task.dart';
import 'package:flutter_provider_utilities/flutter_provider_utilities.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/base_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permission_decision.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/pairing_failure.dart';
import 'package:omi/services/chat_location_service.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/services/devices/discovery/native_bluetooth_discoverer.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/telemetry/foreground_poll.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';

enum PairingPermission { nearbyDevices, location }

class OnboardingProvider extends BaseProvider with MessageNotifierMixin implements IDeviceServiceSubsciption {
  DeviceProvider? deviceProvider;
  DeviceConnectFailureShownFailureReason? pairingFailureReason;
  int pairingFailureVersion = 0;
  PairingPermission? pairingPermissionPrompt;
  BluetoothAdapterState? pairingAdapterState;
  bool get _isAndroid => Platform.isAndroid || _osAndroidSdk > 0;

  bool _locationServicesOff = false;

  /// The location block is the phone's Location switch, not Omi's permission (Android 11 and older).
  bool get locationServicesOff => _locationServicesOff && _isLocationPermissionBlock(pairingFailureReason);

  void dismissPairingFailure() {
    _locationServicesOff = false;
    pairingFailureReason = null;
    pairingAdapterState = null;
    notifyListeners();
  }

  /// The last Bluetooth (iOS) or Nearby devices (Android) request came back denied for good: the OS
  /// will not ask again, so only this app's Settings page can grant it.
  bool _bluetoothPermissionNeedsSettings = false;

  /// The same for location, which Android 11 and older need to search.
  bool _locationPermissionNeedsSettings = false;

  /// The pairing card leads with Open Settings: Try Again alone would hit the same block at once.
  bool get pairingBlockNeedsSettings =>
      locationServicesOff ||
      _bluetoothPermissionNeedsSettings && _isBluetoothPermissionBlock(pairingFailureReason) ||
      _locationPermissionNeedsSettings && _isLocationPermissionBlock(pairingFailureReason);

  bool get canRequestPairingPermission =>
      _isAndroid &&
      !pairingBlockNeedsSettings &&
      (_isBluetoothPermissionBlock(pairingFailureReason) || _isLocationPermissionBlock(pairingFailureReason));

  static bool _isBluetoothPermissionBlock(DeviceConnectFailureShownFailureReason? reason) =>
      reason == DeviceConnectFailureShownFailureReason.bluetoothPermissionDenied ||
      reason == DeviceConnectFailureShownFailureReason.nearbyDevicesDenied;

  static bool _isLocationPermissionBlock(DeviceConnectFailureShownFailureReason? reason) =>
      reason == DeviceConnectFailureShownFailureReason.locationPermissionMissing;

  /// Resume never opens a system prompt. Only the still-visible block can restart the scan.
  Future<bool> recheckPairingBlock() async {
    final epoch = _scanEpoch;
    final reason = pairingFailureReason;
    final adapter = pairingAdapterState;
    if (_isDisposed || isConnected || isClicked) return false;
    if (adapter != null) {
      await BluetoothReadiness.instance.ensureReady(BluetoothUse.discovery, showGuidance: false);
      if (BluetoothReadiness.instance.state == adapter) return false;
    } else if (pairingPermissionPrompt != null ||
        _isBluetoothPermissionBlock(reason) ||
        _isLocationPermissionBlock(reason)) {
      if (!await readBluetoothPermission() || (_searchNeedsLocation && !await Permission.locationWhenInUse.isGranted)) {
        return false;
      }
      if (locationServicesOff && await Permission.location.serviceStatus.isDisabled) return false;
    } else {
      return false;
    }
    return !_isDisposed && epoch == _scanEpoch && !isConnected && !isClicked && reason == pairingFailureReason;
  }

  /// Android 11 and older search for Bluetooth devices only with the location permission.
  bool get _searchNeedsLocation => _osAndroidSdk > 0 && _osAndroidSdk <= 30;

  @visibleForTesting
  void debugSetAndroidSdk(int sdk) {
    _osAndroidSdk = sdk;
    _osFactsLoaded = true;
  }

  bool isClicked = false;
  bool isConnected = false;
  int batteryPercentage = -1;
  String deviceName = '';
  DeviceType? deviceType;
  String deviceId = '';
  String? connectingToDeviceId;
  List<BtDevice> deviceList = [];
  List<BtDevice> savedDeviceList = [];
  Timer? _didNotMakeItTimer;
  VoidCallback? _scanListener;
  Timer? _connectSettleTimer;
  Completer<void>? _connectSettle;

  /// Per device (upper-case id), bumped only by [cancelConnect]: an attempt whose device was stopped
  /// ends at its next step instead of connecting or saving it. A newer tap never cancels an attempt,
  /// so a connect already in its settle still finishes when another device is tapped.
  final Map<String, int> _cancelEpochs = {};

  /// The device whose tap-to-connect is in its 2 s settle, so stopping another device leaves it alone.
  String? _settlingDeviceId;

  /// A tap-to-connect is connected and in its settle, before it persists the device and calls
  /// goNext. [isConnected] stays true afterwards, so it cannot tell a settling attempt apart.
  bool get isSettlingConnection => _connectSettleTimer != null;

  /// Devices (upper-case id) whose tap-to-connect has its link and is being saved: they stay connected
  /// when the reader leaves the screen.
  final Set<String> _saving = {};
  bool isSaving(BtDevice device) => _saving.contains(device.id.toUpperCase());

  /// A connect that does not run through [handleTap] (an Apple Watch) holds the pairing screens as a tapped
  /// device does, until null: one connect at a time.
  void holdPairing(BtDevice? device) {
    if (_isDisposed) return;
    isClicked = device != null;
    connectingToDeviceId = device?.id;
    notifyListeners();
  }

  /// The Watch is being connected, so an Omi waits. An Omi's own connect, also one from a page that was left, does not
  /// hold the other rows.
  bool get isConnectingWatch => connectingToDeviceId == 'apple-watch';

  int _scanEpoch = 0;
  bool _reportNativeScanBlocks = false;
  final OnboardingPermissionDecisionLog _permissionDecisions = OnboardingPermissionDecisionLog();
  String? _lastPairingBlockKey;
  int _osAndroidSdk = 0;
  int _osIosVersion = 0;
  bool _osFactsLoaded = false;
  VoidCallback? _removeScanBlockedListener;
  bool _isDisposed = false;
  bool enableInstructions = false;

  /// The search ran for a while and no device answered.
  bool get foundNothing => deviceList.isEmpty && enableInstructions && pairingFailureReason == null;
  Map<String, BtDevice> foundDevicesMap = {};

  @visibleForTesting
  final Future<int> Function()? debugReadAndroidSdk;

  OnboardingProvider({this.debugReadAndroidSdk}) {
    _syncSavedDevices();
    _removeScanBlockedListener = BleBridge.instance.addScanBlockedListener(_onNativeScanBlocked);
    unawaited(_ensureOsFacts());
  }

  /// Only devices advertising in the current scan; saved ones sort first.
  List<BtDevice> get visibleDeviceList {
    final visibleDevices = <BtDevice>[];
    for (final savedDevice in savedDeviceList) {
      final onlineDevice = foundDevicesMap[savedDevice.id];
      if (onlineDevice != null) visibleDevices.add(onlineDevice);
    }
    for (final device in deviceList) {
      if (!visibleDevices.any((visibleDevice) => visibleDevice.id == device.id)) {
        visibleDevices.add(device);
      }
    }
    return visibleDevices;
  }

  bool isSavedDevice(BtDevice device) => savedDeviceList.any((savedDevice) => savedDevice.id == device.id);

  bool isDeviceOnline(BtDevice device) => foundDevicesMap.containsKey(device.id);

  int get nearbyDeviceCount => deviceList.length;

  void _syncSavedDevices() {
    savedDeviceList = SharedPreferencesUtil().btDevices.where((device) => device.id.isNotEmpty).toList();
  }

  //----------------- Onboarding Permissions -----------------
  bool hasBluetoothPermission = false;
  bool hasLocationPermission = false;
  bool hasNotificationPermission = false;
  bool hasBackgroundPermission = false; // Android only
  bool hasMicrophonePermission = false;
  bool isLoading = false;

  Future updatePermissions() async {
    hasBluetoothPermission = await Permission.bluetooth.isGranted;
    hasLocationPermission = await Permission.location.isGranted;
    hasNotificationPermission = await Permission.notification.isGranted;
    hasMicrophonePermission = await Permission.microphone.isGranted;

    SharedPreferencesUtil().notificationsEnabled = hasNotificationPermission;
    SharedPreferencesUtil().locationEnabled = hasLocationPermission;
    notifyListeners();
  }

  void setLoading(bool value) {
    isLoading = value;
    notifyListeners();
  }

  void updateBluetoothPermission(bool value) {
    hasBluetoothPermission = value;
    if (value) _bluetoothPermissionNeedsSettings = false;
    notifyListeners();
  }

  void updateLocationPermission(bool value) {
    hasLocationPermission = value;
    SharedPreferencesUtil().locationEnabled = value;
    PlatformManager.instance.analytics.setUserAttribute('Location Enabled', SharedPreferencesUtil().locationEnabled);
    notifyListeners();
  }

  void updateNotificationPermission(bool value) {
    hasNotificationPermission = value;
    SharedPreferencesUtil().notificationsEnabled = value;
    PlatformManager.instance.analytics.setUserAttribute(
      'Notifications Enabled',
      SharedPreferencesUtil().notificationsEnabled,
    );
    notifyListeners();
  }

  void updateBackgroundPermission(bool value) {
    hasBackgroundPermission = value;
    PlatformManager.instance.analytics.setUserAttribute('Background Permission Enabled', hasBackgroundPermission);
    notifyListeners();
  }

  void updateMicrophonePermission(bool value) {
    hasMicrophonePermission = value;
    notifyListeners();
  }

  Future askForBluetoothPermissions() async {
    final attempt = ProductTelemetry.instance.start(
      ProductJourney.permission,
      surface: ProductSurface.onboarding,
    );
    try {
      await _ensureOsFacts();
      if (Platform.isIOS && await AccessorySetup.instance.isActive()) {
        // iOS 18+ AccessorySetupKit: there is no Bluetooth permission to ask for (the request returns
        // denied without a prompt, and would create a second CoreBluetooth central). Apple's
        // accessory picker authorizes each device instead.
        _bluetoothPermissionNeedsSettings = false;
        updateBluetoothPermission(true);
      } else if (Platform.isIOS) {
        PermissionStatus bleStatus = await Permission.bluetooth.request();
        Logger.debug('bleStatus: $bleStatus');
        _bluetoothPermissionNeedsSettings = permissionStatusIsPermanentDenial(bleStatus);
        updateBluetoothPermission(bleStatus.isGranted);
      } else if (_searchNeedsLocation) {
        // Before Android 12 the runtime permission for discovery is Location alone.
        updateBluetoothPermission(true);
        updateLocationPermission(await _askForSearchLocation());
      } else {
        final nearby = await requestNearbyDevicesPermission();
        _bluetoothPermissionNeedsSettings = nearby.needsSettings;
        updateBluetoothPermission(nearby.granted);
      }
      // Android checks the adapter after permission recovery, with its own inline guidance.
      if (!_isAndroid && hasBluetoothPermission) {
        await BluetoothReadiness.instance.ensureReady(BluetoothUse.discovery);
      }
      final allowed = hasBluetoothPermission && (!_searchNeedsLocation || hasLocationPermission);
      attempt.complete(
        allowed ? ProductOutcome.success : ProductOutcome.failure,
        failure: allowed ? ProductFailure.none : ProductFailure.permissionDenied,
      );
    } catch (e) {
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.unknown);
      notifyListeners();
    }
    notifyListeners();
  }

  /// Whether Omi may scan for and connect to Bluetooth devices, read without prompting.
  Future<bool> readBluetoothPermission() async {
    final granted = Platform.isIOS
        ? (await AccessorySetup.instance.isActive() || await Permission.bluetooth.isGranted)
        : _searchNeedsLocation ||
            await Permission.bluetoothScan.isGranted && await Permission.bluetoothConnect.isGranted;
    if (granted != hasBluetoothPermission) updateBluetoothPermission(granted);
    return granted;
  }

  /// Starts looking for nearby devices in the background, without prompts, when Bluetooth is
  /// already allowed. "Connect your Omi" then shows the device the moment it opens.
  Future<void> startQuietDeviceScan() async {
    if (_isDisposed || isConnected) return;
    // iOS 18+: devices are found by Apple's accessory picker, not by the app's scan.
    if (await AccessorySetup.instance.isActive()) return;
    await _ensureOsFacts();
    if (!await readBluetoothPermission() || (_searchNeedsLocation && !await Permission.locationWhenInUse.isGranted))
      return;
    // Only when the radio is already on: an off adapter would raise the shared "Enable Bluetooth"
    // guidance over an unrelated step. "Connect your Omi" handles that case itself.
    try {
      if (BluetoothReadiness.parse(await BleHostApi().getBluetoothState()) != BluetoothAdapterState.on) return;
    } catch (_) {
      return;
    }
    if (_isDisposed) return;
    ServiceManager.instance().device.subscribe(this, this);
    await deviceProvider?.initiateConnection('OnboardingEarlyScan');
  }

  /// Ends a search screen's session: stops scanning and clears "nothing found", so the next search
  /// screen (onboarding's Connect Omi or the in-app pairing page, which share this provider) starts
  /// fresh instead of opening on a stale "No Omi Found".
  void endSearch() {
    cancelActiveScan();
    enableInstructions = false;
  }

  Future askForNotificationPermissions() async {
    final attempt = ProductTelemetry.instance.start(
      ProductJourney.permission,
      surface: ProductSurface.onboarding,
    );
    try {
      var isAllowed = await NotificationService.instance.requestNotificationPermissions(onboarding: true);
      updateNotificationPermission(isAllowed);
      final status = await Permission.notification.status;
      _recordOnboardingPermission(
        permission: OnboardingPermissionResultPermission.notifications,
        granted: isAllowed,
        permanentlyDenied: !isAllowed && permissionStatusIsPermanentDenial(status),
      );
      attempt.complete(
        isAllowed ? ProductOutcome.success : ProductOutcome.failure,
        failure: isAllowed ? ProductFailure.none : ProductFailure.permissionDenied,
      );
      notifyListeners();
    } catch (e) {
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.unknown);
      notifyListeners();
      return false;
    }
  }

  Future askForBackgroundPermissions() async {
    final attempt = ProductTelemetry.instance.start(
      ProductJourney.permission,
      surface: ProductSurface.onboarding,
    );
    try {
      await FlutterForegroundTask.requestIgnoreBatteryOptimization();
      var isAllowed = await FlutterForegroundTask.isIgnoringBatteryOptimizations;
      updateBackgroundPermission(isAllowed);
      _recordOnboardingPermission(
        permission: OnboardingPermissionResultPermission.backgroundActivity,
        granted: isAllowed,
        permanentlyDenied: false,
      );
      attempt.complete(
        isAllowed ? ProductOutcome.success : ProductOutcome.failure,
        failure: isAllowed ? ProductFailure.none : ProductFailure.permissionDenied,
      );
      notifyListeners();
    } catch (e) {
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.unknown);
      return false;
    }
  }

  Future<(bool, PermissionStatus)> askForLocationPermissions() async {
    final attempt = ProductTelemetry.instance.start(
      ProductJourney.permission,
      surface: ProductSurface.onboarding,
    );
    try {
      if (await Permission.location.serviceStatus.isDisabled) {
        Logger.debug('Location service is disabled');
        attempt.complete(ProductOutcome.failure, failure: ProductFailure.permissionDenied);
        _recordOnboardingPermission(
          permission: OnboardingPermissionResultPermission.location,
          granted: false,
          permanentlyDenied: false,
          servicesDisabled: true,
        );
        return (false, PermissionStatus.denied);
      }
      var res = await Permission.locationWhenInUse.request();
      if (res.isGranted) {
        unawaited(ChatLocationService.instance.refreshIfNeeded(force: true));
      }
      _recordOnboardingPermission(
        permission: OnboardingPermissionResultPermission.location,
        granted: res.isGranted,
        permanentlyDenied: permissionStatusIsPermanentDenial(res),
      );
      attempt.complete(
        res.isGranted ? ProductOutcome.success : ProductOutcome.failure,
        failure: res.isGranted ? ProductFailure.none : ProductFailure.permissionDenied,
      );
      return (true, res);
    } catch (e) {
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.unknown);
      return (false, PermissionStatus.denied);
    }
  }

  Future askForMicrophonePermissions() async {
    final attempt = ProductTelemetry.instance.start(
      ProductJourney.permission,
      surface: ProductSurface.onboarding,
    );
    try {
      PermissionStatus micStatus = await Permission.microphone.request();
      Logger.debug('micStatus: $micStatus');
      updateMicrophonePermission(micStatus.isGranted);
      attempt.complete(
        micStatus.isGranted ? ProductOutcome.success : ProductOutcome.failure,
        failure: micStatus.isGranted ? ProductFailure.none : ProductFailure.permissionDenied,
      );
      return micStatus.isGranted;
    } catch (e) {
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.unknown);
      rethrow;
    }
  }
  //----------------- Onboarding Permissions -----------------

  void setDeviceProvider(DeviceProvider provider) {
    deviceProvider = provider;
  }

  @visibleForTesting
  Future<void> askCompanionAssociation(String deviceId) async {
    // Android asks in its own window. The "Improve Connection" dialog only sends people back here to be asked
    // again, so once they were, whatever they answered, it has nothing to say over the next screen.
    SharedPreferencesUtil().companionAssociationPrompted = true;
    try {
      BleHostApi().stopScan();
      final associatedAddress = await BleHostApi().requestCompanionDeviceAssociation(deviceId);
      Logger.debug('CompanionDeviceManager association result: $associatedAddress');
    } catch (e) {
      Logger.debug('CompanionDeviceManager association failed (non-fatal): $e');
    }
  }

  /// The link of the device tapped in the list.
  ///
  /// On Android the tapped device is kept in the service's list first: every scan replaces that list, and the
  /// one Android's own question cut short can end without it, which failed the connect while Android already
  /// held the link. Android also often drops a first link within seconds (GATT status 133) and makes the next
  /// one, so a quick failure is tried once more before the reader sees it.
  @visibleForTesting
  Future<DeviceConnection?> linkTapped(
    BtDevice device, {
    required bool Function() cancelled,
    required bool android,
    Duration pause = const Duration(seconds: 1),
  }) async {
    final service = ServiceManager.instance().device;
    if (android) service.addAuthorizedDevice(device);
    final tried = Stopwatch()..start();
    final first = await service.ensureConnection(device.id, force: true, cancelled: cancelled);
    if (!android ||
        first?.status == DeviceConnectionState.connected ||
        tried.elapsed > const Duration(seconds: 15) ||
        const {BluetoothAdapterState.off, BluetoothAdapterState.unauthorized}
            .contains(BluetoothReadiness.instance.state)) {
      return first;
    }
    await Future<void>.delayed(pause);
    // Forgetting the device meanwhile also ends the attempt: a second link would bring it back.
    if (cancelled() || !service.canAutoReconnectDevice(device.id)) return null;
    service.addAuthorizedDevice(device);
    return service.ensureConnection(device.id, force: true, cancelled: cancelled);
  }

  // Method to handle taps on devices
  Future<void> handleTap({required BtDevice device, required bool isFromOnboarding, VoidCallback? goNext}) async {
    VoidCallback? finishFirstChargePreparation;
    final cancelKey = device.id.toUpperCase();
    int? epoch;
    bool cancelled() => _isDisposed || (epoch != null && (_cancelEpochs[cancelKey] ?? 0) != epoch);
    try {
      if (isClicked) return;
      pairingFailureReason = null;
      pairingAdapterState = null;
      _locationServicesOff = false;
      isClicked = true;

      connectingToDeviceId = device.id;
      notifyListeners();
      epoch = _cancelEpochs[cancelKey] ?? 0;
      _logConnectStep(device.id, 'start');

      // On Android, associate via CompanionDeviceManager BEFORE GATT connection.
      // Device must still be advertising for the system chooser to find it.
      // Stop our scan first so CompanionDeviceManager's scan doesn't conflict.
      if (Platform.isAndroid) await askCompanionAssociation(device.id);

      final resolvedDeviceType = DeviceConnectionFactory.resolveDeviceType(device);
      final firstOmiPairing = resolvedDeviceType == DeviceType.omi &&
          !SharedPreferencesUtil().btDevices.any((saved) => saved.id.toUpperCase() == device.id.toUpperCase());
      if (firstOmiPairing) finishFirstChargePreparation = deviceProvider?.prepareFirstChargeCheck(device.id);
      // A tap on a row is the person's own retry after a stale bond.
      ServiceManager.instance().device.clearStaleBondRecoveryRequirement();
      final connection = await linkTapped(device, cancelled: cancelled, android: Platform.isAndroid);
      if (cancelled()) return _logConnectStep(device.id, 'cancelled');
      if (connection == null || connection.status != DeviceConnectionState.connected) {
        throw StateError('Device initialization did not complete');
      }
      Logger.debug('Connected to device: ${device.name}');
      _logConnectStep(device.id, 'link_ready');
      _saving.add(cancelKey);
      deviceId = device.id;
      SharedPreferencesUtil().recordPendantLink(device);
      await SharedPreferencesUtil().btDeviceSet(device);
      _syncSavedDevices();
      deviceName = device.name;
      deviceType = device.type;
      var cDevice = await _getConnectedDevice(deviceId);
      if (cancelled()) return _logConnectStep(device.id, 'cancelled');
      if (cDevice != null) {
        unawaited(deviceProvider!.setConnectedDevice(cDevice));
        SharedPreferencesUtil().deviceName = cDevice.name;
        deviceProvider!.setIsConnected(true);
      }
      await deviceProvider?.scanAndConnectToDevice();
      if (cancelled()) return _logConnectStep(device.id, 'cancelled');
      _logConnectStep(device.id, 'provider_connected');
      finishFirstChargePreparation?.call();
      finishFirstChargePreparation = null;
      var connectedDevice = deviceProvider!.connectedDevice;
      batteryPercentage = deviceProvider!.batteryLevel;
      isConnected = true;
      isClicked = false;
      connectingToDeviceId = null; // Reset the connecting device
      notifyListeners();
      // A newer tap or dispose ends this wait through [_endConnectSettle] rather than leaving it
      // pending forever.
      _endConnectSettle();
      final settle = _connectSettle = Completer<void>();
      _settlingDeviceId = cancelKey;
      _connectSettleTimer = Timer(const Duration(seconds: 2), () {
        if (!settle.isCompleted) settle.complete();
      });
      await settle.future;
      if (identical(_connectSettle, settle)) {
        _connectSettleTimer = null;
        _connectSettle = null;
        _settlingDeviceId = null;
      }
      if (cancelled()) return _logConnectStep(device.id, 'cancelled');
      _logConnectStep(device.id, 'settled');
      SharedPreferencesUtil().btDevice = connectedDevice!;
      _syncSavedDevices();
      SharedPreferencesUtil().deviceName = connectedDevice.name;

      foundDevicesMap.clear();
      deviceList.clear();
      if (isFromOnboarding) {
        goNext!();
      } else {
        notifyInfo('DEVICE_CONNECTED');
      }
    } catch (e) {
      Logger.debug('Error connecting to device: $e');
      // A stopped attempt fails as its link is dropped; the screen has already moved on.
      if (cancelled()) return _logConnectStep(device.id, 'cancelled');
      _logConnectStep(device.id, 'failed', error: e.runtimeType.toString());
      isClicked = false; // Allow clicks again after finishing the operation
      connectingToDeviceId = null; // Reset the connecting device
      deviceProvider?.setIsConnected(false);
      pairingFailureVersion++;
      pairingFailureReason =
          connectFailureReason(e, staleBond: ServiceManager.instance().device.staleBondRecoveryRequired);
      if (_isAndroid && e is BluetoothAdapterUnavailableException && e.state != BluetoothAdapterState.unauthorized) {
        pairingAdapterState = e.state;
      }
      PlatformManager.instance.analytics.deviceConnectFailed(classifyDeviceConnectError(e));
      notifyError('DEVICE_CONNECT_FAILED');
      notifyListeners();
    } finally {
      if (epoch != null) _saving.remove(cancelKey);
      finishFirstChargePreparation?.call();
    }

    notifyListeners();
  }

  /// iOS 18+: connects a device Apple's accessory picker just authorized, by its identifier, through
  /// the same path as a tap in the list ([handleTap]: saving, settling and failure reasons behave the
  /// same). No scan and no Bluetooth permission are involved. True once connected and saved.
  Future<bool> connectAuthorizedDevice(BtDevice device) async {
    ServiceManager.instance().device.addAuthorizedDevice(device);
    var connected = false;
    await handleTap(device: device, isFromOnboarding: true, goNext: () => connected = true);
    return connected;
  }

  /// Stops [device]'s tap-to-connect (the pairing screen gave up on it, or the person stopped it): the
  /// attempt ends at its next step. Another device's attempt is left alone. A device that is not the
  /// app's current device also has the link it may have made dropped, so a pendant left showing blue
  /// does not hold the next attempt; the current device keeps its link and reconnects on its own.
  Future<void> cancelConnect(BtDevice device) async {
    final key = device.id.toUpperCase();
    _cancelEpochs[key] = (_cancelEpochs[key] ?? 0) + 1;
    if (_settlingDeviceId == key) _endConnectSettle();
    final wasConnecting = connectingToDeviceId == device.id;
    if (wasConnecting) {
      isClicked = false;
      connectingToDeviceId = null;
    }
    final current = SharedPreferencesUtil().btDevice.id.toUpperCase() == key;
    // Stopped in its final settle: the link is about to drop, so the page must not stay "connected".
    if (!current && isConnected && deviceId == device.id) {
      isConnected = false;
      deviceProvider?.setIsConnected(false);
    }
    if (!_isDisposed) notifyListeners();
    _logConnectStep(device.id, 'stopped', error: wasConnecting ? null : 'not_connecting');
    if (current) return;
    await ServiceManager.instance().device.disconnectDevice(device.id);
  }

  void _endConnectSettle() {
    _connectSettleTimer?.cancel();
    _connectSettleTimer = null;
    _settlingDeviceId = null;
    final settle = _connectSettle;
    _connectSettle = null;
    if (settle != null && !settle.isCompleted) settle.complete();
  }

  /// One line per tap-to-connect step in the debug log a person can share, so a connect that hangs
  /// shows where it stopped.
  void _logConnectStep(String deviceId, String step, {String? error}) {
    unawaited(DebugLogManager.logEvent('pairing_connect', {
      'device_id': deviceId,
      'step': step,
      if (error != null) 'error': error,
    }));
  }

  void _resetPairingPresentation() {
    batteryPercentage = -1;
    isConnected = false;
    deviceName = '';
    deviceType = null;
    deviceId = '';
    notifyListeners();
  }

  // TODO: thinh, use connection directly
  Future<BtDevice?> _getConnectedDevice(String deviceId) async {
    if (deviceId.isEmpty) {
      return null;
    }
    var connection = await ServiceManager.instance().device.ensureConnection(deviceId);
    return connection?.device;
  }

  /// [userRetry] is a tap on Scan Again or Try Again, which also retries after a stale bond.
  Future<void> scanDevices({required VoidCallback onShowDialog, bool userRetry = false}) async {
    _cancelScanTimers();
    final epoch = ++_scanEpoch;
    _reportNativeScanBlocks = false;
    // The provider outlives the picker. A previous success hides the device list.
    if (!isSettlingConnection && (isConnected || SharedPreferencesUtil().btDevice.id.isEmpty)) {
      _resetPairingPresentation();
    }
    if (_isDisposed || epoch != _scanEpoch) return;
    await _ensureOsFacts();
    if (_isDisposed || epoch != _scanEpoch) return;

    // Subscribe before checking the adapter so a successful enable action can
    // retry discovery and publish its results back to this page.
    ServiceManager.instance().device.subscribe(this, this);

    if (_isAndroid) {
      final statuses = _searchNeedsLocation
          ? [await Permission.locationWhenInUse.status]
          : [await Permission.bluetoothScan.status, await Permission.bluetoothConnect.status];
      if (_isDisposed || epoch != _scanEpoch) return;
      final granted = statuses.every((status) => status.isGranted);
      if (_searchNeedsLocation) {
        if (hasLocationPermission != granted || SharedPreferencesUtil().locationEnabled != granted) {
          updateLocationPermission(granted);
        }
        if (granted) _locationPermissionNeedsSettings = false;
      }
      updateBluetoothPermission(_searchNeedsLocation || granted);
      if (!granted) {
        final permanent = statuses.any(permissionStatusIsPermanentDenial);
        if (_searchNeedsLocation) {
          _locationPermissionNeedsSettings |= permanent;
        } else {
          _bluetoothPermissionNeedsSettings |= permanent;
        }
        if (_searchNeedsLocation ? _locationPermissionNeedsSettings : _bluetoothPermissionNeedsSettings) {
          _showAndroidPermissionBlock(epoch);
        } else {
          // This is a pre-prompt, not a failed pairing attempt.
          pairingPermissionPrompt = _searchNeedsLocation ? PairingPermission.location : PairingPermission.nearbyDevices;
          notifyListeners();
        }
        return;
      }
      if (_searchNeedsLocation) {
        final servicesOff = await Permission.location.serviceStatus.isDisabled;
        if (_isDisposed || epoch != _scanEpoch) return;
        if (servicesOff) {
          _emitPairingBlocked(DevicePairingBlockedReason.locationPermissionMissing, locationServicesOff: true);
          _armInstructionsTimer(epoch, scanStarted: false);
          return;
        }
      }
    } else if (!hasBluetoothPermission) {
      await askForBluetoothPermissions();
      if (_isDisposed || epoch != _scanEpoch) return;
      if (!hasBluetoothPermission) {
        _emitPairingBlocked(DevicePairingBlockedReason.bluetoothPermissionDenied);
        _armInstructionsTimer(epoch, scanStarted: false);
        onShowDialog();
        return;
      }
    }

    if (!await BluetoothReadiness.instance.ensureReady(BluetoothUse.discovery, showGuidance: !_isAndroid)) {
      if (_isDisposed || epoch != _scanEpoch) return;
      _emitPairingBlocked(_pairingBlockForAdapter(BluetoothReadiness.instance.state),
          adapterState: BluetoothReadiness.instance.state);
      _armInstructionsTimer(epoch, scanStarted: false);
      return;
    }
    if (_isDisposed || epoch != _scanEpoch) return;

    _reportNativeScanBlocks = true;
    if (defaultTargetPlatform == TargetPlatform.android) {
      _watchAndroidScan(epoch);
    } else {
      _armInstructionsTimer(epoch, scanStarted: true);
    }
    if (userRetry) ServiceManager.instance().device.clearStaleBondRecoveryRequirement();
    await _requestDiscovery();
  }

  Future<void> _requestDiscovery() async {
    // The saved-device reconnect only looks for that device. A manual search
    // must also find replacements without changing the saved pairing.
    final service = ServiceManager.instance().device;
    if (SharedPreferencesUtil().btDevice.id.isNotEmpty) {
      if (!service.staleBondRecoveryRequired) await service.discover();
      return;
    }
    await deviceProvider?.initiateConnection("Onboarding");
  }

  /// Only Allow or an explicit retry reaches Android's runtime permission dialog.
  Future<bool> requestPairingPermission() async {
    final epoch = ++_scanEpoch;
    await askForBluetoothPermissions();
    if (_isDisposed || epoch != _scanEpoch || isConnected) return false;
    pairingPermissionPrompt = null;
    if (hasBluetoothPermission && (!_searchNeedsLocation || hasLocationPermission)) return true;
    _showAndroidPermissionBlock(epoch);
    return false;
  }

  void _showAndroidPermissionBlock(int epoch) {
    _emitPairingBlocked(_searchNeedsLocation
        ? DevicePairingBlockedReason.locationPermissionMissing
        : DevicePairingBlockedReason.nearbyDevicesDenied);
    _armInstructionsTimer(epoch, scanStarted: false);
  }

  Future<bool> _askForSearchLocation() async {
    final status = await Permission.locationWhenInUse.request();
    _locationPermissionNeedsSettings = !status.isGranted &&
        androidDenialNeedsSettings(status,
            showsRationale: await Permission.locationWhenInUse.shouldShowRequestRationale);
    return status.isGranted;
  }

  void _cancelScanTimers() {
    _didNotMakeItTimer?.cancel();
    final listener = _scanListener;
    if (listener != null) NativeBluetoothDiscoverer.progress.removeListener(listener);
    _scanListener = null;
  }

  void _watchAndroidScan(int epoch) {
    final progress = NativeBluetoothDiscoverer.progress;
    // Give transient connection state one chance to settle. A skipped request
    // still needs a way back to Scan Again and support, even without a scan.
    const retryDelay = Duration(seconds: 2);
    const helpDelay = Duration(seconds: deviceScanEmptyAfterSeconds);
    _didNotMakeItTimer = Timer(retryDelay, () {
      if (_isDisposed || epoch != _scanEpoch) return;
      _didNotMakeItTimer = Timer(helpDelay - retryDelay, () {
        _showScanHelp(epoch, (outcome: DeviceScanEmptyDiagnosisScanOutcome.notStarted, peripheralsSeen: 0));
      });
      if (!ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState) &&
          !isConnected &&
          connectingToDeviceId == null &&
          ServiceManager.instance().device.status != DeviceServiceStatus.scanning) {
        unawaited(_requestDiscovery());
      }
    });

    ScanDiagnosis? completed;
    void onProgress() {
      final scan = progress.value;
      if (scan.outcome == DeviceScanEmptyDiagnosisScanOutcome.notStarted) return;
      if (scan.outcome == DeviceScanEmptyDiagnosisScanOutcome.unfinished) {
        _didNotMakeItTimer?.cancel();
        _didNotMakeItTimer = Timer(helpDelay, () {
          _showScanHelp(epoch, completed ?? scan);
        });
        return;
      }
      // Freeze this scan's result before the next periodic poll can replace it.
      progress.removeListener(onProgress);
      _scanListener = null;
      if (scan.outcome == DeviceScanEmptyDiagnosisScanOutcome.completed) {
        completed = scan;
      } else if (scan.outcome == DeviceScanEmptyDiagnosisScanOutcome.blocked) {
        _armInstructionsTimer(epoch, scanStarted: false);
      } else {
        _showScanHelp(epoch, scan);
      }
    }

    _scanListener = onProgress;
    progress.addListener(onProgress);
    // A quiet scan can already be running when the picker opens.
    if (progress.value.outcome == DeviceScanEmptyDiagnosisScanOutcome.unfinished) onProgress();
  }

  void _armInstructionsTimer(int epoch, {required bool scanStarted}) {
    _didNotMakeItTimer?.cancel();
    final scanWindow = NativeBluetoothDiscoverer.markScanWindow();
    _didNotMakeItTimer = Timer(const Duration(seconds: deviceScanEmptyAfterSeconds), () {
      _showScanHelp(epoch, scanStarted ? NativeBluetoothDiscoverer.scanSince(scanWindow) : null);
    });
  }

  void _showScanHelp(int epoch, ScanDiagnosis? scan) {
    if (_isDisposed || epoch != _scanEpoch) return;
    _cancelScanTimers();
    if (scan != null && shouldReportEmptyDeviceScan(deviceCount: deviceList.length)) {
      if (defaultTargetPlatform != TargetPlatform.android ||
          scan.outcome == DeviceScanEmptyDiagnosisScanOutcome.completed) {
        PlatformManager.instance.analytics.deviceScanEmpty(afterSeconds: deviceScanEmptyAfterSeconds);
      }
      const TypedEvents()
          .emit(DeviceScanEmptyDiagnosis(scanOutcome: scan.outcome, peripheralsSeen: scan.peripheralsSeen));
    }
    enableInstructions = true;
    notifyListeners();
  }

  void _recordOnboardingPermission({
    required OnboardingPermissionResultPermission permission,
    required bool granted,
    required bool permanentlyDenied,
    bool servicesDisabled = false,
  }) {
    if (!_permissionDecisions.claim(
      permission: permission,
      granted: granted,
      permanentlyDenied: permanentlyDenied,
      servicesDisabled: servicesDisabled,
    )) {
      return;
    }
    PlatformManager.instance.analytics.onboardingPermissionResult(
      permission: permission,
      granted: granted,
      permanentlyDenied: permanentlyDenied,
      servicesDisabled: servicesDisabled,
    );
  }

  Future<void> _ensureOsFacts() async {
    if (_osFactsLoaded) return;
    try {
      if (debugReadAndroidSdk != null) {
        _osAndroidSdk = await debugReadAndroidSdk!();
      } else if (Platform.isAndroid) {
        _osAndroidSdk = (await DeviceInfoPlugin().androidInfo).version.sdkInt;
      } else if (Platform.isIOS) {
        _osIosVersion = iosMajorVersion((await DeviceInfoPlugin().iosInfo).systemVersion);
      }
      _osFactsLoaded = true;
    } catch (error) {
      Logger.debug('pairing OS facts unavailable: $error');
    }
  }

  void _onNativeScanBlocked(String reason) {
    if (!_reportNativeScanBlocks) return;
    final block = pairingBlockFromNativeScan(reason);
    if (block == null) return;
    // A native refusal ends this scan too. Don't poll behind the card or report an empty scan.
    deviceProvider?.stopDiscoveryScanning();
    _armInstructionsTimer(_scanEpoch, scanStarted: false);
    _emitPairingBlocked(block,
        locationServicesOff: reason == 'location_services_off',
        adapterState: switch (block) {
          DevicePairingBlockedReason.bluetoothOff => BluetoothAdapterState.off,
          DevicePairingBlockedReason.noAdapter => BluetoothAdapterState.unsupported,
          DevicePairingBlockedReason.scannerUnavailable => BluetoothAdapterState.unknown,
          _ => null,
        });
  }

  DevicePairingBlockedReason? _pairingBlockForAdapter(BluetoothAdapterState state) {
    if (_isAndroid) {
      return switch (state) {
        BluetoothAdapterState.on => null,
        BluetoothAdapterState.off => DevicePairingBlockedReason.bluetoothOff,
        BluetoothAdapterState.unauthorized => _searchNeedsLocation
            ? DevicePairingBlockedReason.locationPermissionMissing
            : DevicePairingBlockedReason.nearbyDevicesDenied,
        BluetoothAdapterState.unsupported => DevicePairingBlockedReason.noAdapter,
        _ => DevicePairingBlockedReason.scannerUnavailable,
      };
    }
    return switch (state) {
      BluetoothAdapterState.unauthorized => pairingBlockBeforeScan(
          isAndroid: Platform.isAndroid,
          androidSdk: _osAndroidSdk,
          bluetoothGranted: hasBluetoothPermission,
          locationGranted: hasLocationPermission,
          adapterOff: false,
        ),
      BluetoothAdapterState.on => null,
      _ => DevicePairingBlockedReason.bluetoothOff,
    };
  }

  void _emitPairingBlocked(DevicePairingBlockedReason? reason,
      {BluetoothAdapterState? adapterState, bool locationServicesOff = false}) {
    if (reason == null) return;
    final key = '$_scanEpoch|${reason.wireName}';
    if (_lastPairingBlockKey == key) return;
    _lastPairingBlockKey = key;
    _locationServicesOff = locationServicesOff;
    pairingFailureVersion++;
    pairingAdapterState = _isAndroid && adapterState != BluetoothAdapterState.unauthorized ? adapterState : null;
    pairingFailureReason = blockedFailureReason(reason, adapterState: adapterState);
    notifyListeners();
    PlatformManager.instance.analytics.devicePairingBlocked(
      reason: reason,
      androidSdk: _osAndroidSdk < 0 ? 0 : _osAndroidSdk,
      iosVersion: _osIosVersion < 0 ? 0 : _osIosVersion,
    );
  }

  void cancelActiveScan() {
    _reportNativeScanBlocks = false;
    pairingPermissionPrompt = null;
    pairingAdapterState = null;
    pairingFailureReason = null;
    _locationServicesOff = false;
    _scanEpoch++;
    _cancelScanTimers();
    deviceProvider?.stopDiscoveryScanning();
  }

  @override
  void dispose() {
    _isDisposed = true;
    _removeScanBlockedListener?.call();
    _removeScanBlockedListener = null;
    cancelActiveScan();
    _endConnectSettle();
    ServiceManager.instance().device.unsubscribe(this);
    super.dispose();
  }

  @override
  void onDeviceConnectionStateChanged(String deviceId, DeviceConnectionState state) {
    // TODO: implement onDeviceConnectionStateChanged
  }

  @override
  void onDevices(List<BtDevice> devices) {
    _syncSavedDevices();
    List<BtDevice> foundDevices = devices;

    // Update foundDevicesMap with new devices and remove the ones not found anymore
    Map<String, BtDevice> updatedDevicesMap = {};
    for (final device in foundDevices) {
      // If it's a new device, add it to the map. If it already exists, this will just update the entry.
      updatedDevicesMap[device.id] = device;
    }

    // Remove devices that are no longer found
    foundDevicesMap.keys.where((id) => !updatedDevicesMap.containsKey(id)).toList().forEach(foundDevicesMap.remove);

    // Merge the new devices into the current map to maintain order
    foundDevicesMap.addAll(updatedDevicesMap);

    // Convert the values of the map back to a list
    List<BtDevice> orderedDevices = foundDevicesMap.values.toList();
    deviceList = orderedDevices;
    if (visibleDeviceList.isNotEmpty) {
      if (pairingFailureReason == DeviceConnectFailureShownFailureReason.notFoundOrDropped) {
        pairingFailureReason = null;
      }
      _cancelScanTimers();
    }
    // Also when the list empties, so a device that stopped advertising leaves the screen.
    notifyListeners();
  }

  @override
  void onStatusChanged(DeviceServiceStatus status) {
    // TODO: implement onStatusChanged
  }
}
