import 'package:omi/utils/support_chat.dart';
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:version/version.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/home/home_navigation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omiglass_connection.dart';
import 'package:omi/services/services.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/firmware_install_verification.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/ui/ui.dart';
import 'package:provider/provider.dart';

class OmiGlassOtaUpdate extends StatefulWidget {
  final BtDevice? device;
  final Map<String, dynamic>? latestFirmwareDetails;

  /// Tests stand in for the glasses; production opens the real connection.
  final Future<DeviceConnection?> Function(String deviceId)? connect;

  const OmiGlassOtaUpdate({super.key, this.device, this.latestFirmwareDetails, @visibleForTesting this.connect});

  @override
  State<OmiGlassOtaUpdate> createState() => _OmiGlassOtaUpdateState();
}

class _OmiGlassOtaUpdateState extends State<OmiGlassOtaUpdate> {
  final TextEditingController _ssidController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();

  bool _isLoading = false;
  bool _isUpdating = false;
  bool _isSuccess = false;
  bool _isFailed = false;

  /// The server gave no usable answer about newer firmware, so nothing here may say "up to date".
  bool _checkFailed = false;

  /// What the page says under the progress ring or in the failed state. Resolved to localized text
  /// at build time ([_statusText]); raw exceptions are never shown.
  _OtaMessage _status = _OtaMessage.checking;
  OmiGlassOtaStatus? _lastOtaStatus;
  int _progress = 0;
  bool _obscurePassword = true;

  StreamSubscription? _otaStatusSubscription;
  OmiGlassConnection? _connection;
  DeviceProvider? _deviceProvider;

  // Track high progress for handling device reboot/disconnection
  bool _reachedHighProgress = false;
  bool _sawRebootDisconnect = false;
  bool _checkingRevision = false;
  OmiGlassConnection? _preRebootConnection;
  Timer? _confirmTimer;
  Timer? _revisionDeadline;
  Timer? _revisionRetry;
  static const int _highProgressThreshold = 90;
  // The glasses report every 5%, so a slow network can be silent for a while.
  static const Duration _confirmTimeout = Duration(seconds: 30);

  // Version checking state
  bool _hasUpdate = false;
  String _latestVersion = '';
  String _currentVersion = '';
  String _downloadUrl = '';
  String _changelog = '';

  @override
  void initState() {
    super.initState();
    _ssidController.text = SharedPreferencesUtil().otaWifiSsid;
    _passwordController.text = SharedPreferencesUtil().otaWifiPassword;
    _currentVersion = widget.device?.firmwareRevision ?? '';
    _deviceProvider = Provider.of<DeviceProvider>(context, listen: false);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _deviceProvider!.setOnFirmwareUpdatePage(true);
    });
    _initializeAndCheck();
  }

  @override
  void dispose() {
    _otaStatusSubscription?.cancel();
    _confirmTimer?.cancel();
    _stopVerification();
    _ssidController.dispose();
    _passwordController.dispose();
    final provider = _deviceProvider;
    if (provider != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        provider.setOnFirmwareUpdatePage(false);
        provider.resetFirmwareUpdateState();
      });
    }
    super.dispose();
  }

  Future<DeviceConnection?> _connect() =>
      widget.connect?.call(widget.device!.id) ??
      ServiceManager.instance().device.ensureConnection(widget.device!.id, force: true);

  Future<void> _initializeAndCheck() async {
    setState(() {
      _isLoading = true;
      _checkFailed = false;
      _status = _OtaMessage.checking;
    });

    String? version;
    try {
      // Check OTA support
      final connection = await _connect();
      if (connection is OmiGlassConnection) {
        _connection = connection;
        final isSupported = await connection.isOtaSupported();
        if (!isSupported) {
          if (mounted) {
            setState(() {
              _isFailed = true;
              _status = _OtaMessage.notSupported;
              _isLoading = false;
            });
          }
          return;
        }
        // Trying again after silence near the end: the glasses may still be at it. Offer no second install then.
        if (_reachedHighProgress) {
          final running = await connection.getOtaStatus();
          if (running != null && !running.isIdle) {
            await connection.subscribeToOtaStatus(
              onStatusReceived: _handleOtaStatus,
              onStreamEnded: _handleConnectionLost,
              onStreamError: (_) => _handleConnectionLost(),
            );
            _isUpdating = true;
            _handleOtaStatus(running);
            return;
          }
          // Read from the glasses: the app may not have noticed yet that they restarted.
          version = await connection.readFirmwareRevision() ?? '';
        }
      } else {
        if (mounted) {
          setState(() {
            Logger.debug('OmiGlassOtaUpdate: connection type mismatch: ${connection.runtimeType}');
            _isFailed = true;
            _status = _OtaMessage.connectFailed;
            _isLoading = false;
          });
        }
        return;
      }

      // Check for firmware updates - use provider's data if widget didn't receive details
      Map<String, dynamic> details = widget.latestFirmwareDetails ?? {};
      if (!_isAnswer(details)) details = _deviceProvider!.latestOmiGlassFirmwareDetails;
      if (!_isAnswer(details)) {
        // The check at connection failed or has not finished: ask again before saying anything.
        await _deviceProvider!.checkFirmwareUpdates();
        details = _deviceProvider!.latestOmiGlassFirmwareDetails;
      }
      // The glasses may have reconnected with new firmware since the page opened.
      final paired = _deviceProvider!.pairedDevice;
      if (version != null) {
        _currentVersion = version;
      } else if (paired != null && paired.id == widget.device?.id) {
        _currentVersion = paired.firmwareRevision;
      }
      _checkFailed = !_isAnswer(details) || version == '';
      _hasUpdate = false;

      if (!_checkFailed && !DeviceUtils.isNoNewerFirmware(details)) {
        _latestVersion = details['version'];
        _downloadUrl = details['download_url'] ?? '';
        _changelog = details['changelog'] ?? '';

        try {
          final current = Version.parse(_currentVersion);
          final latest = Version.parse(_latestVersion);
          _hasUpdate = latest > current;
        } catch (e) {
          Logger.debug('OmiGlassOtaUpdate: Version parse error: $e');
          // If we can't parse, assume update available if versions differ
          _hasUpdate = _currentVersion != _latestVersion;
        }
      }
    } catch (e) {
      Logger.debug('OmiGlassOtaUpdate: Error during init: $e');
      if (mounted) {
        setState(() {
          _isFailed = true;
          _status = _OtaMessage.connectFailed;
        });
      }
    } finally {
      if (mounted) {
        setState(() {
          _isLoading = false;
        });
      }
    }
  }

  /// Whether [details] is what the server said, rather than what is left when it could not be asked.
  static bool _isAnswer(Map<String, dynamic> details) =>
      DeviceUtils.isNoNewerFirmware(details) || (details['version']?.toString() ?? '').isNotEmpty;

  Future<void> _startOtaUpdate() async {
    final ssid = _ssidController.text.trim();
    final password = _passwordController.text;

    if (ssid.isEmpty) {
      OmiFeedback.error(context, context.l10n.enterWifiNetworkName);
      return;
    }

    if (password.isEmpty) {
      OmiFeedback.error(context, context.l10n.enterWifiPassword);
      return;
    }

    if (_downloadUrl.isEmpty) {
      OmiFeedback.error(context, context.l10n.otaUpdateUnavailable);
      return;
    }

    // Save credentials for next time
    SharedPreferencesUtil().otaWifiSsid = ssid;
    SharedPreferencesUtil().otaWifiPassword = password;

    setState(() {
      _isUpdating = true;
      _isSuccess = false;
      _isFailed = false;
      _status = _OtaMessage.starting;
      _lastOtaStatus = null;
      _progress = 0;
      _reachedHighProgress = false;
    });
    _confirmTimer?.cancel();
    _stopVerification();

    try {
      if (_connection == null) {
        final connection = await _connect();
        if (connection is! OmiGlassConnection) {
          throw Exception('Connection type mismatch: expected OmiGlassConnection, got ${connection.runtimeType}');
        }
        _connection = connection;
      }

      Logger.debug('OmiGlassOtaUpdate: Calling performOtaUpdate...');
      final success = await _connection!.performOtaUpdate(
        ssid: ssid,
        password: password,
        firmwareUrl: _downloadUrl,
        onStatusUpdate: _handleOtaStatus,
        onConnectionLost: _handleConnectionLost,
      );

      if (!success) {
        if (mounted) {
          setState(() {
            _isUpdating = false;
            _isFailed = true;
            _status = _OtaMessage.startFailed;
          });
        }
      }
    } catch (e) {
      Logger.debug('OmiGlassOtaUpdate: Error during OTA: $e');
      if (_reachedHighProgress) {
        _handleConnectionLost();
      } else if (mounted) {
        setState(() {
          _isUpdating = false;
          _isFailed = true;
          _status = _OtaMessage.startFailed;
        });
      }
    }
  }

  void _handleOtaStatus(OmiGlassOtaStatus status) {
    if (!mounted) return;
    _confirmTimer?.cancel();

    setState(() {
      // Word from the glasses after the page gave up waiting for it: the update is still running.
      if (_isFailed && _status == _OtaMessage.unconfirmed) {
        _isFailed = false;
        _isUpdating = true;
      }
      _lastOtaStatus = status;
      _status = _OtaMessage.device;
      _progress = status.progress;

      if (status.progress >= _highProgressThreshold || status.isInstallComplete || status.isRebooting) {
        _reachedHighProgress = true;
      }

      if (status.isFailed || status.isSuccess) {
        _stopVerification();
        _isUpdating = false;
        _isSuccess = status.isSuccess;
        _isFailed = status.isFailed;
      } else if (status.isRebooting && !_isSuccess && !_isFailed) {
        _isUpdating = true;
        _verifyAfterRestart();
      } else if (_reachedHighProgress && _isUpdating && _revisionDeadline == null) {
        _confirmTimer = Timer(_confirmTimeout, _unconfirmed);
      }
    });
  }

  void _stopVerification() {
    _revisionDeadline?.cancel();
    _revisionDeadline = null;
    _revisionRetry?.cancel();
    _revisionRetry = null;
    _sawRebootDisconnect = false;
    _checkingRevision = false;
    _preRebootConnection = null;
  }

  void _unconfirmed() {
    _stopVerification();
    if (!mounted || !_isUpdating) return;
    setState(() {
      _isUpdating = false;
      _isSuccess = false;
      _isFailed = true;
      _status = _OtaMessage.unconfirmed;
    });
  }

  void _handleConnectionLost() {
    if (!mounted || !_reachedHighProgress || !_isUpdating) return;
    _sawRebootDisconnect = true;
    _verifyAfterRestart(checkImmediately: true);
  }

  void _verifyAfterRestart({bool checkImmediately = false}) {
    _confirmTimer?.cancel();
    if (_revisionDeadline == null) {
      _preRebootConnection = _connection;
      _revisionDeadline = Timer(const Duration(minutes: 3), _unconfirmed);
    }
    if (checkImmediately) {
      _revisionRetry?.cancel();
      _revisionRetry = null;
      unawaited(_checkRevision());
    } else if (_revisionRetry == null && !_checkingRevision) {
      _revisionRetry = Timer(const Duration(seconds: 5), () => unawaited(_checkRevision()));
    }
  }

  Future<void> _checkRevision() async {
    final deadline = _revisionDeadline;
    if (deadline == null || !deadline.isActive || _checkingRevision) return;
    _checkingRevision = true;
    final sawDisconnectBeforeRead = _sawRebootDisconnect;
    void scheduleRetry() {
      if (identical(_revisionDeadline, deadline) && deadline.isActive) {
        _revisionRetry?.cancel();
        _revisionRetry = Timer(const Duration(seconds: 5), () => unawaited(_checkRevision()));
      }
    }

    var shouldRecheck = false;
    try {
      final connection = await _connect();
      if (!identical(_revisionDeadline, deadline) || !deadline.isActive) return;
      if (connection is! OmiGlassConnection) {
        _sawRebootDisconnect = true;
        scheduleRetry();
        return;
      }
      final reconnectedLink = _preRebootConnection != null && !identical(connection, _preRebootConnection);
      if (reconnectedLink) _sawRebootDisconnect = true;
      final revision = DeviceUtils.normalizeFirmwareVersion(await connection.readFirmwareRevision());
      if (!identical(_revisionDeadline, deadline) || !deadline.isActive) return;
      if (!isKnownFirmwareVersion(revision)) {
        scheduleRetry();
        return;
      }
      _connection = connection;
      if (revision == DeviceUtils.normalizeFirmwareVersion(_latestVersion)) {
        _stopVerification();
        if (!mounted) return;
        setState(() {
          _currentVersion = revision;
          _isUpdating = false;
          _isSuccess = true;
          _isFailed = false;
        });
        return;
      }
      if (sawDisconnectBeforeRead || reconnectedLink) {
        _unconfirmed();
        return;
      }
      if (_sawRebootDisconnect) {
        shouldRecheck = true;
      } else {
        scheduleRetry();
      }
    } catch (e) {
      Logger.debug('OmiGlassOtaUpdate: waiting for firmware revision: $e');
      scheduleRetry();
    } finally {
      _checkingRevision = false;
    }
    if (shouldRecheck) unawaited(_checkRevision());
  }

  Future<void> _cancelUpdate() async {
    _confirmTimer?.cancel();
    _stopVerification();
    if (_connection != null) {
      await _connection!.cancelOtaUpdate();
    }
    if (!mounted) return;
    setState(() => _isUpdating = false);
    OmiFeedback.info(context, context.l10n.otaUpdateCancelled);
  }

  String get _deviceName => widget.device?.name ?? 'OmiGlass';

  /// Human, localized text for the current state; device status codes map to causes, never raw
  /// exceptions (onboarding-home #18).
  String _statusText(BuildContext context) {
    final l10n = context.l10n;
    switch (_status) {
      case _OtaMessage.checking:
        return l10n.checkingForUpdates;
      case _OtaMessage.notSupported:
        return l10n.otaNotSupported;
      case _OtaMessage.connectFailed:
        return l10n.otaConnectFailed(_deviceName);
      case _OtaMessage.unconfirmed:
        return l10n.otaUnconfirmed(_deviceName);
      case _OtaMessage.starting:
        return l10n.otaStarting;
      case _OtaMessage.startFailed:
        return l10n.otaStartFailed;
      case _OtaMessage.device:
        final status = _lastOtaStatus;
        if (status == null) return l10n.otaStarting;
        if (status.isWifiConnecting) return l10n.otaWifiConnecting;
        if (status.isWifiConnected) return l10n.otaWifiConnected;
        if (status.isWifiFailed) return l10n.otaWifiFailed;
        if (status.isDownloading) return l10n.downloadingFirmware;
        if (status.isDownloadComplete || status.isInstalling) return l10n.installingFirmware;
        if (status.isDownloadFailed) return l10n.otaDownloadFailed;
        if (status.isInstallFailed) return l10n.otaInstallFailed;
        if (status.isInstallComplete || status.isRebooting) return l10n.otaRebooting(_deviceName);
        if (status.isError) return l10n.firmwareUpdateFailedMessage;
        return l10n.otaStarting;
    }
  }

  Widget _buildTextField({
    required TextEditingController controller,
    required String label,
    required String hint,
    required FaIconData icon,
    bool obscureText = false,
    Widget? suffixIcon,
  }) {
    return Container(
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.mdAll),
      child: TextField(
        controller: controller,
        obscureText: obscureText,
        style: OmiType.body,
        decoration: InputDecoration(
          labelText: label,
          hintText: hint,
          hintStyle: OmiType.body.copyWith(color: OmiColors.textTertiary),
          labelStyle: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
          prefixIcon: SizedBox(
            width: 48,
            child: Center(child: FaIcon(icon, color: OmiColors.textTertiary, size: 18)),
          ),
          prefixIconConstraints: const BoxConstraints(minWidth: 48, minHeight: 48),
          suffixIcon: suffixIcon,
          border: InputBorder.none,
          contentPadding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: 18),
        ),
      ),
    );
  }

  Widget _card({required Widget child, EdgeInsetsGeometry padding = EdgeInsets.zero}) {
    return Container(
      width: double.infinity,
      padding: padding,
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.xlAll),
      child: child,
    );
  }

  Widget _warningCard(String text) {
    return Container(
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(
        color: OmiColors.warning.withValues(alpha: 0.12),
        borderRadius: OmiRadius.mdAll,
        border: Border.all(color: OmiColors.warning.withValues(alpha: 0.35)),
      ),
      child: Row(
        children: [
          ExcludeSemantics(
            child: FaIcon(FontAwesomeIcons.triangleExclamation, color: OmiColors.warning, size: 18),
          ),
          const SizedBox(width: 14),
          Expanded(child: Text(text, style: OmiType.subhead.copyWith(height: 1.4))),
        ],
      ),
    );
  }

  Widget _buildVersionItem(
      {required FaIconData icon, required String label, required String version, Color? chipColor}) {
    return Padding(
      padding: const EdgeInsets.all(OmiSpacing.md),
      child: Row(
        children: [
          SizedBox(width: 24, height: 24, child: FaIcon(icon, color: OmiColors.textTertiary, size: 18)),
          const SizedBox(width: OmiSpacing.md),
          Expanded(child: Text(label, style: OmiType.body)),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: 6),
            decoration: BoxDecoration(color: chipColor ?? OmiColors.surface2, borderRadius: OmiRadius.pillAll),
            child: Text(version, style: OmiType.footnote.copyWith(fontWeight: FontWeight.w500)),
          ),
        ],
      ),
    );
  }

  Widget _buildUpdateSection() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Version cards
        _card(
          child: Column(
            children: [
              _buildVersionItem(
                icon: FontAwesomeIcons.microchip,
                label: context.l10n.currentVersion,
                version: _currentVersion,
                chipColor: _hasUpdate ? OmiColors.dangerSurface : null,
              ),
              if (_hasUpdate) ...[
                Divider(height: 1, color: OmiColors.border),
                _buildVersionItem(
                  icon: FontAwesomeIcons.cloudArrowDown,
                  label: context.l10n.latestVersion,
                  version: _latestVersion,
                  chipColor: OmiColors.successSurface,
                ),
              ],
            ],
          ),
        ),

        // Up to date status line (only when not needing update)
        if (!_hasUpdate) ...[
          const SizedBox(height: OmiSpacing.md),
          Padding(
            padding: const EdgeInsets.only(left: OmiSpacing.xxs),
            child: Row(
              children: [
                Flexible(
                  child: Text(context.l10n.deviceUpToDate,
                      style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                ),
                const SizedBox(width: OmiSpacing.xs),
                FaIcon(FontAwesomeIcons.circleCheck, color: OmiColors.success, size: 14),
              ],
            ),
          ),
        ],

        // Changelog
        if (_hasUpdate && _changelog.isNotEmpty) ...[
          const SizedBox(height: OmiSpacing.xl),
          OmiSectionHeader(context.l10n.whatsNew),
          _card(
            padding: const EdgeInsets.all(OmiSpacing.lg),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: _changelog
                  .split('\n')
                  .where((line) => line.trim().isNotEmpty)
                  .map(
                    (change) => Padding(
                      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Container(
                            margin: const EdgeInsets.only(top: 6),
                            width: 6,
                            height: 6,
                            decoration: BoxDecoration(color: OmiColors.textTertiary, shape: BoxShape.circle),
                          ),
                          const SizedBox(width: OmiSpacing.sm),
                          Expanded(
                            child: Text(
                              change.trim(),
                              style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.4),
                            ),
                          ),
                        ],
                      ),
                    ),
                  )
                  .toList(),
            ),
          ),
        ],

        if (_hasUpdate) ...[
          const SizedBox(height: OmiSpacing.xl),
          // WiFi credentials section
          OmiSectionHeader(context.l10n.wifiConfiguration, subtitle: context.l10n.wifiConfigurationSubtitle),
          const SizedBox(height: OmiSpacing.xxs),
          _buildTextField(
            controller: _ssidController,
            label: context.l10n.networkNameSsid,
            hint: context.l10n.enterWifiNetworkName,
            icon: FontAwesomeIcons.wifi,
          ),
          const SizedBox(height: OmiSpacing.sm),
          _buildTextField(
            controller: _passwordController,
            label: context.l10n.password,
            hint: context.l10n.enterWifiPassword,
            icon: FontAwesomeIcons.lock,
            obscureText: _obscurePassword,
            suffixIcon: OmiIconButton(
              icon: FaIcon(_obscurePassword ? FontAwesomeIcons.eye : FontAwesomeIcons.eyeSlash, size: 16),
              label: _obscurePassword ? context.l10n.showPassword : context.l10n.hidePassword,
              color: OmiColors.textTertiary,
              onPressed: () => setState(() => _obscurePassword = !_obscurePassword),
            ),
          ),
          const SizedBox(height: OmiSpacing.xl),
          // Before starting: what to do during the update.
          _warningCard(context.l10n.otaKeepNearby),
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(
            key: const Key('omiglass_ota_install'),
            label: context.l10n.installUpdate,
            leading: const FaIcon(FontAwesomeIcons.download),
            expand: true,
            onPressed: _startOtaUpdate,
          ),
        ],
      ],
    );
  }

  Widget _buildProgressSection() {
    final status = _statusText(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _card(
          padding: const EdgeInsets.all(OmiSpacing.xxl),
          child: Semantics(
            liveRegion: true,
            label: _progress > 0 ? '$status, $_progress%' : status,
            excludeSemantics: true,
            child: Column(
              children: [
                SizedBox(
                  width: 120,
                  height: 120,
                  child: Stack(
                    children: [
                      SizedBox(
                        width: 120,
                        height: 120,
                        child: CircularProgressIndicator(
                          // omi-ux-allow: raw-spinner -- progress ring (determinate once the device reports)
                          value: _progress > 0 ? _progress / 100 : null,
                          strokeWidth: 8,
                          backgroundColor: OmiColors.surface2,
                          valueColor: AlwaysStoppedAnimation<Color>(OmiColors.textPrimary),
                        ),
                      ),
                      if (_progress > 0) Center(child: Text('$_progress%', style: OmiType.title1)),
                    ],
                  ),
                ),
                const SizedBox(height: OmiSpacing.xl),
                Text(status, textAlign: TextAlign.center, style: OmiType.headline),
              ],
            ),
          ),
        ),
        const SizedBox(height: OmiSpacing.md),
        _warningCard(context.l10n.firmwareUpdateWarning),
        const SizedBox(height: OmiSpacing.xl),
        OmiButton.destructive(
          key: const Key('omiglass_ota_cancel'),
          label: context.l10n.cancelUpdate,
          leading: const FaIcon(FontAwesomeIcons.xmark),
          expand: true,
          onPressed: _cancelUpdate,
        ),
      ],
    );
  }

  Widget _buildSuccessSection() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _card(
          padding: const EdgeInsets.all(OmiSpacing.xxl),
          child: Column(
            children: [
              Container(
                width: 80,
                height: 80,
                decoration: BoxDecoration(color: OmiColors.successSurface, shape: BoxShape.circle),
                child: Center(child: FaIcon(FontAwesomeIcons.check, color: OmiColors.success, size: 32)),
              ),
              const SizedBox(height: OmiSpacing.xl),
              Semantics(header: true, child: Text(context.l10n.firmwareUpdated, style: OmiType.title3)),
              const SizedBox(height: OmiSpacing.xs),
              Text(
                context.l10n.otaUpdatedMessage(_deviceName),
                textAlign: TextAlign.center,
                style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.4),
              ),
            ],
          ),
        ),
        const SizedBox(height: OmiSpacing.xl),
        OmiButton(
          label: context.l10n.done,
          expand: true,
          // Back to the Home underneath, not a second Home on top of the stack.
          onPressed: () => HomeNavigation.returnHome(context),
        ),
      ],
    );
  }

  Widget _buildFailedSection() {
    final unconfirmed = _status == _OtaMessage.unconfirmed;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _card(
          padding: const EdgeInsets.all(OmiSpacing.xxl),
          child: Semantics(
            liveRegion: true,
            child: Column(
              children: [
                Container(
                  width: 80,
                  height: 80,
                  decoration: BoxDecoration(
                      color: unconfirmed ? OmiColors.surface2 : OmiColors.dangerSurface, shape: BoxShape.circle),
                  child: Center(
                      child: FaIcon(unconfirmed ? FontAwesomeIcons.circleQuestion : FontAwesomeIcons.xmark,
                          color: unconfirmed ? OmiColors.textSecondary : OmiColors.danger, size: 32)),
                ),
                const SizedBox(height: OmiSpacing.xl),
                Semantics(
                    header: true,
                    child: Text(
                        unconfirmed
                            ? context.l10n.firmwareUpdateUnconfirmedTitle
                            : context.l10n.firmwareUpdateFailedTitle,
                        style: OmiType.title3)),
                const SizedBox(height: OmiSpacing.xs),
                Text(
                  _statusText(context),
                  textAlign: TextAlign.center,
                  style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.4),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: OmiSpacing.xl),
        OmiButton(
          label: context.l10n.tryAgain,
          leading: const FaIcon(FontAwesomeIcons.arrowRotateLeft),
          expand: true,
          onPressed: () {
            // Nothing was learned about newer firmware yet, or it may have changed: ask again.
            final checkAgain =
                const {_OtaMessage.connectFailed, _OtaMessage.notSupported, _OtaMessage.unconfirmed}.contains(_status);
            setState(() {
              _isFailed = false;
              _progress = 0;
            });
            if (checkAgain) _initializeAndCheck();
          },
        ),
        const SizedBox(height: OmiSpacing.xs),
        OmiButton.secondary(
          label: context.l10n.contactSupportAction,
          expand: true,
          onPressed: () => openSupportMessenger(context),
        ),
      ],
    );
  }

  Widget _buildLoadingSection() {
    return _card(
      padding: const EdgeInsets.all(48),
      child: OmiSpinner(label: _statusText(context)),
    );
  }

  Widget _buildContent() {
    if (_isLoading) return _buildLoadingSection();
    if (_isSuccess) return _buildSuccessSection();
    if (_isFailed) return _buildFailedSection();
    if (_isUpdating) return _buildProgressSection();
    if (_checkFailed) {
      return OmiErrorState(
        key: const Key('omiglass_check_failed'),
        message: isKnownFirmwareVersion(_currentVersion)
            ? context.l10n.firmwareCheckFailed
            : context.l10n.unableToDetermineFirmwareVersion,
        onRetry: _initializeAndCheck,
      );
    }
    return _buildUpdateSection();
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: !_isUpdating,
      child: Scaffold(
        backgroundColor: OmiColors.surface0,
        appBar: OmiPageBar(
          isStep: true,
          automaticallyImplyLeading: false,
          leading: _isUpdating ? null : const OmiBackButton(),
          title: Text(context.l10n.firmwareUpdate),
        ),
        body: SafeArea(
          child: SingleChildScrollView(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg, vertical: OmiSpacing.md),
            child: _buildContent(),
          ),
        ),
      ),
    );
  }
}

enum _OtaMessage { checking, notSupported, connectFailed, starting, startFailed, unconfirmed, device }
