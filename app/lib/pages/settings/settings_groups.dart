import 'dart:io';

import 'package:flutter/material.dart';

import 'package:device_info_plus/device_info_plus.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/activity/activity_settings_row.dart';
import 'package:omi/pages/phone_calls/phone_calls_feature.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/pages/settings/data_export.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/telemetry/chunk_diagnostics.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_service.dart';

/// The Settings group pages. The Settings sheet shows Account, the five groups here, Integrations
/// and Developer Settings; each group row opens one of these pages, which lists the rows that used
/// to sit at the top level (or on Profile) with their behaviour unchanged.
///
/// Every page is opened through [openSettingsDestination], which records "Settings Page Opened"
/// with the group's page name.

/// A small coloured label after a row title ("BETA", "NEW").
class SettingsTag extends StatelessWidget {
  const SettingsTag(this.label, this.color, {super.key});

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xs, vertical: OmiSpacing.xxs),
      decoration: BoxDecoration(color: color.withValues(alpha: 0.2), borderRadius: OmiRadius.smAll),
      child: Text(
        label,
        style: OmiType.caption.copyWith(color: color, fontWeight: FontWeight.w600),
      ),
    );
  }
}

/// The widget key of the row that opens [destination] on a group page (for UI harnesses).
ValueKey<String> settingsRowKey(SettingsDestination destination) => ValueKey('settings_row_${destination.name}');

/// The shared page shell: back button, title, and grouped rows on the page colour.
class _GroupPage extends StatelessWidget {
  const _GroupPage({required this.pageKey, required this.title, required this.children});

  final String pageKey;
  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      key: ValueKey(pageKey),
      appBar: AppBar(leading: const OmiBackButton(), title: Text(title)),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, OmiSpacing.lg, OmiSpacing.lg, OmiSpacing.xxl),
        children: children,
      ),
    );
  }
}

/// Opening a row from a group page, then redrawing it: row values (transcription provider, voice
/// response) may have changed on the page just closed.
mixin _GroupRows<T extends StatefulWidget> on State<T> {
  Future<void> open(SettingsDestination destination) async {
    await openSettingsDestination(context, destination);
    if (mounted) setState(() {});
  }

  Widget row(
    SettingsDestination destination, {
    required FaIconData icon,
    required String title,
    String? subtitle,
    String? value,
  }) {
    return OmiSettingsRow(
      key: settingsRowKey(destination),
      leading: FaIcon(icon),
      title: title,
      subtitle: subtitle,
      value: value,
      onTap: () => open(destination),
    );
  }
}

// -----------------------------------------------------------------------------------------------
// Device

/// Device: the device's settings, Offline Sync and Phone Calls.
class DeviceGroupPage extends StatefulWidget {
  const DeviceGroupPage({super.key});

  @override
  State<DeviceGroupPage> createState() => _DeviceGroupPageState();
}

class _DeviceGroupPageState extends State<DeviceGroupPage> with _GroupRows {
  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final deviceConnected = context.select<DeviceProvider, bool>((p) => p.isConnected);
    // The Device Settings page also serves remembered-but-disconnected devices (its Diagnostics
    // row reads per-device native history that survives a drop, and the persisted pairing exists
    // before the provider hydrates it on the connect path), so keep the destination while the
    // app remembers any device instead of only while the link is up.
    final rememberedDevice = context.select<DeviceProvider, bool>((p) => p.hasRememberedDevice);
    return _GroupPage(
      pageKey: 'settings_page_device',
      title: l10n.device,
      children: [
        OmiSettingsGroup(
          children: [
            if (deviceConnected || rememberedDevice)
              row(SettingsDestination.device, icon: FontAwesomeIcons.bluetooth, title: l10n.deviceSettings),
            row(SettingsDestination.offlineSync, icon: FontAwesomeIcons.solidCloud, title: l10n.offlineSync),
            if (PhoneCallsFeature.visible)
              row(SettingsDestination.phoneCalls, icon: FontAwesomeIcons.phone, title: l10n.phoneCalls),
            // Most-opened Settings item: people come here to fix microphone, Bluetooth and notifications.
            row(SettingsDestination.permissions, icon: FontAwesomeIcons.shieldHalved, title: l10n.permissions),
          ],
        ),
      ],
    );
  }
}

// -----------------------------------------------------------------------------------------------
// Recording & Transcription

/// Recording & Transcription: how Omi hears you (provider, language, vocabulary), your voice and
/// the people around you, when conversations end, and the two capture modes.
class RecordingGroupPage extends StatefulWidget {
  const RecordingGroupPage({super.key});

  @override
  State<RecordingGroupPage> createState() => _RecordingGroupPageState();
}

class _RecordingGroupPageState extends State<RecordingGroupPage> with _GroupRows {
  final _prefs = SharedPreferencesUtil();

  String _transcriptionValue() {
    return _prefs.useCustomStt ? SttProviderConfig.get(_prefs.customSttConfig.provider).displayName : 'Omi';
  }

  String _voiceResponseModeLabel(int mode) {
    switch (mode) {
      case 0:
        return context.l10n.voiceResponseOff;
      case 2:
        return context.l10n.voiceResponseAlways;
      case 1:
      default:
        return context.l10n.voiceResponseHeadphonesOnly;
    }
  }

  Future<void> _setBackgroundMode(bool value) async {
    final accepted = await context.read<CaptureProvider>().setBackgroundModeEnabled(value);
    if (accepted && mounted) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final captureProvider = context.watch<CaptureProvider>();
    final backgroundEnabled = _prefs.backgroundModeEnabled;
    final canEnableBackground = captureProvider.hasNativeBackgroundStreamRoute;

    return _GroupPage(
      pageKey: 'settings_page_recording',
      title: l10n.recordingAndTranscription,
      children: [
        OmiSettingsGroup(
          children: [
            row(
              SettingsDestination.transcription,
              icon: FontAwesomeIcons.microphone,
              title: l10n.transcription,
              value: _transcriptionValue(),
            ),
            row(SettingsDestination.language, icon: FontAwesomeIcons.globe, title: l10n.language),
            row(SettingsDestination.customVocabulary, icon: FontAwesomeIcons.book, title: l10n.customVocabulary),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
        OmiSettingsGroup(
          children: [
            row(SettingsDestination.voiceProfile, icon: FontAwesomeIcons.waveSquare, title: l10n.speechProfile),
            row(SettingsDestination.people, icon: FontAwesomeIcons.users, title: l10n.identifyingOthers),
            OmiSettingsRow(
              key: const ValueKey('settings_row_voiceResponseMode'),
              leading: const FaIcon(FontAwesomeIcons.volumeHigh),
              title: l10n.voiceResponseMode,
              value: _voiceResponseModeLabel(_prefs.voiceResponseMode),
              onTap: () => open(SettingsDestination.voice),
            ),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
        OmiSettingsGroup(
          children: [
            row(
              SettingsDestination.conversationTimeout,
              icon: FontAwesomeIcons.clock,
              title: l10n.conversationTimeout,
              subtitle: l10n.setWhenConversationsAutoEnd,
            ),
          ],
        ),
        // Background Mode is Android only. Transcribe Later is retired (SCA-4440): audio always uploads.
        if (PlatformService.isAndroid) ...[
          const SizedBox(height: OmiSpacing.xl),
          OmiSectionHeader(l10n.recording, trailing: SettingsTag(l10n.beta, OmiColors.textSecondary)),
          OmiSettingsGroup(
            children: [
              OmiSettingsRow.toggle(
                key: const ValueKey('settings_row_backgroundMode'),
                leading: const FaIcon(FontAwesomeIcons.towerBroadcast),
                title: l10n.backgroundModeTitle,
                subtitle: canEnableBackground || backgroundEnabled
                    ? l10n.backgroundModeDescription
                    : l10n.backgroundModeUnavailable,
                value: backgroundEnabled,
                onChanged: (backgroundEnabled || canEnableBackground) ? _setBackgroundMode : null,
              ),
            ],
          ),
        ],
      ],
    );
  }
}

// -----------------------------------------------------------------------------------------------
// Notifications & Display

/// Notifications & Display: notifications, the home screen and how conversations are listed.
class NotificationsDisplayGroupPage extends StatefulWidget {
  const NotificationsDisplayGroupPage({super.key});

  @override
  State<NotificationsDisplayGroupPage> createState() => _NotificationsDisplayGroupPageState();
}

class _NotificationsDisplayGroupPageState extends State<NotificationsDisplayGroupPage> with _GroupRows {
  String _appearanceLabel(ThemeMode mode) => switch (mode) {
        ThemeMode.system => context.l10n.appearanceSystem,
        ThemeMode.light => context.l10n.appearanceLight,
        ThemeMode.dark => context.l10n.appearanceDark,
      };

  Future<void> _showAppearancePicker() async {
    final provider = context.read<AppearanceProvider>();
    final picked = await showOmiSheet<ThemeMode>(
      context: context,
      title: context.l10n.appearance,
      builder: (sheetContext) => OmiSettingsGroup(
        children: [
          for (final mode in ThemeMode.values)
            OmiSettingsRow(
              title: _appearanceLabel(mode),
              trailing: mode == provider.mode ? Icon(Icons.check, color: OmiColors.textPrimary, size: 20) : null,
              showChevron: false,
              onTap: () => Navigator.of(sheetContext).pop(mode),
            ),
        ],
      ),
    );
    if (picked != null && mounted) await provider.setMode(picked);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final appearance = context.watch<AppearanceProvider>().mode;
    return _GroupPage(
      pageKey: 'settings_page_notifications',
      title: l10n.notificationsAndDisplay,
      children: [
        OmiSettingsGroup(
          children: [
            const ActivitySettingsRow(),
            row(SettingsDestination.notifications, icon: FontAwesomeIcons.solidBell, title: l10n.notifications),
            row(SettingsDestination.conversationDisplay, icon: FontAwesomeIcons.list, title: l10n.conversationDisplay),
            OmiSettingsRow(
              key: const ValueKey('settings_row_appearance'),
              leading: const FaIcon(FontAwesomeIcons.circleHalfStroke),
              title: l10n.appearance,
              value: _appearanceLabel(appearance),
              onTap: _showAppearancePicker,
            ),
          ],
        ),
      ],
    );
  }
}

// -----------------------------------------------------------------------------------------------
// Privacy & Data

/// Privacy & Data: data protection, and exporting or importing data.
class PrivacyDataGroupPage extends StatefulWidget {
  const PrivacyDataGroupPage({super.key});

  @override
  State<PrivacyDataGroupPage> createState() => _PrivacyDataGroupPageState();
}

class _PrivacyDataGroupPageState extends State<PrivacyDataGroupPage> with _GroupRows {
  Future<void> _setRecordingReportsEnabled(String uid, bool enabled) async {
    final saved = await ChunkDiagnostics.instance.setEnabled(uid, enabled);
    if (!mounted) return;
    if (!saved) {
      OmiFeedback.error(context, context.l10n.somethingWentWrong,
          actionLabel: context.l10n.tryAgain, onAction: () => _setRecordingReportsEnabled(uid, enabled));
    }
    setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final uid = context.select<AuthenticationProvider?, String?>((auth) {
      if (auth == null || auth.requiresReauthentication) return null;
      final user = auth.user;
      return user == null || user.isAnonymous ? null : user.uid;
    });
    return _GroupPage(
      pageKey: 'settings_page_privacy',
      title: l10n.dataAndPrivacy,
      children: [
        OmiSettingsGroup(
          children: [
            row(SettingsDestination.dataPrivacy, icon: FontAwesomeIcons.shield, title: l10n.dataProtection),
            if (uid != null && [TargetPlatform.iOS, TargetPlatform.android].contains(Theme.of(context).platform))
              ValueListenableBuilder<bool>(
                valueListenable: AnalyticsManager.trackingConsent,
                builder: (context, analyticsEnabled, _) => OmiSettingsRow.toggle(
                  key: const ValueKey('recording_reliability_reports'),
                  leading: const FaIcon(FontAwesomeIcons.stethoscope),
                  title: l10n.chunkTimelineSharing,
                  subtitle: l10n.chunkTimelineSharingDescription,
                  value: ChunkDiagnostics.instance.sharingEnabled(uid),
                  onChanged: analyticsEnabled ? (enabled) => _setRecordingReportsEnabled(uid, enabled) : null,
                ),
              ),
            ValueListenableBuilder<bool>(
              valueListenable: DataExport.exportInProgress,
              builder: (context, exporting, _) => OmiSettingsRow(
                key: settingsRowKey(SettingsDestination.exportData),
                leading: const FaIcon(FontAwesomeIcons.fileExport),
                title: l10n.exportAllData,
                subtitle: l10n.exportConversationsToJson,
                trailing: exporting ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
                showChevron: !exporting,
                onTap: exporting ? null : () => open(SettingsDestination.exportData),
              ),
            ),
            row(
              SettingsDestination.importData,
              icon: FontAwesomeIcons.fileImport,
              title: l10n.importData,
              subtitle: l10n.importDataFromOtherSources,
            ),
          ],
        ),
      ],
    );
  }
}

// -----------------------------------------------------------------------------------------------
// Help & About

/// Help & About: the help center (where Intercom is supported), What's New, and the
/// app version with a copy button.
class HelpAboutGroupPage extends StatefulWidget {
  const HelpAboutGroupPage({super.key});

  @override
  State<HelpAboutGroupPage> createState() => _HelpAboutGroupPageState();
}

class _HelpAboutGroupPageState extends State<HelpAboutGroupPage> with _GroupRows {
  String? _version;
  String? _buildNumber;
  String? _shortDeviceInfo;

  @override
  void initState() {
    super.initState();
    _loadAppAndDeviceInfo();
  }

  Future<String?> _getShortDeviceInfo() async {
    try {
      final deviceInfoPlugin = DeviceInfoPlugin();
      if (Platform.isAndroid) {
        final androidInfo = await deviceInfoPlugin.androidInfo;
        return '${androidInfo.brand} ${androidInfo.model} — Android ${androidInfo.version.release}';
      } else if (Platform.isIOS) {
        final iosInfo = await deviceInfoPlugin.iosInfo;
        return '${iosInfo.name} — iOS ${iosInfo.systemVersion}';
      }
    } catch (_) {}
    return null;
  }

  Future<void> _loadAppAndDeviceInfo() async {
    try {
      final packageInfo = await PackageInfo.fromPlatform();
      final shortDevice = await _getShortDeviceInfo();
      if (!mounted) return;
      setState(() {
        _version = packageInfo.version;
        _buildNumber = packageInfo.buildNumber;
        _shortDeviceInfo = shortDevice;
      });
    } catch (_) {}
  }

  Future<void> _copyVersionInfo() async {
    final versionPart = _buildNumber != null ? 'Omi AI ${_version ?? ""} ($_buildNumber)' : 'Omi AI ${_version ?? ""}';
    final devicePart = _shortDeviceInfo ?? context.l10n.unknownDevice;
    await OmiClipboard.copy(context, '$versionPart — $devicePart');
  }

  Widget _buildVersionInfo() {
    if (!Platform.isIOS && !Platform.isAndroid) return const SizedBox.shrink();
    final displayText = _buildNumber != null ? '${_version ?? ""} ($_buildNumber)' : (_version ?? '');
    return Row(
      key: const ValueKey('settings_row_version'),
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        Text(displayText, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
        OmiIconButton(
          icon: const Icon(Icons.copy, size: 14),
          label: context.l10n.copyToClipboard,
          color: OmiColors.textTertiary,
          onPressed: _copyVersionInfo,
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return _GroupPage(
      pageKey: 'settings_page_help',
      title: l10n.helpAndAbout,
      children: [
        OmiSettingsGroup(
          children: [
            if (PlatformService.isIntercomSupported)
              row(SettingsDestination.helpCenter, icon: FontAwesomeIcons.book, title: l10n.helpCenter),
            row(SettingsDestination.whatsNew, icon: FontAwesomeIcons.solidStar, title: l10n.whatsNew),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
        _buildVersionInfo(),
      ],
    );
  }
}
