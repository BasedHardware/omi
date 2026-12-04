// SCA-6567: Home's row for a capture stall that has made no progress for hours. It only reads the
// notice CaptureWedgeMonitor declares; detection, thresholds and the flag live there. Same geometry
// as QuietPayerRow. One action, in the app only.

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/conversations/sync_pending_work.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/capture_stall_notice.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The surface name the row's Retry reports through [CaptureWedgeMonitor.onRecoveryActioned].
const captureStallRowSurface = 'home_capture_stall';

/// One row naming what is stuck, how much audio, and for how long, with the one action that fixes it.
///
/// Phone queue not uploading: Fix opens Offline Sync details for the phone queue, the page that
/// owns the upload retry. Audio stuck on the Omi: Retry runs the monitor's own retry, the tap the
/// live page's capture line uses.
class CaptureStallRow extends StatelessWidget {
  const CaptureStallRow({super.key, required this.notice, this.monitor, this.openPhoneQueue, this.retryTransfer});

  final CaptureStallNotice notice;

  /// Whose retry Retry runs; defaults to [CaptureWedgeMonitor.instance].
  final CaptureWedgeMonitor? monitor;

  /// What Fix opens; tests swap in a fake. Defaults to Offline Sync details for the phone queue.
  final void Function(BuildContext context)? openPhoneQueue;

  /// What Retry runs; tests swap in a fake. Defaults to the monitor's retry.
  final VoidCallback? retryTransfer;

  void _fix(BuildContext context) {
    final open = openPhoneQueue;
    if (open != null) return open(context);
    final sync = context.read<SyncProvider?>();
    if (sync != null) openOfflineSyncDetails(context, sync, phoneLocal: true);
  }

  void _retry() {
    final retry = retryTransfer;
    if (retry != null) return retry();
    final wedge = monitor ?? CaptureWedgeMonitor.instance;
    wedge.onRecoveryActioned(surface: captureStallRowSurface);
    wedge.retryVisibleEpisode();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final minutes = notice.pendingAudio.inMinutes;
    final hours = notice.stalledFor.inHours;
    final onPhone = notice.condition == CaptureStallCondition.phoneQueueNotUploading;
    final title = onPhone ? l10n.captureStallPhoneTitle : l10n.captureStallDeviceTitle;
    final body =
        onPhone ? l10n.captureStallPhoneMessage(minutes, hours) : l10n.captureStallDeviceMessage(minutes, hours);
    final headlineSize = OmiType.headline.fontSize!;
    final largeText = MediaQuery.textScalerOf(context).scale(headlineSize) > headlineSize * 1.3;
    final message = Row(
      children: [
        ExcludeSemantics(
          child: SizedBox.square(
            dimension: 10,
            child: DecoratedBox(decoration: BoxDecoration(color: OmiColors.warning, shape: BoxShape.circle)),
          ),
        ),
        const SizedBox(width: OmiSpacing.sm),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(title, style: OmiType.headline),
              Text(body, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
            ],
          ),
        ),
      ],
    );
    final action = OmiButton(
      key: ValueKey(onPhone ? 'capture_stall_fix' : 'capture_stall_retry'),
      label: onPhone ? l10n.captureStallPhoneFix : l10n.captureStallDeviceRetry,
      variant: OmiButtonVariant.secondary,
      size: OmiButtonSize.compact,
      pill: true,
      onPressed: onPhone ? () => _fix(context) : _retry,
    );
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 0),
      child: MergeSemantics(
        child: DecoratedBox(
          key: const ValueKey('capture_stall_row'),
          decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.xlAll),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.sm, OmiSpacing.sm),
            child: largeText
                ? Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [message, const SizedBox(height: OmiSpacing.sm), action],
                  )
                : Row(children: [Expanded(child: message), const SizedBox(width: OmiSpacing.sm), action]),
          ),
        ),
      ),
    );
  }
}
