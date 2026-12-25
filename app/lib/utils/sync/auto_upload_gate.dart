// Owns the answer to "do phone recordings upload by themselves, and if not, why".
// The upload coordinator, the sync pages and the diagnostics export all read it here,
// so the wording can never claim a wait the coordinator will not end.
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// Why recordings on the phone do not upload by themselves.
enum AutoUploadOff {
  /// A transcription provider other than Omi is selected, or was when the audio was recorded
  /// ([OwnProviderHold]): uploads wait for a manual Sync.
  customStt('custom_transcription_provider'),

  /// The Auto-Sync switch in device settings is off.
  autoSyncOff('auto_sync_off');

  const AutoUploadOff(this.diagnosticsName);

  final String diagnosticsName;
}

/// Null while uploads start by themselves. The transfer coordinator's `autoUploadEnabled` and the
/// sync screens read this one answer, so a status never promises an upload the app will not start.
AutoUploadOff? autoUploadOff() {
  final prefs = SharedPreferencesUtil();
  if (prefs.useCustomStt) return AutoUploadOff.customStt;
  if (!prefs.autoSyncOfflineRecordings) return AutoUploadOff.autoSyncOff;
  return null;
}

/// [autoUploadOff] as every sync surface words it for [rows]: null while a Sync runs, because the
/// recordings behind the current batch are on their way then.
AutoUploadOff? autoUploadOffShown({required bool syncing, Iterable<Wal> rows = const []}) {
  if (syncing) return null;
  final off = autoUploadOff();
  if (off != null || OwnProviderPeriods.isEmpty) return off;
  return rows.any((wal) => OwnProviderHold.holds(wal) && walWaitsForManualSync(wal)) ? AutoUploadOff.customStt : null;
}

/// A recording on the phone that only a manual Sync moves while automatic upload is off: bound for
/// the cloud, not a backup copy of a saved conversation, not held for the user. One a Sync already
/// tried counts too: its retry is an automatic upload, and none starts.
bool walWaitsForManualSync(Wal wal) =>
    wal.status == WalStatus.miss &&
    (wal.syncDisplayState == WalSyncDisplayState.waiting || wal.syncDisplayState == WalSyncDisplayState.retrying) &&
    !walIsOnDevice(wal) &&
    wal.processing == WalProcessing.cloud &&
    !walIsConversationCopy(wal);

/// Diagnostics export fields: the transcription mode (never a provider name or key) and whether
/// uploads start by themselves, with the reason when they do not.
Map<String, Object?> autoUploadDiagnosticsFields() {
  final prefs = SharedPreferencesUtil();
  final off = autoUploadOff();
  return {
    'transcription_mode': !prefs.useCustomStt
        ? 'omi'
        : prefs.onDeviceSttSelected
            ? 'on_device'
            : 'custom_provider',
    'automatic_upload': {'enabled': off == null, 'off_reason': off?.diagnosticsName},
  };
}
