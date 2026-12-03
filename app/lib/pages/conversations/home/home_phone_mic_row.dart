// Home's explicit phone-mic Start (SCA-6403): one row, shown only while nothing else owns capture.
// Once the mic is live, Home's one live row stands for it and Finish on its Listening page stops it.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// "Record with Phone Mic" with a Start action, first on Home while the phone mic is free.
///
/// The capture layer decides whether the phone may start ([CaptureProvider.canStartPhoneMic]: no
/// pendant, call or other owner holds capture); this row only asks. It draws nothing otherwise.
class HomePhoneMicStartRow extends StatefulWidget {
  const HomePhoneMicStartRow({super.key});

  @override
  State<HomePhoneMicStartRow> createState() => _HomePhoneMicStartRowState();
}

class _HomePhoneMicStartRowState extends State<HomePhoneMicStartRow> {
  bool _starting = false;

  Future<void> _start() async {
    if (_starting) return;
    final capture = context.read<CaptureProvider>();
    if (!capture.canStartPhoneMic) return;
    OmiHaptics.medium();
    setState(() => _starting = true);
    try {
      await capture.startPhoneMic();
    } on MicrophonePermissionDenied {
      // A known cause with its own way forward: the microphone is not allowed (ux-contract §17.8).
      if (mounted) {
        OmiFeedback.error(context, context.l10n.micBlockedCannotRecord,
            actionLabel: context.l10n.openSettings, onAction: () => unawaited(openAppSettings()));
      }
    } catch (_) {
      // Say so where the reader is, with the way forward: start again.
      if (mounted) {
        OmiFeedback.error(context, context.l10n.somethingWentWrong,
            actionLabel: context.l10n.retry, onAction: () => unawaited(_start()));
      }
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final canStart = context.select<CaptureProvider, bool>((c) => c.canStartPhoneMic);
    // Starting: the row holds its place (with the spinner) until the live row replaces it.
    if (!canStart && !_starting) return const SizedBox.shrink();
    final l10n = context.l10n;
    return HomeRowShell(
      key: const Key('home_phone_mic_start_row'),
      tile: HomeRowTile(child: Icon(Icons.fiber_manual_record_rounded, size: 14, color: OmiColors.danger)),
      title: l10n.recordWithPhoneMic,
      semanticsLabel: '${l10n.start}, ${l10n.recordWithPhoneMic}',
      // The card is one button. Its trailing label shares that tap target and stays the same
      // width while the permission prompt is open.
      trailing: Container(
        key: const Key('home_phone_mic_start'),
        height: 36,
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.pillAll),
        child: Stack(alignment: Alignment.center, children: [
          Opacity(
            opacity: _starting ? 0 : 1,
            child: Text(l10n.start,
                style: OmiType.subhead.copyWith(color: OmiColors.textPrimary, fontWeight: FontWeight.w600)),
          ),
          if (_starting) OmiSpinner(size: OmiSpinnerSize.small, color: OmiColors.textDisabled),
        ]),
      ),
      onTap: _starting ? null : _start,
    );
  }
}
