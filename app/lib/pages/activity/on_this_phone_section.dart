// Activity distinguishes recordings intentionally kept on the phone from failed uploads.

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/models/local_recording.dart';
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

/// Whether the bulk upload action sends [r]. Failed uploads have their own Retry action.
bool sendableFromPhone(LocalRecording r, {required bool onDeviceActive}) =>
    r.state == LocalRecordingState.pending && !onDeviceActive;

/// Recordings kept only on this phone, in the same rows Home uses (play, Try Again, swipe to
/// delete with a confirm), under a header that counts them and offers Transcribe all. Nothing when
/// there are none.
class OnThisPhoneSection extends StatefulWidget {
  const OnThisPhoneSection({super.key});

  static bool hasContent(LocalRecordingsProvider? recordings) => recordings?.recordings.any((r) => !r.isBusy) ?? false;

  static bool hasUploadFailure(LocalRecordingsProvider? recordings) =>
      recordings?.recordings.any((r) => r.state == LocalRecordingState.failed) ?? false;

  @override
  State<OnThisPhoneSection> createState() => _OnThisPhoneSectionState();
}

class _OnThisPhoneSectionState extends State<OnThisPhoneSection> {
  bool _sending = false;

  Future<void> _transcribeAll(LocalRecordingsProvider provider, List<LocalRecording> recordings) async {
    if (_sending) return;
    setState(() => _sending = true);
    final outcomes = <LocalUploadOutcome>[];
    for (final r in recordings) {
      final outcome = await provider.upload(r);
      outcomes.add(outcome);
      // Out of allowance or the server is full: the rest would only fail the same way.
      if (outcome == LocalUploadOutcome.fairUseLimited || outcome == LocalUploadOutcome.backendBusy) break;
    }
    if (!mounted) return;
    setState(() => _sending = false);
    final l = context.l10n;
    if (outcomes.contains(LocalUploadOutcome.fairUseLimited)) {
      OmiFeedback.error(context, l.fairUseBudgetExhausted);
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
    if (recordings.isEmpty) return const SizedBox.shrink();
    final kept = recordings.where((r) => r.state == LocalRecordingState.pending).toList();
    final failed = recordings.where((r) => r.state == LocalRecordingState.failed);
    final l = context.l10n;
    final onDevice = OnDeviceTranscriptionController.instance.isActive;
    final sendable = [
      for (final r in recordings)
        if (sendableFromPhone(r, onDeviceActive: onDevice)) r,
    ];
    final count = MaterialLocalizations.of(context).formatDecimal(kept.length);
    final header = Semantics(
      header: true,
      child: Text(
        '${l.activityOnThisPhone.toUpperCase()} · $count',
        style:
            OmiType.footnote.copyWith(fontWeight: FontWeight.w600, color: OmiColors.textSecondary, letterSpacing: 0.4),
      ),
    );
    final transcribeAll = sendable.isEmpty
        ? null
        : OmiButton.tertiary(
            key: const Key('activity_transcribe_all'),
            label: l.uploadAllToTranscribe,
            isLoading: _sending,
            onPressed: _sending ? null : () => _transcribeAll(provider, sendable),
          );
    return Column(
      key: const Key('activity_on_this_phone'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (failed.isNotEmpty) ...[
          Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.xxs, OmiSpacing.md, 0, 0),
            child: Semantics(
              header: true,
              child: Text(
                l.recordingUploadProblems.toUpperCase(),
                style: OmiType.footnote
                    .copyWith(fontWeight: FontWeight.w600, color: OmiColors.textSecondary, letterSpacing: 0.4),
              ),
            ),
          ),
          for (final r in failed)
            RecordingListItem(key: ValueKey('activity_rec_${r.id}'), recording: r, margin: HomeRowShell.listMargin),
        ],
        if (kept.isNotEmpty) ...[
          Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.xxs, OmiSpacing.md, 0, 0),
            child: Wrap(
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              spacing: OmiSpacing.sm,
              children: [header, if (transcribeAll != null) transcribeAll],
            ),
          ),
          for (final r in kept)
            RecordingListItem(key: ValueKey('activity_rec_${r.id}'), recording: r, margin: HomeRowShell.listMargin),
        ],
      ],
    );
  }
}
