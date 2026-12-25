import 'package:flutter/material.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/widgets/omi_confirm_dialog.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:provider/provider.dart';

/// Confirmation gate for manually syncing offline recordings.
///
/// Users on a third-party (custom) STT provider transcribe live on their own
/// provider, so their recordings normally never touch Omi's STT. Offline files,
/// however, can only be processed on Omi's servers — which means they DO use
/// Omi transcription and count toward the plan limit. Auto-sync is disabled for
/// these users (see capture/sync providers); when they manually press Sync we
/// surface this trade-off and let them opt in per their choice. Recordings made
/// with their own provider ask the same after that choice is gone.
///
/// [ownProvider] is the answer for a tap on particular recordings; without it any waiting one counts.
///
/// Returns `true` when the sync should proceed. For everyone else this is a no-op
/// that always returns `true` (no dialog).
Future<bool> confirmSyncForCustomStt(BuildContext context, {bool? ownProvider}) async {
  if (!SharedPreferencesUtil().useCustomStt && !(ownProvider ?? _hasOwnProviderAudio(context))) return true;

  final l = context.l10n;
  final confirmed = await OmiConfirmDialog.show(
    context,
    title: l.syncCustomSttWarningTitle,
    message: l.syncCustomSttWarningMessage,
    confirmLabel: l.sync,
    cancelLabel: l.cancel,
    confirmColor: Colors.white,
  );
  return confirmed ?? false;
}

/// The same gate for "Transcribe" and "Try again" on recordings kept on the phone.
Future<bool> confirmTranscribeForCustomStt(BuildContext context, Iterable<LocalRecording> recordings) =>
    confirmSyncForCustomStt(context,
        ownProvider: recordings.any((r) => OwnProviderPeriods.covers(r.timerStart, r.seconds)));

bool _hasOwnProviderAudio(BuildContext context) =>
    !OwnProviderPeriods.isEmpty &&
    (context
            .read<SyncProvider?>()
            ?.missingWals
            .any((wal) => !wal.onDeviceOnly && !wal.holdForUser && OwnProviderHold.holds(wal)) ??
        false);
