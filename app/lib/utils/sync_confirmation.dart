import 'package:flutter/material.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/wal.dart';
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
/// [only] names the recordings of a row's own action; without it the Sync takes all of them.
///
/// Returns `true` when the sync should proceed, with the recordings approved if it asked. With Omi
/// selected a cancelled Sync still proceeds for the other recordings: only the ones it asked about
/// stay. For everyone else this is a no-op that always returns `true` (no dialog).
Future<bool> confirmSyncForCustomStt(BuildContext context, {Iterable<Wal>? only}) async {
  final own = SharedPreferencesUtil().useCustomStt;
  if (!own && OwnProviderPeriods.isEmpty) return true;
  var others = false;
  if (!own) {
    final rows = only ?? context.read<SyncProvider?>()?.missingWals ?? const <Wal>[];
    final asked = rows.where((w) => (only != null || !w.onDeviceOnly && !w.holdForUser) && OwnProviderHold.holds(w));
    if (asked.isEmpty) return true;
    others = only == null && rows.length > asked.length;
  }

  if (await _ask(context, own: own)) {
    only == null ? OwnProviderHold.approveRecorded() : only.forEach(OwnProviderHold.approve);
    return true;
  }
  return others;
}

/// The same gate for "Transcribe" and "Try again" on recordings kept on the phone.
Future<bool> confirmTranscribeForCustomStt(BuildContext context, Iterable<LocalRecording> recordings) async {
  final own = SharedPreferencesUtil().useCustomStt;
  return !own && !recordings.any((r) => r.ownProvider) || await _ask(context, own: own);
}

Future<bool> _ask(BuildContext context, {required bool own}) async {
  final l = context.l10n;
  final confirmed = await OmiConfirmDialog.show(
    context,
    title: l.syncCustomSttWarningTitle,
    message: own ? l.syncCustomSttWarningMessage : l.syncOwnProviderRecordingsMessage,
    confirmLabel: l.sync,
    cancelLabel: l.cancel,
    confirmColor: Colors.white,
  );
  return confirmed ?? false;
}
