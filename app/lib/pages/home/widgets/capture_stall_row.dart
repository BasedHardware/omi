// Home's row for a capture stall: six hours with no forward progress, with the
// audio waiting on the phone or still on the Omi. The shape of [QuietPayerRow]
// and one action, the one that moves the queue. It is the monitor's slow-burn
// declaration that draws it, so Activity and the bell speak for the same state.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/conversations/sync_pending_work.dart';
import 'package:omi/pages/episodes/episode_presentation.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Whole minutes of kept audio the row names; it rounds down, never ahead of
/// what the reader actually has.
int captureStallMinutes(CaptureStall stall) => stall.pendingSeconds ~/ 60;

/// Whether Home shows the row for [stall] in this state. Pure, so the rules are
/// tested without widgets. Live capture and a conversation being finished keep
/// the slot clear, as for the quiet-payer row, so the row never competes with
/// the live card. Pendant audio waiting to sync is one of those for the phone
/// queue; for audio stuck on the Omi it is the condition itself, so there it
/// is not.
bool captureStallHomeVisible({
  required CaptureStall? stall,
  required bool capturing,
  required bool processing,
  required bool held,
  required bool waitingOnPendant,
  required bool liveWindow,
}) =>
    stall != null &&
    !capturing &&
    !processing &&
    !held &&
    !liveWindow &&
    !(waitingOnPendant && stall.kind == CaptureStallKind.phone);

/// Home's row for a capture stall (SCA-6567). Phone queue: the title says the
/// recordings are not uploading and **Fix** opens Offline Sync's phone-local
/// details, the surface that owns the retry. Capture device: the title says the
/// audio is stuck on the Omi and **Retry** calls the monitor's existing transfer
/// retry, the same tap path as the live page.
class CaptureStallRow extends StatelessWidget {
  const CaptureStallRow({
    super.key,
    required this.stall,
    required this.monitor,
    this.onShown,
    this.openDetails,
    this.onRetry,
  });

  final CaptureStall stall;
  final CaptureWedgeMonitor monitor;

  /// Marks the day's record as shown; tests swap in a fake.
  final Future<void> Function()? onShown;

  /// The page Fix opens; tests swap in a fake.
  final void Function(BuildContext context)? openDetails;

  /// Stands in for the transfer retry in tests.
  final void Function()? onRetry;

  @override
  Widget build(BuildContext context) {
    // A missing provider is an unknown answer: the row waits.
    final capturing = context.select<CaptureProvider?, bool>(
      (capture) =>
          capture == null || EpisodePresentation.streamingSource(capture) != null || capture.isPendantBatchRecording,
    );
    final processing = context.select<ConversationProvider?, bool>(
      (list) => list == null || list.processingConversations.isNotEmpty,
    );
    final held = context.select<LocalRecordingsProvider?, bool>(
      (recordings) => recordings == null || recordings.recordings.isNotEmpty,
    );
    final waitingOnPendant = context.select<SyncProvider?, bool>(
      (sync) => sync == null || sync.missingWalsOnDevice.isNotEmpty,
    );
    // The open v3 conversation is Home's top row and is not in the conversation list.
    final liveWindow = context.select<ConversationsV3Provider?, bool>((v3) => v3 == null || v3.live != null);
    if (!captureStallHomeVisible(
      stall: stall,
      capturing: capturing,
      processing: processing,
      held: held,
      waitingOnPendant: waitingOnPendant,
      liveWindow: liveWindow,
    )) {
      return const SizedBox.shrink();
    }
    return _ShownCaptureStallRow(
      stall: stall,
      monitor: monitor,
      onShown: onShown,
      openDetails: openDetails,
      onRetry: onRetry,
    );
  }
}

/// The row itself, mounted only once every gate passed: its first frame is what
/// counts as shown in the day record.
class _ShownCaptureStallRow extends StatefulWidget {
  const _ShownCaptureStallRow({
    required this.stall,
    required this.monitor,
    this.onShown,
    this.openDetails,
    this.onRetry,
  });

  final CaptureStall stall;
  final CaptureWedgeMonitor monitor;
  final Future<void> Function()? onShown;
  final void Function(BuildContext context)? openDetails;
  final void Function()? onRetry;

  @override
  State<_ShownCaptureStallRow> createState() => _ShownCaptureStallRowState();
}

class _ShownCaptureStallRowState extends State<_ShownCaptureStallRow> {
  @override
  void initState() {
    super.initState();
    // On screen, not merely mounted: a row that never reached a frame is fired,
    // not shown.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      unawaited((widget.onShown ?? widget.monitor.markCaptureStallShown)());
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final stall = widget.stall;
    final onOmi = stall.kind == CaptureStallKind.device;
    final minutes = captureStallMinutes(stall);
    final headlineSize = OmiType.headline.fontSize!;
    final largeText = MediaQuery.textScalerOf(context).scale(headlineSize) > headlineSize * 1.3;
    final message = Row(
      children: [
        ExcludeSemantics(
          child: SizedBox.square(
            dimension: 10,
            child: DecoratedBox(decoration: BoxDecoration(color: OmiColors.textTertiary, shape: BoxShape.circle)),
          ),
        ),
        const SizedBox(width: OmiSpacing.sm),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                onOmi ? l10n.captureStallDeviceTitle : l10n.captureStallPhoneTitle,
                style: OmiType.headline,
                key: const ValueKey('capture_stall_title'),
              ),
              Text(
                onOmi ? l10n.captureStallDeviceMessage(minutes) : l10n.captureStallPhoneMessage(minutes),
                style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
              ),
            ],
          ),
        ),
      ],
    );
    final action = OmiButton(
      key: const ValueKey('capture_stall_action'),
      label: onOmi ? l10n.captureStallRetry : l10n.captureStallFix,
      variant: OmiButtonVariant.secondary,
      size: OmiButtonSize.compact,
      pill: true,
      onPressed: () {
        if (onOmi) {
          (widget.onRetry ?? widget.monitor.retryCaptureStall)();
          return;
        }
        final open = widget.openDetails;
        if (open != null) {
          open(context);
          return;
        }
        openOfflineSyncDetails(context, context.read<SyncProvider>(), phoneLocal: true);
      },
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
