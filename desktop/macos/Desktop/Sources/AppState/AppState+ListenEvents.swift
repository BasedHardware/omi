@preconcurrency import AVFoundation
import Combine
import SwiftUI
@preconcurrency import UserNotifications

/// Whether a cloud-published proactive message earns a desktop delivery.
///
/// Pure so the decision is testable without a runtime owner, a notification
/// service, or a live listen socket — the handler previously had no way to
/// assert "shown here, suppressed there", only that it did not crash.
///
/// This deliberately stops at *routing*. Once a message is admitted it goes to
/// `NotificationService`, which owns the master toggle, the frequency throttle,
/// the snooze and the presence withholding. Re-deciding any of those here would
/// give the cloud a second, divergent copy of the user's notification policy,
/// which is the exact failure this type exists to prevent.
enum ProactiveListenAdmission {
  enum Reason: String, Equatable {
    case emptyMessage
    case noRuntimeOwner
  }

  enum Outcome: Equatable {
    case deliver(title: String, message: String, assistantId: String)
    case skip(Reason)
  }

  static let fallbackAssistantID = "proactive-listen"

  static func decide(
    appID: String,
    title: String,
    message: String,
    hasRuntimeOwner: Bool
  ) -> Outcome {
    guard !message.isEmpty else { return .skip(.emptyMessage) }
    // A stale listen session must not deliver to whoever is signed in now.
    guard hasRuntimeOwner else { return .skip(.noRuntimeOwner) }
    return .deliver(
      title: title,
      message: message,
      assistantId: appID.isEmpty ? fallbackAssistantID : appID)
  }
}

@MainActor
extension AppState {
  func handleBackendSegments(_ segments: [TranscriptionService.BackendSegment]) {
    var segmentsToPersist = [TranscriptionService.BackendSegment]()

    for incomingSegment in segments {
      guard !incomingSegment.text.isEmpty else { continue }
      UpdateInstallActivity.markTranscriptActivity()

      // Extract speaker_id from backend (e.g. "SPEAKER_00" → 0). Keep an
      // unattributed segment unknown: coercing nil to speaker 0 granted it the
      // primary-user fallback used by wake word and barge-in admission.
      let speakerId = incomingSegment.speaker_id ?? -1

      var segment: TranscriptionService.BackendSegment
      if sttSession.useLocalSTT, let manualPersonId = liveManualSpeakerPersonMap[speakerId] {
        segment = segmentWithPersonId(incomingSegment, personId: manualPersonId)
      } else {
        segment = incomingSegment
      }

      // Omi speaks into a room Omi is also recording, so ambient capture returns the
      // assistant's own voice attributed to the primary speaker. Every consumer below
      // then acts on it as if a person had spoken: barge-in halts the very playback that
      // produced it (observed live, three times in one six-turn session, which is why a
      // long answer stops partway), the wake word can be commanded by an answer carrying
      // the wake phrase, and the conversation record and memory extraction gain speech
      // nobody said. One guard here, where all of them route through.
      switch VoicePlaybackEchoPolicy.classify(
        transcript: segment.text,
        spokenWords: FloatingBarVoicePlaybackService.shared.recentlySpokenWords
      ) {
      case .keep:
        break
      case .drop:
        log("Transcription [ECHO]: dropped Omi's own playback heard back")
        continue
      case .keepResidue(let spoken):
        // The user talked over the end of the playback. There is no pause to close the
        // window on while Omi is speaking, so both land in one segment; keeping only the
        // part Omi did not say is what lets a barge-in survive.
        log("Transcription [ECHO]: kept the user's words from a segment Omi spoke over")
        segment.text = spoken
      }

      // Barge-in interruption: if the user speaks while voice playback is active,
      // halt playback immediately so Omi never talks over the user.
      if VoiceBargeInPolicy.shouldInterrupt(
        isUser: segment.is_user,
        speaker: speakerId,
        text: segment.text,
        previouslyHeard: segment.id.flatMap { id in
          speakerSegments.first(where: { $0.segmentId == id })?.text
        },
        isSpeaking: FloatingBarVoicePlaybackService.shared.isSpeaking,
        spokenWords: FloatingBarVoicePlaybackService.shared.recentlySpokenWords
      ) {
        log("Transcription [BARGE-IN]: User spoke mid-playback; interrupting voice output")
        FloatingBarVoicePlaybackService.shared.interruptCurrentResponse()
      }

      // Convert backend segment to local SpeakerSegment
      let translations = (segment.translations ?? []).map {
        SegmentTranslation(lang: $0.lang, text: $0.text)
      }
      let newSeg = SpeakerSegment(
        segmentId: segment.id,
        speaker: speakerId,
        text: segment.text,
        start: segment.start,
        end: segment.end,
        isUser: segment.is_user,
        personId: segment.person_id,
        translations: translations
      )

      var wakeWordSegment: SpeakerSegment?

      // Upsert: if we already have a segment with this ID, update it; otherwise append
      if let segId = segment.id,
        let existingIdx = speakerSegments.firstIndex(where: { $0.segmentId == segId })
      {
        // Adjust word count: subtract old words, add new words
        let oldWords = speakerSegments[existingIdx].text.split(separator: " ").count
        totalWordCount += newSeg.text.split(separator: " ").count - oldWords
        // Preserve existing translations if the backend didn't send new ones
        var updatedSeg = newSeg
        if translations.isEmpty && !speakerSegments[existingIdx].translations.isEmpty {
          updatedSeg.translations = speakerSegments[existingIdx].translations
        }
        speakerSegments[existingIdx] = updatedSeg
        wakeWordSegment = updatedSeg
        log(
          "Transcript [UPDATE] Speaker \(speakerId) [\(String(format: "%.1f", segment.start))s-\(String(format: "%.1f", segment.end))s]"
        )
        segmentsToPersist.append(segment)
      } else if sttSession.useLocalSTT {
        // Echo dedup is local-STT-only by architecture: only the local engine
        // runs the two capture lanes (mic + system-audio tap) that produce
        // cross-lane playback duplicates. Cloud mode mixes mic and system into
        // one mono stream, so the same playback cannot transcribe twice and
        // is_user comes from backend diarization — running this dedup there
        // would risk suppressing real speech with no echo to remove.
        switch LocalTranscriptionDuplicatePolicy.decision(for: newSeg, existing: speakerSegments) {
        case .accept:
          appendNewTranscriptSegment(newSeg, segment: segment, to: &segmentsToPersist)
          wakeWordSegment = newSeg

        case .suppressIncoming:
          log(
            "Transcript [DEDUP] Suppressed mic playback duplicate [\(String(format: "%.1f", segment.start))s-\(String(format: "%.1f", segment.end))s]"
          )

        case .replaceExisting(let existingSegmentId):
          guard let existingIdx = speakerSegments.firstIndex(where: { $0.segmentId == existingSegmentId }) else {
            appendNewTranscriptSegment(newSeg, segment: segment, to: &segmentsToPersist)
            wakeWordSegment = newSeg
            break
          }

          let oldWords = speakerSegments[existingIdx].text.split(separator: " ").count
          let newWords = newSeg.text.split(separator: " ").count
          totalWordCount += newWords - oldWords

          var replacement = newSeg
          replacement.segmentId = existingSegmentId
          speakerSegments[existingIdx] = replacement
          wakeWordSegment = replacement
          segmentsToPersist.append(segmentWithID(segment, id: existingSegmentId))
          log(
            "Transcript [DEDUP] Promoted system-audio copy over mic playback duplicate [\(String(format: "%.1f", segment.start))s-\(String(format: "%.1f", segment.end))s]"
          )
        }
      } else {
        appendNewTranscriptSegment(newSeg, segment: segment, to: &segmentsToPersist)
        wakeWordSegment = newSeg
      }

      // A local mic/system duplicate can be playback echo. Only a segment that
      // survived that policy may trigger the wake-word command path.
      if let wakeWordSegment {
        WakeWordService.shared.observe(wakeWordSegment)
      }
    }

    // Sliding window: trim old segments from memory (they're already persisted in SQLite)
    if speakerSegments.count > maxInMemorySegments {
      let excess = speakerSegments.count - maxInMemorySegments
      speakerSegments.removeFirst(excess)
    }

    log(
      "Transcript [SEGMENTS] Total: \(totalSegmentCount) segments (in-memory: \(speakerSegments.count))"
    )

    // Update published segments for UI (via isolated monitor)
    LiveTranscriptMonitor.shared.updateSegments(speakerSegments)

    // Persist segments to DB for crash safety (upsert by backend segment ID).
    // Before the session row exists, hold them for the bind (or stop) that
    // gives them one instead of dropping the opening of the recording.
    guard !segmentsToPersist.isEmpty else { return }
    if let sessionId = currentSessionId {
      enqueueTranscriptPersistence(segmentsToPersist, sessionId: sessionId)
    } else {
      bufferSegmentsBeforeSession(segmentsToPersist)
    }
  }

  /// Upper bound on segments held for a session that has not been written yet.
  /// Creation normally lands within seconds; the cap only matters when the DB
  /// cannot write at all, where it keeps memory bounded.
  static let maxSegmentsBufferedBeforeSession = 1_000

  private func bufferSegmentsBeforeSession(_ segments: [TranscriptionService.BackendSegment]) {
    pendingSegmentsBeforeSession.append(contentsOf: segments)
    let overflow = pendingSegmentsBeforeSession.count - Self.maxSegmentsBufferedBeforeSession
    if overflow > 0 {
      pendingSegmentsBeforeSession.removeFirst(overflow)
      log("Transcription: Dropped \(overflow) segments buffered before the DB session (cap reached)")
    }
  }

  /// Bind a freshly written DB session to the live recording and persist every
  /// segment that arrived before it existed. Returns false (and binds nothing)
  /// when the recording that requested the row has since stopped or rotated.
  @discardableResult
  func bindCreatedSession(_ sessionId: Int64, recordingGeneration generation: UInt64) -> Bool {
    guard recordingGeneration == generation else { return false }
    currentSessionId = sessionId
    flushSegmentsBufferedBeforeSession(into: sessionId)
    LiveNotesMonitor.shared.startSession(sessionId: sessionId)
    return true
  }

  func takeSegmentsBufferedBeforeSession() -> [TranscriptionService.BackendSegment] {
    defer { pendingSegmentsBeforeSession = [] }
    return pendingSegmentsBeforeSession
  }

  /// The DB session of a recording that just stopped. A short take can stop
  /// while its row is still being written; adopt that row from the creation
  /// task and queue the segments that were buffered while it was missing.
  func adoptStoppedRecordingSession(
    sessionAtStop: Int64?,
    bufferedSegments: [TranscriptionService.BackendSegment],
    creation: Task<Int64?, Never>?
  ) async -> Int64? {
    var sessionId = sessionAtStop
    if sessionId == nil {
      sessionId = await creation?.value
    }
    guard let sessionId else {
      if !bufferedSegments.isEmpty {
        log("Transcription: \(bufferedSegments.count) segments have no DB session to persist to")
      }
      return nil
    }
    if !bufferedSegments.isEmpty {
      log("Transcription: Persisting \(bufferedSegments.count) segments buffered before DB session \(sessionId)")
      enqueueTranscriptPersistence(bufferedSegments, sessionId: sessionId)
    }
    return sessionId
  }

  private func flushSegmentsBufferedBeforeSession(into sessionId: Int64) {
    let buffered = takeSegmentsBufferedBeforeSession()
    guard !buffered.isEmpty else { return }
    log("Transcription: Persisting \(buffered.count) segments buffered before DB session \(sessionId)")
    enqueueTranscriptPersistence(buffered, sessionId: sessionId)
  }

  private func appendNewTranscriptSegment(
    _ newSegment: SpeakerSegment,
    segment: TranscriptionService.BackendSegment,
    to segmentsToPersist: inout [TranscriptionService.BackendSegment]
  ) {
    totalWordCount += newSegment.text.split(separator: " ").count
    speakerSegments.append(newSegment)
    totalSegmentCount += 1
    captureAttempt?.noteSpeech()
    segmentsToPersist.append(segment)
    log(
      "Transcript [ADD] Speaker \(newSegment.speaker) [\(String(format: "%.1f", newSegment.start))s-\(String(format: "%.1f", newSegment.end))s]"
    )
  }

  /// Apply the stopped session's playback, speaker and dedup rules without
  /// running live commands or mutating the transcript of a new recording.
  func localStopSegments(
    _ segments: [TranscriptionService.BackendSegment], previous: [SpeakerSegment],
    assignments: [Int: String], playback: [String]
  ) -> [TranscriptionService.BackendSegment] {
    var existing = previous
    var accepted: [TranscriptionService.BackendSegment] = []
    for incoming in segments {
      let speaker = incoming.speaker_id ?? -1
      var segment = assignments[speaker].map { segmentWithPersonId(incoming, personId: $0) } ?? incoming
      switch VoicePlaybackEchoPolicy.classify(transcript: segment.text, spokenWords: playback) {
      case .keep: break
      case .drop: continue
      case .keepResidue(let words): segment.text = words
      }
      var candidate = SpeakerSegment(
        segmentId: segment.id, speaker: speaker, text: segment.text,
        start: segment.start, end: segment.end, isUser: segment.is_user, personId: segment.person_id)
      switch LocalTranscriptionDuplicatePolicy.decision(for: candidate, existing: existing) {
      case .accept:
        existing.append(candidate)
      case .suppressIncoming:
        continue
      case .replaceExisting(let id):
        candidate.segmentId = id
        if let index = existing.firstIndex(where: { $0.segmentId == id }) { existing[index] = candidate }
        segment = segmentWithID(segment, id: id)
      }
      accepted.append(segment)
    }
    return accepted
  }

  private func segmentWithPersonId(
    _ segment: TranscriptionService.BackendSegment,
    personId: String
  ) -> TranscriptionService.BackendSegment {
    TranscriptionService.BackendSegment(
      id: segment.id,
      text: segment.text,
      speaker: segment.speaker,
      speaker_id: segment.speaker_id,
      is_user: false,
      person_id: personId,
      start: segment.start,
      end: segment.end,
      translations: segment.translations
    )
  }

  private func segmentWithID(
    _ segment: TranscriptionService.BackendSegment,
    id: String
  ) -> TranscriptionService.BackendSegment {
    TranscriptionService.BackendSegment(
      id: id,
      text: segment.text,
      speaker: segment.speaker,
      speaker_id: segment.speaker_id,
      is_user: segment.is_user,
      person_id: segment.person_id,
      start: segment.start,
      end: segment.end,
      translations: segment.translations
    )
  }

  private func enqueueTranscriptPersistence(
    _ segments: [TranscriptionService.BackendSegment],
    sessionId: Int64
  ) {
    let previous = transcriptPersistenceTail
    // A stop that adopts its row late is already bound; by then the live recording may be another's.
    let account = OwnerBoundWork.account ?? captureAccount
    transcriptPersistenceTail = Task { @MainActor [weak self] in
      await previous?.value
      guard let self else { return }
      await OwnerBoundWork.$account.withValue(account) {
        await self.persistBackendSegmentsToStorage(segments, sessionId: sessionId)
      }
    }
  }

  func flushTranscriptPersistence() async {
    await transcriptPersistenceTail?.value
  }

  func persistBackendSegmentsToStorage(
    _ segments: [TranscriptionService.BackendSegment],
    sessionId: Int64
  ) async {
    for segment in segments {
      guard !segment.text.isEmpty else { continue }
      let speakerId = segment.speaker_id ?? 0
      do {
        try await TranscriptionStorage.shared.upsertSegment(
          sessionId: sessionId,
          backendSegmentId: segment.id,
          speaker: speakerId,
          text: segment.text,
          startTime: segment.start,
          endTime: segment.end,
          isUser: segment.is_user,
          personId: segment.person_id,
          speakerLabel: segment.speaker,
          translationsJson: segment.storedTranslations
        )
        await RewindDatabase.shared.reportQuerySuccess()
      } catch is CancellationError {
        log("Transcription: Segments not persisted, their account signed out")
        return
      } catch {
        logError("Transcription: Failed to persist segment to DB", error: error)
        await RewindDatabase.shared.reportQueryError(error)
      }
    }
  }

  func bindActiveSessionToBackendConversation(_ backendId: String) {
    guard
      DesktopConversationMatchPolicy.shouldBindConversationSession(
        incomingBackendId: backendId,
        expectedBackendId: currentClientConversationId,
        activeBackendId: currentBackendConversationId,
        ignoredRotatedBackendIds: ignoredRotatedBackendConversationIds
      )
    else {
      pendingBackendConversationId = nil
      // A repeated callback for an already-ignored rollover is harmless. Do
      // not evict an unrelated guard entry just because that stale callback
      // arrived again; eviction is reserved for a newly observed rotation.
      ignoredRotatedBackendConversationIds = DesktopConversationMatchPolicy.rememberingRotatedBackendId(
        backendId,
        activeBackendId: currentBackendConversationId,
        ignoredRotatedBackendIds: ignoredRotatedBackendConversationIds,
        maxCount: Self.maxIgnoredRotatedBackendConversationIds
      )
      log("Transcription: Ignoring non-matching backend conversation id \(backendId) for current local session")
      return
    }

    ignoredRotatedBackendConversationIds = []
    currentBackendConversationId = backendId

    guard let sessionId = currentSessionId else {
      pendingBackendConversationId = backendId
      log("Transcription: Deferred backend conversation bind until local DB session exists (backend: \(backendId))")
      return
    }

    pendingBackendConversationId = nil
    let account = captureAccount
    Task {
      do {
        try await OwnerBoundWork.$account.withValue(account) {
          try await TranscriptionStorage.shared.bindBackendConversation(id: sessionId, backendId: backendId)
        }
      } catch {
        logError(
          "Transcription: Failed to bind DB session \(sessionId) to backend conversation \(backendId)", error: error)
      }
    }
  }

  /// Reject out-of-order versioned lifecycle events before they can mutate UI
  /// or local-session display state. Events without the additive envelope keep
  /// the established legacy identity/timestamp compatibility behavior.
  func acceptsLifecycleEnvelope(
    _ event: TranscriptionService.ListenEvent,
    conversationId: String,
    expectedLifecyclePhase: String,
    expectedBackendId: String?
  ) -> Bool {
    let recordingSessionId = event.raw["recording_session_id"] as? String
    let lifecycleVersion = event.raw["lifecycle_version"] as? Int
    let lifecyclePhase = event.raw["lifecycle_phase"] as? String
    let lifecycleSequence = event.raw["lifecycle_sequence"] as? Int
    let lastAcceptedSequence = recordingSessionId.flatMap { lifecycleSequenceByRecordingSession[$0] }
    guard
      DesktopConversationMatchPolicy.acceptsLifecycleEnvelope(
        recordingSessionId: recordingSessionId,
        conversationId: conversationId,
        lifecycleVersion: lifecycleVersion,
        lifecyclePhase: lifecyclePhase,
        lifecycleSequence: lifecycleSequence,
        expectedLifecyclePhase: expectedLifecyclePhase,
        expectedBackendId: expectedBackendId,
        lastAcceptedSequence: lastAcceptedSequence
      )
    else {
      log("Transcription: Ignoring stale or misbound versioned lifecycle event for \(conversationId)")
      return false
    }
    if let recordingSessionId, let lifecycleSequence {
      if lifecycleSequenceByRecordingSession.count >= Self.maxLifecycleRecordingSessions,
        lifecycleSequenceByRecordingSession[recordingSessionId] == nil,
        let evicted = lifecycleSequenceByRecordingSession.keys.first
      {
        lifecycleSequenceByRecordingSession.removeValue(forKey: evicted)
      }
      lifecycleSequenceByRecordingSession[recordingSessionId] = lifecycleSequence
    }
    return true
  }

  /// Handle message events from Python backend `/v4/listen`
  func handleListenEvent(_ event: TranscriptionService.ListenEvent) {
    switch event.type {
    case "service_status":
      let status = event.raw["status"] as? String ?? "unknown"
      if status == "stt_failed" {
        // The socket is closed immediately after this status. Keep a
        // user-visible truth state through reconnects; only a subsequent
        // ready status proves that live transcription recovered.
        transcriptionServiceError = "Transcription unavailable"
      } else if status == "ready" {
        transcriptionServiceError = nil
      }
      log("Transcription: Backend service status: \(status)")

    case "conversation_session":
      guard let backendId = event.raw["conversation_id"] as? String, !backendId.isEmpty else {
        log("Transcription: Ignoring conversation_session event without conversation_id")
        break
      }
      guard
        acceptsLifecycleEnvelope(
          event,
          conversationId: backendId,
          expectedLifecyclePhase: "in_progress",
          expectedBackendId: currentClientConversationId
        )
      else {
        break
      }
      bindActiveSessionToBackendConversation(backendId)

    case "memory_processing_started":
      // ConversationEvent: conversation is nested under "memory"
      let memory = event.raw["memory"] as? [String: Any]
      let processingId = memory?["id"] as? String ?? "?"
      let recordingSessionId = event.raw["recording_session_id"] as? String
      let conversationId = event.raw["conversation_id"] as? String ?? processingId
      guard conversationId == processingId,
        acceptsLifecycleEnvelope(
          event,
          conversationId: conversationId,
          expectedLifecyclePhase: "processing",
          expectedBackendId: currentClientConversationId
        )
      else {
        break
      }
      guard
        DesktopConversationMatchPolicy.lifecycleEventBelongsToRecording(
          memoryId: processingId,
          recordingSessionId: recordingSessionId,
          expectedBackendId: currentClientConversationId
        )
      else {
        log("Transcription: Ignoring stale memory_processing_started \(processingId) for current recording")
        break
      }
      log("Transcription: Backend started processing conversation: \(processingId)")
      isSavingConversation = true

    case "memory_created":
      // ConversationEvent: conversation is nested under "memory"
      let memory = event.raw["memory"] as? [String: Any]
      let memoryId = memory?["id"] as? String ?? "?"
      let recordingSessionId = event.raw["recording_session_id"] as? String
      log("Transcription: Backend created conversation: \(memoryId)")

      // Mark DB session as completed so TranscriptionRetryService won't re-upload.
      // Only bind the session captured before rotation; live events may arrive while
      // the next recording is already active.
      let conversationId = event.raw["conversation_id"] as? String ?? memoryId
      guard conversationId == memoryId,
        let targetIndex = DesktopConversationMatchPolicy.matchingFinishedRecordingIndex(
          memoryId: memoryId,
          memory: memory,
          recordingSessionId: recordingSessionId,
          pending: pendingFinishedRecordings
        )
      else {
        log("Transcription: Ignoring memory_created \(memoryId); no matching finished local recording")
        break
      }
      let target = pendingFinishedRecordings[targetIndex]
      guard
        acceptsLifecycleEnvelope(
          event,
          conversationId: conversationId,
          expectedLifecyclePhase: "completed",
          expectedBackendId: target.clientConversationId
        )
      else {
        break
      }

      isSavingConversation = false
      pendingFinishedRecordings.remove(at: targetIndex)
      if let recordingSessionId {
        lifecycleSequenceByRecordingSession.removeValue(forKey: recordingSessionId)
      }

      if let sessionId = target.sessionId {
        Task {
          do {
            try await OwnerBoundWork.$account.withValue(target.account) {
              _ = try await TranscriptionStorage.shared.markSessionCompleted(
                id: sessionId, backendId: memoryId)
            }
            log("Transcription: Marked DB session \(sessionId) completed (backend: \(memoryId))")
          } catch {
            logError(
              "Transcription: Failed to mark DB session \(sessionId) completed", error: error)
          }
        }
      } else {
        log("Transcription: Accepted memory_created \(memoryId) without a durable local session")
        AnalyticsManager.shared.conversationCreated(
          conversationId: memoryId,
          source: target.source.rawValue,
          durationSeconds: max(0, Int(Date().timeIntervalSince(target.startedAt)))
        )
      }

      // Check daily goal generation
      GoalGenerationService.shared.onConversationCreated()

      // Refresh conversations list
      Task {
        await loadConversations()
      }

    case "speaker_label_suggestion":
      applyRefactorSpeakerEvent(event.raw)

    case "segments_deleted":
      if let segmentIds = event.raw["segment_ids"] as? [String] {
        log("Transcription: Backend deleted \(segmentIds.count) segments")
        // Decrement counters for deleted segments
        let deletedSegments = speakerSegments.filter { seg in
          guard let segId = seg.segmentId else { return false }
          return segmentIds.contains(segId)
        }
        let deletedWords = deletedSegments.reduce(0) { $0 + $1.text.split(separator: " ").count }
        totalWordCount = max(0, totalWordCount - deletedWords)
        totalSegmentCount = max(0, totalSegmentCount - deletedSegments.count)

        speakerSegments.removeAll { seg in
          guard let segId = seg.segmentId else { return false }
          return segmentIds.contains(segId)
        }
        LiveTranscriptMonitor.shared.updateSegments(speakerSegments)

        // Also remove from DB
        if let sessionId = currentSessionId {
          let account = captureAccount
          Task {
            do {
              try await OwnerBoundWork.$account.withValue(account) {
                try await TranscriptionStorage.shared.deleteSegmentsByBackendIds(
                  sessionId: sessionId, segmentIds: segmentIds)
              }
            } catch {
              logError("Transcription: Failed to delete segments from DB", error: error)
            }
          }
        }
      }

    case "freemium_threshold_reached":
      let remaining = event.raw["remaining_seconds"] as? Int ?? 0
      log("Transcription: Freemium threshold reached, \(remaining)s remaining")
      // BYOK users must never be paywalled. The backend exempts them, but a
      // heartbeat/Firestore lag can briefly let this event slip through right
      // after activation — ignore it so we don't kill a BYOK user's capture.
      if APIKeyService.hasTranscriptionBYOK {
        log("Paywall: ignoring freemium threshold — BYOK active locally")
        if isPaywalled { isPaywalled = false }
        break
      }
      triggerUsageLimitPopup(reason: "transcription")
      // Hard-stop client-side capture so the mic LED and screen-recording
      // indicator actually turn off. Without this, popup shows but the user
      // still sees the mic indicator green and assumes recording continues —
      // confusing and a battery/trust hit. Sticky until next app launch or
      // successful plan reactivation.
      isPaywalled = true
      // The admission event is fresher than the 60s trial-metadata poll: record
      // it so `fetchTrialMetadata` cannot immediately clear the flag and let a
      // persisted-intent restore re-arm capture into another rejection — a
      // verdict disagreement would otherwise loop stop/start forever (SCA-526).
      lastPaywallAdmissionStopAt = Date()
      if isTranscribing {
        log("Paywall: stopping transcription (freemium threshold)")
        captureAttempt?.noteErrorTerminal()
        stopTranscription(finalizationReason: .paywall)
      }
      Task { @MainActor in
        ProactiveAssistantsPlugin.shared.stopMonitoring(reason: .paywall)
      }

    case "translating":
      if let segmentsArray = event.raw["segments"] as? [[String: Any]] {
        do {
          let data = try JSONSerialization.data(withJSONObject: segmentsArray)
          let translatedSegments = try JSONDecoder().decode(
            [TranscriptionService.BackendSegment].self, from: data)
          log("Transcription: Translation event with \(translatedSegments.count) segments")
          for translated in translatedSegments {
            guard let segId = translated.id else { continue }
            let newTranslations = (translated.translations ?? []).map {
              SegmentTranslation(lang: $0.lang, text: $0.text)
            }
            guard !newTranslations.isEmpty else { continue }

            // Update in-memory if the segment is still loaded
            if let idx = speakerSegments.firstIndex(where: { $0.segmentId == segId }) {
              speakerSegments[idx].translations = newTranslations
            }

            // Always persist to SQLite — even if the segment was trimmed from
            // the in-memory window, the event payload has all fields needed
            if let sessionId = currentSessionId {
              let mapped = newTranslations.map { TranscriptTranslation(lang: $0.lang, text: $0.text) }
              let translationsJson = (try? JSONEncoder().encode(mapped))
                .flatMap { String(data: $0, encoding: .utf8) }
              let account = captureAccount
              Task {
                try? await OwnerBoundWork.$account.withValue(account) {
                  _ = try await TranscriptionStorage.shared.upsertSegment(
                    sessionId: sessionId,
                    backendSegmentId: segId,
                    speaker: translated.speaker_id ?? 0,
                    text: translated.text,
                    startTime: translated.start,
                    endTime: translated.end,
                    isUser: translated.is_user,
                    personId: translated.person_id,
                    speakerLabel: translated.speaker,
                    translationsJson: translationsJson
                  )
                }
              }
            }
          }
          LiveTranscriptMonitor.shared.updateSegments(speakerSegments)
        } catch {
          logError("Transcription: Failed to parse translation event", error: error)
        }
      } else {
        log("Transcription: Translation event received (no segments)")
      }

    case "last_memory":
      let memoryId = event.raw["memory_id"] as? String ?? "?"
      log("Transcription: Last conversation event: \(memoryId)")

    case "photo_processing":
      log("Transcription: Photo processing event (not used on desktop)")

    case "photo_described":
      log("Transcription: Photo described event (not used on desktop)")

    case "proactive_message":
      let appId = event.raw["app_id"] as? String ?? ""
      let title = event.raw["title"] as? String ?? "Omi"
      let message = event.raw["message"] as? String ?? ""
      // The message body is user conversation content; log only its provenance.
      let authorizationSnapshot = RuntimeOwnerIdentity.captureAuthorizationSnapshot()
      let admission = ProactiveListenAdmission.decide(
        appID: appId,
        title: title,
        message: message,
        hasRuntimeOwner: authorizationSnapshot != nil)
      guard case .deliver(let deliveryTitle, let deliveryMessage, let assistantId) = admission,
        let authorizationSnapshot
      else {
        if case .skip(let reason) = admission {
          log("Transcription: Dropping proactive_message — \(reason.rawValue)")
        }
        break
      }
      log("Transcription: Proactive message from \(assistantId)")
      // Deliver through NotificationService rather than the floating-bar primitive.
      // A cloud interjection is proactive in exactly the sense the user's controls
      // mean: routing it here keeps the master toggle, the off-by-default migration,
      // the frequency throttle, and the snooze/presence withholding on one door,
      // instead of giving the cloud a path that ignores all of them. It also owns
      // the spoken delivery (`isProactive: respectFrequency`), so the caller does
      // not need its own NotificationSpeechOnDelivery.
      NotificationService.shared.sendNotification(
        ownerID: authorizationSnapshot.ownerID,
        title: deliveryTitle,
        message: deliveryMessage,
        assistantId: assistantId,
        sound: .default,
        respectFrequency: true,
        authorizationSnapshot: authorizationSnapshot
      )

    default:
      log("Transcription: Unhandled event type: \(event.type)")
    }
  }

  /// Update the display transcript — no-op since word count is tracked incrementally
  /// and views use LiveTranscriptMonitor.segments directly
  func updateTranscriptDisplay() {
    // Previously rebuilt currentTranscript from all speakerSegments on every incoming segment,
    // causing O(N^2) string allocations. Word count is now tracked via totalWordCount.
  }

  /// Append text to transcript (fallback when no word-level data)
  func appendToTranscript(_ text: String) {
    if !currentTranscript.isEmpty {
      currentTranscript += "\n"
    }
    currentTranscript += text
  }

  /// Request microphone permission
}
