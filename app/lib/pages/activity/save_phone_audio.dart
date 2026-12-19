// Save for recordings kept only on this phone: their audio as WAV files through the system share
// sheet (Save to Files on iOS). Used by the phone-only sheet and the Activity log's On this phone
// rows. Saving only reads the audio; the recording stays on the phone with its custody unchanged.

import 'package:flutter/material.dart';

import 'package:share_plus/share_plus.dart' show ShareResultStatus;

import 'package:omi/models/local_recording.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/audio_player_utils.dart' show AudioExportNoSpace;
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Saves [recordings]' audio in one share sheet. [source]: row | all. Save All (`all`) is the
/// phone's one audio export: it also includes every owner_unknown file on this phone (REQ-004), after
/// one confirm when no record matches some of them to the signed-in account, and [onProgress]
/// reports its files built of the total. A total failure says so in a toast; a partial
/// one, once its share sheet closes, says how many files were saved and how many couldn't be read;
/// a phone without room for the copy says about how much space it needs. A share sheet the reader
/// closes is not a save and stays silent.
Future<void> savePhoneAudio(
  BuildContext context,
  LocalRecordingsProvider provider,
  List<LocalRecording> recordings, {
  required String source,
  void Function(int done, int total)? onProgress,
}) async {
  final l = context.l10n;
  try {
    final ShareResultStatus status;
    var count = recordings.length;
    var skipped = 0;
    if (source == 'all') {
      final result = await provider.saveAllAudio(
        recordings,
        onProgress: onProgress,
        confirmUnmatched: (unmatched) async =>
            context.mounted &&
            await showOmiConfirm(
              context,
              title: l.phoneOnlySaveUnmatchedTitle(unmatched),
              message: l.phoneOnlySaveUnmatchedMessage(unmatched),
              confirmLabel: l.continueAction,
            ),
      );
      status = result.status;
      count = result.saved;
      skipped = result.skipped;
    } else {
      status = await provider.saveAudio(recordings);
    }
    if (status != ShareResultStatus.dismissed) {
      PlatformManager.instance.analytics.phoneOnlyAudioSaved(count: count, source: source, skipped: skipped);
      // After the sheet, not before: the sheet covers a toast shown as it opens.
      if (skipped > 0 && context.mounted) {
        OmiFeedback.error(context, l.phoneOnlySavePartial(count, count + skipped, skipped));
      }
    }
  } on AudioExportNoSpace catch (e) {
    Logger.error('Phone-only audio: not enough space, needs ${e.neededBytes} bytes');
    if (context.mounted) OmiFeedback.error(context, l.phoneOnlySaveNoSpace(gigabytesNeeded(e.neededBytes)));
  } catch (e) {
    Logger.error('Phone-only audio: save failed: $e');
    if (context.mounted) OmiFeedback.error(context, l.phoneOnlySaveFailed);
  }
}

/// Whole gigabytes, rounded up, for "needs about N GB free".
@visibleForTesting
int gigabytesNeeded(int bytes) => (bytes / (1024 * 1024 * 1024)).ceil();
