import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/wals/server_cancel_pause.dart';
import 'package:omi/services/wals/wal.dart';

/// Which confirmation a delete on Offline Sync gets.
///
/// Deleting an uploaded recording that the server has not transcribed also cancels and erases its
/// server job (`LocalWalSyncImpl.deleteWal`, `cancelSyncJob`), so that
/// confirmation says the server copy goes too ([AppLocalizations.deleteFromServerMessage]).
///
/// While the server's owner-cancel kill switch is off ([ServerCancelPause]), the delete still
/// records its cancel for later, but the server keeps processing for now; the row then gets the
/// phone-copy wording ([AppLocalizations.deleteWhileProcessingMessage]).
///
/// If any file is only on this device, preserve its loss warning. For a fully uploaded
/// selection, promise server erasure only when every member has a job handle.
///
/// A synced recording can include a server-held file (they share the Synced tab). Its delete gets
/// the upload's message followed by [AppLocalizations.deleteRecordingKeepsConversation].
({String title, String message}) walDeleteConfirmation(
  AppLocalizations l10n,
  Iterable<Wal> wals, {
  required String notUploadedMessage,
  bool? serverCancelPaused,
}) {
  final selected = wals.toList();
  // A server-held upload is listed as synced, but deleting it still erases its server job: it is
  // confirmed as the upload it is.
  final states = selected.map((w) => w.serverHeld ? WalSyncDisplayState.uploaded : w.syncDisplayState).toList();
  final allOnServer = states.every((s) => s == WalSyncDisplayState.uploaded || s == WalSyncDisplayState.synced);
  // Promise server erasure only when every upload in the selection has a job handle.
  final uploads = selected.where((w) => w.status == WalStatus.uploaded);
  final erasesServerCopy =
      uploads.every((w) => (w.jobId ?? '').isNotEmpty) && !(serverCancelPaused ?? ServerCancelPause.instance.paused);
  final uploadTitle = erasesServerCopy ? l10n.deleteFromServerTitle : l10n.deleteWhileProcessingTitle;
  final uploadMessage = erasesServerCopy ? l10n.deleteFromServerMessage : l10n.deleteWhileProcessingMessage;
  if (states.contains(WalSyncDisplayState.synced)) {
    final keepsConversation = l10n.deleteRecordingKeepsConversation;
    // A synced recording can hold a server-held file: deleting it also cancels that upload.
    if (allOnServer && selected.any((w) => w.serverHeld)) {
      return (title: uploadTitle, message: '$uploadMessage\n\n$keepsConversation');
    }
    return (
      title: l10n.deleteRecording,
      message: allOnServer ? keepsConversation : '$notUploadedMessage\n\n$keepsConversation',
    );
  }
  if (selected.isEmpty || !allOnServer) {
    return (title: l10n.deleteRecording, message: notUploadedMessage);
  }
  return (title: uploadTitle, message: uploadMessage);
}
