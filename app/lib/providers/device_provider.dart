// Pendant/device connection state for the UI: pairing, connect/disconnect,
// battery and charging alerts, and device-driven WAL sync scoping.
//
// Dart orchestrates intent and presentation only -- native BLE owns bonding
// and radio retries, and the saved-reconnect policy allows one Dart attempt at
// a time with bounded backoff (app/lib/services/devices/ARCHITECTURE.md).
import 'dart:async';

import 'package:omi/services/devices/battery_display_policy.dart';
import 'package:omi/services/devices/battery_display_telemetry.dart';
import 'package:omi/services/devices/battery_stuck_store.dart';
import 'package:omi/services/devices/charge_start_tracker.dart';
import 'package:omi/services/experiments/battery_display_guard_gate.dart';
import 'package:omi/utils/first_run_launch.dart';
import 'package:omi/services/devices/fully_charged_alert_gate.dart';
import 'package:omi/services/wals/sync_wake_scope.dart';
import 'dart:io';

import 'package:flutter/material.dart';

import 'package:omi/ui/omi_routes.dart';
import 'package:omi/backend/http/api/device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/pages/home/firmware_update.dart';
import 'package:omi/pages/home/omiglass_ota_update.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/native_link_reconciler.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/firmware_device_session.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/device_last_seen_tracker.dart';
import 'package:omi/services/devices/device_pairing_state.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/telemetry/client_telemetry.dart';
import 'package:omi/services/telemetry/foreground_poll.dart';
import 'package:omi/services/battery_widget_service.dart';
import 'package:omi/services/wals/wal_syncs.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/firmware_update_build_policy.dart';
import 'package:omi/utils/firmware_install_verification.dart';
import 'package:omi/utils/firmware_update_battery.dart';
import 'package:omi/utils/firmware_update_check_session.dart';
import 'package:omi/utils/firmware_update_hold.dart';
import 'package:omi/utils/firmware_update_prompt_coordinator.dart';
import 'package:omi/utils/analytics/device_health_telemetry.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/debouncer.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/confirmation_dialog.dart';
import 'package:uuid/uuid.dart';
import 'package:omi/ui/feedback/omi_dialogs.dart';

typedef BleDiagnosticsLoader = Future<BleDeviceDiagnostics> Function(String deviceId);
typedef FindDeviceRunner = Future<bool> Function(BtDevice device);

class DeviceProvider extends ChangeNotifier implements IDeviceServiceSubsciption {
  CaptureProvider? captureProvider;
  LocalRecordingsProvider? localRecordingsProvider;

  bool isConnecting = false;
  bool isConnected = false;
  OfflineStorageCapability _offlineStorageCapability = OfflineStorageCapability.unverified;
  OfflineStorageCapability get offlineStorageCapability => _offlineStorageCapability;
  Future<void>? _offlineStorageCheck;
  bool supportsMultiFileSync = SharedPreferencesUtil().deviceSupportsMultiFileSync;

  // Latest on-device ring-buffer storage snapshot (firmware 3.0.20+ only).
  // Surfaced on the Auto Sync page as a storage-usage indicator. Null when the
  // device predates the ring protocol or hasn't been read yet.
  RingStatus? _ringStatus;
  RingStatus? get ringStatus => _ringStatus;

  BtDevice? connectedDevice;

  /// The connected device whose sound the app streams now. [connectedDevice] is set before that, and a phone
  /// recording or a call can hold the capture.
  String? get capturedDeviceId => (captureProvider?.isStreamingDevice ?? false) ? _startedDeviceId : null;
  String? _startedDeviceId;

  /// The device between [tryDevice] and [endTry].
  String? _triedDeviceId;
  BtDevice? pairedDevice;

  /// The last connection of this run and who was signed in for it.
  ({String id, String uid})? _connectedFor;

  /// Who was signed in when [pairedDevice] was last read from storage. The saved device is the phone's and outlives
  /// Sign Out, so a read says nothing about whose it is: it counts only when no account is known to have connected it.
  String? _loadedFor;

  /// [pairedDevice], only while it is the saved device and the signed-in account's to reconnect.
  BtDevice? get accountPairedDevice {
    final id = pairedDevice?.id ?? '';
    if (id.isEmpty) return null;
    final saved = SharedPreferencesUtil().savedDeviceOwnership;
    if (saved == null || saved.id.toUpperCase() != id.toUpperCase()) return null;
    final connected = _connectedFor?.id == id ? _connectedFor?.uid == saved.uid : null;
    final offered = connected == true || (saved.paired ?? connected ?? _loadedFor == saved.uid);
    return offered ? pairedDevice : null;
  }

  /// Whether the app remembers any device, including before [getDeviceInfo] hydrates
  /// [pairedDevice] on the connect path. A cold start with a pendant that never reconnects
  /// still has the persisted pairing in `SharedPreferencesUtil().btDevice`.
  bool get hasRememberedDevice => pairedDevice?.id.isNotEmpty ?? SharedPreferencesUtil().btDevice.id.isNotEmpty;

  /// Capability-normalized identity for capture/home restarts.
  ///
  /// `getDeviceInfo()` reclassifies image-stream hardware as
  /// [DeviceType.openglass] on [pairedDevice]. Home and speech-profile
  /// restarts must prefer that over the advertising-time [connectedDevice]
  /// so the Omi-button gate matches Device Settings.
  BtDevice? get capabilityNormalizedDevice {
    final connected = connectedDevice;
    final paired = pairedDevice;
    if (paired != null && (connected == null || paired.id == connected.id)) {
      return paired;
    }
    return connected ?? paired;
  }

  bool get supportsInteractiveTutorial {
    final device = capabilityNormalizedDevice;
    return connectedDevice != null &&
        device != null &&
        device.type == DeviceType.omi &&
        DeviceUtils.isOmiCv1(modelNumber: device.modelNumber, deviceName: device.name);
  }

  DateTime? _deviceSessionStartedAt;
  String? _deviceSessionOperationId;
  final BleDiagnosticsLoader _bleDiagnosticsLoader;
  final FindDeviceRunner _findDeviceRunner;
  final Future<DeviceConnection?> Function(String) _chargingConnectionLoader;
  final DeviceConnection? Function(String) _diagnosticsConnectionLookup;
  final CaptureWedgeMonitor _wedgeMonitor;
  final Set<String> _intentionalDisconnectDevices = {};

  void markDisconnectIntentional(String deviceId) {
    // A marker belongs to the connected episode. An already-down action
    // still retires capture below, but has no later disconnect to classify.
    if (connectedDevice?.id.toUpperCase() == deviceId.toUpperCase()) {
      _intentionalDisconnectDevices.add(deviceId.toUpperCase());
    }
    // The link may already be down, with no further native callback owed.
    captureProvider?.updateRecordingDevice(null);
    _wedgeMonitor.dismissDeviceEpisode(deviceId);
  }

  Future<bool>? _findDeviceRequest;
  StreamSubscription<List<int>>? _bleBatteryLevelListener;
  StreamSubscription? _bleChargingStatusListener;

  /// The percentage the pendant last sent. Firmware-update gating and diagnostics
  /// read this; UI reads [displayBatteryLevel].
  int batteryLevel = -1;

  /// The percentage to show, or -1 when it is unknown or not believable (see
  /// [BatteryDisplayPolicy]): a low reading while charging or a stuck near-empty one.
  int get displayBatteryLevel => batteryHideReason == null ? batteryLevel : -1;

  /// Why [batteryLevel] is withheld from the UI, or null when it shows.
  BatteryHideReason? get batteryHideReason {
    if (!_batteryGuardApplies) return null;
    // Until this connection's charging status is read, a low reading may be 3.0.24's frozen
    // on-charger value; treat it as charging-low for that moment.
    if (_batteryDisplay.enabled && !_chargingStatusReady && batteryLevel >= 0 && batteryLevel < 20) {
      return BatteryHideReason.chargingLow;
    }
    return _batteryDisplay.hideReason(batteryLevel, charging: isCharging);
  }

  /// Only the Omi pendant firmware has the stale-reading behavior the guard handles.
  bool get _batteryGuardApplies {
    final device = capabilityNormalizedDevice ?? connectedDevice;
    return device != null && DeviceConnectionFactory.resolveDeviceType(device) == DeviceType.omi;
  }

  /// True when a near-empty reading looks stuck; restarting Omi refreshes it.
  bool get batteryReadingStuck {
    final reason = batteryHideReason;
    // A first pairing may be genuinely empty; only an observed stuck reading suggests a restart.
    return reason == BatteryHideReason.flat || reason == BatteryHideReason.longCharge;
  }

  /// True while a new Omi pendant awaits its first believable reading.
  bool get awaitingFirstBatteryReading =>
      _batteryGuardApplies && _batteryDisplay.awaitingFirstChargeFor(connectedDevice?.id);

  int get settingsBatteryLevel => _firstChargeDeviceId == null ? displayBatteryLevel : -1;
  final BatteryDisplayPolicy _batteryDisplay;
  final Future<bool> Function() _batteryDisplayGuardAllowed;
  final void Function(BatteryHideReason reason) _reportBatteryHidden;
  final void Function(BatteryReadingReveal reveal, {String? firmwareRevision}) _reportBatteryRevealed;
  bool _batteryDisplayGuardLoaded = false;
  String? _batteryDisplayDeviceId;
  int _batteryDisplaySession = -1;
  Timer? _batteryDisplayTimer;
  final Set<BatteryHideReason> _reportedHideReasons = {};

  /// The hide reason listeners were last told (null: shown); [_batteryDisplayUnpublished] before
  /// this connection's first. A reason change matters even while the number stays hidden: unconfirmed
  /// turning flat brings up the restart hint in Device Settings.
  static const Object _batteryDisplayUnpublished = Object();
  Object? _publishedBatteryHideReason = _batteryDisplayUnpublished;
  bool isCharging = false;
  bool? _observedChargingStatus;
  bool? get observedChargingStatus => _observedChargingStatus;
  int _batterySession = 0;
  final _chargeStarts = ChargeStartTracker();
  late final FullyChargedAlertGate _fullyChargedAlert;
  int _lastNotifiedBatteryLevel = -1;
  DateTime? _lastBatteryNotifyTime;
  bool _hasLowBatteryAlerted = false;
  @visibleForTesting
  bool get hasLowBatteryAlertedForTesting => _hasLowBatteryAlerted;
  static const _firstChargeSettleTime = Duration(seconds: 12);
  static const _batteryConnectionTimeout = Duration(seconds: 3);
  // Let the native GATT read finish or time out before queuing another read.
  static const _batteryReadTimeout = Duration(seconds: 12);
  static const _batteryRetryDelays = [Duration(seconds: 2), Duration(seconds: 4), Duration(seconds: 8)];
  String? _firstPairingCandidateId;
  String? _firstChargeDeviceId;
  Timer? _batteryReadTimer;
  bool _firstChargeSettled = false;
  bool _chargingStatusReady = false;
  bool _havingNewFirmware = false;
  bool get havingNewFirmware =>
      _havingNewFirmware && pairedDevice != null && isConnected && _allowsFirmwareUpdateForPairedDevice;

  // Track firmware update state to prevent showing dialog during updates
  final FirmwareUpdateCheckSessionGuard _firmwareUpdateCheckSessionGuard = FirmwareUpdateCheckSessionGuard();
  FirmwareUpdateCheckSession? _checkingFirmwareSession;
  String? _firmwareUpdateDeviceId;
  final FirmwareUpdatePromptCoordinator _firmwareUpdatePromptCoordinator = FirmwareUpdatePromptCoordinator();
  bool _pairingLostDialogShowing = false;
  bool _isFirmwareUpdateInProgress = false;
  bool get isFirmwareUpdateInProgress => _isFirmwareUpdateInProgress;

  // Current and latest firmware versions for UI display
  String get currentFirmwareVersion => pairedDevice?.firmwareRevision ?? 'Unknown';
  String _latestFirmwareVersion = '';
  String get latestFirmwareVersion => _latestFirmwareVersion;

  // Latest stable firmware version (for rollback comparison)
  String _latestStableFirmwareVersion = '';
  String get latestStableFirmwareVersion => _latestStableFirmwareVersion;
  String _latestStableFirmwareMinVersion = '';

  /// Rollback is offered only when the stable release differs from the pendant's firmware, its declared
  /// minimum lets it install there, and the pendant has not refused it ([FirmwareUpdateHold.mayOffer]).
  bool get offersStableFirmwareRollback {
    final current = pairedDevice?.firmwareRevision ?? '';
    return FirmwareUpdateHold.mayOffer(pairedDevice, latestStableFirmwareVersion) &&
        DeviceUtils.normalizeFirmwareVersion(current) != latestStableFirmwareVersion &&
        DeviceUtils.firmwareFloor(currentFirmware: current, minVersion: _latestStableFirmwareMinVersion) ==
            FirmwareFloor.met;
  }

  // OmiGlass firmware update details from GitHub releases
  Map<String, dynamic> _latestOmiGlassFirmwareDetails = {};
  Map<String, dynamic> get latestOmiGlassFirmwareDetails => _latestOmiGlassFirmwareDetails;

  bool _discoveryWanted = false;
  bool _discoveryObserving = false;
  _DiscoveryLifecycleObserver? _discoveryObserver;
  late final ForegroundPoll _discoveryPoll = ForegroundPoll(
    const Duration(seconds: 10),
    _onDiscoveryTick,
    tickOnArm: true,
  );
  Timer? _disconnectRescanTimer;
  Timer? _firmwarePromptTimer;
  Timer? _deviceHealthTimer;
  bool _isDisposed = false;
  final Debouncer _disconnectDebouncer = Debouncer(delay: const Duration(milliseconds: 500));
  final Debouncer _connectDebouncer = Debouncer(delay: const Duration(milliseconds: 100));
  final DateTime Function() _clock;
  final ConversationLocationCapture? _lastSeenLocation;
  late final DeviceLastSeenTracker _lastSeen = DeviceLastSeenTracker(
    clock: _clock,
    location: _lastSeenLocation,
    onChanged: () {
      if (!_isDisposed) notifyListeners();
    },
  );

  void Function(BtDevice device)? onDeviceConnected;
  void Function(BtDevice device, int fileCount, int totalBytes)? onOfflineDataDetected;

  /// Bumped on [clearUserData]. Capture at admission; never re-read after an
  /// await. Adopting the live counter would publish a retired connect into the
  /// session that replaced it.
  int _sessionGeneration = 0;

  /// Connect continuation admitted under this generation. WAL attach,
  /// coordinator wake, and capture streaming must use this token, not
  /// `_sessionGeneration` at callback time. -1 means no admitted connect.
  int _admittedConnectGeneration = -1;
  late final NativeLinkReconciler nativeLink = NativeLinkReconciler(this);
  (DeviceConnection, int)? _admittedLink;
  // When a resume reconcile arms a readoption, admissions for that device are
  // constrained to the pairing the reconcile probed: the persisted pairing
  // must still name that device when an admission or its async continuation
  // runs, or a pairing persisted in the windows between (an input picker
  // seeding another microphone) is silently overwritten. Armed before the
  // link starts forming, so the constraint holds for whichever connected
  // event queues the admission.
  String? _readoptExpectedPair;

  DeviceProvider({
    BleDiagnosticsLoader? bleDiagnosticsLoader,
    FindDeviceRunner? findDeviceRunner,
    CaptureWedgeMonitor? captureWedgeMonitor,
    Future<DeviceConnection?> Function(String)? chargingConnectionLoader,
    Future<DeviceConnection?> Function(String)? deviceInfoConnectionLoader,
    DeviceConnection? Function(String)? diagnosticsConnectionLookup,
    DateTime Function()? clock,
    Duration Function()? monotonicNow,
    Duration? fullyChargedMinimumDwell,
    FullyChargedNotification? fullyChargedNotification,
    FullyChargedLevelMismatch? fullyChargedLevelMismatch,
    Future<bool> Function()? batteryDisplayGuardAllowed,
    void Function(BatteryHideReason reason)? batteryHiddenReporter,
    void Function(BatteryReadingReveal reveal, {String? firmwareRevision})? batteryRevealedReporter,
    BatteryStuckStore? batteryStuckStore,
    ConversationLocationCapture? lastSeenLocation,
  })  : _batteryDisplay = BatteryDisplayPolicy(clock: clock, store: batteryStuckStore ?? PrefsBatteryStuckStore()),
        _batteryDisplayGuardAllowed = batteryDisplayGuardAllowed ?? BatteryDisplayGuardGate.allowed,
        _reportBatteryHidden = batteryHiddenReporter ?? emitBatteryHidden,
        _reportBatteryRevealed = batteryRevealedReporter ?? emitBatteryRevealed,
        _bleDiagnosticsLoader = bleDiagnosticsLoader ?? BleHostApi().getDeviceDiagnostics,
        _findDeviceRunner = findDeviceRunner ?? _defaultFindDeviceRunner,
        _deviceInfoConnectionLoader = deviceInfoConnectionLoader ?? ServiceManager.instance().device.ensureConnection,
        _diagnosticsConnectionLookup =
            diagnosticsConnectionLookup ?? ((deviceId) => ServiceManager.instance().device.connectionFor(deviceId)),
        _chargingConnectionLoader = chargingConnectionLoader ?? ServiceManager.instance().device.ensureConnection,
        _wedgeMonitor = captureWedgeMonitor ?? CaptureWedgeMonitor.instance,
        _lastSeenLocation = lastSeenLocation,
        _clock = clock ?? DateTime.now {
    _fullyChargedAlert = FullyChargedAlertGate(
      now: _clock,
      monotonicNow: monotonicNow,
      minimumDwell: fullyChargedMinimumDwell ?? FullyChargedAlertGate.minimumOnChargerDwell,
      onFullyCharged: (level) {
        final deviceId = _fullyChargedAlert.lastFiredDeviceId;
        if (deviceId == null) return;
        if (fullyChargedNotification != null) {
          fullyChargedNotification(level);
          _fullyChargedAlert.markPresented(deviceId);
          return;
        }
        unawaited(_presentFullyChargedNotification(deviceId));
      },
      onLevelMismatch: ({required int notifiedAtLevel, required int correctedLevel}) {
        _recordFullyChargedLevelMismatch(notifiedAtLevel: notifiedAtLevel, correctedLevel: correctedLevel);
        fullyChargedLevelMismatch?.call(notifiedAtLevel: notifiedAtLevel, correctedLevel: correctedLevel);
      },
    );
    ServiceManager.instance().device.subscribe(this, this);
    BleBridge.instance.pairingLostCallback = _handlePairingLost;
    // Wiring only, no periodic timer here: tests construct this provider
    // directly, and a pending timer at test end fails the binding. App
    // bootstrap (main) owns the watchdog's periodic loop.
    SyncHealthWatchdog.instance
      ..onEvaluation = _onSyncHealthEvaluation
      ..evaluateSyncHealth();
  }

  bool _isSyncStalled = false;

  /// The sync health watchdog's verdict for the paired pendant (#15501):
  /// no sync activity at all for over its stall threshold.
  bool get isSyncStalled => _isSyncStalled;

  /// The watchdog's latest evaluation, null before the first one.
  SyncHealthEvaluation? get syncHealth => SyncHealthWatchdog.instance.lastEvaluation;

  /// Mirrors every watchdog evaluation into the wedge monitor's Needs
  /// attention row and rebuilds listeners when the stall state flips.
  void _onSyncHealthEvaluation(SyncHealthEvaluation evaluation) {
    checkPausedReminder();
    _wedgeMonitor.observeSyncSilence(
      stalled: evaluation.isStalled,
      since: DateTime.fromMillisecondsSinceEpoch(SharedPreferencesUtil().lastSyncTimestamp),
    );
    if (_isSyncStalled == evaluation.isStalled) return;
    _isSyncStalled = evaluation.isStalled;
    notifyListeners();
  }

  /// Only while linked: a recovery disconnect keeps capture's recording device.
  void checkPausedReminder() {
    if (isConnected) captureProvider?.checkPausedReminder();
  }

  bool _isCurrent(int generation) => !_isDisposed && generation >= 0 && generation == _sessionGeneration;

  void _detachAccountOwnedDeviceBindings() {
    try {
      final syncs = ServiceManager.instance().wal.getSyncs();
      syncs.setDevice(null);
      syncs.flashPage.setDevice(null);
    } catch (_) {
      // Tests and early construction may not have WAL ready.
    }
    captureProvider?.updateRecordingDevice(null);
  }

  /// The live link was made for the account signed in now. [clearUserData] leaves a link up, and one from
  /// before records for nobody.
  bool get isConnectedForAccount =>
      isConnected &&
      connectedDevice != null &&
      _admittedConnectGeneration == _sessionGeneration &&
      _connectedFor?.uid == SharedPreferencesUtil().uid;

  /// Drops a link that is not [isConnectedForAccount], so the device can be found and connected again.
  Future<void> dropLinkOfPreviousAccount() async {
    final device = connectedDevice;
    if (device == null || isConnectedForAccount) return;
    await ServiceManager.instance().device.disconnectDevice(device.id);
  }

  /// Invalidates in-flight connect, firmware, and auto-sync work. The BLE link
  /// is hardware and is not torn down; WAL attach, coordinator wake, and other
  /// account publication from the retired generation must not land.
  void clearUserData() {
    _lastSeen.retire();
    ServiceManager.instance().device.savedReconnect.stop();
    _sessionGeneration++;
    _firstPairingCandidateId = null;
    _resetBatteryState();
    _admittedLink = null;
    _readoptExpectedPair = null;
    _deviceHealthTimer?.cancel();
    _deviceHealthTimer = null;
    _admittedConnectGeneration = -1;
    _fullyChargedAlert.reset();
    stopDiscoveryScanning();
    _disconnectDebouncer.cancel();
    _connectDebouncer.cancel();
    _findDeviceRequest = null;
    _intentionalDisconnectDevices.clear();
    _wedgeMonitor.reset();
    _firmwareUpdateCheckSessionGuard.invalidate();
    _firmwareUpdatePromptCoordinator.invalidatePresentation();
    _checkingFirmwareSession = null;
    _havingNewFirmware = false;
    _latestFirmwareVersion = '';
    _latestStableFirmwareVersion = '';
    _latestStableFirmwareMinVersion = '';
    _latestOmiGlassFirmwareDetails = {};
    _ringStatus = null;
    _resetOfflineStorageCapability();
    isConnecting = false;
    _detachAccountOwnedDeviceBindings();
    notifyListeners();
  }

  void _handlePairingLost() {
    final generation = _sessionGeneration;
    ServiceManager.instance().device.requireStaleBondRecovery();
    stopDiscoveryScanning();
    updateConnectingStatus(false);
    final pairedDeviceId = SharedPreferencesUtil().btDevice.id;
    if (pairedDeviceId.isNotEmpty) {
      unawaited(ServiceManager.instance().device.disconnectDevice(pairedDeviceId));
    }
    _showPairingLostDialog(generation);
  }

  void _showPairingLostDialog(int generation) {
    if (_pairingLostDialogShowing) return;

    void present() {
      if (!_isCurrent(generation) || _pairingLostDialogShowing) return;
      final context = globalNavigatorKey.currentContext;
      if (context == null || !context.mounted) {
        WidgetsBinding.instance.addPostFrameCallback((_) => present());
        return;
      }

      _pairingLostDialogShowing = true;
      showDialog<void>(
        context: context,
        barrierDismissible: false,
        // One answer only (acknowledge), so an alert, not a confirmation.
        builder: (dialogContext) => OmiAlertDialog(
          title: dialogContext.l10n.bluetooth,
          message: dialogContext.l10n.deviceUnpairedMessage,
          actions: [
            OmiDialogAction(
              label: dialogContext.l10n.gotIt,
              isDefault: true,
              onPressed: () => Navigator.of(dialogContext).pop(),
            ),
          ],
        ),
      ).whenComplete(() => _pairingLostDialogShowing = false);
    }

    present();
  }

  /// Called from the proxy provider on every CaptureProvider notify (each
  /// transcript segment). The references only change when the providers are
  /// recreated; notifying otherwise rebuilds every device listener per segment.
  void setProviders(CaptureProvider provider, LocalRecordingsProvider recordingsProvider) {
    if (identical(captureProvider, provider) && identical(localRecordingsProvider, recordingsProvider)) return;
    captureProvider = provider;
    localRecordingsProvider = recordingsProvider;
    notifyListeners();
  }

  /// Silent reference wiring for setup paths (e.g. quick actions): the device
  /// read models do not derive from these dependencies, so re-binding them by
  /// reference emits no device-state notifications.
  void bindProviders(CaptureProvider provider, LocalRecordingsProvider recordingsProvider) {
    captureProvider = provider;
    localRecordingsProvider = recordingsProvider;
  }

  Future<void> setConnectedDevice(BtDevice? device) async {
    if (device != null) {
      final alias = SharedPreferencesUtil().deviceAlias(device.id);
      if (alias.isNotEmpty) {
        device = device.copyWith(name: alias);
      }
    }
    final generation = _sessionGeneration;
    final endedDevice = device == null ? (pairedDevice ?? connectedDevice) : null;
    final sessionStartedAt = _deviceSessionStartedAt;
    final sessionOperationId = _deviceSessionOperationId;
    final now = DateTime.now();
    final capture = captureProvider;
    final liveCaptureDevice = capture?.recordingDevice;
    final endedDeviceWasLiveCapture = endedDevice != null &&
        endedDevice.id == liveCaptureDevice?.id &&
        capture!.recordingState == RecordingState.deviceRecord &&
        !capture.isPaused &&
        !SharedPreferencesUtil().batchModeEnabled;
    final endedSessionWasIntentional =
        endedDevice != null && _intentionalDisconnectDevices.remove(endedDevice.id.toUpperCase());
    final isNewConnection = device != null && connectedDevice?.id != device.id;
    if (isNewConnection || device == null) {
      _resetBatteryState();
      _resetOfflineStorageCapability();
    }
    if (device != null) {
      SharedPreferencesUtil().recordPendantLink(device);
      _lastSeen.linkUp(device.id);
    } else {
      _recordPendantLoss();
    }
    if (isNewConnection || device == null) _startedDeviceId = null;
    connectedDevice = device;
    pairedDevice = device;
    if (device != null) _connectedFor = (id: device.id, uid: SharedPreferencesUtil().uid);
    _beginFirstChargeCheck();
    if (isNewConnection) {
      if (_firmwareUpdateDeviceId != null && _firmwareUpdateDeviceId != device.id) {
        _firmwareUpdatePromptCoordinator.clearAvailableVersion(invalidateDeferral: true);
      }
      _firmwareUpdateDeviceId = device.id;
      _firmwareUpdateCheckSessionGuard.start(device.id);
      _deviceSessionStartedAt = now;
      _deviceSessionOperationId = const Uuid().v4();
    } else if (device == null) {
      _firmwareUpdateCheckSessionGuard.invalidate();
      _deviceSessionStartedAt = null;
      _deviceSessionOperationId = null;
    }
    await getDeviceInfo(forceRefresh: isNewConnection);
    if (!_isCurrent(generation)) return;
    if (isNewConnection) {
      PlatformManager.instance.analytics.deviceConnected(pairedDevice ?? device);
    }
    if (device != null) {
      if (isNewConnection) {
        final prefs = SharedPreferencesUtil();
        final uid = prefs.uid;
        if (uid.isNotEmpty &&
            prefs.getStringList('pairedDeviceIds:$uid').any((id) => id.toUpperCase() == device.id.toUpperCase())) {
          DevicePairingStateTracker.shared.noteLocallyPairedBeforeConnect(uid: uid, deviceId: device.id);
        }
      }
      final firstPairedAt = await _markDevicePaired(device.id, generation);
      if (!_isCurrent(generation)) return;
      if (firstPairedAt != null) {
        PlatformManager.instance.analytics.devicePaired(firstPairedAt);
      }
    }
    if (endedDevice != null && sessionStartedAt != null) {
      if (endedDeviceWasLiveCapture) {
        _wedgeMonitor.onBleSessionEnded(
          deviceId: endedDevice.id,
          deviceType: endedDevice.type,
          duration: now.difference(sessionStartedAt),
          intentional: endedSessionWasIntentional,
        );
      }
      BleDisconnectEvent? disconnect;
      try {
        final diagnostics = await _bleDiagnosticsLoader(endedDevice.id);
        if (!_isCurrent(generation)) return;
        final sessionStartMs = sessionStartedAt.millisecondsSinceEpoch;
        for (final event in diagnostics.disconnectHistory.reversed) {
          if (event.timestamp >= sessionStartMs) {
            disconnect = event;
            break;
          }
        }
      } catch (_) {
        if (!_isCurrent(generation)) return;
        // Native diagnostics are best-effort; local timing still makes the event useful.
      }
      if (!_isCurrent(generation)) return;
      final sessionDuration = disconnect != null && disconnect.connectionDurationMs > 0
          ? Duration(milliseconds: disconnect.connectionDurationMs)
          : now.difference(sessionStartedAt);
      PlatformManager.instance.analytics.deviceSessionEnded(
        device: endedDevice,
        duration: sessionDuration,
        reason: disconnect?.reason,
        hciReasonCode: disconnect?.reasonCode,
      );
      try {
        ClientTelemetry.instance.observeDeviceSession(
          operationId: sessionOperationId ?? const Uuid().v4(),
          analyticsVendor: endedDevice.type.analyticsVendor,
          duration: sessionDuration,
          reason: disconnect?.reason,
          hciReasonCode: disconnect?.reasonCode,
          intentional: endedSessionWasIntentional,
          recoveryOutcome: endedSessionWasIntentional ? 'none' : 'unknown',
        );
      } catch (_) {}
    }
    if (!_isCurrent(generation)) return;
    Logger.debug('setConnectedDevice: $device');
    notifyListeners();
  }

  Future<String?> _markDevicePaired(String deviceId, int generation) async {
    if (!_isCurrent(generation)) return null;
    final preferences = SharedPreferencesUtil();
    final uid = preferences.uid;
    if (uid.isEmpty || deviceId.isEmpty) return null;

    final pairedDevicesKey = 'pairedDeviceIds:$uid';
    final pairedDeviceIds = preferences.getStringList(pairedDevicesKey);
    if (pairedDeviceIds.contains(deviceId)) return null;

    final firstPairedAtKey = 'firstPairedAt:$uid';
    var firstPairedAt = preferences.getString(firstPairedAtKey);
    if (firstPairedAt.isEmpty) {
      firstPairedAt = DateTime.now().toUtc().toIso8601String();
      await preferences.saveString(firstPairedAtKey, firstPairedAt);
      if (!_isCurrent(generation)) return null;
    }
    if (!await preferences.saveStringList(pairedDevicesKey, [...pairedDeviceIds, deviceId])) return null;
    if (!_isCurrent(generation) || preferences.uid != uid) return null;
    return firstPairedAt;
  }

  final Future<DeviceConnection?> Function(String) _deviceInfoConnectionLoader;

  final _firmwareRevisions = StreamController<FirmwareRevisionObservation>.broadcast(sync: true);

  Stream<FirmwareRevisionObservation> get firmwareRevisions => _firmwareRevisions.stream;

  Future<String?> readFirmwareForDiagnostics(String deviceId) async {
    final generation = _sessionGeneration;
    if (!isConnected || connectedDevice?.id != deviceId) return null;
    final version = await readConnectedFirmwareRevision(deviceId, _diagnosticsConnectionLookup);
    return _isCurrent(generation) && isConnected && connectedDevice?.id == deviceId ? version : null;
  }

  Future getDeviceInfo({bool forceRefresh = false}) async {
    final generation = _sessionGeneration;
    if (connectedDevice != null) {
      final firmware = pairedDevice?.firmwareRevision;
      if (!forceRefresh && firmware != null && firmware.isNotEmpty && firmware != 'Unknown') {
        if (!_isCurrent(generation)) return;
        _persistPairedDevice();
        return;
      }
      final readingDevice = connectedDevice!;
      final readingSession = _firmwareUpdateCheckSessionGuard.capture();
      final connection = await _deviceInfoConnectionLoader(readingDevice.id);
      if (!_isCurrent(generation) ||
          connectedDevice?.id != readingDevice.id ||
          (readingSession != null && !_firmwareUpdateCheckSessionGuard.isCurrent(readingSession))) {
        return;
      }
      // BtDevice.getDeviceInfo(null) falls back to persisted metadata. Preserve
      // the discovery identity, but report the unread firmware as unknown.
      if (connection == null && (forceRefresh || readingDevice.id == _triedDeviceId)) {
        final alias = SharedPreferencesUtil().deviceAlias(readingDevice.id);
        pairedDevice = readingDevice.copyWith(
          name: alias.isNotEmpty ? alias : readingDevice.name,
          firmwareRevision: 'Unknown',
        );
        _persistPairedDevice();
        return;
      }
      final info = await readingDevice.getDeviceInfo(connection);
      if (!_isCurrent(generation) ||
          connectedDevice?.id != readingDevice.id ||
          (readingSession != null && !_firmwareUpdateCheckSessionGuard.isCurrent(readingSession))) {
        return;
      }
      final alias = SharedPreferencesUtil().deviceAlias(info.id);
      pairedDevice = alias.isNotEmpty ? info.copyWith(name: alias) : info;
      if (info.type == DeviceType.openglass) {
        _clearFirstChargeCheck();
      }
      if (connection != null) {
        _firmwareRevisions.add((deviceId: readingDevice.id, version: info.firmwareRevision));
      }
      // A prior failed read left legacy SD detached. Publish the retry's
      // firmware to the existing attachment without attaching an early connect.
      if (pairedDevice != null) {
        ServiceManager.instance()
            .wal
            .getSyncs()
            .updateFirmwareVersion(pairedDevice!.id, pairedDevice!.firmwareRevision);
      }
      _persistPairedDevice();
    } else {
      if (!_isCurrent(generation)) return;
      if (SharedPreferencesUtil().btDevice.id.isEmpty) {
        pairedDevice = BtDevice.empty();
      } else {
        final stored = SharedPreferencesUtil().btDevice;
        final alias = SharedPreferencesUtil().deviceAlias(stored.id);
        pairedDevice = alias.isNotEmpty ? stored.copyWith(name: alias) : stored;
        _loadedFor = SharedPreferencesUtil().uid;
        unawaited(_lastSeen.recoverMissedDrop(pairedDevice!.id, _bleDiagnosticsLoader));
      }
    }
    if (!_isCurrent(generation)) return;
    notifyListeners();
  }

  /// Publishes the paired device to preferences unless a readoption armed a
  /// pairing constraint and the persisted pairing has since moved on: the
  /// armed publication belongs to the probe-time pairing, and writing here
  /// would silently overwrite the newer choice (an input picker's selection).
  void _persistPairedDevice() {
    if (_readoptPairMovedOn(pairedDevice!.id)) {
      Logger.debug('Skipping paired-device persist: pairing moved on from $_readoptExpectedPair');
      return;
    }
    if (_triedDeviceId == pairedDevice!.id && SharedPreferencesUtil().btDevice.id != _triedDeviceId) {
      ServiceManager.instance().device.savedDeviceReleased = true;
      return;
    }
    SharedPreferencesUtil().btDevice = pairedDevice!;
  }

  /// Until [keepTriedDevice], the device [id] is not saved when it connects: the one saved before stays saved,
  /// also when the app closes meanwhile. Ends with [endTry].
  void tryDevice(String id) => _triedDeviceId = id;

  /// Saves the tried device, which is connected, in place of the one saved before.
  Future<void> keepTriedDevice() async {
    final device = pairedDevice;
    if (device == null || device.id != _triedDeviceId) throw StateError('The tried device is not connected');
    await SharedPreferencesUtil().btDeviceSet(device);
  }

  /// The app looks for the saved device again, whichever that is now. A device that is not kept must no longer be
  /// connected here, or a read that ends late saves it.
  void endTry() {
    _triedDeviceId = null;
    ServiceManager.instance().device.savedDeviceReleased = false;
    // Its link may have stayed up meanwhile, and then nothing else brings it back here.
    unawaited(nativeLink.reconcile());
  }

  /// True when a readoption armed a pairing constraint for [deviceId] and the
  /// persisted pairing no longer names it.
  bool _readoptPairMovedOn(String deviceId) =>
      _readoptExpectedPair == deviceId && SharedPreferencesUtil().btDevice.id != deviceId;

  /// Sets a local user-defined alias for the device, persisting it to preferences.
  Future<bool> renameDevice(String newName, {String? deviceId}) async {
    final targetId = deviceId ?? (connectedDevice ?? pairedDevice)?.id;
    if (targetId == null || targetId.isEmpty) return false;

    final normalized = newName.trim();
    if (normalized.isEmpty) return false;

    final saved = await SharedPreferencesUtil().saveDeviceAlias(targetId, normalized);
    if (!saved) return false;

    // If the device is actively connected, persist onboard the hardware over BLE
    final activeConn = (_admittedLink?.$1.device.id == targetId) ? _admittedLink?.$1 : null;
    if (activeConn != null) {
      try {
        await activeConn.setDeviceName(normalized);
      } catch (e) {
        Logger.debug('DeviceProvider: Error persisting device name to hardware: $e');
      }
    }

    if (connectedDevice?.id == targetId) {
      connectedDevice = connectedDevice!.copyWith(name: normalized);
    }
    if (pairedDevice?.id == targetId) {
      pairedDevice = pairedDevice!.copyWith(name: normalized);
    }

    final targetDevice = (pairedDevice?.id == targetId ? pairedDevice : null) ??
        (connectedDevice?.id == targetId ? connectedDevice : null);
    if (targetDevice != null) {
      await SharedPreferencesUtil().btDeviceSet(targetDevice.copyWith(name: normalized));
    }
    SharedPreferencesUtil().deviceName = normalized;
    notifyListeners();
    return true;
  }

  /// Hardware find-device LED. Not account publication; left unfenced.
  Future<bool> findDevice() {
    final device = connectedDevice ?? pairedDevice;
    if (!isConnected ||
        device == null ||
        device.type != DeviceType.omi ||
        FirmwareUpdateBuildPolicy.current.isOpenGlassDevice(device)) {
      return Future.value(false);
    }

    final existingRequest = _findDeviceRequest;
    if (existingRequest != null) return existingRequest;

    late final Future<bool> request;
    request = _runFindDevice(device).whenComplete(() {
      if (identical(_findDeviceRequest, request)) {
        _findDeviceRequest = null;
      }
    });
    _findDeviceRequest = request;
    return request;
  }

  Future<bool> _runFindDevice(BtDevice device) async {
    try {
      return await _findDeviceRunner(device);
    } catch (e) {
      Logger.debug('DeviceProvider: Failed to play find-device pattern: $e');
      return false;
    }
  }

  static Future<bool> _defaultFindDeviceRunner(BtDevice device) async {
    final connection = await ServiceManager.instance().device.ensureConnection(device.id).timeout(
      const Duration(seconds: 5),
      onTimeout: () {
        Logger.debug('DeviceProvider: Timed out finding the active device connection');
        return null;
      },
    );
    return await connection?.playFindDevicePattern() ?? false;
  }

  Future<int> _retrieveBatteryLevel(String deviceId) async {
    try {
      final connection = await _chargingConnectionLoader(deviceId);
      return await connection?.retrieveBatteryLevel() ?? -1;
    } catch (e) {
      Logger.debug('Initial battery read failed: $e');
      return -1;
    }
  }

  Future<void> initiateBleBatteryListener() async {
    final generation = _sessionGeneration;
    if (!_isCurrent(generation) || connectedDevice == null) {
      return;
    }
    final device = connectedDevice!;
    final batteryDeviceId = device.id;
    final batterySession = _batterySession;
    _beginBatteryDisplay(batteryDeviceId, batterySession);
    _bleBatteryLevelListener?.cancel();
    final connection = await _chargingConnectionLoader(batteryDeviceId);
    if (!_isCurrentBatterySession(generation, batterySession, batteryDeviceId)) return;
    final listener = await connection?.getBleBatteryLevelListener(
      onBatteryLevelChange: (int value) {
        if (!_isCurrentBatterySession(generation, batterySession, batteryDeviceId)) return;
        // Every callback is a sample. A stale 100 from before this charge cannot
        // notify; attribute it to the device this listener was opened for.
        _fullyChargedAlert.onBatterySample(batteryDeviceId, value);
        _publishBatterySample(value);
      },
    );
    if (!_isCurrentBatterySession(generation, batterySession, batteryDeviceId)) {
      unawaited(listener?.cancel());
      return;
    }
    _bleBatteryLevelListener = listener;
    if (batteryLevel < 0 &&
        _firstChargeDeviceId == null &&
        (connection == null || connection is OmiDeviceConnection) &&
        DeviceConnectionFactory.resolveDeviceType(capabilityNormalizedDevice ?? device) == DeviceType.omi) {
      _scheduleBatteryRead(_batteryRetryDelays.first, nextRetry: 1);
    }
    notifyListeners();
  }

  void _publishBatterySample(int value, {bool refresh = false}) {
    if (value < 0 || value > 100) return;
    final firstChargeResolved = _firstChargeSettled;
    if (firstChargeResolved) {
      _clearFirstChargeCheck();
    } else if (_firstChargeDeviceId == null) {
      _cancelBatteryRead();
    }
    _batteryDisplay.onSample(value, charging: isCharging);
    final notified = _updateBatteryLevel(value, refresh: refresh);
    _noteLowBattery(value);
    // Ordinary changes keep the level throttle; a number appearing or disappearing, or its hide
    // reason changing, forces a rebuild.
    final displayChanged = _noteBatteryDisplay();
    if ((firstChargeResolved || displayChanged) && !notified) notifyListeners();
  }

  void _beginBatteryDisplay(String deviceId, int session) {
    if (_batteryDisplayDeviceId == deviceId && _batteryDisplaySession == session) return;
    _batteryDisplayDeviceId = deviceId;
    _batteryDisplaySession = session;
    _batteryDisplayTimer?.cancel();
    _batteryDisplayTimer = null;
    _reportedHideReasons.clear();
    _publishedBatteryHideReason = _batteryDisplayUnpublished;
    _batteryDisplay.beginConnection(deviceId);
    if (!_batteryDisplayGuardLoaded) {
      _batteryDisplayGuardLoaded = true;
      unawaited(_loadBatteryDisplayGuard());
    }
  }

  Future<void> _loadBatteryDisplayGuard() async {
    final allowed = await _batteryDisplayGuardAllowed();
    if (_isDisposed || _batteryDisplay.enabled == allowed) return;
    _batteryDisplay.enabled = allowed;
    _noteBatteryDisplay();
    notifyListeners();
  }

  /// Publishes the shown battery to the iOS widget, reports a newly hidden reading
  /// once per connection, and wakes the UI when an unconfirmed reading turns flat. Returns
  /// true when the shown number or its hide reason differs from what listeners were last told.
  bool _noteBatteryDisplay() {
    final device = connectedDevice;
    if (device == null) return false;
    BatteryWidgetService().updateBatteryInfo(
      deviceName: device.name,
      batteryLevel: displayBatteryLevel,
      deviceType: device.type.name,
      isConnected: true,
    );
    final reason = batteryHideReason;
    final reveal = _batteryDisplay.noteDisplayState(
        level: batteryLevel, charging: isCharging, reason: reason, recordHide: _chargingStatusReady);
    if (reveal != null) {
      final fw = resolveBatteryFirmwareRevision(capabilityNormalizedDevice?.firmwareRevision, device.firmwareRevision);
      _reportBatteryRevealed(reveal, firmwareRevision: fw);
    }
    if (reason != null && _chargingStatusReady && _reportedHideReasons.add(reason)) {
      _reportBatteryHidden(reason);
    }
    final displayChanged = _publishedBatteryHideReason != reason;
    _publishedBatteryHideReason = reason;
    _batteryDisplayTimer?.cancel();
    _batteryDisplayTimer = null;
    final wait = _batteryDisplay.untilFlat(batteryLevel, charging: isCharging);
    if (wait != null) {
      final session = _batterySession;
      _batteryDisplayTimer = Timer(wait + const Duration(seconds: 1), () {
        _batteryDisplayTimer = null;
        if (_isDisposed || session != _batterySession) return;
        if (_noteBatteryDisplay()) notifyListeners();
      });
    }
    return displayChanged;
  }

  void _noteLowBattery(int value) {
    if (value > RetentionKnob.lowBatteryPercent.value) _hasLowBatteryAlerted = false;
    if (value >= RetentionKnob.lowBatteryPercent.value || _hasLowBatteryAlerted || _firstChargeDeviceId != null) return;
    // A stuck, charging or not-yet-falling near-empty reading is not a low battery; a real one
    // falls, shows, and then alerts.
    if (batteryHideReason != null) return;
    _hasLowBatteryAlerted = true;
    final ctx = globalNavigatorKey.currentContext;
    unawaited(NotificationService.instance.createNotification(
      title: ctx?.l10n.lowBatteryAlertTitle ?? "Low Battery Alert",
      body: ctx?.l10n.lowBatteryAlertBody(value) ?? "Your battery is at $value%. Time for a recharge! 🔋",
    ));
  }

  /// Mark a first pairing before BLE connects so an early sample uses the same
  /// settle window. The pairing caller retires this marker when the attempt ends.
  VoidCallback prepareFirstChargeCheck(String deviceId) {
    _firstPairingCandidateId = deviceId;
    if (_beginFirstChargeCheck()) notifyListeners();
    return () {
      if (_firstPairingCandidateId == deviceId) _firstPairingCandidateId = null;
    };
  }

  bool _beginFirstChargeCheck() {
    final device = connectedDevice;
    if (device == null ||
        device.id != _firstPairingCandidateId ||
        DeviceConnectionFactory.resolveDeviceType(device) != DeviceType.omi ||
        _firstChargeDeviceId == device.id) {
      return false;
    }
    _cancelBatteryRead();
    _firstChargeDeviceId = device.id;
    _firstPairingCandidateId = null;
    _batteryDisplay.markFirstPairing(device.id);
    if (_chargingStatusReady) _updateFirstChargeCheck(isCharging);
    return true;
  }

  void _updateFirstChargeCheck(bool charging) {
    _chargingStatusReady = true;
    if (_firstChargeDeviceId == null) return;
    if (charging) {
      _cancelBatteryRead();
      _firstChargeSettled = false;
    } else if (!_firstChargeSettled) {
      _scheduleBatteryRead(_firstChargeSettleTime);
    }
  }

  void _clearFirstChargeCheck() {
    _cancelBatteryRead();
    _firstChargeSettled = false;
    _firstChargeDeviceId = null;
  }

  void _cancelBatteryRead() {
    _batteryReadTimer?.cancel();
    _batteryReadTimer = null;
  }

  void _scheduleBatteryRead(Duration delay, {int nextRetry = 0}) {
    if (_batteryReadTimer != null) return;
    late final Timer timer;
    timer = Timer(delay, () async {
      _firstChargeSettled = _firstChargeDeviceId != null;
      final level = await _readBatteryLevelForRetry(timer);
      // A sample, charge restart, or disconnect supersedes an in-flight read.
      if (_batteryReadTimer != timer) return;
      _batteryReadTimer = null;
      if (level >= 0 && level <= 100) {
        _publishBatterySample(level, refresh: true);
        return;
      }
      if (nextRetry < _batteryRetryDelays.length) {
        _scheduleBatteryRead(_batteryRetryDelays[nextRetry], nextRetry: nextRetry + 1);
      }
    });
    _batteryReadTimer = timer;
  }

  Future<int> _readBatteryLevelForRetry(Timer timer) async {
    final deviceId = connectedDevice?.id;
    if (deviceId == null || !isConnected) return -1;
    final generation = _sessionGeneration;
    final batterySession = _batterySession;
    try {
      final connection = await _chargingConnectionLoader(deviceId).timeout(_batteryConnectionTimeout);
      if (connection == null ||
          _batteryReadTimer != timer ||
          !_isCurrentBatterySession(generation, batterySession, deviceId)) {
        return -1;
      }
      final level = await connection.retrieveBatteryLevel().timeout(_batteryReadTimeout);
      return _isCurrentBatterySession(generation, batterySession, deviceId) ? level : -1;
    } catch (e) {
      Logger.debug('Battery refresh failed: $e');
      return -1;
    }
  }

  Future<void> initiateChargingStatusListener({bool allowCaptureResume = true}) async {
    final generation = _sessionGeneration;
    if (!_isCurrent(generation) || connectedDevice == null) return;
    final deviceId = connectedDevice!.id;
    final batterySession = _batterySession;
    _bleChargingStatusListener?.cancel();

    var connection = await _chargingConnectionLoader(deviceId);
    if (!_isCurrentBatterySession(generation, batterySession, deviceId)) return;
    // TODO(astra): non-Omi connections, including Friend Pendant, expose no charging-status API. (#5491)
    if (connection is! OmiDeviceConnection) {
      _updateFirstChargeCheck(isCharging);
      return;
    }

    final currentStatus = await connection.readChargingStatus();
    if (!_isCurrentBatterySession(generation, batterySession, deviceId)) return;
    final allowInitialResume = allowCaptureResume && !SyncWakeScope.syncOnly;
    var initialObservationDone = currentStatus != null;
    // Failed reads are unknown: retain the last successful observation and UI state.
    if (currentStatus != null) {
      _updateFirstChargeCheck(currentStatus);
      final chargeStarted = _chargeStarts.observe(connectedDevice!.id, currentStatus);
      // An initial read made by a sync wake is observation, not a charge-start event.
      if (chargeStarted && allowInitialResume) captureProvider?.onChargingStarted();
      final wasCharging = isCharging;
      _publishChargingStatus(currentStatus);
      BatteryWidgetService().updateChargingState(currentStatus);
      _noteChargingForFullyChargedAlert(currentStatus, wasCharging: wasCharging);
    }

    final listener = await connection.getChargingStatusListener(
      onChargingStatusChange: (bool charging) {
        if (!_isCurrentBatterySession(generation, batterySession, deviceId)) return;
        _updateFirstChargeCheck(charging);
        // Firmware notifies its current byte on subscribe. After a failed read,
        // that first sample inherits the initial read's observation-only gate.
        // A later scope must defer transport work, not consume an authorized
        // charge edge. Capture's scope-drop reconciliation owns that deferral.
        final allowResume = initialObservationDone || allowInitialResume;
        initialObservationDone = true;
        final chargeStarted = _chargeStarts.observe(connectedDevice!.id, charging);
        if (chargeStarted && allowResume) captureProvider?.onChargingStarted();
        final wasCharging = isCharging;
        _publishChargingStatus(charging);
        if (wasCharging != charging) {
          BatteryWidgetService().updateChargingState(charging);
        }
        _noteChargingForFullyChargedAlert(charging, wasCharging: wasCharging);
      },
    );
    if (!_isCurrentBatterySession(generation, batterySession, deviceId)) {
      unawaited(listener?.cancel());
      return;
    }
    _bleChargingStatusListener = listener;
    // If the initial read was unavailable, begin a bounded check once setup has
    // finished. Until then the default false value does not imply an unplug.
    _updateFirstChargeCheck(isCharging);
    if (_noteBatteryDisplay()) notifyListeners();
  }

  void _publishChargingStatus(bool charging) {
    final changed = _observedChargingStatus != charging;
    _observedChargingStatus = charging;
    final deviceId = connectedDevice?.id;
    DeviceHealthTelemetry.observeCharging(capabilityNormalizedDevice, charging, at: _clock());
    if (deviceId != null) _batteryDisplay.onCharging(deviceId, charging);
    isCharging = charging;
    final displayChanged = _noteBatteryDisplay();
    if (changed || displayChanged) notifyListeners();
  }

  Future<void> _presentFullyChargedNotification(String deviceId) async {
    final generation = _sessionGeneration;
    final ctx = globalNavigatorKey.currentContext;
    final presented = await NotificationService.instance.createNotification(
      title: ctx?.l10n.batteryFullyChargedTitle ?? "Omi is fully charged",
      body: ctx?.l10n.batteryFullyChargedBody ?? "Your Omi device is fully charged. Feel free to unplug!",
    );
    if (!_isCurrent(generation) || !presented) return;
    _fullyChargedAlert.markPresented(deviceId);
  }

  void _recordFullyChargedLevelMismatch({required int notifiedAtLevel, required int correctedLevel}) {
    // No device-notification analytics event exists. Logged once per cycle,
    // only after createNotification's permission check. An attempt, not delivery.
    Logger.debug(
      'Fully charged notification mismatch attempt: fully_charged_notified_at_level=$notifiedAtLevel corrected_level=$correctedLevel',
    );
  }

  /// False→true restarts this device's dwell, including a reconnect. Link loss
  /// clears [isCharging] without counting as an unplug.
  void _noteChargingForFullyChargedAlert(bool charging, {required bool wasCharging}) {
    final deviceId = connectedDevice?.id;
    if (deviceId == null || deviceId.isEmpty) return;
    if (!charging) {
      _fullyChargedAlert.onUnplugged(deviceId);
      return;
    }
    if (!wasCharging || !_fullyChargedAlert.hasChargeWindowFor(deviceId)) {
      _fullyChargedAlert.onChargeStarted(deviceId);
    }
  }

  @visibleForTesting
  DateTime? get fullyChargedChargeStartedAt {
    final id = connectedDevice?.id;
    return id == null ? null : _fullyChargedAlert.chargeStartedAtFor(id);
  }

  @visibleForTesting
  bool get hasFullyChargedAlerted {
    final id = connectedDevice?.id;
    return id != null && _fullyChargedAlert.hasAlertedFor(id);
  }

  @visibleForTesting
  void onFullyChargedBatterySampleForTesting(int level, {DateTime? at}) {
    final id = connectedDevice?.id;
    if (id != null) _fullyChargedAlert.onBatterySample(id, level, at: at);
  }

  bool _isCurrentBatterySession(int generation, int session, String deviceId) =>
      _isCurrent(generation) && session == _batterySession && connectedDevice?.id == deviceId;

  void _resetBatteryState() {
    DeviceHealthTelemetry.resetBatterySession(connectedDevice?.id);
    _batterySession++;
    _batteryDisplayTimer?.cancel();
    _batteryDisplayTimer = null;
    _clearFirstChargeCheck();
    _chargingStatusReady = false;
    batteryLevel = -1;
    isCharging = false;
    _observedChargingStatus = null;
    _lastNotifiedBatteryLevel = -1;
    _lastBatteryNotifyTime = null;
    unawaited(_bleBatteryLevelListener?.cancel());
    _bleBatteryLevelListener = null;
    unawaited(_bleChargingStatusListener?.cancel());
    _bleChargingStatusListener = null;
  }

  bool _updateBatteryLevel(int value, {DateTime? now, bool refresh = false}) {
    final levelChanged = value != batteryLevel;
    batteryLevel = value;
    final currentTime = now ?? DateTime.now();
    DeviceHealthTelemetry.observeBattery(capabilityNormalizedDevice, value, at: currentTime);

    // Throttle notifyListeners to reduce battery drain from excessive UI rebuilds
    // Always publish unknown readings and crossings of the shared firmware or low-battery thresholds.
    final delta = (_lastNotifiedBatteryLevel - value).abs();
    final elapsed =
        _lastBatteryNotifyTime == null ? const Duration(minutes: 999) : currentTime.difference(_lastBatteryNotifyTime!);
    final crossedLowBatteryThreshold =
        (value < 20 && _lastNotifiedBatteryLevel >= 20) || (value >= 20 && _lastNotifiedBatteryLevel < 20);
    final crossedFirmwareThreshold =
        (value >= kFirmwareUpdateMinBattery) != (_lastNotifiedBatteryLevel >= kFirmwareUpdateMinBattery);
    final shouldNotify = (refresh && levelChanged) ||
        _lastNotifiedBatteryLevel == -1 ||
        delta >= 5 ||
        elapsed.inMinutes >= 15 ||
        crossedLowBatteryThreshold ||
        crossedFirmwareThreshold ||
        (value < 0 && _lastNotifiedBatteryLevel >= 0);
    if (shouldNotify) {
      _lastNotifiedBatteryLevel = value;
      _lastBatteryNotifyTime = currentTime;
      notifyListeners();
      return true;
    }
    return false;
  }

  /// Exercises the same sample publication and throttling as the BLE callback.
  @visibleForTesting
  bool updateBatteryLevelForTesting(int value, {DateTime? now}) => _updateBatteryLevel(value, now: now);

  /// Resets battery throttling state for testing.
  @visibleForTesting
  void resetBatteryThrottlingForTesting() {
    _lastNotifiedBatteryLevel = -1;
    _lastBatteryNotifyTime = null;
  }

  /// Kicks off a single connection attempt. Native handles auto-reconnect after this.
  /// Hardware connect is not account publication; `_handleDeviceConnected` is.
  Future<void> initiateConnection(String caller, {bool boundDeviceOnly = false}) async {
    if (_isDisposed) return;
    final preferences = SharedPreferencesUtil();
    final savedDevice = preferences.btDevice;
    final pairedDeviceId = savedDevice.id;
    // An older pairing may have no link history on this build. Begin the
    // observation window now so a missing stamp cannot imply 72 hours away.
    if (connectedDevice == null && !isConnected && preferences.savedDeviceOwnership?.paired == true) {
      preferences.recordPendantLink(savedDevice, disconnectedAt: _clock());
    }
    if (pairedDeviceId.isNotEmpty) {
      unawaited(DeviceHealthTelemetry.maybeEmit(savedDevice));
    }

    if (ServiceManager.instance().device.staleBondRecoveryRequired) {
      Logger.debug('initiateConnection ($caller): blocked until stale bond recovery');
      return;
    }

    // Arm recovery even if native restoration connected before the home frame.
    if (pairedDeviceId.isNotEmpty && savedDevice.locator?.kind == TransportKind.bluetooth) {
      await ServiceManager.instance().device.reconnectSavedDevice('launch');
      return;
    }

    // Already connected — nothing to do
    if (isConnected || connectedDevice != null) return;

    // No paired device (onboarding) — start periodic scanning so devices
    // turned on after the page loads are still discovered.
    if (pairedDeviceId.isEmpty) {
      if (boundDeviceOnly) return;
      _startDiscoveryScanning();
      return;
    }

    // Known device — use ensureConnection which creates the NativeBleTransport,
    // then connects natively. If native is already connected, it just re-notifies Dart.
    // force: true ensures we retry even if a previous attempt left a stale connection.
    try {
      await ServiceManager.instance().device.ensureConnection(pairedDeviceId, force: true);
    } catch (e) {
      // Timeout or transport failure — native keeps trying in the background.
      // NativeBleTransport's BleBridge registration persists, so auto-reconnect still works.
      Logger.debug('initiateConnection ($caller): ensureConnection failed: $e');
    }
  }

  bool get _discoveryScanBlocked =>
      _isDisposed ||
      isConnected ||
      connectedDevice != null ||
      (pairedDevice?.id.isNotEmpty ?? false) ||
      SharedPreferencesUtil().btDevice.id.isNotEmpty;

  void _startDiscoveryScanning() {
    if (_discoveryScanBlocked) {
      stopDiscoveryScanning();
      return;
    }
    _discoveryWanted = true;
    _discoveryObserver ??= _DiscoveryLifecycleObserver(_onDiscoveryLifecycle);
    if (!_discoveryObserving) {
      WidgetsBinding.instance.addObserver(_discoveryObserver!);
      _discoveryObserving = true;
    }
    if (!_discoveryPoll.active) {
      _discoveryPoll.start();
    } else {
      _discoveryPoll.arm();
    }
  }

  void _onDiscoveryLifecycle(AppLifecycleState state) {
    if (!_discoveryWanted) return;
    if (state != AppLifecycleState.resumed) {
      _discoveryPoll.onLifecycle(state);
      return;
    }
    if (_discoveryScanBlocked) {
      stopDiscoveryScanning();
      return;
    }
    _discoveryPoll.onLifecycle(state);
  }

  void _onDiscoveryTick() {
    if (!_discoveryWanted || _discoveryScanBlocked) {
      stopDiscoveryScanning();
      return;
    }
    unawaited(_runDiscoveryScan());
  }

  void stopDiscoveryScanning() {
    _discoveryWanted = false;
    _discoveryPoll.stop();
    final observer = _discoveryObserver;
    if (observer != null && _discoveryObserving) {
      WidgetsBinding.instance.removeObserver(observer);
    }
    _discoveryObserving = false;
    _discoveryObserver = null;
  }

  @visibleForTesting
  void startDiscoveryScanningForTesting() => _startDiscoveryScanning();

  @visibleForTesting
  bool get hasActiveDiscoveryTimer => _discoveryPoll.isTicking;

  Future<void> _runDiscoveryScan() async {
    if (_discoveryScanBlocked) {
      stopDiscoveryScanning();
      return;
    }
    final deviceService = ServiceManager.instance().device;
    if (deviceService.status == DeviceServiceStatus.ready) {
      try {
        await deviceService.discover();
      } catch (e) {
        Logger.debug('_runDiscoveryScan: discover failed: $e');
      }
    }
  }

  Future scanAndConnectToDevice() async {
    final generation = _sessionGeneration;
    updateConnectingStatus(true);
    if (!_isCurrent(generation)) return;
    if (isConnected && connectedDevice != null) {
      updateConnectingStatus(false);
      return;
    }

    ServiceManager.instance().device.clearStaleBondRecoveryRequirement();

    final pairedDeviceId = SharedPreferencesUtil().btDevice.id;
    if (pairedDeviceId.isEmpty) {
      if (!_isCurrent(generation)) return;
      updateConnectingStatus(false);
      return;
    }

    try {
      var connection = await ServiceManager.instance().device.ensureConnection(pairedDeviceId, force: true);
      if (!_isCurrent(generation)) return;
      if (connection != null) {
        await setConnectedDevice(connection.device);
        if (!_isCurrent(generation)) return;
        await refreshOfflineStorageCapability();
        if (!_isCurrent(generation)) return;
        SharedPreferencesUtil().deviceName = connection.device.name;
        setIsConnected(true);
      }
    } catch (e) {
      if (!_isCurrent(generation)) return;
      Logger.debug('scanAndConnectToDevice: connection failed: $e');
    }

    if (!_isCurrent(generation)) return;
    updateConnectingStatus(false);
    notifyListeners();
  }

  void updateConnectingStatus(bool value) {
    isConnecting = value;
    notifyListeners();
  }

  /// A reconnect the reader asked for (the phone mic sheet's Connect). The saved-pendant reconnect
  /// has no connecting state of its own, so its attempt shows as [isConnecting] on the header pill
  /// until it ends, connected or not. Completes when the attempt has ended.
  ///
  /// Under AccessorySetupKit a saved pendant the app was never given (from before the update, its
  /// migration declined or refused) cannot reconnect at all, so Connect first offers Apple's picker
  /// for it; picking it authorizes the saved identifier and the reconnect below then reaches it
  /// (SCA-6563).
  ///
  /// The picker can stay up while the account or the saved device changes, and the service reconnects whatever is
  /// saved, so the request is dropped unless both are still the ones it was made for.
  Future<void> reconnectSavedDeviceFromUser(String trigger) async {
    final generation = _sessionGeneration;
    final request = ++_userReconnects;
    final prefs = SharedPreferencesUtil();
    final uid = prefs.uid;
    final saved = prefs.btDevice;
    updateConnectingStatus(true);
    try {
      await AccessorySetup.instance.authorizeSaved(saved);
      if (!_isCurrent(generation) || prefs.uid != uid || prefs.btDevice.id != saved.id) return;
      await ServiceManager.instance().device.reconnectSavedDevice(trigger, userInitiated: true);
    } finally {
      // A later session or a newer Connect owns the state now.
      if (_isCurrent(generation) && request == _userReconnects) updateConnectingStatus(false);
    }
  }

  int _userReconnects = 0;

  void _recordPendantLoss() {
    final device = capabilityNormalizedDevice;
    if (_isDisposed || device == null || connectedDevice?.id != device.id) return;
    final prefs = SharedPreferencesUtil();
    if (_connectedFor != null && _connectedFor!.uid != prefs.uid) return;
    prefs.recordPendantLink(device, disconnectedAt: _clock());
    unawaited(_lastSeen.linkLost(device.id, batteryLevel: settingsBatteryLevel));
  }

  /// The app leaves the screen: the last moment it can be sure to save where the connected device is.
  void onAppHidden() {
    final device = connectedDevice;
    if (device != null && isConnectedForAccount) unawaited(_lastSeen.refreshWhileConnected(device.id));
  }

  void setIsConnected(bool value) {
    final device = capabilityNormalizedDevice;
    if (value && device != null) {
      SharedPreferencesUtil().recordPendantLink(device);
      _lastSeen.linkUp(device.id);
    } else if (isConnected && !value) {
      _recordPendantLoss();
    }
    isConnected = value;
    // Every path that drops the mirror must allow the live link to be re-admitted.
    if (!value) {
      _admittedLink = null;
      _resetBatteryState();
      _resetOfflineStorageCapability();
    }
    if (isConnected) {
      stopDiscoveryScanning();
    }
    notifyListeners();
  }

  @override
  void dispose() {
    unawaited(_firmwareRevisions.close());
    ServiceManager.instance().device.savedReconnect.stop();
    _isDisposed = true;
    _sessionGeneration++;
    nativeLink.dispose();
    _deviceHealthTimer?.cancel();
    _deviceHealthTimer = null;
    _admittedConnectGeneration = -1;
    _firmwareUpdatePromptCoordinator.invalidatePresentation();
    if (BleBridge.instance.pairingLostCallback == _handlePairingLost) {
      BleBridge.instance.pairingLostCallback = null;
    }
    _bleBatteryLevelListener?.cancel();
    _bleChargingStatusListener?.cancel();
    _clearFirstChargeCheck();
    _batteryDisplayTimer?.cancel();
    _fullyChargedAlert.dispose();
    stopDiscoveryScanning();
    _disconnectRescanTimer?.cancel();
    _firmwarePromptTimer?.cancel();
    _deviceHealthTimer?.cancel();
    _disconnectDebouncer.cancel();
    _connectDebouncer.cancel();
    if (SyncHealthWatchdog.instance.onEvaluation == _onSyncHealthEvaluation) {
      SyncHealthWatchdog.instance.onEvaluation = null;
    }
    ServiceManager.instance().device.unsubscribe(this);
    super.dispose();
  }

  void onDeviceDisconnected({bool captureLinkAlreadyHandled = false}) async {
    final generation = _sessionGeneration;
    // Before the teardown below clears the device and its battery.
    _recordPendantLoss();
    // Capture before setConnectedDevice(null) clears both device references.
    final disconnectedDeviceId = pairedDevice?.id ?? connectedDevice?.id;
    if (PendantAbsence.isPendant(pairedDevice ?? connectedDevice)) {
      PendantAbsence.instance.observeAbsence(SharedPreferencesUtil().uid);
    }
    Logger.debug('onDisconnected inside: $connectedDevice');
    _havingNewFirmware = false;
    _firmwareUpdatePromptCoordinator.invalidatePresentation();
    // Link loss is not an unplug. Keep this device's alert; another device does not inherit it.
    if (disconnectedDeviceId != null) _fullyChargedAlert.onLinkLost(disconnectedDeviceId);
    if (!captureLinkAlreadyHandled) _notifyCaptureLinkLost(disconnectedDeviceId);
    BatteryWidgetService().updateChargingState(false);
    unawaited(setConnectedDevice(null));
    setIsConnected(false);
    updateConnectingStatus(false);

    // Recovery changes the link, not the user's capture intent. Retain the
    // session (and Resume control) while native reports the physical link down.

    // Batch mode: the native writer finalizes the in-progress recording on
    // disconnect (.bin.part -> .bin). Rescan shortly after the rename completes
    // so the new recording shows up in the conversations list.
    Future.delayed(const Duration(seconds: 1), () {
      if (!_isCurrent(generation)) return;
      localRecordingsProvider?.refresh();
    });

    // Wals
    try {
      final syncs = ServiceManager.instance().wal.getSyncs();
      syncs.setDevice(null);
      syncs.flashPage.setDevice(null);
    } catch (_) {
      // Tests and early construction may not have WAL ready.
    }

    if (!_isCurrent(generation)) return;

    PlatformManager.instance.crashReporter.logInfo('Omi Device Disconnected');

    unawaited(_trackDeviceDisconnected(disconnectedDeviceId, generation));
    BatteryWidgetService().updateBatteryInfo(
      deviceName: SharedPreferencesUtil().deviceName,
      batteryLevel: -1,
      deviceType: 'omi',
      isConnected: false,
    );

    // #3328: do not create a user-facing disconnect / "wear your Omi" push.
    // Onboard storage keeps recording across BLE drops; backend daily wear
    // reminder is also off.

    // Notify interactive device onboarding of disconnect
    captureProvider?.deviceOnboardingProvider?.onDeviceDisconnected();

    // Re-evaluate sync health while the app is open: a link drop is not a
    // stall by itself (#3328), but the evaluation keeps the persisted silence
    // age and the Needs attention row current after any transport change.
    SyncHealthWatchdog.instance.evaluateSyncHealth();
  }

  void _notifyCaptureLinkLost(String? deviceId) {
    final intentional = deviceId != null && _intentionalDisconnectDevices.contains(deviceId.toUpperCase());
    if (!intentional && deviceId != null && BleBridge.instance.preservesCaptureIntent(deviceId)) {
      captureProvider?.pendantLinkInterrupted();
      return;
    }
    captureProvider?.updateRecordingDevice(null,
        reconnectDeviceId: !intentional &&
                deviceId != null &&
                !SyncWakeScope.syncOnly &&
                BleBridge.instance.allowsRecordingReconnect(deviceId)
            ? deviceId
            : null);
  }

  /// Emits the enriched Device Disconnected analytics event with the reason
  /// native persisted for this disconnect. Both platforms persist the event
  /// before notifying Dart, so the freshest history entry is the one that
  /// triggered this callback; diagnostics are best-effort and degrade to
  /// `unknown` when the read fails (non-BLE devices, early teardown).
  Future<void> _trackDeviceDisconnected(String? deviceId, int generation) async {
    BleDisconnectEvent? latest;
    if (deviceId != null && deviceId.isNotEmpty) {
      try {
        final diagnostics = await _bleDiagnosticsLoader(deviceId);
        if (!_isCurrent(generation)) return;
        final history = diagnostics.disconnectHistory;
        if (history.isNotEmpty) latest = history.last;
      } catch (_) {
        if (!_isCurrent(generation)) return;
        // Native diagnostics are best-effort; emit without reason detail.
      }
    }
    if (!_isCurrent(generation)) return;
    PlatformManager.instance.analytics.deviceDisconnected(
      reason: latest?.reason,
      reasonCode: latest?.reasonCode,
      appState: latest?.appState,
    );
  }

  Future<(String, bool, String, Map)> shouldUpdateFirmware() async {
    if (pairedDevice == null || connectedDevice == null) {
      return ('No paired device is connected', false, '', {});
    }

    var device = pairedDevice!;
    if (device.firmwareRevision.isEmpty) {
      // BLE read of the firmware-revision characteristic failed. Skip the
      // upgrade check rather than asking the backend what's "newer than
      // unknown" — that path returns a misleading legacy version.
      return ('Unable to determine current firmware version', false, '', {});
    }
    var latestFirmwareDetails = await getLatestFirmwareVersion(
          deviceModelNumber: device.modelNumber,
          firmwareRevision: device.firmwareRevision,
          hardwareRevision: device.hardwareRevision,
          manufacturerName: device.manufacturerName,
          serialNumber: device.serialNumber,
          bootloaderSha256: await readConnectedBootloaderSha256(device.id),
          // The OpenGlass update page tells "nothing newer" from a check that failed.
          noNewerAsUpToDate: _isOmiGlassDevice,
        ) ??
        {};

    var (message, hasUpdate, version) = await DeviceUtils.shouldUpdateFirmware(
      currentFirmware: device.firmwareRevision,
      latestFirmwareDetails: latestFirmwareDetails,
    );
    if (hasUpdate && await FirmwareUpdateHold.heldFor(device, version)) hasUpdate = false;
    return (message, hasUpdate, version, latestFirmwareDetails);
  }

  void _onDeviceConnected(BtDevice device, int generation) async {
    final syncOnly = SyncWakeScope.syncOnly;
    Logger.debug('_onConnected inside: $connectedDevice');
    if (!_isCurrent(generation)) return;
    final deviceSetup = setConnectedDevice(device);
    final batterySession = _batterySession;
    final connectionSession = _firmwareUpdateCheckSessionGuard.capture();
    await deviceSetup;
    if (!_isCurrent(generation)) return;
    if (connectionSession == null || !_isCurrentDeviceSession(connectionSession)) {
      Logger.debug('Discarding device setup continuation from a stale connection session');
      return;
    }
    // A readoption's authorization is only as fresh as its last check: device
    // setup awaits BLE work, and a pairing persisted during that window (an
    // input picker seeding another microphone) must not get battery, capture,
    // and WAL side effects started for the retired pairing.
    if (_readoptPairMovedOn(device.id)) {
      Logger.debug('Discarding device setup continuation of ${device.id}: pairing moved on during setup');
      return;
    }

    final normalizedDevice = pairedDevice ?? device;
    if (PendantAbsence.isPendant(normalizedDevice)) {
      PendantAbsence.instance.recordConnection(SharedPreferencesUtil().uid);
    }
    if (captureProvider != null) {
      captureProvider?.updateRecordingDevice(normalizedDevice);
    }

    await refreshOfflineStorageCapability();
    if (!_isCurrentBatterySession(generation, batterySession, device.id)) return;
    setIsConnected(true);
    unawaited(_lastSeen.refreshWhileConnected(device.id));
    // A live link is sync-activity evidence for the stall watchdog: the
    // pendant (re)connecting means retrieval can proceed (#15501).
    SyncHealthWatchdog.instance.recordSyncActivity(source: 'device_connected');

    // Read initial battery level
    _beginBatteryDisplay(device.id, batterySession);
    int currentLevel = await _retrieveBatteryLevel(device.id);
    if (!_isCurrentBatterySession(generation, batterySession, device.id)) return;
    if (_readoptPairMovedOn(device.id)) {
      Logger.debug('Discarding readoption of ${device.id}: pairing moved on before side effects');
      return;
    }
    if (currentLevel >= 0 && currentLevel <= 100) {
      _batteryDisplay.onSample(currentLevel, charging: isCharging, opening: true);
      _updateBatteryLevel(currentLevel);
      _noteBatteryDisplay();
    }

    // Anchor the charge-start edge before subscribing to battery so a
    // subscribe snapshot is a sample after the edge, not a stale cache.
    await initiateChargingStatusListener(allowCaptureResume: !syncOnly);
    if (!_isCurrentBatterySession(generation, batterySession, device.id)) return;
    await initiateBleBatteryListener();
    if (!_isCurrentBatterySession(generation, batterySession, device.id)) return;
    if (batteryLevel != -1 && batteryLevel < 20) {
      _hasLowBatteryAlerted = false;
    }
    updateConnectingStatus(false);
    await captureProvider?.streamDeviceRecording(device: normalizedDevice);
    if (!_isCurrent(generation)) return;
    if (_isCurrentBatterySession(generation, batterySession, device.id)) {
      _startedDeviceId = device.id;
      notifyListeners();
    }

    await getDeviceInfo();
    if (!_isCurrent(generation)) return;
    if (_readoptPairMovedOn(device.id)) {
      Logger.debug('Discarding readoption of ${device.id}: pairing moved on before final publication');
      return;
    }
    SharedPreferencesUtil().deviceName = device.name;

    // getDeviceInfo() may have reclassified the discovery object — an Omi-typed
    // Glass unit becomes DeviceType.openglass once hasImageStream is read. Push
    // the capability-normalized paired device so consumers of the recording
    // device (e.g. the Omi button-actions gate) see the same identity as
    // pairedDevice instead of the raw advertising-time object.
    final normalizedPairedDevice = pairedDevice ?? normalizedDevice;
    if (captureProvider != null) {
      captureProvider?.updateRecordingDevice(normalizedPairedDevice);
    }

    // Wals — pass the firmware resolved by getDeviceInfo() above so background
    // discovery routes ring-buffer devices correctly; `device` here is the raw
    // connect object whose firmwareRevision is often still 'Unknown'.
    // Use the admitted connect token, never a fresh `_sessionGeneration` read:
    // recapturing here would attach WAL drain and wake the coordinator into
    // the session that replaced this connect.
    if (!_isCurrent(generation) || _admittedConnectGeneration != generation) return;
    final syncs = ServiceManager.instance().wal.getSyncs();
    syncs.setDevice(device, firmwareVersion: currentFirmwareVersion);
    syncs.flashPage.setDevice(device);

    // Device connection and inventory are a recovery wake, even when the
    // home page is not mounted. The coordinator serializes it with every
    // other foreground trigger and applies the auto-sync preference itself.
    unawaited(RecordingTransferCoordinator.instance.wake(WakeTrigger.deviceConnected));

    // Auto-sync: check if device has offline files
    unawaited(_checkAndStartAutoSync(device, generation));
    if (pairedDevice != null) unawaited(DeviceHealthTelemetry.maybeEmit(pairedDevice!));
    final healthDevice = pairedDevice;
    _deviceHealthTimer ??= Timer.periodic(const Duration(hours: 1), (_) {
      if (!_isCurrent(generation)) return;
      final current = pairedDevice ?? healthDevice;
      if (current != null) unawaited(DeviceHealthTelemetry.maybeEmit(current));
    });

    notifyListeners();

    // Check firmware updates
    _checkFirmwareUpdates(generation);

    if (Platform.isAndroid) {
      unawaited(_ensureCompanionAssociation(device, generation));
    }

    onDeviceConnected?.call(device);

    // Notify interactive device onboarding of reconnect
    captureProvider?.deviceOnboardingProvider?.onDeviceReconnected();
  }

  Future<void> _checkAndStartAutoSync(BtDevice device, int generation) async {
    if (!_isCurrent(generation)) return;
    try {
      // Use firmware version as the reliable signal for multi-file support
      // Read from pairedDevice which has firmwareRevision populated by getDeviceInfo()
      final fwVersion = pairedDevice?.firmwareRevision ?? device.firmwareRevision;
      final protocol = RingProtocol.storageProtocolForFirmware(fwVersion);
      supportsMultiFileSync =
          protocol == DeviceStorageProtocol.multiFile || protocol == DeviceStorageProtocol.ringBuffer;
      SharedPreferencesUtil().deviceSupportsMultiFileSync = supportsMultiFileSync;
      notifyListeners();

      if (!supportsMultiFileSync) return;

      var connection = await ServiceManager.instance().device.ensureConnection(device.id);
      if (!_isCurrent(generation)) return;
      if (connection == null) return;

      // fw >= 3.0.20 speaks the ring-buffer protocol; auto-detect via the 16-byte
      // ring status read instead of the multi-file file-list endpoint (which the
      // ring firmware no longer serves).
      if (protocol == DeviceStorageProtocol.ringBuffer) {
        final ringStatus = await connection.getRingStatus();
        if (!_isCurrent(generation)) return;
        final info = connection.lastRingInfo;
        final coherent = _coherentRingStatus(ringStatus, info);
        if (coherent != null) {
          _ringStatus = coherent;
          notifyListeners();
        }
        if (coherent == null || coherent.unreadPackets <= 0) return;
        RecordingTransferCoordinator.instance.wakeRingFromBle(device.id);
        Logger.debug(
          'DeviceProvider: Ring auto-sync detected ${coherent.unreadPackets} unread packets (${coherent.usedBytes} bytes)',
        );
        onOfflineDataDetected?.call(device, coherent.unreadPackets, coherent.usedBytes);
        return;
      }

      final status = await connection.getStorageFileStats();
      if (!_isCurrent(generation)) return;
      if (status == null || status.fileCount == 0) return;

      Logger.debug('DeviceProvider: Auto-sync detected ${status.fileCount} files (${status.totalUsedBytes} bytes)');
      onOfflineDataDetected?.call(device, status.fileCount, status.totalUsedBytes);
    } catch (e) {
      if (!_isCurrent(generation)) return;
      Logger.debug('DeviceProvider: Auto-sync check failed: $e');
    }
  }

  /// Refresh the on-device ring-buffer storage snapshot for the storage-usage
  /// indicator. No-op on firmware < 3.0.20 (the ring protocol isn't served) or
  /// when there's no active connection. Safe to call from UI (e.g. on page open).
  Future<void> refreshRingStorageStatus() async {
    final generation = _sessionGeneration;
    try {
      final fwVersion = pairedDevice?.firmwareRevision ?? connectedDevice?.firmwareRevision;
      if (!WalSyncs.isRingBufferFirmware(fwVersion)) return;
      final deviceId = pairedDevice?.id ?? connectedDevice?.id;
      if (deviceId == null) return;
      final connection = await ServiceManager.instance().device.ensureConnection(deviceId);
      if (!_isCurrent(generation)) return;
      if (connection == null) return;
      final info = await connection.getRingInfo();
      if (!_isCurrent(generation)) return;
      final status = await connection.getRingStatus();
      if (!_isCurrent(generation)) return;
      final coherent = _coherentRingStatus(status, info ?? connection.lastRingInfo);
      if (coherent != null) {
        _ringStatus = coherent;
        notifyListeners();
      }
    } catch (e) {
      if (!_isCurrent(generation)) return;
      Logger.debug('DeviceProvider: refreshRingStorageStatus failed: $e');
    }
  }

  static RingStatus? _coherentRingStatus(RingStatus? status, RingInfo? info) {
    if (info == null) return status;
    final pkt = info.packetSize > 0 ? info.packetSize : 444;
    final infoUnread = info.unreadPackets;
    final infoFree = (info.capacityPackets - infoUnread).clamp(0, info.capacityPackets) * pkt;
    if (status == null) {
      return RingStatus(usedBytes: infoUnread * pkt, unreadPackets: infoUnread, freeBytes: infoFree, rtcValid: 0);
    }
    final free = status.freeBytes > 0 ? status.freeBytes : infoFree;
    return RingStatus(
      usedBytes: status.usedBytes,
      unreadPackets: status.unreadPackets,
      freeBytes: free,
      rtcValid: status.rtcValid,
    );
  }

  Future<void> _ensureCompanionAssociation(BtDevice device, int generation) async {
    if (!_isCurrent(generation)) return;
    try {
      if (SharedPreferencesUtil().companionAssociationPrompted) return;
      if (await BleHostApi().hasCompanionDeviceAssociation()) return;
      if (!_isCurrent(generation)) return;
      final ctx = globalNavigatorKey.currentContext;
      if (ctx == null || !ctx.mounted) return;
      SharedPreferencesUtil().companionAssociationPrompted = true;
      await showOmiAlert(
        ctx,
        title: ctx.l10n.improveConnectionTitle,
        message: ctx.l10n.improveConnectionContent,
        okLabel: ctx.l10n.improveConnectionAction,
      );
    } catch (e) {
      if (!_isCurrent(generation)) return;
      Logger.debug('CompanionDevice association check failed: $e');
    }
  }

  void _handleDeviceConnected(String deviceId, int generation, {bool requirePersistedPair = false}) async {
    if (!_isCurrent(generation) || !ServiceManager.instance().device.canAutoReconnectDevice(deviceId)) return;
    _admittedConnectGeneration = generation;
    var connection = await ServiceManager.instance().device.ensureConnection(deviceId);
    if (!_isCurrent(generation) || !ServiceManager.instance().device.canAutoReconnectDevice(deviceId)) return;
    if (connection == null) {
      return;
    }
    // A readoption authorized the persisted pairing at probe time, but this
    // admission waited on DeviceService: pairing may have moved on (an input
    // picker persisting a different microphone) and publishing the old device
    // would overwrite that choice in preferences and start its side effects.
    if ((requirePersistedPair || _readoptExpectedPair == deviceId) && SharedPreferencesUtil().btDevice.id != deviceId) {
      Logger.debug('Discarding readoption of $deviceId: pairing moved on before admission');
      return;
    }
    // One admission per physical connect: overlapping connected events (a
    // native connect still initializing, a resume reconcile) must not run
    // connect side effects twice.
    final link = (connection, connection.connectionEpoch);
    if (_admittedLink == link) return;
    _admittedLink = link;
    _onDeviceConnected(connection.device, generation);
  }

  void _checkFirmwareUpdates(int generation) async {
    if (!_isCurrent(generation)) return;
    if (!_allowsFirmwareUpdateForPairedDevice) {
      _havingNewFirmware = false;
      _firmwareUpdatePromptCoordinator.clearAvailableVersion(invalidateDeferral: true);
      return;
    }
    final checkSession = _firmwareUpdateCheckSessionGuard.capture();
    if (checkSession == null || !_isCurrentFirmwareCheckSession(checkSession)) {
      return;
    }
    if (_isFirmwareUpdateInProgress ||
        (_checkingFirmwareSession != null && _firmwareUpdateCheckSessionGuard.isCurrent(_checkingFirmwareSession!))) {
      return;
    }

    _checkingFirmwareSession = checkSession;
    try {
      final hasUpdate = await checkFirmwareUpdates(session: checkSession, generation: generation);
      if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) {
        Logger.debug('Discarding firmware update prompt from a stale device session');
        return;
      }

      // Show firmware update dialog if needed
      if (hasUpdate && _havingNewFirmware) {
        // Use a small delay to ensure the UI is ready
        Future.delayed(const Duration(milliseconds: 500), () {
          if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) return;
          final context = globalNavigatorKey.currentContext;
          if (context != null && context.mounted) {
            showFirmwareUpdateDialog(context);
          }
        });
      }
    } finally {
      if (identical(_checkingFirmwareSession, checkSession)) {
        _checkingFirmwareSession = null;
      }
    }
  }

  bool _isCurrentFirmwareCheckSession(FirmwareUpdateCheckSession session) {
    return _isCurrentDeviceSession(session) && isConnected;
  }

  bool _isCurrentDeviceSession(FirmwareUpdateCheckSession session) {
    return _firmwareUpdateCheckSessionGuard.isCurrent(session) &&
        connectedDevice?.id == session.deviceId &&
        pairedDevice?.id == session.deviceId;
  }

  bool get _isOmiGlassDevice => FirmwareUpdateBuildPolicy.current.isOpenGlassDevice(pairedDevice);

  bool get _allowsFirmwareUpdateForPairedDevice =>
      FirmwareUpdateBuildPolicy.current.allowsFirmwareUpdateForDevice(pairedDevice);

  Future<bool> checkFirmwareUpdates({FirmwareUpdateCheckSession? session, int? generation}) async {
    generation ??= _sessionGeneration;
    if (!_isCurrent(generation)) return false;
    final checkSession = session ?? _firmwareUpdateCheckSessionGuard.capture();
    if (checkSession == null || !_isCurrentFirmwareCheckSession(checkSession)) {
      return false;
    }
    if (!_allowsFirmwareUpdateForPairedDevice) {
      _havingNewFirmware = false;
      _firmwareUpdatePromptCoordinator.clearAvailableVersion(invalidateDeferral: true);
      return false;
    }
    int retryCount = 0;
    const maxRetries = 3;
    const retryDelay = Duration(seconds: 3);

    while (retryCount < maxRetries) {
      if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) {
        return false;
      }
      try {
        var (message, hasUpdate, version, firmwareDetails) = await shouldUpdateFirmware();
        if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) {
          Logger.debug('Discarding firmware update result from a stale device session');
          return false;
        }

        final latestFirmwareVersion = version.isNotEmpty ? version : message;
        Map<String, dynamic>? latestOmiGlassFirmwareDetails;

        // For OmiGlass devices, populate the firmware details for the OTA UI
        if (_isOmiGlassDevice && DeviceUtils.isNoNewerFirmware(firmwareDetails)) {
          latestOmiGlassFirmwareDetails = DeviceUtils.firmwareNoNewer;
        } else if (_isOmiGlassDevice && firmwareDetails.isNotEmpty) {
          // Map backend response to OmiGlass OTA UI expected format
          final versionStr = firmwareDetails['version']?.toString() ?? '';
          final cleanVersion = versionStr.startsWith('v') ? versionStr.substring(1) : versionStr;
          final changelog = firmwareDetails['changelog'];
          final changelogStr = changelog is List ? changelog.join('\n') : (changelog?.toString() ?? '');

          latestOmiGlassFirmwareDetails = {
            'version': cleanVersion,
            'download_url': firmwareDetails['zip_url'] ?? '',
            'changelog': changelogStr,
          };
        }

        // Fetch latest stable version for rollback comparison
        String? latestStableFirmwareVersion;
        String latestStableFirmwareMinVersion = '';
        try {
          var stableDetails = await getStableFirmwareVersion(
                  deviceModelNumber: pairedDevice?.modelNumber ?? '',
                  bootloaderSha256: await readConnectedBootloaderSha256(pairedDevice?.id ?? '')) ??
              {};
          if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) {
            Logger.debug('Discarding stable firmware result from a stale device session');
            return false;
          }
          latestStableFirmwareVersion = DeviceUtils.normalizeFirmwareVersion(stableDetails['version']);
          latestStableFirmwareMinVersion = stableDetails['min_version']?.toString() ?? '';
        } catch (e) {
          if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) {
            Logger.debug('Discarding firmware update result from a stale device session');
            return false;
          }
          Logger.debug('Error fetching stable firmware version: $e');
        }

        if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) {
          return false;
        }
        _havingNewFirmware = hasUpdate;
        _latestFirmwareVersion = latestFirmwareVersion;
        if (hasUpdate) {
          _firmwareUpdatePromptCoordinator.setAvailableVersion(latestFirmwareVersion);
        } else {
          _firmwareUpdatePromptCoordinator.clearAvailableVersion();
        }
        if (latestOmiGlassFirmwareDetails != null) {
          _latestOmiGlassFirmwareDetails = latestOmiGlassFirmwareDetails;
        }
        if (latestStableFirmwareVersion != null) {
          _latestStableFirmwareVersion = latestStableFirmwareVersion;
          _latestStableFirmwareMinVersion = latestStableFirmwareMinVersion;
        }
        notifyListeners();
        return hasUpdate;
      } catch (e) {
        if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) {
          Logger.debug('Discarding firmware check failure from a stale device session');
          return false;
        }
        retryCount++;
        Logger.debug('Error checking firmware update (attempt $retryCount): $e');

        if (retryCount == maxRetries) {
          Logger.debug('Max retries reached, giving up');
          _havingNewFirmware = false;
          _firmwareUpdatePromptCoordinator.clearAvailableVersion();
          notifyListeners();
          return false;
        }

        await Future.delayed(retryDelay);
        if (!_isCurrent(generation) || !_isCurrentFirmwareCheckSession(checkSession)) {
          return false;
        }
      }
    }
    return false;
  }

  // Track if user is currently viewing a firmware update page
  bool _isOnFirmwareUpdatePage = false;
  void setOnFirmwareUpdatePage(bool value) {
    _isOnFirmwareUpdatePage = value;
    if (value) {
      _firmwareUpdatePromptCoordinator.invalidatePresentation();
    }
  }

  void showFirmwareUpdateDialog(BuildContext context) {
    // First-run launch: pairing and the first conversation come first; the next launch prompts.
    if (FirstRunLaunch.deferred) return;
    if (!_allowsFirmwareUpdateForPairedDevice ||
        !_havingNewFirmware ||
        !SharedPreferencesUtil().showFirmwareUpdateDialog ||
        _isFirmwareUpdateInProgress ||
        _isOnFirmwareUpdatePage) {
      return;
    }

    final prompt = _firmwareUpdatePromptCoordinator.beginPresentation();
    if (prompt == null) return;

    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (dialogContext) {
        final route = ModalRoute.of(dialogContext);
        final navigator = Navigator.of(dialogContext);
        _firmwareUpdatePromptCoordinator.attachDismissal(prompt, () {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (!dialogContext.mounted || route == null || !route.isActive) return;
            if (route.isCurrent) {
              navigator.pop();
            } else {
              navigator.removeRoute(route);
            }
          });
        });

        return ConfirmationDialog(
          title: dialogContext.l10n.firmwareUpdateAvailable,
          description: dialogContext.l10n.firmwareUpdateAvailableDescription(_latestFirmwareVersion),
          confirmText: dialogContext.l10n.update,
          cancelText: dialogContext.l10n.later,
          onConfirm: () {
            if (!_firmwareUpdatePromptCoordinator.accept(prompt)) return;
            Logger.info('Firmware update prompt accepted');
            setFirmwareUpdateInProgress(true);
            if (_isOmiGlassDevice) {
              navigator.push(
                omiPageRoute(
                  fullWindow: true,
                  builder: (context) =>
                      OmiGlassOtaUpdate(device: pairedDevice, latestFirmwareDetails: _latestOmiGlassFirmwareDetails),
                ),
              );
            } else {
              navigator.push(
                omiPageRoute(fullWindow: true, builder: (context) => FirmwareUpdate(device: pairedDevice)),
              );
            }
          },
          onCancel: () {
            if (_firmwareUpdatePromptCoordinator.defer(prompt)) {
              Logger.info('Firmware update prompt deferred by user');
            }
          },
        );
      },
    ).whenComplete(() {
      _firmwareUpdatePromptCoordinator.complete(prompt);
    });
  }

  void _resetOfflineStorageCapability() {
    _offlineStorageCheck = null;
    _offlineStorageCapability = OfflineStorageCapability.unverified;
  }

  Future<OfflineStorageCapability> _readOfflineStorageCapability(String deviceId) async {
    try {
      final connection = await _deviceInfoConnectionLoader(deviceId);
      return await connection?.probeOfflineStorageCapability() ?? OfflineStorageCapability.unverified;
    } catch (error) {
      Logger.debug('Device storage check failed: $error');
      return OfflineStorageCapability.unverified;
    }
  }

  Future<void> refreshOfflineStorageCapability() {
    final device = connectedDevice;
    if (_isDisposed || device == null) return Future<void>.value();
    final activeCheck = _offlineStorageCheck;
    if (activeCheck != null) return activeCheck;

    // Link and account resets retire the pending check, even on reconnect to
    // the same device. Concurrent consumers share the one characteristic read.
    late final Future<void> check;
    check = _readOfflineStorageCapability(device.id).then((capability) {
      if (!identical(_offlineStorageCheck, check)) return;
      _offlineStorageCheck = null;
      if (_isDisposed || connectedDevice?.id != device.id) return;
      _offlineStorageCapability = capability;
      notifyListeners();
    });
    return _offlineStorageCheck = check;
  }

  /// Readopts a service link native already holds while the mirror shows the
  /// persisted pairing disconnected. The reconciler authorizes this at probe
  /// time — and arms the pairing constraint before the link forms — so every
  /// admission for this device revalidates the persisted pairing at admission
  /// and through the publication continuation.
  void readoptServiceLink(String deviceId) {
    if (_isDisposed) return;
    _readoptExpectedPair = deviceId;
    final generation = _sessionGeneration;
    _disconnectDebouncer.cancel();
    _connectDebouncer.run(() {
      if (!_isCurrent(generation)) return;
      _handleDeviceConnected(deviceId, generation, requirePersistedPair: true);
    });
  }

  /// Arms the readoption pairing constraint for [deviceId] before the link
  /// starts forming: whichever connected event queues the admission — the
  /// transport's own event or the reconciler's — it must still match the
  /// persisted pairing when it and its continuation run.
  void armReadoptPairConstraint(String deviceId) {
    if (_isDisposed) return;
    _readoptExpectedPair = deviceId;
  }

  @override
  void onDeviceConnectionStateChanged(String deviceId, DeviceConnectionState state) async {
    Logger.debug("provider > device connection state changed...$deviceId...$state...${connectedDevice?.id}");
    final generation = _sessionGeneration;
    switch (state) {
      case DeviceConnectionState.connected:
        _disconnectDebouncer.cancel();
        _connectDebouncer.run(() {
          if (!_isCurrent(generation)) return;
          _handleDeviceConnected(deviceId, generation);
        });
        break;
      case DeviceConnectionState.connecting:
        break;
      case DeviceConnectionState.disconnected:
        _connectDebouncer.cancel();
        // Check if this is the paired device or currently connected device
        // Coz connectedDevice and pairedDevice are the same but connectedDevice becomes null after disconnect
        if (deviceId == connectedDevice?.id || deviceId == pairedDevice?.id) {
          // Record when the live pendant link ended, before any UI debounce.
          if (connectedDevice?.id == deviceId) _recordPendantLoss();
          // Capture sees the loss before a sub-500ms reconnect can cancel the
          // UI debounce. Native published its reason before this callback.
          _notifyCaptureLinkLost(deviceId);
          // Invalidate immediately, before disconnect UI/capture work is debounced.
          _resetBatteryState();
          _resetOfflineStorageCapability();
          _startedDeviceId = null;
          notifyListeners();
          _disconnectDebouncer.run(() {
            if (!_isCurrent(generation)) return;
            onDeviceDisconnected(captureLinkAlreadyHandled: true);
          });
        }
        break;
    }
  }

  @override
  void onDevices(List<BtDevice> devices) async {}

  @override
  void onStatusChanged(DeviceServiceStatus status) {}

  Future<void> prepareDFU(String targetId) async {
    if (!FirmwareUpdateBuildPolicy.current.allowsOmiFirmwareUpdate) return;
    if (targetId.isEmpty || !isConnected || connectedDevice?.id != targetId) {
      throw StateError('Firmware target is no longer connected');
    }
    setFirmwareUpdateInProgress(true);
    await ServiceManager.instance().device.disconnectDevice(targetId, requireNativeRelease: true);
  }

  // Reset firmware update state when update completes or fails
  void resetFirmwareUpdateState() {
    _isFirmwareUpdateInProgress = false;
    ServiceManager.instance().device.reconnectPaused = false;
    unawaited(ServiceManager.instance().device.reconnectSavedDevice('resume'));
    notifyListeners();
  }

  // Set firmware update state when starting an update
  void setFirmwareUpdateInProgress(bool inProgress) {
    _isFirmwareUpdateInProgress = inProgress;
    ServiceManager.instance().device.reconnectPaused = inProgress;
    if (inProgress) {
      _firmwareUpdatePromptCoordinator.invalidatePresentation();
    }
    notifyListeners();
  }
}

class _DiscoveryLifecycleObserver with WidgetsBindingObserver {
  _DiscoveryLifecycleObserver(this._onState);

  final void Function(AppLifecycleState state) _onState;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _onState(state);
}
