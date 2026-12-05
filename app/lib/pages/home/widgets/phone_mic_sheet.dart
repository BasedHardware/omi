// The phone mic's one Start (SCA-6403): a sheet behind the header's device pill, offered only while
// no pendant is connected and the capture layer says the phone may start. Home has no other entry.
// Once the mic is live the pill itself is the recording indicator; Finish on its Listening page is
// the one stop.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/pages/episodes/live_episode_clock.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Whether tapping the device pill should open [PhoneMicSheet] instead of going straight to the
/// device or pairing page. False whenever the phone may not start (a kill switch, a call, another
/// owner), so the pill then behaves exactly as it did before the phone mic returned.
bool phoneMicSheetAvailable(BuildContext context) => context.read<CaptureProvider?>()?.showPhoneMicStart ?? false;

/// Opens the sheet. [deviceName] is the paired pendant, or null when none is paired; [deviceImage]
/// is its product glyph (an asset path), shown beside its status.
///
/// The sheet has no title: it is not an error. Its rows say where the pendant is and offer the
/// phone, so a reader who records with the phone on purpose is not told something is wrong. It sits
/// on [OmiColors.surface0] so its grouped cards read as cards, as Settings does.
Future<void> showPhoneMicSheet(
  BuildContext context, {
  required String? deviceName,
  String? deviceImage,
  required bool connecting,
  required VoidCallback onReconnect,
  required VoidCallback onDeviceSettings,
  required VoidCallback onConnectDevice,
}) {
  // Errors are shown on the page under the sheet, which stays mounted after the sheet closes.
  final page = context;
  return showOmiSurfaceSheet<void>(
    context: context,
    surface: () => OmiColors.surface0,
    builder: (sheet) => OmiSheetScaffold(
        child: PhoneMicSheet(
      deviceName: deviceName,
      deviceImage: deviceImage,
      connecting: connecting,
      onStart: () => startPhoneMicFrom(page, close: () => Navigator.of(sheet).pop()),
      onReconnect: () {
        Navigator.of(sheet).pop();
        onReconnect();
      },
      onDeviceSettings: () {
        Navigator.of(sheet).pop();
        onDeviceSettings();
      },
      onConnectDevice: () {
        Navigator.of(sheet).pop();
        onConnectDevice();
      },
    )),
  );
}

/// Starts the phone mic, closes the sheet, and on failure says why where the reader is: a denied
/// microphone with Open Settings (ux-contract §17.8), anything else with Try Again.
Future<void> startPhoneMicFrom(BuildContext page, {VoidCallback? close}) async {
  final capture = page.read<CaptureProvider>();
  if (!capture.canStartPhoneMic) return;
  OmiHaptics.medium();
  try {
    await capture.startPhoneMic();
    close?.call();
  } on MicrophonePermissionDenied {
    close?.call();
    if (page.mounted) {
      OmiFeedback.error(page, page.l10n.micBlockedCannotRecord,
          actionLabel: page.l10n.openSettings, onAction: () => unawaited(openAppSettings()));
    }
  } catch (_) {
    close?.call();
    if (page.mounted) {
      OmiFeedback.error(page, page.l10n.somethingWentWrong,
          actionLabel: page.l10n.retry, onAction: () => unawaited(startPhoneMicFrom(page)));
    }
  }
}

/// Two grouped cards. A paired pendant: its glyph, name and status (opens Device Settings) and
/// Reconnect while no reconnect runs. No pendant: Connect Device. And the phone: Record with Phone
/// Mic, first when there is no pendant to talk about.
class PhoneMicSheet extends StatefulWidget {
  const PhoneMicSheet({
    super.key,
    required this.deviceName,
    this.deviceImage,
    required this.connecting,
    required this.onStart,
    required this.onReconnect,
    required this.onDeviceSettings,
    required this.onConnectDevice,
  });

  final String? deviceName;
  final String? deviceImage;
  final bool connecting;
  final Future<void> Function() onStart;
  final VoidCallback onReconnect;
  final VoidCallback onDeviceSettings;
  final VoidCallback onConnectDevice;

  @override
  State<PhoneMicSheet> createState() => _PhoneMicSheetState();
}

class _PhoneMicSheetState extends State<PhoneMicSheet> {
  // The phone row shows its wait on itself and ignores a second tap (ux-contract §17.9).
  bool _starting = false;

  Future<void> _start() async {
    if (_starting) return;
    setState(() => _starting = true);
    try {
      await widget.onStart();
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // The capture layer may withdraw the phone while the sheet is open (the pendant came back, a
    // call started); the row then goes away rather than failing on tap.
    final canStart = context.select<CaptureProvider?, bool>((c) => c?.showPhoneMicStart ?? false);
    // Live, not the value at open: a reconnect that ends while the sheet is open brings Reconnect back
    // instead of leaving a spinner with no end (ux-contract §17.9).
    final connecting = context.select<DeviceProvider?, bool?>((d) => d?.isConnecting) ?? widget.connecting;
    final deviceName = widget.deviceName;
    final paired = deviceName != null;

    final phone = canStart
        ? OmiSettingsGroup(children: [
            OmiSettingsRow(
              key: const Key('phone_mic_sheet_start'),
              leading: Icon(Icons.mic_rounded, color: OmiColors.textPrimary),
              title: l10n.recordWithPhoneMic,
              subtitle: l10n.recordWithPhoneMicSubtitle,
              trailing: _starting ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
              showChevron: !_starting,
              onTap: _starting ? null : () => unawaited(_start()),
            ),
          ])
        : null;

    final Widget device;
    if (paired) {
      final image = widget.deviceImage;
      device = OmiSettingsGroup(children: [
        OmiSettingsRow(
          key: const Key('phone_mic_sheet_settings'),
          leading: image == null
              ? Icon(Icons.bluetooth_disabled_rounded, color: OmiColors.textPrimary)
              : Image.asset(image, width: 28, height: 28, fit: BoxFit.contain),
          title: deviceName,
          subtitle: connecting ? l10n.deviceConnecting : l10n.disconnected,
          trailing: connecting ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
          showChevron: true,
          onTap: widget.onDeviceSettings,
        ),
        if (!connecting)
          OmiSettingsRow(
            key: const Key('phone_mic_sheet_reconnect'),
            leading: Icon(Icons.refresh_rounded, color: OmiColors.textPrimary),
            title: l10n.reconnect,
            showChevron: false,
            onTap: widget.onReconnect,
          ),
      ]);
    } else {
      device = OmiSettingsGroup(children: [
        OmiSettingsRow(
          key: const Key('phone_mic_sheet_connect'),
          // The asset is white; tint it so it shows on the light sheet too.
          leading: Image.asset(Assets.images.logoTransparent.path, width: 20, height: 20, color: OmiColors.textPrimary),
          title: l10n.connectDevice,
          onTap: widget.onConnectDevice,
        ),
      ]);
    }

    // A paired pendant leads with where it is; with none, the phone is the way to record now.
    final groups = <Widget>[
      if (paired) device,
      if (phone != null) phone,
      if (!paired) device,
    ];
    return Column(
      key: const Key('phone_mic_sheet'),
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < groups.length; i++) ...[
          if (i > 0) const SizedBox(height: OmiSpacing.md),
          groups[i],
        ],
        const SizedBox(height: OmiSpacing.md),
      ],
    );
  }
}

/// The header pill while the phone mic owns capture: a dot, "Phone" and how long it has run.
/// The dot is red while listening and grey while paused.
class PhoneMicRecordingPillContent extends StatelessWidget {
  const PhoneMicRecordingPillContent({super.key, required this.paused, required this.startedAt});

  final bool paused;
  final DateTime? startedAt;

  @override
  Widget build(BuildContext context) {
    final style = OmiType.caption.copyWith(
        fontSize: 12, // omi-ux-allow: font-size-literal -- the device pill's other states are 12pt
        fontWeight: FontWeight.bold,
        color: OmiColors.textPrimary);
    return Row(
      key: const Key('phone_mic_recording_pill'),
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(Icons.circle, size: 8, color: paused ? OmiColors.textTertiary : OmiColors.danger),
        const SizedBox(width: 6),
        Text(context.l10n.phone, style: style),
        // A clock (0:42, 12:05) rather than the list's 42s / 3m 12s, so the header does not jump.
        if (startedAt != null)
          LiveEpisodeClock(
            clock: () => LiveRunningLength.now(),
            builder: (context, now) {
              final seconds = now.difference(startedAt!).inSeconds;
              if (seconds <= 0) return const SizedBox.shrink();
              return Padding(
                padding: const EdgeInsets.only(left: 6),
                child: Text(OmiDuration.offset(seconds),
                    style: style.copyWith(
                        fontWeight: FontWeight.w500,
                        color: OmiColors.textSecondary,
                        fontFeatures: const [FontFeature.tabularFigures()])),
              );
            },
          ),
      ],
    );
  }
}
