// The Activity log's On this phone section (SCA-5226): recordings kept only on this phone, waiting
// to be transcribed or that could not be sent. Home shows a recording only while it is being sent or
// the server is processing it, so this section is where waiting audio lives; Home's alert card
// (phone_only_alert.dart) speaks up only when waiting has become a problem.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';

import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/activity/save_phone_audio.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/conversations/widgets/recording_list_item.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/app_review_service.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The recordings On this phone lists: every one not being sent or processed, in the provider's
/// order (newest first, sorted where the ledger is read).
List<LocalRecording> onThisPhoneRecordings(Iterable<LocalRecording> all) => [
      for (final r in all)
        if (!r.isBusy) r,
    ];

/// Whether Transcribe all sends [r]: one waiting (unless on-device transcription owns the waiting
/// ones), or one that failed where sending again can help. Never one 60 days old or older: the
/// server no longer takes it, so it can only be saved or deleted.
bool sendableFromPhone(LocalRecording r, {required bool onDeviceActive, required DateTime now}) =>
    !r.onDeviceOnly &&
    !phoneOnlyTooOld(r, now) &&
    switch (r.state) {
      LocalRecordingState.pending => !onDeviceActive,
      LocalRecordingState.failed => r.retryCanHelp,
      LocalRecordingState.uploading || LocalRecordingState.processing => false,
    };

/// Recordings kept only on this phone, in the same rows Home uses (play, Try Again, swipe to
/// delete with a confirm; one too old to transcribe offers Save and Delete), under a header that
/// counts them and offers Transcribe all. When none of them can be sent (for example, all are too
/// old), the header offers Download all: the phone's one audio export, which also saves the
/// owner_unknown files on this phone (REQ-004), including when there are no rows.
class OnThisPhoneSection extends StatefulWidget {
  const OnThisPhoneSection({super.key, this.unlinked = 0});

  final int unlinked;

  /// Whether the section draws anything.
  static bool hasContent(LocalRecordingsProvider? recordings) =>
      recordings != null && (recordings.recordings.any((r) => !r.isBusy) || recordings.hasOwnerUnknownAudio);

  @override
  State<OnThisPhoneSection> createState() => _OnThisPhoneSectionState();
}

class _OnThisPhoneSectionState extends State<OnThisPhoneSection> {
  bool _sending = false;
  bool _saving = false;

  /// Download all's files built of the total, once it knows the total.
  ({int done, int total})? _saveProgress;

  Future<void> _saveAll(LocalRecordingsProvider provider, List<LocalRecording> recordings) async {
    if (_saving) return;
    setState(() => _saving = true);
    await savePhoneAudio(context, provider, recordings, source: 'all', onProgress: (done, total) {
      if (mounted) setState(() => _saveProgress = (done: done, total: total));
    });
    if (mounted) {
      setState(() {
        _saving = false;
        _saveProgress = null;
      });
    }
  }

  Future<void> _transcribeAll(LocalRecordingsProvider provider, List<LocalRecording> recordings) async {
    if (_sending) return;
    setState(() => _sending = true);
    final outcomes = <LocalUploadOutcome>[];
    for (final r in recordings) {
      final outcome = await provider.upload(r);
      outcomes.add(outcome);
      // Out of allowance or the server is full: the rest would only fail the same way.
      if (outcome == LocalUploadOutcome.fairUseLimited ||
          outcome == LocalUploadOutcome.backendBusy ||
          outcome == LocalUploadOutcome.planRefused) {
        break;
      }
    }
    if (!mounted) return;
    setState(() => _sending = false);
    final l = context.l10n;
    if (outcomes.contains(LocalUploadOutcome.fairUseLimited)) {
      OmiFeedback.error(context, l.fairUseBudgetExhausted);
    } else if (outcomes.contains(LocalUploadOutcome.planRefused)) {
      OmiFeedback.error(context, l.phoneKeptAudioUnsupported);
    } else if (outcomes.contains(LocalUploadOutcome.backendBusy)) {
      AppReviewService().recordBadExperience(AppReviewBadExperience.captureFailure);
      OmiFeedback.error(context, l.msgUploadFileFailed);
    } else if (outcomes.contains(LocalUploadOutcome.failed)) {
      AppReviewService().recordBadExperience(AppReviewBadExperience.captureFailure);
      OmiFeedback.error(context, l.anErrorOccurredTryAgain);
    }
  }

  @override
  Widget build(BuildContext context) {
    final provider = context.watch<LocalRecordingsProvider?>();
    if (provider == null) return const SizedBox.shrink();
    final recordings = onThisPhoneRecordings(provider.recordings);
    if (recordings.isEmpty && !provider.hasOwnerUnknownAudio && widget.unlinked == 0) return const SizedBox.shrink();
    final l = context.l10n;
    final onDevice = OnDeviceTranscriptionController.instance.isActive;
    final sendable = [
      for (final r in recordings)
        if (sendableFromPhone(r, onDeviceActive: onDevice, now: clock.now())) r,
    ];
    final largeText = MediaQuery.textScalerOf(context).scale(1) >= 1.6;
    final header = Semantics(
      header: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            l.activityOnThisPhone.toUpperCase(),
            // The same header as the Activity log's sections.
            style: OmiType.footnote
                .copyWith(fontWeight: FontWeight.w600, color: OmiColors.textSecondary, letterSpacing: 0.4),
          ),
          if (widget.unlinked > 0)
            Text(
              l.activityUnlinkedRecordings(widget.unlinked),
              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
            ),
          if (recordings.isNotEmpty)
            Text(
              l.activityOnThisPhoneSummary(recordings.length),
              style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
            ),
        ],
      ),
    );
    final savable = [
      for (final r in recordings)
        if (provider.canPlay(r)) r,
    ];
    final action = sendable.isNotEmpty
        ? OmiButton.tertiary(
            key: const Key('activity_transcribe_all'),
            label: l.activityTranscribeAll,
            isLoading: _sending,
            onPressed: _sending ? null : () => _transcribeAll(provider, sendable),
          )
        : savable.isNotEmpty || provider.hasOwnerUnknownAudio
            ? OmiButton.tertiary(
                key: const Key('activity_save_all'),
                // A long export counts its files in the button; the spinner covers finding them.
                label: switch (_saveProgress) {
                  (:final done, :final total) => l.phoneOnlySavePreparing(done, total),
                  null => l.phoneOnlyDownloadAll,
                },
                isLoading: _saving && _saveProgress == null,
                // Not returned: the button would spin over the count until the share sheet closed.
                // savePhoneAudio reports every failure itself.
                onPressed: _saving ? null : () => unawaited(_saveAll(provider, savable)),
              )
            : null;
    return Column(
      key: const Key('activity_on_this_phone'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.xxs, OmiSpacing.md, 0, 0),
          child: largeText
              // At the accessibility text sizes the button moves under the header, as Needs
              // attention's Retry all does, so the header keeps whole words.
              ? Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [header, if (action != null) action],
                )
              : Row(children: [Expanded(child: header), if (action != null) action]),
        ),
        for (final r in recordings)
          RecordingListItem(key: ValueKey('activity_rec_${r.id}'), recording: r, margin: HomeRowShell.listMargin),
      ],
    );
  }
}
