import 'package:flutter/material.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Presents unfinished phone recordings separately from cloud progress.
/// An empty cloud queue can still leave unfinished recordings here or at the server.
String idleSyncTitle(SyncProvider sync, AppLocalizations l) => sync.hasPhoneOnlyPending ||
        sync.derivedWals.hasPhoneKeptWaiting ||
        sync.derivedWals.hasPhoneBackups ||
        sync.uploadedWals.any((w) => w.serverHeld)
    ? l.syncCardNoNewRecordings
    : l.syncCardAllBackedUp;

/// Phone-only recordings are separate from the cloud queue and allowance holds.
class PhoneRecordings extends StatelessWidget {
  const PhoneRecordings(this.sync, {super.key});

  final SyncProvider sync;

  @override
  Widget build(BuildContext context) {
    // The allowance card requires a measured duration. Keep an unmeasured tail visible too.
    final views = sync.derivedWals;
    final unmeasuredHold = views.hasPhoneKeptWaiting && views.phoneKeptSeconds == 0;
    final l = context.l10n;
    if (!sync.hasPhoneOnlyPending && !unmeasuredHold) {
      // Copies of saved conversations wait for transcript coverage, never for the user.
      if (!views.hasPhoneBackups) return const SizedBox.shrink();
      final backup = views.phoneBackupSeconds;
      return Padding(
        padding: const EdgeInsets.only(top: OmiSpacing.sm),
        child: Text(
            backup > 0 ? '${l.syncDetailsBeingChecked} · ${OmiDuration.compact(backup, l)}' : l.syncDetailsBeingChecked,
            key: const Key('phone_backup_copies'),
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
      );
    }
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
