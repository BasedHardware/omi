import 'dart:async';

import 'package:flutter/material.dart';
import 'package:omi/pages/phone_calls/phone_calls_feature.dart';
import 'package:omi/pages/settings/phone_call_settings_page.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/conversation_detail/maps_util.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/settings/device/bee_audio_key_page.dart';
import 'package:omi/pages/settings/device/device_catching_up_card.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/pages/conversations/sync_pending_work.dart';
import 'package:omi/pages/home/firmware_update.dart';
import 'package:omi/pages/home/omiglass_ota_update.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/settings/device/device_control_sheets.dart';
import 'package:omi/pages/settings/device/device_info_groups.dart';
import 'package:omi/pages/settings/device/device_last_seen_card.dart';
import 'package:omi/pages/settings/device/device_live_sections.dart';
import 'package:omi/pages/settings/device/first_charge_battery_sheet.dart';
import 'package:omi/pages/settings/device/heard_today.dart';
import 'package:omi/pages/episodes/episode_presentation.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:omi/pages/settings/device/device_page_header.dart';
import 'package:omi/pages/settings/device_diagnostics.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/rayban_meta_connection.dart';
import 'package:omi/services/capture/pendant_button_mapping.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/help_articles.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/firmware_update_build_policy.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/platform/platform_service.dart';

/// The one device page: status, controls, sync, firmware, device information and Forget Device.
///
/// Canonical implementation. It is reached from the Settings drawer, the capture "connect" flow,
/// the home-screen quick action, and (through the `ConnectedDevice` alias in
/// `pages/home/device.dart`) the header battery pill.
class DeviceSettings extends StatefulWidget {
  const DeviceSettings({super.key, this.pendingWork, this.openMap = MapsUtil.launchMap});

  /// Defaults to the same shared server view used by Home and the bell.
  final PendingWorkStore? pendingWork;

  /// Opens the phone's map app at the last seen location.
  final void Function(double latitude, double longitude) openMap;

  @override
  State<DeviceSettings> createState() => _DeviceSettingsState();
}

/// [Provider.of] for a provider the page can live without (streaming metrics, pending sync).
T? _maybeProvider<T>(BuildContext context, {bool listen = true}) {
  try {
    return Provider.of<T>(context, listen: listen);
  } on ProviderNotFoundException {
    return null;
  }
}

class _DeviceSettingsState extends State<DeviceSettings> {
  static const Duration _findDeviceRequestTimeout = Duration(seconds: 30);

  CaptureProvider? _captureProvider;

  PendingWorkStore get _pendingWork => widget.pendingWork ?? PendingWorkStore.instance;

  double? _dimRatio;
  double? _micGain;
  Timer? _preview;

  bool _isFindingDevice = false;

  bool _autoSyncOfflineRecordings = SharedPreferencesUtil().autoSyncOfflineRecordings;
  bool _savedToCustomStt = SharedPreferencesUtil().savedRecordingsToCustomStt;
  bool _savedTranscriptsToOmi = SharedPreferencesUtil().savedRecordingsTranscriptsToOmi;
  bool _syncAlertsEnabled = SharedPreferencesUtil().syncAlertsEnabled;
  bool _omiButtonActionsEnabled = SharedPreferencesUtil().omiButtonActionsEnabled;

  Future<String>? _rayBanMetaCameraStatusFuture;
  String? _rayBanMetaCameraStatusDeviceId;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (!mounted) return;
      unawaited(_pendingWork.refresh());
      // Register for streaming metrics right away, so an early unmount cannot race the
      // async device-info fetch below and leak the listener.
      _captureProvider = _maybeProvider<CaptureProvider>(context, listen: false);
      _captureProvider?.addMetricsListener();
      await context.read<DeviceProvider>().getDeviceInfo();
      if (!mounted) return;
      _loadDeviceFeatures();
    });
  }

  @override
  void dispose() {
    _captureProvider?.removeMetricsListener();
    _preview?.cancel();
    super.dispose();
  }

  // Device features: LED dimming and mic gain.

  Future<void> _loadDeviceFeatures() async {
    final deviceProvider = context.read<DeviceProvider>();
    // BtDevice.empty() (id '') is the nothing-remembered sentinel, not a device to connect to.
    if (!deviceProvider.isConnected || (deviceProvider.pairedDevice?.id.isEmpty ?? true)) return;
    final connection = await ServiceManager.instance().device.ensureConnection(deviceProvider.pairedDevice!.id);
    if (connection == null) return;
    final features = await connection.getFeatures();
    final ratio = (features & OmiFeatures.ledDimming) != 0 ? await connection.getLedDimRatio() : null;
    final gain = (features & OmiFeatures.micGain) != 0 ? await connection.getMicGain() : null;
    if (!mounted) return;
    setState(() {
      _dimRatio = ratio?.toDouble();
      _micGain = gain?.toDouble();
    });
  }

  Future<double?> _writeLevel(double value, {required bool brightness, bool preview = false}) async {
    final deviceId = context.read<DeviceProvider>().pairedDevice?.id;
    var attemptedWrite = false;
    var reportedError = false;
    int? actual;
    try {
      final connection = deviceId == null ? null : await ServiceManager.instance().device.ensureConnection(deviceId);
      if (connection != null) {
        attemptedWrite = true;
        if (brightness) {
          await connection.setLedDimRatio(value.round());
          if (!preview) actual = await connection.getLedDimRatio() ?? await connection.getLedDimRatio();
        } else {
          await connection.setMicGain(value.round());
          if (!preview) actual = await connection.getMicGain() ?? await connection.getMicGain();
        }
      }
    } catch (_) {
      if (!preview && mounted) {
        reportedError = true;
        OmiFeedback.error(context, context.l10n.failedToSaveCheckConnection);
      }
    }
    if (preview || !mounted) return null;
    if (!reportedError && actual != value.round()) {
      OmiFeedback.error(context, context.l10n.failedToSaveCheckConnection);
    }
    if (actual != null) {
      setState(() {
        if (brightness) {
          _dimRatio = actual!.toDouble();
        } else {
          _micGain = actual!.toDouble();
        }
      });
      return actual.toDouble();
    }
    if (attemptedWrite) {
      // The write may have landed before the link dropped; clear the stale reading instead of restoring it.
      setState(() {
        if (brightness) {
          _dimRatio = null;
        } else {
          _micGain = null;
        }
      });
      return null;
    }
    return brightness ? _dimRatio : _micGain;
  }

  void _showLevelSheet({required bool brightness}) {
    final show = brightness ? showLedBrightnessSheet : showMicGainSheet;
    show(
      context,
      initial: (brightness ? _dimRatio : _micGain)!,
      onChanged: (value) {
        if (!(_preview?.isActive ?? false)) {
          _preview =
              Timer(const Duration(milliseconds: 300), () => _writeLevel(value, brightness: brightness, preview: true));
        }
      },
      onChangeEnd: (value) {
        _preview?.cancel();
        return _writeLevel(value, brightness: brightness);
      },
    );
  }

  String _doubleTapActionLabel(int action) {
    switch (action) {
      case 1:
        return context.l10n.deviceOnboardingMuteUnmute;
      case 2:
        return context.l10n.starConversation;
      case 3:
        return context.l10n.doubleTapAskOmi;
      default:
        return context.l10n.endConversation;
    }
  }

  Future<void> _pickDoubleTapAction() async {
    final prefs = SharedPreferencesUtil();
    final action = await showDoubleTapActionSheet(context, current: prefs.doubleTapAction);
    if (action == null || !mounted) return;
    final next = PendantButtonMapping.fromDoubleTapPreset(action);
    if (prefs.pendantButtonMapping.askGesture != next.askGesture) {
      _maybeProvider<CaptureProvider>(context, listen: false)?.cancelActiveVoiceSession();
    }
    await prefs.savePendantButtonMapping(next);
    if (mounted) setState(() {});
  }

  Future<void> _findDevice(DeviceProvider provider) async {
    if (_isFindingDevice) return;
    setState(() => _isFindingDevice = true);

    var found = false;
    try {
      found = await provider.findDevice().timeout(_findDeviceRequestTimeout);
    } catch (e) {
      Logger.debug('DeviceSettings: Find-device request failed: $e');
    } finally {
      if (mounted) setState(() => _isFindingDevice = false);
    }

    if (mounted && !found) {
      OmiFeedback.error(
        context,
        context.l10n.anErrorOccurredTryAgain,
        actionLabel: context.l10n.tryAgain,
        onAction: () => _findDevice(provider),
      );
    }
  }

  // Ray-Ban Meta.

  Future<String> _rayBanMetaCameraStatus(DeviceProvider provider) {
    final deviceId = provider.connectedDevice?.id;
    if (_rayBanMetaCameraStatusFuture == null || _rayBanMetaCameraStatusDeviceId != deviceId) {
      _rayBanMetaCameraStatusDeviceId = deviceId;
      _rayBanMetaCameraStatusFuture = () async {
        try {
          if (deviceId == null) return 'unavailable';
          final connection = await ServiceManager.instance().device.ensureConnection(deviceId);
          if (connection is! RayBanMetaDeviceConnection) return 'unavailable';
          return await connection.getCameraPermissionStatus();
        } catch (_) {
          return 'unavailable';
        }
      }();
    }
    return _rayBanMetaCameraStatusFuture!;
  }

  Future<void> _captureRayBanMetaPhoto() async {
    try {
      final deviceId = context.read<DeviceProvider>().connectedDevice?.id;
      if (deviceId == null) return;
      final connection = await ServiceManager.instance().device.ensureConnection(deviceId);
      if (connection is! RayBanMetaDeviceConnection) return;
      final cameraStatus = await connection.getCameraPermissionStatus();
      if (cameraStatus != 'granted') {
        if (mounted) OmiFeedback.info(context, context.l10n.raybanMetaImageCaptureUnavailable);
        return;
      }
      await connection.capturePhoto();
      if (mounted) OmiFeedback.confirm(context, context.l10n.raybanMetaPhotoRequested);
    } catch (e) {
      if (mounted) OmiFeedback.error(context, context.l10n.errorConnectingRayBanMeta(readableError(e)));
    }
  }

  // Firmware, sync and support.

  void _openProductUpdate(DeviceProvider provider) {
    final isOpenGlass = FirmwareUpdateBuildPolicy.current.isOpenGlassDevice(provider.connectedDevice);
    Logger.debug('ProductUpdate: type=${provider.connectedDevice?.type} isOpenGlass=$isOpenGlass');
    routeToPage(
      context,
      isOpenGlass
          ? OmiGlassOtaUpdate(
              device: provider.pairedDevice,
              latestFirmwareDetails: provider.latestOmiGlassFirmwareDetails,
            )
          : FirmwareUpdate(device: provider.pairedDevice),
      fullWindow: true,
    );
  }

  Future<void> _confirmRollback(DeviceProvider provider) async {
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.rollbackConfirmTitle,
      message: context.l10n.rollbackConfirmMessage(provider.latestStableFirmwareVersion),
      confirmLabel: context.l10n.rollBack,
    );
    if (!confirmed || !mounted) return;
    routeToPage(context, FirmwareUpdate(device: provider.pairedDevice, isRollback: true), fullWindow: true);
  }

  Future<void> _openChargingHelp(DeviceProvider provider) async {
    final deviceName = provider.pairedDevice?.name ?? 'DevKit1';
    if (PlatformService.isIntercomSupported) {
      await IntercomManager.instance.displayChargingArticle(deviceName);
      return;
    }
    final uri = HelpArticle.charging(deviceName).url;
    if (await canLaunchUrl(uri)) {
      await launchUrl(uri, mode: LaunchMode.externalApplication);
    }
  }

  /// Drops the link and stops reconnecting to it, but keeps the device set up and saved: for
  /// someone moving between several devices. Undone by connecting again, so it asks nothing.
  Future<void> _disconnectDevice(DeviceProvider provider) async {
    final deviceId = provider.connectedDevice?.id ?? SharedPreferencesUtil().btDevice.id;
    if (deviceId.isEmpty) return;
    provider.markDisconnectIntentional(deviceId);
    try {
      await ServiceManager.instance().device.disconnectDevice(deviceId, userInitiated: true);
    } catch (_) {} // omi-ux-allow: silent-catch -- reconnect is already disarmed; the page shows Disconnected
    provider.setIsConnected(false);
    provider.updateConnectingStatus(false);
    if (!mounted) return;
    OmiFeedback.info(context, context.l10n.disconnected);
  }

  /// The Connect page: every device set up for this app, nearby first, and Pair a New Device. Back
  /// here, the (possibly different) device's info and its LED and mic controls are read again.
  Future<void> _openConnect() async {
    await routeToPage(context, ConnectDevicePage(onConnected: _leaveConnect));
    if (!mounted) return;
    final provider = context.read<DeviceProvider>();
    if (!provider.isConnected) return;
    setState(() {
      _dimRatio = null;
      _micGain = null;
    });
    await provider.getDeviceInfo(forceRefresh: true);
    if (!mounted) return;
    await _loadDeviceFeatures();
  }

  void _leaveConnect() {
    if (mounted && Navigator.of(context).canPop()) omiPop(context);
  }

  // Forget and unpair. Neither can be undone, so both confirm every time (ux-contract §4).

  /// Forgets the active device and [deviceId] (the connected one, should it differ), in the saved
  /// list as well: the pairing screen builds its rows from that list.
  Future<void> _clearStoredDevice(String? deviceId) async {
    final preferences = SharedPreferencesUtil();
    for (final id in {preferences.btDevice.id, deviceId ?? ''}) {
      await preferences.btDeviceForget(id);
    }
    preferences.deviceName = '';
  }

  void _leavePage() {
    if (mounted && Navigator.of(context).canPop()) omiPop(context);
  }

  Future<void> _forgetDevice(DeviceProvider provider) async {
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.forgetDeviceConfirmTitle,
      message: l10n.forgetDeviceConfirmMessage,
      confirmLabel: l10n.forgetDevice,
      destructive: true,
    );
    if (!confirmed) return;

    // Read the id before the stored device is cleared.
    final deviceId = provider.connectedDevice?.id ?? SharedPreferencesUtil().btDevice.id;
    if (deviceId.isNotEmpty) provider.markDisconnectIntentional(deviceId);
    await _clearStoredDevice(deviceId);
    // Fully tear down the connection, transport and native service.
    if (deviceId.isNotEmpty) {
      // forgetDevice also unmanages the native link. Bounded and caught: a native side that fails
      // or never answers must not strand Forget Device before the local cleanup below.
      try {
        await ServiceManager.instance().device.forgetDevice(deviceId).timeout(const Duration(seconds: 10));
      } catch (error) {
        Logger.debug('Forget device teardown failed: ${error.runtimeType}');
      }
    }
    provider.setIsConnected(false);
    await provider.setConnectedDevice(null);
    provider.updateConnectingStatus(false);
    PlatformManager.instance.analytics.disconnectFriendClicked();
    if (!mounted) return;
    OmiFeedback.confirm(context, l10n.deviceForgottenMessage);
    _leavePage();
  }

  Future<void> _unpairLimitless(DeviceProvider provider) async {
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.unpairDeviceConfirmTitle,
      message: l10n.unpairDialogMessage,
      confirmLabel: l10n.unpair,
      destructive: true,
    );
    if (!confirmed) return;

    final device = provider.connectedDevice;
    await _clearStoredDevice(device?.id);
    if (device != null) {
      provider.markDisconnectIntentional(device.id);
      final connection = await ServiceManager.instance().device.ensureConnection(device.id);
      if (connection != null) {
        await connection.unpair();
        await connection.disconnect();
      }
    }
    provider.setIsConnected(false);
    provider.setConnectedDevice(null);
    provider.updateConnectingStatus(false);
    if (!mounted) return;
    OmiFeedback.info(context, l10n.deviceUnpairedMessage);
    _leavePage();
  }

  // Sections.

  Widget _customizationGroup(BtDevice? device, DeviceProvider provider) {
    final l10n = context.l10n;
    final isOmi = device?.type == DeviceType.omi;
    final supportsFind = isOmi && !FirmwareUpdateBuildPolicy.current.isOpenGlassDevice(device);
    final doubleTapRow = OmiSettingsRow(
      leading: const FaIcon(FontAwesomeIcons.handPointer),
      title: l10n.doubleTap,
      value: _doubleTapActionLabel(SharedPreferencesUtil().doubleTapAction),
      onTap: _pickDoubleTapAction,
      showChevron: true,
    );
    return OmiSettingsGroup(
      header: l10n.customizationSection,
      children: [
        if (supportsFind)
          OmiSettingsRow(
            key: const Key('find_device_button'),
            leading: const FaIcon(FontAwesomeIcons.bullseye),
            title: l10n.findDevice,
            showChevron: false,
            trailing: _isFindingDevice ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
            onTap: () => _findDevice(provider),
          ),
        if (isOmi) ...[
          OmiSettingsRow.toggle(
            key: const Key('omi_button_actions_toggle'),
            leading: const FaIcon(FontAwesomeIcons.handPointer),
            title: l10n.omiButtonActions,
            value: _omiButtonActionsEnabled,
            onChanged: (value) {
              setState(() => _omiButtonActionsEnabled = value);
              SharedPreferencesUtil().omiButtonActionsEnabled = value;
              if (!value) {
                // Drop any in-flight voice-command session so audio captured while actions
                // were enabled is not submitted after disabling.
                context.read<CaptureProvider>().cancelActiveVoiceSession();
              }
            },
          ),
          // Double tap is only configurable while Omi button actions are enabled.
          if (_omiButtonActionsEnabled) doubleTapRow,
        ] else
          doubleTapRow,
        if (_dimRatio != null)
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.lightbulb),
            title: l10n.ledBrightness,
            value: '${_dimRatio!.round()}%',
            onTap: () => _showLevelSheet(brightness: true),
            showChevron: true,
          ),
        if (_micGain != null)
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.microphone),
            title: l10n.micGain,
            value: micGainLevelLabel(context, _micGain!.round()),
            onTap: () => _showLevelSheet(brightness: false),
            showChevron: true,
          ),
      ],
    );
  }

  Widget _deviceGroup(DeviceProvider provider) {
    final l10n = context.l10n;
    const firmwarePolicy = FirmwareUpdateBuildPolicy.current;
    final paired = provider.pairedDevice;
    final connected = provider.connectedDevice;
    final isRayBan = paired?.type == DeviceType.raybanMeta;
    final pendingSeconds = context.select<SyncProvider?, int>((s) => s?.missingWalsInSeconds ?? 0);
    // getDeviceInfo() leaves pairedDevice as BtDevice.empty() (id '') when nothing is remembered;
    // native diagnostics are keyed by device id, so an empty id has no history to send.
    final diagnosticsId = (paired?.id.isNotEmpty ?? false) ? paired!.id : connected?.id;

    return OmiSettingsGroup(
      header: l10n.device,
      children: [
        // The interactive tutorial teaches CV1 button behaviour. DevKit, Glass and Neo share
        // DeviceType.omi, so gate on the GATT model as well.
        if (provider.supportsInteractiveTutorial)
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.graduationCap),
            title: l10n.deviceTutorial,
            onTap: () =>
                routeToPage(context, const InteractiveDeviceOnboardingWrapper(allowExit: true), fullWindow: true),
          ),
        // Ray-Ban Meta: on-demand photo capture. The Meta AI app manages its firmware, so the
        // update rows are hidden for it.
        if (isRayBan)
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.camera),
            title: l10n.raybanMetaCapturePhoto,
            onTap: connected != null ? _captureRayBanMetaPhoto : null,
          ),
        if (!isRayBan && firmwarePolicy.allowsFirmwareUpdateForDevice(paired))
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.download),
            title: l10n.productUpdate,
            // An update needs the device itself, so without it the row says so and is inert.
            value: connected == null
                ? l10n.disconnected
                : provider.havingNewFirmware
                    ? l10n.available
                    : null,
            onTap: connected != null ? () => _openProductUpdate(provider) : null,
          ),
        // Roll back only to a stable release that differs from the current firmware and can install over it.
        if (!isRayBan &&
            firmwarePolicy.allowsOmiFirmwareUpdate &&
            connected != null &&
            provider.offersStableFirmwareRollback)
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.rotateLeft),
            title: l10n.rollbackToStableFirmware,
            onTap: () => _confirmRollback(provider),
          ),
        // Bee firmware 0.6.1+ encrypts audio; the key is imported here.
        if (paired?.type == DeviceType.bee)
          OmiSettingsRow(
            key: const Key('bee_audio_key'),
            leading: const FaIcon(FontAwesomeIcons.key),
            title: l10n.beeAudioKeyTitle,
            onTap: () => routeToPage(context, BeeAudioKeyPage(deviceId: paired!.id)),
          ),
        OmiSettingsRow(
          leading: const FaIcon(FontAwesomeIcons.sdCard),
          key: const ValueKey('settings_row_offlineSync'),
          title: l10n.offlineSync,
          trailing: pendingSeconds > 0 ? _PendingSyncChip(seconds: pendingSeconds) : null,
          showChevron: true,
          onTap: () {
            // Saved phone audio remains accessible even with a separate wearable backlog.
            final sync = context.read<SyncProvider?>();
            // Older history in wal_index.sqlite is saved phone audio too.
            if (sync != null &&
                (sync.allWals.any((w) => w.storage == WalStorage.disk) || sync.syncedHistory?.hasRows == true)) {
              openOfflineSyncDetails(context, sync, phoneLocal: true, multiFileSync: provider.supportsMultiFileSync);
            } else {
              openDeviceOfflineSync(context, provider);
            }
          },
        ),
        if (PhoneCallsFeature.visible)
          OmiSettingsRow(
              key: const ValueKey('settings_row_phoneCalls'),
              leading: const FaIcon(FontAwesomeIcons.phone),
              title: l10n.phoneCalls,
              onTap: () => routeToPage(context, const PhoneCallSettingsPage())),
        // Language is chosen in one place; the device page links to it.
        OmiSettingsRow(
          key: const Key('device_transcription_language'),
          leading: const FaIcon(FontAwesomeIcons.language),
          title: l10n.transcriptionLanguage,
          onTap: () => routeToPage(context, const TranscriptionSettingsPage()),
        ),
        // Omi devices only: opt out of syncing offline recordings automatically on connect.
        if (paired?.type == DeviceType.omi)
          OmiSettingsRow.toggle(
            leading: const FaIcon(FontAwesomeIcons.arrowsRotate),
            title: l10n.autoSync,
            subtitle: l10n.autoSyncDescription,
            value: _autoSyncOfflineRecordings,
            onChanged: (value) {
              setState(() => _autoSyncOfflineRecordings = value);
              SharedPreferencesUtil().autoSyncOfflineRecordings = value;
            },
          ),
        // Saved recordings go to the user's own live STT server, never Omi's cloud.
        // Shown only with Custom Live selected: the one provider that confirms a recording.
        if (paired?.type == DeviceType.omi && SharedPreferencesUtil().customSttBacklogAvailable) ...[
          OmiSettingsRow.toggle(
            key: const Key('saved_recordings_to_custom_stt_toggle'),
            leading: const FaIcon(FontAwesomeIcons.server),
            title: l10n.savedRecordingsToCustomStt,
            subtitle: l10n.savedRecordingsToCustomSttDescription,
            value: _savedToCustomStt,
            onChanged: (value) {
              setState(() => _savedToCustomStt = value);
              SharedPreferencesUtil().savedRecordingsToCustomStt = value;
            },
          ),
          if (_savedToCustomStt)
            OmiSettingsRow.toggle(
              key: const Key('saved_recordings_transcripts_to_omi_toggle'),
              leading: const FaIcon(FontAwesomeIcons.cloudArrowUp),
              title: l10n.savedRecordingsTranscriptsToOmi,
              subtitle: l10n.savedRecordingsTranscriptsToOmiDescription,
              value: _savedTranscriptsToOmi,
              onChanged: (value) {
                setState(() => _savedTranscriptsToOmi = value);
                SharedPreferencesUtil().savedRecordingsTranscriptsToOmi = value;
              },
            ),
        ],
        // Pendant stall alerts (#15501): the kill switch for the watchdog's
        // out-of-app notification. On by default — silent multi-day loss is
        // the failure it exists for. While stalled, the subtitle says so.
        if (paired?.type == DeviceType.omi || paired?.type == DeviceType.friendPendant)
          OmiSettingsRow.toggle(
            key: const Key('sync_health_alerts_toggle'),
            leading: const FaIcon(FontAwesomeIcons.bell),
            title: l10n.syncHealthAlerts,
            subtitle: provider.isSyncStalled
                ? l10n.activityAttentionSyncStalledSubtitle(
                    provider.syncHealth?.timeSinceLastSync?.inHours ?? SyncHealthWatchdog.stallThreshold.inHours,
                  )
                : l10n.syncHealthAlertsDescription,
            value: _syncAlertsEnabled,
            onChanged: (value) {
              setState(() => _syncAlertsEnabled = value);
              SharedPreferencesUtil().syncAlertsEnabled = value;
            },
          ),
        // Native diagnostics persist per device, so a disconnected pendant can still send its
        // disconnect history and BLE log to support, which is when they matter most.
        if (diagnosticsId != null)
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.stethoscope),
            title: l10n.diagnostics,
            onTap: () => routeToPage(context, DeviceDiagnostics(deviceId: diagnosticsId)),
          ),
        OmiSettingsRow(
          leading: const FaIcon(FontAwesomeIcons.circleQuestion),
          title: l10n.chargingIssues,
          onTap: () => _openChargingHelp(provider),
        ),
      ],
    );
  }

  Widget _forgetGroup(DeviceProvider provider) {
    final l10n = context.l10n;
    return OmiSettingsGroup(
      children: [
        // Disconnect keeps the device for later; Forget removes it from the app.
        if (provider.isConnected)
          OmiSettingsRow(
            key: const Key('disconnect_device_button'),
            leading: const FaIcon(FontAwesomeIcons.plug),
            title: l10n.disconnectDevice,
            showChevron: false,
            onTap: () => _disconnectDevice(provider),
          ),
        OmiSettingsRow(
          key: const Key('forget_device_button'),
          leading: const FaIcon(FontAwesomeIcons.linkSlash),
          title: l10n.forgetDevice,
          isDestructive: true,
          showChevron: false,
          onTap: () => _forgetDevice(provider),
        ),
        // Limitless pendants also need a BLE unpair so another phone can take them.
        if (provider.isConnected && provider.connectedDevice?.type == DeviceType.limitless)
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.ban),
            title: l10n.unpairAndForget,
            isDestructive: true,
            showChevron: false,
            onTap: () => _unpairLimitless(provider),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final provider = context.watch<DeviceProvider>();
    final capture = context.read<CaptureProvider?>();
    // Audio metrics/transcript notifications must not rebuild the settings page.
    final (deviceSource, devicePaused, canPause) = context.select<CaptureProvider?, (String?, bool, bool)>(
      (c) => (c?.liveCaptureSource, c?.isPaused ?? false, c != null && EpisodePresentation.canPause(c)),
    );
    final paired = provider.pairedDevice;
    final connected = provider.connectedDevice;
    final showUnknownBattery = provider.isConnected &&
        connected != null &&
        DeviceConnectionFactory.resolveDeviceType(paired?.id == connected.id ? paired! : connected) == DeviceType.omi;
    const gap = SizedBox(height: OmiSpacing.xxl);

    final deviceStreaming = capture != null && deviceSource != null && deviceSource != 'phone';

    return Scaffold(
      key: const ValueKey('settings_page_device'),
      backgroundColor: OmiColors.surface0,
      appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(context.l10n.deviceSettings)),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 48),
        children: [
          DevicePageHeader(
            pairedDevice: paired,
            connectedDevice: connected,
            listening: connected != null && deviceStreaming && !devicePaused,
            paused: connected != null && deviceStreaming && devicePaused,
            pausePending: devicePaused && context.select<CaptureProvider?, bool>((c) => c?.pausePending ?? false),
            resumePending: devicePaused &&
                context.select<CaptureProvider?, bool>((c) => (c?.pausePending ?? false) && c!.resumePending),
          ),
          const SizedBox(height: OmiSpacing.xl),
          _liveSections(
            connected: connected != null,
            batteryLevel: connected == null
                ? -1
                : showUnknownBattery
                    ? provider.settingsBatteryLevel
                    : provider.displayBatteryLevel,
            isCharging: connected != null && provider.isCharging,
            showUnknownBattery: showUnknownBattery,
            batteryStuck: connected != null && provider.batteryReadingStuck,
            awaitingFirstBatteryReading: connected != null && provider.awaitingFirstBatteryReading,
            firmwareRevision: (paired ?? connected)?.firmwareRevision,
          ),
          if (deviceStreaming && canPause) ...[
            DeviceControlsGroup(paused: devicePaused, onToggle: () => _togglePause(capture)),
            gap,
          ],
          if (provider.isConnected)
            _customizationGroup(paired ?? connected, provider)
          else
            OmiSettingsGroup(
              children: [
                DeviceLastSeenCard(deviceId: paired?.id ?? '', openMap: widget.openMap),
                Column(
                  children: [
                    OmiSettingsRow(
                      key: const Key('connect_device_button'),
                      leading: const FaIcon(FontAwesomeIcons.bluetooth),
                      title: context.l10n.connectDevice,
                      onTap: _openConnect,
                    ),
                    if (DeviceLastSeenCard.needsLocation(paired?.id ?? '')) const DeviceLastSeenLocationRow(),
                  ],
                ),
              ],
            ),
          gap,
          _deviceGroup(provider),
          gap,
          DeviceInfoGroups(
            pairedDevice: paired,
            isDeviceConnected: connected != null,
            rayBanCameraStatus: paired?.type == DeviceType.raybanMeta ? _rayBanMetaCameraStatus(provider) : null,
          ),
          gap,
          _forgetGroup(provider),
          if (connected != null)
            Builder(builder: (context) {
              final metrics = context.select<CaptureProvider?, (bool, double, double)>(
                (c) => c == null || !c.havingRecordingDevice
                    ? (false, 0, 0)
                    : (true, c.bleReceiveRateKbps, c.wsSendRateKbps),
              );
              return metrics.$1
                  ? Column(children: [
                      gap,
                      DeviceStreamingMetrics(bleReceiveKbps: metrics.$2, wsSendKbps: metrics.$3),
                    ])
                  : const SizedBox.shrink();
            }),
        ],
      ),
    );
  }
}

extension _DeviceLiveSections on _DeviceSettingsState {
  Widget _liveSections({
    required bool connected,
    required int batteryLevel,
    required bool isCharging,
    required bool showUnknownBattery,
    bool batteryStuck = false,
    bool awaitingFirstBatteryReading = false,
    String? firmwareRevision,
  }) {
    const gap = SizedBox(height: OmiSpacing.xxl);
    return Builder(builder: (context) {
      // One WAL pass per sync notification, shared by the stat row's tiles.
      // Capture/episode updates subscribe below this builder and never rescan it;
      // deviceCatchUpLocal memoizes on the WAL list identity, so a progress-only
      // notify reuses the last snapshot instead of rescanning, and the server
      // flag and status line select on their own.
      final l10n = context.l10n;
      final online = context.select<ConnectivityProvider?, bool>((c) => c?.isConnected ?? true);
      // One inventory pass feeds both the tile amounts and the pipeline status.
      final (local, pipeline) = context.select<SyncProvider?, (DeviceCatchUpLocal, AudioPipelineStatus)>((s) {
        final rows = s?.derivedWals.pendingMembers ?? const <Wal>[];
        return (
          deviceCatchUpLocal(rows, alreadyCollapsed: true),
          s?.pipelineStatus(online: online, rows: rows) ?? AudioPipelineStatus.calm,
        );
      });
      final serverProcessing = context.select<SyncProvider?, bool>((s) => s?.syncState.isProcessing ?? false);
      // A server cooldown reads as Offline Sync reads it; the limiter's expiry notify clears it.
      final uploadsPausedTitle = context.select<SyncProvider?, String?>((s) =>
          s != null && s.isRateLimited && s.rateLimitReason != RateLimitReason.edgeThrottle
              ? syncCooldownTitle(s.rateLimitReason, l10n)
              : null);
      // The status line reads sync state only; whether server jobs exist comes
      // from the memoized snapshot, so a progress tick never rescans the inventory.
      final syncStatus = context.select<SyncProvider?, String>((s) => s == null
          ? ''
          : SyncPendingWork.stageLabelFor(
              s.syncState,
              l10n,
              rateLimited: s.isRateLimited,
              rateLimitReason: s.isRateLimited ? s.rateLimitReason : null,
              serverJobs: local.hasUploaded || s.syncState.isProcessing,
            ));
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Catching up lives in the stat row, so the row stays while audio is still on its
          // way even with the device disconnected.
          ListenableBuilder(
            listenable: _pendingWork,
            builder: (context, _) {
              final catchUp =
                  _catchUp(context, local: local, serverProcessing: serverProcessing, syncStatus: syncStatus);
              // On the Way stays reachable while anything is pending, server work included, but only
              // pendant-to-phone transfer reads as Catching up.
              final hasWork = catchUp != null || pipeline.state != AudioPipelineState.calm;
              if (!connected && !hasWork) {
                return const SizedBox.shrink();
              }
              return Column(children: [
                Builder(
                    builder: (context) => DeviceStatsRow(
                          batteryLevel: batteryLevel,
                          isCharging: isCharging,
                          showUnknownBattery: showUnknownBattery,
                          batteryStuck: batteryStuck,
                          awaitingFirstBatteryReading: awaitingFirstBatteryReading,
                          onOpenFirstChargeBatteryInfo: awaitingFirstBatteryReading
                              ? () => showFirstChargeBatterySheet(
                                    context,
                                    isCharging: isCharging,
                                    firmwareRevision: firmwareRevision,
                                  )
                              : null,
                          heardTodaySeconds: _heardTodaySeconds(context),
                          onDeviceSeconds: local.onDeviceSeconds,
                          pipeline: pipeline,
                          uploadsPausedTitle: uploadsPausedTitle,
                          onOpenCatchUp:
                              hasWork ? () => routeToPage(context, OnTheWayPage(pendingWork: _pendingWork)) : null,
                        )),
                gap,
              ]);
            },
          ),
          Builder(builder: (context) {
            final rightNow = _rightNow(context);
            return rightNow.hasContent ? Column(children: [rightNow, gap]) : const SizedBox.shrink();
          }),
        ],
      );
    });
  }

  /// Speech heard today: transcript time inside today's local day across the
  /// loaded conversations, plus the active live episode's own interval since
  /// its start or anchor, merged so nothing is counted twice. A pendant that
  /// streams without a break files its conversations under the session's start
  /// day, so bucketing by that day hid today's speech.
  int _heardTodaySeconds(BuildContext context) {
    final liveEpisodeStart = _liveEpisodeStart(context);
    return context.select<ConversationProvider?, int>((conversations) {
      return heardTodaySpeechSeconds(
        conversations: conversations == null
            ? const []
            : [
                ...conversations.groupedConversations.values.expand((group) => group),
                ...conversations.processingConversations,
              ],
        now: DateTime.now(),
        liveEpisodeStart: liveEpisodeStart,
      );
    });
  }

  /// The active live episode's own start: the server episode's start, kept
  /// stable by the shared anchor across reconnects and restarts. Null when no
  /// episode is live. Never the capture session's origin
  /// (`liveCaptureStartedAt`): a pendant that streams without a break never
  /// resets it, so it would name the whole session as heard.
  DateTime? _liveEpisodeStart(BuildContext context) {
    final episodes = _maybeProvider<EpisodeProvider>(context, listen: false);
    if (episodes == null || !episodes.enabled) return null;
    final capture = _maybeProvider<CaptureProvider>(context, listen: false);
    return context.select<EpisodeProvider, DateTime?>((e) => _anchoredLiveEpisodeStart(e, capture, DateTime.now()));
  }

  static DateTime? _anchoredLiveEpisodeStart(EpisodeProvider e, CaptureProvider? capture, DateTime now) {
    final episode = e.live;
    if (episode == null) return null;
    if (capture == null) return episode.startedAt.isAfter(now) ? null : episode.startedAt;
    final elapsed = EpisodePresentation.elapsed(episode, capture, now, anchor: e.liveAnchor);
    return elapsed.inSeconds <= 0 ? null : now.subtract(elapsed);
  }

  /// Everything still on its way to becoming conversations, from the shared WAL snapshot plus
  /// server work; null when nothing is.
  DeviceCatchUpSummary? _catchUp(BuildContext context,
      {required DeviceCatchUpLocal local, required bool serverProcessing, required String syncStatus}) {
    final conversations = context.watch<ConversationProvider?>();
    return DeviceCatchUpSummary.from(
      local: local,
      serverProcessing: serverProcessing,
      // Local or phone-run work reads On the Way's own stage; server work the
      // phone did not start has no local stage to report.
      status: local.hasPending || serverProcessing ? syncStatus : context.l10n.processing,
      pending: _pendingWork.pending,
      conversations: conversations?.conversations ?? const [],
      processing: conversations?.processingConversations ?? const [],
    );
  }

  DeviceRightNowGroup _rightNow(BuildContext context) {
    final capture = context.read<CaptureProvider?>();
    // Only the visible source, its running length and its audio health depend on
    // capture, not its transcript text, socket state, or BLE/network rate samples.
    final (source, _, pendantFailed, pendantVerified, reconnecting) =
        context.select<CaptureProvider?, (String?, DateTime?, bool, bool, bool)>(
      (c) => (
        c?.liveCaptureSource,
        c?.liveCaptureStartedAt,
        c?.pendantCaptureActionRequired ?? false,
        c?.pendantCaptureVerified ?? true,
        c?.pendantReconnectInFlight ?? false,
      ),
    );
    final deviceStreaming = source != null && source != 'phone';
    final episodes = _maybeProvider<EpisodeProvider>(context);
    final live = episodes != null && episodes.enabled && deviceStreaming ? episodes.live : null;
    final l10n = context.l10n;
    // The pendant's own audio health names the row: a confirmed-subscription quiet
    // is Listening with a running length, a wait shows no length, and an exhausted
    // recovery is a failure with the one action that can fix it.
    final noAudio = deviceStreaming && pendantFailed;
    final connecting = deviceStreaming && !pendantFailed && !pendantVerified;
    return DeviceRightNowGroup(
      liveTitle: noAudio
          ? l10n.captureNoAudioFromPendant
          : live == null
              ? null
              : (live.title.isEmpty ? l10n.episodeListeningNow : live.title),
      liveSubtitle: noAudio
          ? l10n.captureNoAudioDetail
          : connecting
              ? l10n.captureConnecting
              : null,
      liveProblem: noAudio,
      // No tap while a reconnect runs: the controller ignores one anyway, and the
      // row saying nothing is quieter than a second teardown racing the first.
      onFixProblem: noAudio && capture != null && !reconnecting
          ? () {
              OmiHaptics.medium();
              final message = l10n.somethingWentWrong;
              capture.reconnectRecordingPendant().catchError((Object error) {
                AppSnackbar.showSnackbar(message);
              });
            }
          : null,
      liveLengthNow: live == null || capture == null || connecting
          ? null
          : (_) => EpisodePresentation.runningLength(
              EpisodePresentation.elapsed(live, capture, episodes!.now(), anchor: episodes.liveAnchor), l10n),
      onOpenLive: capture == null
          ? null
          : () => routeToPage(context, LiveEpisodePage(topConversationId: capture.topConversationId)),
    );
  }

  Future<void> _togglePause(CaptureProvider capture) async {
    try {
      OmiHaptics.medium();
      if (capture.isPaused) {
        await capture.resumeCapture(source: CaptureMuteSource.deviceSettings);
      } else {
        await capture.pauseCapture(source: CaptureMuteSource.deviceSettings);
      }
    } catch (_) {
      if (mounted) OmiFeedback.error(context, context.l10n.somethingWentWrong);
    }
  }
}

/// How much recording is waiting on the device to be synced ("4m 10s"). Neutral: the audio is safe on the device.
class _PendingSyncChip extends StatelessWidget {
  const _PendingSyncChip({required this.seconds});

  final int seconds;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: 6),
      decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.pillAll),
      child: Text(
        OmiDuration.compact(seconds, context.l10n),
        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w500),
      ),
    );
  }
}
