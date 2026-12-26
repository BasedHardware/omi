import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/widgets/omi_confirm_dialog.dart';
import 'package:omi/ui/ui.dart';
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
/// Returns `true` when the sync should proceed. A yes approves exactly the recordings the question
/// was about ([OwnProviderHold.approve]); nothing else approves anything. With Omi selected a
/// cancelled Sync still proceeds for the other recordings: only the ones it asked about stay. For
/// everyone else this is a no-op that always returns `true` (no dialog).
Future<bool> confirmSyncForCustomStt(BuildContext context, {Iterable<Wal>? only}) async {
  final sync = context.read<SyncProvider?>();
  final own = SharedPreferencesUtil().useCustomStt;
  final rows = [...only ?? sync?.missingWals ?? const <Wal>[]];
  final asked = rows
      .where(only != null
          ? (w) => own || OwnProviderHold.holds(w)
          : (w) => OwnProviderHold.asksBeforeSync(w) || own && !w.onDeviceOnly && !w.holdForUser)
      .toList();
  if (!own && asked.isEmpty) return true;

  final forPhone = own ? SharedPreferencesUtil().onDeviceSttSelected : asked.any(OwnProviderHold.keptForPhone);
  final seconds = asked.fold(0, (sum, w) => sum + max(0, w.seconds));
  if (await _ask(context, own: own, forPhone: forPhone, seconds: seconds)) {
    final pendant = only == null && (own || asked.any(OwnProviderHold.onPendant));
    OwnProviderHold.approve(asked, pendant: pendant);
    final saved = sync?.saveSyncApprovals();
    if (saved != null && context.mounted) unawaited(_tellIfNotSaved(context, saved));
    return true;
  }
  return !own && asked.length < rows.length;
}

/// The Sync goes on without waiting for this. If the yes is not saved, the app asks again after a
/// restart, so the user is told.
Future<void> _tellIfNotSaved(BuildContext context, Future<bool> saved) async {
  if (await saved || !context.mounted) return;
  OmiFeedback.error(context, context.l10n.settingNotSaved);
}

/// The same gate for "Transcribe" and "Try again" on recordings kept on the phone. The action
/// itself sends them, so nothing is approved for later.
Future<bool> confirmTranscribeForCustomStt(BuildContext context, Iterable<LocalRecording> recordings) async {
  final own = SharedPreferencesUtil().useCustomStt;
  return !own && !recordings.any((r) => r.ownProvider) ||
      await _ask(context,
          own: own,
          forPhone: SharedPreferencesUtil().onDeviceSttSelected,
          seconds: recordings.fold(0, (sum, r) => sum + max(0, r.seconds)));
}

/// [forPhone]: the recordings are meant for on-device transcription, which is no other provider.
Future<bool> _ask(BuildContext context, {required bool own, required bool forPhone, required int seconds}) async {
  final l = context.l10n;
  final confirmed = await OmiConfirmDialog.show(
    context,
    title: l.syncCustomSttWarningTitle,
    message: switch ((forPhone, own)) {
      (true, _) => seconds > 0 ? l.syncPhoneReviewBody(OmiDuration.long(seconds, l)) : l.syncStepUploadDesc,
      (_, true) => l.syncCustomSttWarningMessage,
      _ => l.syncOwnProviderRecordingsMessage,
    },
    confirmLabel: l.sync,
    cancelLabel: l.cancel,
    confirmColor: Colors.white,
  );
  return confirmed ?? false;
}
