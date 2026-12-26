import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_end_button.dart';
import 'package:omi/pages/episodes/finished_capture_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/utils/reliability_experiments.dart';

/// What the live page showed when Finish was tapped. The page keeps it on screen until the server
/// has answered, and after a failure, so the reader never watches their transcript vanish before
/// the request that could fail (ux-contract §17.3).
typedef HeldCapture = ({List<TranscriptSegment> segments, List<ConversationPhoto> photos});

HeldCapture? holdCapture(CaptureProvider provider) => provider.segments.isEmpty && provider.photos.isEmpty
    ? null
    : (segments: List<TranscriptSegment>.of(provider.segments), photos: List<ConversationPhoto>.of(provider.photos));

/// The account's live window is a valid Finish target only if this device captures it.
String? ownedLiveFinishId(BuildContext context, CaptureProvider capture) =>
    ownedLiveConversationId(context.read<ConversationsV3Provider?>(), capture);

/// [ownedLiveFinishId] for a caller that holds the providers rather than a context.
String? ownedLiveConversationId(ConversationsV3Provider? conversations, CaptureProvider capture) {
  final live = conversations?.live;
  return live != null &&
          LiveConversationEndButton.phoneCaptures(live, capture,
              currentLiveId: live.id, liveCaptureDeviceId: live.v3?.captureDeviceId)
      ? live.id
      : null;
}

/// Finish the live capture: the one path behind the live page's Finish, Home's Wrap Up and the
/// record button's stop. It always answers with a [FinishOutcome]; it never throws.
///
/// [retry] sends Process Now again after a failed Finish even when the page shows nothing new: the
/// failed request processed nothing, and the controller already moved its transcript aside.
///
/// A verified [liveConversationId] allows Process Now before any transcript arrives.
///
/// A phone-mic capture (SCA-6403) always sends its Finish, heard or not: the Finish is what stops
/// the phone and seals its audio, so it may never be skipped as "nothing new". It is sent once; a
/// Finish that made no request is saved for later, and a failed one reports failed.
Future<FinishOutcome> finishLiveCapture(
  BuildContext context,
  CaptureProvider provider, {
  EpisodeProvider? episodes,
  bool retry = false,
  String? liveConversationId,
}) async {
  final v3Feedback = context.read<ConversationsV3Provider?>()?.finishFeedbackEnabled ?? false;
  final preview = provider.livePreview;
  final recentClose = _recentServerClose(provider);
  final finished = provider.lastClientFinish;
  final closeIsLatest = recentClose != null && (finished == null || recentClose.at.isAfter(finished.at));
  // Words the preview heard before the last close or Finish were already processed (the preview
  // keeps its lines across both). A new preview session starts its count again.
  final baseline = closeIsLatest
      ? (words: recentClose.previewWords, session: recentClose.previewSession)
      : finished == null
          ? null
          : (words: finished.previewWords, session: finished.previewSession);
  final heardSinceClose = preview != null &&
      (baseline == null || baseline.session != preview.sessionGeneration
          ? preview.lines.isNotEmpty
          : preview.totalWordsSeen > baseline.words);
  final hadContent = provider.segments.isNotEmpty || provider.photos.isNotEmpty || heardSinceClose;
  final owned = liveConversationId != null;
  final phoneMic = provider.liveCaptureSource == 'phone';
  if (hadContent || retry || owned || phoneMic || (v3Feedback && provider.verifiedLiveServerRecordingId != null)) {
    final previousFinish = provider.lastClientFinish;
    // Process Now can close a recording before Listen announces its successor: a verified recording
    // the server already closed is the previous window's, not the one this tap finishes.
    final verified = provider.verifiedLiveServerRecordingId;
    final finishingRecording = verified != null && !provider.hasClosedServerRecording(verified) ? verified : null;
    final reportEnd = retry ? null : provider.beginHomeRowEndTap(conversationId: liveConversationId);
    provider.noteClientFinish();
    final thisFinish = provider.lastClientFinish;
    FinishOutcome outcome;
    try {
      // Ending the capture fires the shared finalize hook, which closes the episode.
      final answer = await provider.finishCaptureWithOutcome(liveConversationId: liveConversationId);
      if (v3Feedback && answer.absence == ProcessAbsence.notFound) {
        // The pointer may be gone before a result is available, or the server may have captured nothing.
        // A close is this Finish's only when it names the recording being finished or, with no
        // verified recording, arrived after this tap: the previous window's late close is not it.
        final serverClose = _recentServerClose(provider);
        final ours = serverClose != null &&
            (previousFinish == null || serverClose.at.isAfter(previousFinish.at)) &&
            (finishingRecording != null
                ? serverClose.id == finishingRecording
                : serverClose.id != verified && thisFinish != null && !serverClose.at.isBefore(thisFinish.at));
        outcome = ours ? FinishProcessing(serverClose.id) : const FinishAwaitingResult();
      } else {
        // A retry re-sends what the page held after a failed Finish.
        outcome =
            FinishOutcome.fromProcess(answer, heardSomething: hadContent || retry || owned || phoneMic || v3Feedback);
      }
    } on MicrophoneCustodyUnconfirmed {
      outcome = const FinishFailed(FinishFailure.custodyUnconfirmed);
    } on FinishMadeNoRequest {
      outcome = const FinishSavedForLater();
    } catch (_) {
      outcome = const FinishFailed(FinishFailure.exception);
    }
    reportEnd?.call(outcome is! FinishNothingNew && outcome is! FinishSavedForLater && outcome is! FinishDiscarded);
    // Nothing was processed, so the next Finish must still send it.
    if (outcome is FinishFailed || outcome is FinishNotReceived) provider.lastClientFinish = previousFinish;
    return outcome;
  }
  if (episodes != null && episodes.enabled) episodes.onLiveFinalized();
  // The server closed it on its own just before the tap: open that one.
  if (closeIsLatest) return FinishProcessing(recentClose.id);
  return const FinishNothingNew();
}

/// A phone-mic End on the conversation page (SCA-6403): the one Finish, sent once, which stops the
/// phone, seals its audio and processes it. It never throws: a Finish that made no request is saved
/// for later, and anything else that failed reports failed.
Future<FinishOutcome> finishPhoneCapture(CaptureProvider provider, {required String liveConversationId}) async {
  try {
    final answer = await provider.finishCaptureWithOutcome(liveConversationId: liveConversationId);
    return FinishOutcome.fromProcess(answer, heardSomething: true);
  } on MicrophoneCustodyUnconfirmed {
    return const FinishFailed(FinishFailure.custodyUnconfirmed);
  } on FinishMadeNoRequest {
    return const FinishSavedForLater();
  } catch (_) {
    return const FinishFailed(FinishFailure.exception);
  }
}

({String id, DateTime at, int previewWords, int previewSession})? _recentServerClose(CaptureProvider provider) {
  final closed = provider.lastServerClose;
  return closed != null && DateTime.now().difference(closed.at) < const Duration(minutes: 5) ? closed : null;
}

/// The page a successful Finish opens, or null when the outcome opens nothing.
Widget? finishedPageFor(FinishOutcome outcome) => switch (outcome) {
      FinishOpened(:final conversation) => ConversationDetailPage(conversation: conversation),
      FinishProcessing(:final recordingId) => FinishedCapturePage(recordingId: recordingId),
      _ => null,
    };

/// The sentence that tells the reader what Finish did when it opens nothing.
String? finishMessage(BuildContext context, FinishOutcome outcome) {
  final l10n = context.l10n;
  return switch (outcome) {
    FinishNothingNew(alreadySaved: true) => l10n.finishAlreadySaved,
    FinishNothingNew() => l10n.finishNothingNew,
    FinishDiscarded() => l10n.discardedOnlyRecording,
    FinishNotReceived() => l10n.finishAudioNotReceived,
    FinishFailed(reason: FinishFailure.custodyUnconfirmed) => l10n.homeRowCouldNotFinishUntitled,
    FinishFailed(reason: FinishFailure.noAnswer) => l10n.finishFailedOffline,
    FinishFailed() => l10n.finishFailed,
    _ => null,
  };
}

/// Where Finish was tapped.
enum FinishEntry {
  /// The live page: it is replaced by the result, and stays (transcript on screen) on a failure.
  livePage,

  /// Home (Wrap Up, the record button): the result is pushed over Home.
  home,
}

/// Shows [outcome] (ux-contract §17.1): the result opens from every entry point, a failure keeps
/// the reader where they are with Try Again, and nothing-to-do says why. Returns true when the live
/// page should stay (a failure, or audio still on its way).
bool presentFinishOutcome(
  BuildContext context,
  FinishOutcome outcome, {
  required FinishEntry entry,
  VoidCallback? onRetry,
}) {
  final v3 = context.read<ConversationsV3Provider?>();
  final homeShowsProcessing = outcome is FinishProcessing &&
      v3?.finishRow != null &&
      context.read<ConversationProvider?>()?.showsPendingFinishOnHome == true;
  final page = homeShowsProcessing ? null : finishedPageFor(outcome);
  final message = finishMessage(context, outcome);
  final custodyUnconfirmed = outcome is FinishFailed && outcome.reason == FinishFailure.custodyUnconfirmed;
  final stays = (outcome is FinishFailed && !custodyUnconfirmed) || outcome is FinishNotReceived;
  if (outcome is FinishAwaitingResult) {
    unawaited(context.read<ConversationProvider?>()?.resetToDefaultHome());
  }
  if (homeShowsProcessing ||
      page != null ||
      outcome is FinishAwaitingResult ||
      outcome is FinishSavedForLater ||
      (outcome is FinishNothingNew && outcome.alreadySaved)) {
    // Home is where the result lands when the reader goes back, its new row in view (C13).
    context.read<HomeProvider?>()?.showNewestOnHome();
  }
  if (message != null) {
    if (custodyUnconfirmed) {
      OmiFeedback.error(context, message);
    } else if (outcome is FinishFailed) {
      OmiFeedback.error(context, message, actionLabel: context.l10n.tryAgain, onAction: onRetry);
    } else {
      OmiFeedback.info(context, message);
    }
  }
  if (stays) return true;
  if (entry == FinishEntry.home) {
    if (page != null) unawaited(routeToPage(context, page));
    return false;
  }
  // A swipe back during the finish has already popped the live route; it only stays mounted while
  // it animates out, and a pop then would take Home with it and leave the navigator empty.
  final route = ModalRoute.of(context);
  if (route == null || !OmiPanes.isVisible(context)) return false;
  // Experimental design: Finish on the live page closes it and returns to Home, where the ended
  // conversation's row is; it does not slide the conversation's page in over the live one.
  // Reliability experiment fast_end_feedback: the conversation's page opens, as without the design:
  // its title and then its summary land there.
  if (page != null && (!ExperimentalDesign.enabled || ReliabilityExperiments.enabled('fast_end_feedback'))) {
    omiReplace(
      context,
      omiPageRoute<dynamic>(builder: (_) => page, page: page is OmiPanePage ? page as OmiPanePage : null),
    );
  } else {
    omiPop(context);
  }
  return false;
}

/// Try Again for a Finish that failed on Home: send it again and show its outcome there.
Future<void> retryFinishFromHome(BuildContext context, CaptureProvider provider, {String? liveConversationId}) async {
  final outcome = await finishLiveCapture(context, provider,
      episodes: context.read<EpisodeProvider?>(), retry: true, liveConversationId: liveConversationId);
  if (!context.mounted) return;
  presentFinishOutcome(context, outcome,
      entry: FinishEntry.home,
      onRetry: () => retryFinishFromHome(context, provider, liveConversationId: liveConversationId));
}
