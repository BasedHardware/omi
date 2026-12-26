// The live row and the Finishing… row: what is capturing now, and what the reader just ended.
// Both are drawn with HomeRowShell, so they line up with every other Home row.

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/capture_state_labels.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/pages/conversations/widgets/live_capture_card.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/pages/conversations/widgets/quiet_status_marks.dart';
import 'package:omi/pages/episodes/episode_presentation.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/pages/phone_calls/active_call_page.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/ui/components/local_stt_recovery_notice.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// What the capture row paints. Transcript edits and a new device object do not
/// belong here: they were rebuilding this row on every segment notify.
typedef HomeCaptureRowSnapshot = ({
  CaptureDisplayState state,
  String? source,
  bool verified,
  bool awaitingFirstAudio,
  bool admitted,
  LivePreviewController? preview,
  DeviceType? deviceType,
  bool socketReady,
  bool segmentsEmpty,
  bool photosEmpty,
  bool resume,
});

/// Fields the capture row reads. Stable when segments change but stay empty or
/// stay non-empty, and when only [CaptureProvider.segmentsPhotosVersion] bumps.
HomeCaptureRowSnapshot homeCaptureRowSnapshot(CaptureProvider capture) {
  final state = EpisodePresentation.displayState(capture);
  return (
    state: state,
    source: capture.liveCaptureSource,
    verified: capture.pendantCaptureVerified,
    awaitingFirstAudio: state == CaptureDisplayState.connecting && capture.pendantAwaitingFirstAudio,
    admitted: capture.liveWordsShown,
    preview: capture.livePreview,
    deviceType: capture.recordingDevice?.type,
    socketReady: capture.transcriptServiceReady,
    segmentsEmpty: capture.segments.isEmpty,
    photosEmpty: capture.photos.isEmpty,
    resume: capture.isPaused && PausedPendantReminder.instance.offersResume,
  );
}

/// The one live row, first in Today while anything captures.
class HomeLiveRowView extends StatelessWidget {
  const HomeLiveRowView({super.key, required this.row});

  final HomeLiveRow row;

  @override
  Widget build(BuildContext context) {
    final failure = context.select<CaptureProvider, Object?>((c) => c.localSttFailure);
    final Widget body = switch (row.kind) {
      HomeLiveKind.call => const _CallRow(),
      // The server's conversation in progress is its own row, as every conversation is: its live tile,
      // "Listening" until it has a title, its running length, and the latest words from that window.
      HomeLiveKind.conversation => ConversationListItem(
          key: ValueKey(row.conversation!.id),
          conversation: row.conversation!,
          conversationIdx: 0,
          fromHomeLiveSlot: true,
          date: homeDay(row.conversation!.startedAt ?? row.conversation!.createdAt),
        ),
      // A capture the server shows no conversation for yet.
      HomeLiveKind.capture => const _CaptureRow(),
    };
    if (failure == null || row.kind == HomeLiveKind.call) return body;
    final capture = context.read<CaptureProvider>();
    return Column(
      key: const Key('home_live_row'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        body,
        LocalSttRecoveryNotice(
          failure: capture.localSttFailure!,
          onRetry: capture.retryLocalTranscription,
          onSetup: () => routeToPage(context, const TranscriptionSettingsPage()),
        ),
      ],
    );
  }
}

class _CaptureRow extends StatelessWidget {
  const _CaptureRow();

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final snap = context.select<CaptureProvider, HomeCaptureRowSnapshot>(homeCaptureRowSnapshot);
    final state = snap.state;
    final source = snap.source;
    final verified = snap.verified;
    final admitted = snap.admitted;
    final preview = snap.preview;
    final socketReady = snap.socketReady;
    final capture = context.read<CaptureProvider>();
    final micTaken = state == CaptureDisplayState.paused && capture.isCallActive;
    final copy = captureCardCopy(l10n, state, micTaken: micTaken, socketDown: !socketReady);
    final listening = EpisodePresentation.isListening(state);
    final noAudio = state == CaptureDisplayState.noAudio;
    final resumable = snap.resume && state == CaptureDisplayState.paused && source != 'phone' && !capture.isCallActive;
    final checking = source == null || state == CaptureDisplayState.connecting;
    if (checking && snap.awaitingFirstAudio) {
      // Connected again, and only a sound is missing: nothing is being checked, and it is not a claim
      // to be listening either.
      return HomeRowShell(
        key: const Key('home_live_row'),
        tile: HomeRowTile(child: Icon(Icons.circle, size: 10, color: OmiColors.textTertiary)),
        title: l10n.waitingForSound,
        subtitle: l10n.connected,
      );
    }
    if (checking) {
      return HomeRowShell(
        key: const Key('home_live_row'),
        tile: const HomeRowTile(child: QuietSpinner(size: OmiSpinnerSize.small)),
        title: l10n.checkingRecording,
        subtitle: l10n.connected,
      );
    }
    final title = copy.status;
    final titleSaysAll =
        state == CaptureDisplayState.resumePending || (state == CaptureDisplayState.paused && copy.detail == null);

    final canShowPreview = source != 'phone' &&
        snap.deviceType == DeviceType.omi &&
        verified &&
        admitted &&
        listening &&
        snap.segmentsEmpty &&
        snap.photosEmpty;

    Widget subtitle() {
      if (!listening) {
        return Text(
          copy.detail ?? copy.status,
          key: const Key('home_live_row_subtitle'),
          style: HomeRowShell.subtitleStyle,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
        );
      }
      return ListenableBuilder(
        listenable: preview ?? const AlwaysStoppedAnimation<double>(0),
        builder: (context, _) {
          final localLine = context.select<CaptureProvider, String?>((c) {
            if (!listening || (source != 'phone' && !verified) || c.segments.isEmpty) return null;
            // Ignore account-wide snapshots and lines from a closed capture.
            final recording = c.activeRecordingId;
            if (recording == null || c.hasClosedServerRecording(recording)) return null;
            final last = c.segments.last;
            return c.locallyReceivedSegmentIds.contains(last.id) ? last.text.trim() : null;
          });
          final latest =
              localLine ?? (canShowPreview && preview?.admitted == true ? preview!.latestLine?.trim() : null);
          final start = context.select<CaptureProvider, DateTime?>((c) => c.liveWindowStartedAt);
          return LiveRunningLength(
              startedAt: start,
              builder: (context, elapsed) => Text(
                    [if (elapsed.isNotEmpty) elapsed, latest == null || latest.isEmpty ? l10n.live : latest]
                        .join(' · '),
                    key: const Key('home_live_row_subtitle'),
                    style: HomeRowShell.subtitleStyle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ));
        },
      );
    }

    void open() => routeToPage(context, LiveEpisodePage(topConversationId: capture.topConversationId));

    void attempt(Future<void> Function() action) {
      OmiHaptics.medium();
      action().catchError((Object _) {
        // Say so where the reader is, with the way forward: try it again.
        if (context.mounted) {
          OmiFeedback.error(context, l10n.somethingWentWrong, actionLabel: l10n.retry, onAction: () => attempt(action));
        }
      });
    }

    final Widget dot = switch (state) {
      CaptureDisplayState.reconnecting ||
      CaptureDisplayState.pausePending ||
      CaptureDisplayState.resumePending ||
      CaptureDisplayState.connecting =>
        const QuietSpinner(size: OmiSpinnerSize.small),
      // Only lost audio is a warning. Offline or not transcribing still records: the live dot.
      _ when noAudio => Icon(Icons.circle, size: 10, color: OmiColors.warning),
      CaptureDisplayState.paused ||
      CaptureDisplayState.muted =>
        Icon(Icons.circle, size: 10, color: OmiColors.textTertiary),
      _ => const QuietLiveMark(),
    };

    return CaptureStateAnnouncement(
      message: captureStateLabel(l10n, state),
      child: HomeRowShell(
        key: const Key('home_live_row'),
        tile: HomeRowTile(outline: noAudio ? OmiColors.warning : null, child: dot),
        title: title,
        // The title already says all there is to say: no second line repeats it.
        subtitleWidget: titleSaysAll ? null : subtitle(),
        semanticsLabel: listening ? null : [title, if (copy.detail != null) copy.detail].join(', '),
        semanticsHint: l10n.liveTranscript,
        // No chevron: no Home row carries one; the row itself is the tap target.
        trailing: noAudio
            ? HomeRowAction(
                key: const Key('home_live_reconnect'),
                label: l10n.reconnect,
                onPressed: () => attempt(capture.reconnectRecordingPendant))
            : resumable
                ? HomeRowAction(
                    key: const Key('home_live_resume'),
                    label: l10n.resume,
                    onPressed: () => attempt(() => capture.resumeCapture(source: CaptureMuteSource.homeRow)))
                : null,
        actionTrailing: noAudio || resumable,
        onTap: open,
      ),
    );
  }
}

class _CallRow extends StatelessWidget {
  const _CallRow();

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final call = context.watch<PhoneCallProvider>();
    final title = switch (call.callState) {
      PhoneCallState.connecting => l10n.callStateConnecting,
      PhoneCallState.ringing => l10n.callStateRinging,
      _ => l10n.listening,
    };
    final elapsed = call.callState == PhoneCallState.active ? call.callDuration : null;
    final lastLine = call.transcriptSegments.lastOrNull?.text.trim();
    final parts = [
      if (elapsed != null) LiveCaptureCard.formatElapsed(elapsed),
      if (lastLine != null && lastLine.isNotEmpty) '“$lastLine”',
    ];
    return HomeRowShell(
      key: const Key('home_live_call_row'),
      tile: HomeRowTile(child: Icon(Icons.phone_in_talk_rounded, size: 18, color: OmiColors.textPrimary)),
      title: title,
      subtitle: parts.isEmpty ? null : parts.join(' · '),
      semanticsHint: l10n.openCall,
      onTap: () => routeToPage(context, const ActiveCallPage(), fullWindow: true),
    );
  }
}

/// The conversation the reader just ended: tappable, and replaced in place by the server's row.
class HomeFinishingRowView extends StatelessWidget {
  const HomeFinishingRowView({super.key, required this.row});

  final HomeFinishingRow row;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final id = context.select<ConversationsV3Provider?, String?>((p) => p?.finishConversationId);
    // Only its length: until the server's row is visible this phone does not know the step (the
    // transcript may still be queued), and once it is, that row takes this one's place and says it.
    final seconds = row.conversation.getDurationInSeconds();
    final length = seconds > 0 ? OmiDuration.compact(seconds, l10n) : null;

    void open() {
      // Wherever Home found its row: the list, or the processing rows the list has not caught up with.
      final list = context.read<ConversationProvider>();
      final target = id == null
          ? null
          : [...list.conversations, ...list.processingConversations]
              .where((c) => c.id == id && c.id != OptimisticProcessingPlaceholder.id)
              .firstOrNull;
      if (target != null) {
        routeToPage(context, ConversationDetailPage(conversation: target));
        return;
      }
      // Nothing to open yet: say so instead of doing nothing.
      OmiFeedback.info(context, l10n.homeFinishingOpensWhenReady);
    }

    return HomeRowShell(
      key: const Key('home_finishing_row'),
      tile: const HomeRowTile(child: QuietSpinner(size: OmiSpinnerSize.small)),
      title: l10n.episodeFinishingUp,
      subtitle: length,
      onTap: open,
    );
  }
}
