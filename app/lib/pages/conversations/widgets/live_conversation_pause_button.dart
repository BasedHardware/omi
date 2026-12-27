// Pause and resume for the conversation in progress: the shared toggle and the button the live
// bar shows for it. The capture's state stays with CaptureProvider; this file only asks it.
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversations/capture_state_labels.dart';
import 'package:omi/pages/conversations/widgets/live_capture_card.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_end_button.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/footer_glass.dart';

/// Pauses the capture, or resumes one the reader paused: the action of Home's live card.
Future<void> toggleCapturePause(BuildContext context, CaptureProvider provider) async {
  try {
    OmiHaptics.medium();
    if (provider.isPaused) {
      await provider.resumeCapture(source: CaptureMuteSource.liveBar);
    } else {
      await provider.pauseCapture(source: CaptureMuteSource.liveBar);
    }
  } catch (_) {
    // Say so rather than leave an unhandled future.
    if (context.mounted) {
      OmiFeedback.error(
        context,
        context.l10n.somethingWentWrong,
        actionLabel: context.l10n.tryAgain,
        onAction: () => toggleCapturePause(context, provider),
      );
    }
  }
}

/// Experimental design: Pause at the start of a live conversation's bar, opposite End. A frosted
/// circle that pauses the capture this phone is running and resumes it, the same action as the
/// Pause on Home's live card. Shown only where End is: for the conversation this phone captures.
/// Nothing while the capture cannot be paused (a photo device) or the system holds the microphone.
class LiveConversationPauseButton extends StatelessWidget {
  const LiveConversationPauseButton({super.key, required this.conversation, this.trailingGap = 10});

  final ServerConversation conversation;
  final double trailingGap;

  /// A pause the reader chose, as Home's live card reads it.
  static bool readerPaused(CaptureProvider capture) {
    if (capture.liveCaptureSource != null) {
      return capture.isPaused && capture.recordingState == RecordingState.pause;
    }
    return capture.isPaused;
  }

  /// A pause on this phone says nothing about a different device's live conversation.
  static bool pausedFor(BuildContext context, ServerConversation conversation) {
    return _owns(context, conversation, onlyPaused: true);
  }

  /// The pendant has not confirmed the reader's Pause or Resume yet, so nothing may say Paused.
  static bool pendingIn(BuildContext context) =>
      context.select<CaptureProvider?, bool>((capture) => capture?.pausePending ?? false);

  static bool _owns(BuildContext context, ServerConversation conversation, {bool onlyPaused = false}) {
    final (liveId, device) = context.select<ConversationsV3Provider?, (String?, String?)>(
      (v3) => (v3?.live?.id, v3?.live?.v3?.captureDeviceId),
    );
    return context.select<CaptureProvider?, bool>((capture) {
      if (capture == null) return false;
      final paused = readerPaused(capture);
      if (onlyPaused && !paused) return false;
      if (paused && capture.verifiedLiveServerRecordingId == null) {
        final previous = capture.pausedServerRecordingId;
        final sources = conversation.v3?.recordingIds;
        if (previous != null && sources != null && sources.isNotEmpty) {
          // File uploads identify this phone by device. A stale segment alone cannot override a source mismatch.
          return LiveConversationEndButton.fedByThisDevice(conversation,
                  currentLiveId: liveId, liveCaptureDeviceId: device) ||
              sources.contains(previous);
        }
      }
      return LiveConversationEndButton.phoneCaptures(conversation, capture,
          currentLiveId: liveId, liveCaptureDeviceId: device);
    });
  }

  static bool _available(CaptureProvider capture) {
    final paused = readerPaused(capture);
    final micTaken = captureInterruption(
          interrupted: capture.recordingState == RecordingState.interrupted,
          readerPaused: paused,
          osHoldsMic: capture.isCallActive,
        ) ==
        CaptureInterruption.micTaken;
    return !micTaken && LiveCaptureCard.canPause(capture.recordingDevice, source: capture.liveCaptureSource);
  }

  @override
  Widget build(BuildContext context) {
    final shown = _owns(context, conversation) && context.select<CaptureProvider, bool>(_available);
    if (!shown) return const SizedBox.shrink();
    final paused = context.select<CaptureProvider, bool>(readerPaused);
    final label = paused ? context.l10n.resume : context.l10n.pause;
    void toggle() => toggleCapturePause(context, context.read<CaptureProvider>());
    return Padding(
      padding: EdgeInsetsDirectional.only(end: trailingGap),
      child: Semantics(
        button: true,
        label: label,
        excludeSemantics: true,
        onTap: toggle,
        child: FooterGlassSurface(
          key: const Key('live_conversation_pause'),
          height: 56,
          circle: true,
          raised: true,
          onTap: toggle,
          child: Icon(paused ? Icons.play_arrow_rounded : Icons.pause_rounded, size: 26, color: OmiColors.textPrimary),
        ),
      ),
    );
  }
}
