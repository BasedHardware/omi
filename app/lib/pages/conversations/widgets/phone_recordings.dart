import 'package:flutter/material.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Presents unfinished phone recordings separately from cloud progress.
/// An empty cloud queue can still leave unfinished recordings here or at the server.
/// Backup copies of saved conversations are internal custody, never user work (ruling David
/// 2026-12-14), so they never hold back the synced claim.
/// A recording the owner kept on this phone for their own upload ([heldFilesOnPhone]) is never
/// "all synced": it reads as saved on this phone, with its length when known.
String idleSyncTitle(SyncProvider sync, AppLocalizations l, {int? heldSeconds}) {
  if (heldSeconds != null) return heldOnPhoneTitle(heldSeconds, l);
  return sync.hasPhoneOnlyPending || sync.derivedWals.hasPhoneKeptWaiting || sync.uploadedWals.any((w) => w.serverHeld)
      ? l.syncCardNoNewRecordings
      : l.syncCardAllBackedUp;
}

String heldOnPhoneTitle(int seconds, AppLocalizations l) =>
    seconds > 0 ? l.audioSavedLocally(OmiDuration.compact(seconds, l)) : l.privateAndSecureOnDevice;

/// Held files of the signed-in account whose audio is still on disk, as [LocalRecordingsProvider]
/// lists them (it already drops other accounts' files).
Set<String> heldFilesOnPhone(Iterable<LocalRecording>? held) => {
      for (final r in held ?? const <LocalRecording>[])
        if (r.sizeBytes > 0) r.fileName
    };

/// A recording the owner kept on this phone and can still send themselves. Backup and playback
/// copies, linked conversations and server holds never count (#28564). Display only: it grants no
/// upload consent and never joins the automatic queue.
bool isUserHeldOnPhone(Wal w, Set<String> onPhone) =>
    w.holdForUser &&
    w.processing == WalProcessing.userHeld &&
    w.storage == WalStorage.disk &&
    w.status == WalStatus.miss &&
    !w.isSyncing &&
    !w.playbackCopy &&
    !w.serverHeld &&
    w.conversationId == null &&
    w.onDeviceConversation == null &&
    onPhone.contains(w.filePath);

/// Audio length of [isUserHeldOnPhone] recordings, or null when there are none. Each file counts
/// once; phone-only captures and allowance holds are counted elsewhere and never overlap.
int? userHeldSeconds(SyncProvider sync, Set<String> onPhone) {
  if (onPhone.isEmpty) return null;
  var found = false, seconds = 0;
  for (final w in sync.derivedWals.missing) {
    if (!isUserHeldOnPhone(w, onPhone)) continue;
    found = true;
    seconds += w.seconds > 0 ? w.seconds : 0;
  }
  return found ? seconds : null;
}

/// Phone-only recordings are separate from the cloud queue and allowance holds.
class PhoneRecordings extends StatelessWidget {
  const PhoneRecordings(this.sync, {super.key});

  final SyncProvider sync;

  @override
  Widget build(BuildContext context) {
    // The allowance card requires a measured duration. Keep an unmeasured tail visible too.
    final views = sync.derivedWals;
    final unmeasuredHold = views.hasPhoneKeptWaiting && views.phoneKeptSeconds == 0;
    // Copies of saved conversations wait for transcript coverage, never for the user: not listed.
    if (!sync.hasPhoneOnlyPending && !unmeasuredHold) return const SizedBox.shrink();
    final l = context.l10n;
    final seconds = sync.phoneOnlyPendingSeconds;
    final label = seconds > 0 ? l.syncPhonePending(OmiDuration.compact(seconds, l)) : l.onDeviceAudioWaiting;
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.sm),
      child: sync.hasPhoneOnlyPending && sync.canReviewPhoneRecordings
          ? OmiSettingsGroup(children: [
              OmiSettingsRow(
                  key: const Key('review_phone_recordings'),
                  title: l.syncReviewRecordings,
                  subtitle: label,
                  onTap: () => _review(context)),
            ])
          : Text(label, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
    );
  }

  Future<void> _review(BuildContext context) async {
    final l = context.l10n;
    final review = sync.reviewPhoneRecordings();
    if (review == null) {
      OmiFeedback.error(context, l.syncPhoneReviewFailed);
      return;
    }
    final send = await showOmiConfirm(
      context,
      title: l.syncReviewRecordings,
      message: l.syncPhoneReviewBody(OmiDuration.long(review.seconds, l)),
      confirmLabel: l.syncSendToCloud,
      cancelLabel: l.syncKeepOnPhone,
    );
    if (!send || !context.mounted) return;
    final queued = await sync.confirmPhoneRecordings(review);
    if (!queued && context.mounted) OmiFeedback.error(context, l.syncPhoneReviewFailed);
  }
}
