part of 'wal.dart';

/// What can advance one recording right now. Derived, never persisted: changing
/// the selected provider does not rewrite old recordings. This is not proof of
/// durability, permission to delete, or a replacement for the upload budget.
enum WalProcessing {
  capturing,
  deviceDownload,
  cloud,
  userHeld,
  phoneCapture,
  phoneBackup,
  phoneDrain,
  phoneAllowance,
  phonePrepared,
  phoneResult,
  serverProcessing,
  serverHeld,
  transportCopy,
  settled,
  attention;

  bool get isPhonePending =>
      this == phoneCapture || this == phoneBackup || this == phoneDrain || this == phoneAllowance;

  bool canRunLocally({required bool overflowEnabled}) =>
      this == phoneDrain || this == phoneAllowance || (this == phoneCapture && overflowEnabled);
}

extension WalProcessingPolicy on Wal {
  static const conversationDeleted = 'conversation_deleted';

  /// The runner is finished with this recording: it has a conversation, or the user deleted it.
  bool get onDeviceSettled => onDeviceConversation != null || onDeviceUploadFailure == conversationDeleted;

  // The index writes the reviewed decision. Readers retain the privacy
  // barrier until the durable write succeeds, including manual Sync.
  void stageCloudRelease() {
    _releasing = true;
    onDeviceOnly = false;
  }

  void finishCloudRelease({required bool saved}) {
    if (!saved) onDeviceOnly = true;
    _releasing = false;
    _changed();
  }

  void repairLoadedCustody() {
    // Before native park uploads were independent, both entry and live finish
    // could stamp a pending cut. Repair indexed rows before any uploader sees them.
    if (device.startsWith('omibatchpark') && status == WalStatus.miss && jobId == null && recordingSessionId != null) {
      recordingSessionId = null;
      conversationId = null;
    }
    // Older closes stamped unconfirmed ring receipts as live audio and reopened them for repair.
    // Restore the original local-only status without granting retention or audio proof.
    if (isRingMarker && syncedAt == 0 && (status == WalStatus.miss || status == WalStatus.synced)) {
      status = WalStatus.synced;
      conversationId = null;
      keptForTranscriptRecovery = false;
      return;
    }
    repairLegacyImportedCustody();
    repairAllowanceRecordWait();
  }

  /// The server last said it may already hold this recording, and no linked conversation on this
  /// phone can settle that. Only its next answer can: transcribing here could make a duplicate.
  bool get needsServerRecordAnswer => recordWaitCopy && conversationId == null && !keptForTranscriptRecovery;

  /// Older builds kept such a recording for the monthly allowance without asking the server again,
  /// and nothing could move it. Send it back to the upload path it came from.
  void repairAllowanceRecordWait() {
    if (onDeviceOnly &&
        keptForAllowance &&
        capturedOnDeviceOnly == false &&
        onDeviceConversation == null &&
        needsServerRecordAnswer) {
      onDeviceOnly = false;
      keptForAllowance = false;
      retryCount = 0;
    }
  }

  /// A linked recording the monthly allowance kept on this phone. Transcribing it here could make a
  /// duplicate, so only an upload can settle it. Not one the server has proved it holds, and not
  /// one recorded for on-device transcription only.
  bool get isLinkedAudioKept =>
      keptForAllowance &&
      capturedOnDeviceOnly == false &&
      audioEvidence != WalAudioEvidence.serverAudio &&
      processing == WalProcessing.phoneBackup;

  WalProcessing get processing {
    if (isRingMarker) return WalProcessing.settled;
    if (onDeviceConversation != null) return WalProcessing.phoneResult;
    switch (status) {
      case WalStatus.inProgress:
        return WalProcessing.capturing;
      case WalStatus.synced:
        return syncedAt == 0 && !playbackCopy ? WalProcessing.transportCopy : WalProcessing.settled;
      case WalStatus.uploaded:
        return serverHeld ? WalProcessing.serverHeld : WalProcessing.serverProcessing;
      case WalStatus.corrupted:
      case WalStatus.unsupportedAudio:
      case WalStatus.outsideRecoveryWindow:
      case WalStatus.uploadRejected:
        return WalProcessing.attention;
      case WalStatus.miss:
        if (storage == WalStorage.mem) return WalProcessing.capturing;
        if (storage != WalStorage.disk) return WalProcessing.deviceDownload;
        if (_releasing || holdForUser || playbackCopy || serverHeld) return WalProcessing.userHeld;
        if (onDevicePreparedUpload != null) return WalProcessing.phonePrepared;
        if (!onDeviceOnly) return WalProcessing.cloud;
        // Only transcript coverage can settle a linked safety copy. Feeding
        // it into another recognizer would create a second conversation.
        if (conversationId != null || keptForTranscriptRecovery || recordWaitCopy) return WalProcessing.phoneBackup;
        if (keptForAllowance) return WalProcessing.phoneAllowance;
        if (capturedOnDeviceOnly == true &&
            (originalStorage == WalStorage.sdcard || originalStorage == WalStorage.flashPage)) {
          return WalProcessing.phoneDrain;
        }
        return WalProcessing.phoneCapture;
    }
  }

  /// A completed or in-flight job can cover several chunks in a session.
  /// Polling may clear the active job while its last receipt remains.
  bool get hasTranscriptionEvidence =>
      conversationId != null ||
      onDeviceConversation != null ||
      onDevicePreparedUpload != null ||
      jobId != null ||
      lastDiagnosticReceipt != null ||
      uploadedAt > 0 ||
      jobPendingConfirmedAt > 0 ||
      syncedAt > 0;

  /// A known live transcript link is ambiguous even when its exact coverage
  /// could not be proved. Only unclaimed, unsubmitted phone originals (captured
  /// on the phone, or drained from the pendant) may be offered for a new cloud
  /// transcription. Never infer consent from a miss.
  bool get canReviewPhoneAudio =>
      ((processing == WalProcessing.phoneCapture && (originalStorage == null || originalStorage == WalStorage.disk)) ||
          processing == WalProcessing.phoneDrain) &&
      capturedOnDeviceOnly == true &&
      !recoveredOrphan &&
      ownerUid != null &&
      ownerUid!.isNotEmpty &&
      ownerUid != 'legacy' &&
      filePath != null &&
      filePath!.isNotEmpty &&
      timerStart > 0 &&
      seconds > 0 &&
      totalFrames > 0 &&
      retryCount == 0 &&
      !isSyncing &&
      syncedFrameOffset == 0 &&
      !hasTranscriptionEvidence &&
      onDeviceUploadFailure == null &&
      uploadRejectionReason == null &&
      mobileBatchHold == null &&
      allowanceHeldUntil == 0;

  /// Upload permission is distinct from whether a refusal is due for retry.
  bool get canAttemptCloudUpload =>
      processing == WalProcessing.cloud ||
      (status == WalStatus.uploadRejected &&
          !isRingMarker &&
          storage == WalStorage.disk &&
          !holdForUser &&
          !onDeviceOnly &&
          !playbackCopy &&
          !serverHeld &&
          onDeviceConversation == null &&
          onDevicePreparedUpload == null);

  bool get movingToCloud =>
      status == WalStatus.miss &&
      !onDeviceOnly &&
      (processing == WalProcessing.cloud ||
          processing == WalProcessing.deviceDownload ||
          processing == WalProcessing.capturing) &&
      (syncDisplayState == WalSyncDisplayState.waiting ||
          syncDisplayState == WalSyncDisplayState.retrying ||
          syncDisplayState == WalSyncDisplayState.syncing);
}

/// Bounded diagnostic dimensions only. No recording ids, filenames or text.
Map<String, int> walProcessingCounts(Iterable<Wal> rows) {
  final counts = <String, int>{};
  for (final row in rows) {
    counts.update(row.processing.name, (n) => n + 1, ifAbsent: () => 1);
  }
  return counts;
}
