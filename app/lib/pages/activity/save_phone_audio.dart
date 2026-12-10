// Save for recordings kept only on this phone: their audio as WAV files through the system share
// sheet (Save to Files on iOS). Used by the phone-only sheet and the Activity log's On this phone
// rows. Saving only reads the audio; the recording stays on the phone with its custody unchanged.

import 'package:flutter/material.dart';

import 'package:share_plus/share_plus.dart' show ShareResultStatus;

import 'package:omi/models/local_recording.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Saves [recordings]' audio in one share sheet. [source]: row | all. Save All (`all`) is the
/// phone's one audio export: it also includes every owner_unknown file on this phone (REQ-004). A
/// failure says so in a toast; a share sheet the reader closes is not a save.
Future<void> savePhoneAudio(
  BuildContext context,
  LocalRecordingsProvider provider,
  List<LocalRecording> recordings, {
  required String source,
}) async {
  final failed = context.l10n.phoneOnlySaveFailed;
  try {
    final ShareResultStatus status;
    var count = recordings.length;
    if (source == 'all') {
      // A partial export reports the failure before its share sheet opens, then shares the rest.
      final result = await provider.saveAllAudio(recordings, onPartial: (_) {
        if (context.mounted) OmiFeedback.error(context, failed);
      });
      if (result.skipped > 0) return;
      status = result.status;
      count = result.saved;
    } else {
      status = await provider.saveAudio(recordings);
    }
    if (status != ShareResultStatus.dismissed) {
      PlatformManager.instance.analytics.phoneOnlyAudioSaved(count: count, source: source);
    }
  } catch (e) {
    Logger.error('Phone-only audio: save failed: $e');
    if (context.mounted) OmiFeedback.error(context, failed);
  }
}
