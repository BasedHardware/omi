// The phone mic's one Start (SCA-6403): a sheet behind the header's device pill, offered only while
// no pendant is connected and the capture layer says the phone may start. Home has no other entry.
// Once the mic is live the pill itself is the recording indicator; Finish on its Listening page is
// the one stop.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/pages/episodes/live_episode_clock.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Whether tapping the device pill should open [PhoneMicSheet] instead of going straight to the
/// device or pairing page. False whenever the phone may not start (a kill switch, a call, another
/// owner), so the pill then behaves exactly as it did before the phone mic returned.
bool phoneMicSheetAvailable(BuildContext context) => context.read<CaptureProvider?>()?.showPhoneMicStart ?? false;

/// Opens the sheet. [deviceName] is the paired pendant, or null when none is paired.
Future<void> showPhoneMicSheet(
  BuildContext context, {
  required String? deviceName,
  required bool connecting,
  required VoidCallback onReconnect,
  required VoidCallback onDeviceSettings,
  required VoidCallback onConnectDevice,
}) {
  // Errors are shown on the page under the sheet, which stays mounted after the sheet closes.
  final page = context;
  return showOmiSheet<void>(
    context: context,
    title: context.l10n.deviceNotConnected,
    builder: (sheet) => PhoneMicSheet(
      deviceName: deviceName,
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
    ),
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

/// "Device Not Connected": record with the phone instead, or get the pendant back.
class PhoneMicSheet extends StatelessWidget {
  const PhoneMicSheet({
    super.key,
    required this.deviceName,
    required this.connecting,
    required this.onStart,
    required this.onReconnect,
    required this.onDeviceSettings,
    required this.onConnectDevice,
  });

  final String? deviceName;
  final bool connecting;
  final Future<void> Function() onStart;
  final VoidCallback onReconnect;
  final VoidCallback onDeviceSettings;
  final VoidCallback onConnectDevice;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // The capture layer may withdraw the phone while the sheet is open (the pendant came back, a
    // call started); the Start then goes away rather than failing on tap.
    final canStart = context.select<CaptureProvider?, bool>((c) => c?.showPhoneMicStart ?? false);
    final paired = deviceName != null;
    return Column(
      key: const Key('phone_mic_sheet'),
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          paired
              ? '$deviceName · ${connecting ? l10n.deviceConnecting : l10n.disconnected}'
              : l10n.recordWithPhoneMicSubtitle,
          style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
        ),
        const SizedBox(height: OmiSpacing.lg),
        if (canStart)
          OmiButton(
            key: const Key('phone_mic_sheet_start'),
            label: l10n.recordWithPhoneMic,
            icon: Icons.mic_rounded,
            expand: true,
            onPressed: onStart,
          ),
        if (paired && !connecting) ...[
          const SizedBox(height: OmiSpacing.sm),
          OmiButton.secondary(
            key: const Key('phone_mic_sheet_reconnect'),
            label: l10n.reconnect,
            expand: true,
            onPressed: onReconnect,
          ),
        ],
        if (!paired) ...[
          const SizedBox(height: OmiSpacing.sm),
          OmiButton.secondary(
            key: const Key('phone_mic_sheet_connect'),
            label: l10n.connectDevice,
            expand: true,
            onPressed: onConnectDevice,
          ),
        ],
        if (paired) ...[
          const SizedBox(height: OmiSpacing.xs),
          OmiButton.tertiary(
            key: const Key('phone_mic_sheet_settings'),
            label: l10n.deviceSettings,
            expand: true,
            onPressed: onDeviceSettings,
          ),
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
