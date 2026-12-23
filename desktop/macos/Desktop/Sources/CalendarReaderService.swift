import Foundation

// MARK: - Models

struct CalendarEvent: Identifiable {
  let id: String
  let summary: String
  let startTime: String
  let endTime: String
  let attendees: [String]
  let location: String
  let description: String
  let isAllDay: Bool
}

/// Result of a functional connection probe (philosophy §3/§4). Distinct from a
/// stored "connected" flag: it reflects what is true *right now*.
enum CalendarConnectionStatus: Equatable {
  case connected(verifiedAt: Date)
  case needsSignIn(message: String)
  case error(message: String)

  var isConnected: Bool {
    if case .connected = self { return true }
    return false
  }
}

struct CalendarFetchParameters: Equatable {
  let daysBack: Int
  let daysForward: Int
  let maxResults: Int

  static func normalized(daysBack: Int, daysForward: Int, maxResults: Int) -> CalendarFetchParameters {
    CalendarFetchParameters(
      daysBack: min(max(daysBack, 0), 3650),
      daysForward: min(max(daysForward, 0), 3650),
      maxResults: min(max(maxResults, 1), 2500)
    )
  }
}

enum CalendarReaderError: LocalizedError, Equatable {
  case notSignedIn
  case savedSelectionNeedsGrant
  case sessionExpired

  var errorDescription: String? {
    switch self {
    case .notSignedIn:
      return "Connect Google Calendar to let Omi read your events."
    case .savedSelectionNeedsGrant:
      return "Reconnect Google Calendar to restore access to your selected calendars."
    case .sessionExpired:
      return "Google Calendar access expired or was revoked. Reconnect to continue."
    }
  }
}

actor CalendarReaderService {
  static let shared = CalendarReaderService()
  private let calendarAPI: APIClient

  init(calendarAPI: APIClient = .shared) {
    self.calendarAPI = calendarAPI
  }

  /// Imports, chat and verification use the same account and calendar selection.
  /// Only an explicit Connect action can open Google consent.
  func readEvents(
    daysBack: Int = 90,
    daysForward: Int = 14,
    maxResults: Int = 200,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil
  ) async throws -> [CalendarEvent] {
    guard let owner = authorizationSnapshot ?? RuntimeOwnerIdentity.captureAuthorizationSnapshot(),
      RuntimeOwnerIdentity.isAuthorizationCurrent(owner)
    else { throw APIError.unauthorized }
    let status = try await calendarAPI.googleCalendarGrantStatus(authorizationSnapshot: owner)
    guard status.connected else {
      if status.readSelectionConfigured == true { throw CalendarReaderError.savedSelectionNeedsGrant }
      throw CalendarReaderError.notSignedIn
    }
    do {
      let events = try await calendarAPI.googleCalendarGrantEvents(
        daysBack: daysBack, daysForward: daysForward, maxResults: maxResults, authorizationSnapshot: owner)
      guard RuntimeOwnerIdentity.isAuthorizationCurrent(owner) else { throw APIError.unauthorized }
      return events.sorted { $0.startTime > $1.startTime }
    } catch APIError.httpError(400, "Google Calendar not connected") {
      // The first attempt may have invalidated the grant during token refresh.
      throw CalendarReaderError.sessionExpired
    } catch APIError.unauthorized where RuntimeOwnerIdentity.isAuthorizationCurrent(owner) {
      // Provider revocation can arrive between the status check and event read.
      // A failing Omi session must still propagate as an authentication error.
      _ = try await calendarAPI.googleCalendarGrantStatus(authorizationSnapshot: owner)
      throw CalendarReaderError.sessionExpired
    }
  }

  func verifyConnection(
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil
  ) async -> CalendarConnectionStatus {
    do {
      _ = try await readEvents(
        daysBack: 1, daysForward: 1, maxResults: 1, authorizationSnapshot: authorizationSnapshot)
      return .connected(verifiedAt: Date())
    } catch let error as CalendarReaderError {
      return .needsSignIn(message: error.localizedDescription)
    } catch {
      return .error(message: "Couldn’t verify Google Calendar. Check your connection and try again.")
    }
  }

  /// Synthesize profile memories and tasks from calendar events.
  /// The prompt and the model live in the backend behind POST /v1/connectors/synthesize;
  /// this only formats the event rows and persists what comes back.
  func synthesizeFromEvents(events: [CalendarEvent]) async -> (
    memories: Int, tasks: Int, profileSummary: String
  ) {
    guard !events.isEmpty else { return (0, 0, "") }

    // Format events compactly for the backend
    var eventLines: [String] = []
    for event in events {
      var parts = ["[\(event.startTime)] \(event.summary)"]
      if !event.attendees.isEmpty {
        parts.append("With: \(event.attendees.prefix(5).joined(separator: ", "))")
      }
      if !event.location.isEmpty {
        parts.append("Location: \(event.location)")
      }
      if !event.description.isEmpty {
        let desc = String(event.description.prefix(150))
        parts.append("Notes: \(desc)")
      }
      eventLines.append(parts.joined(separator: " | "))
    }

    // Retry the synthesis on transient failure instead of silently dropping the import.
    let maxAttempts = 2
    for attempt in 1...maxAttempts {
      do {
        if ProcessInfo.processInfo.environment["OMI_FORCE_SYNTHESIS_FAIL"] == "1"
          || UserDefaults.standard.bool(forKey: "forceSynthesisFail")
        {
          throw NSError(
            domain: "Synthesis", code: -1, userInfo: [NSLocalizedDescriptionKey: "forced synthesis failure"])
        }
        let synthesis = try await APIClient.shared.synthesizeConnectorItems(
          source: "calendar",
          items: eventLines
        )

        let memoryStrings = synthesis.memories
        let taskDicts = synthesis.tasks
        let profileSummary = synthesis.profile

        let artifacts = memoryStrings.map { memory in
          ImportEvidenceBatchItem(
            title: "Calendar Profile Insight",
            snippet: memory,
            content: memory,
            metadata: ["import_kind": "profile"]
          )
        }
        let legacyMemories = memoryStrings.map { memory in
          MemoryBatchItem(
            content: memory,
            tags: ["calendar", "onboarding"],
            headline: "Calendar Profile Insight",
            source: "google_calendar"
          )
        }
        let saveResult = await OnboardingImportEvidenceService.save(
          artifacts,
          sourceType: "google_calendar",
          logPrefix: "CalendarReaderService",
          legacyMemories: legacyMemories
        )

        // Save tasks
        var tasksSaved = 0
        for taskDict in taskDicts {
          let description = taskDict.description
          guard !description.isEmpty else { continue }
          let priority = taskDict.priority.isEmpty ? "medium" : taskDict.priority
          let dueAt = taskDict.dueAt.isEmpty ? nil : ISO8601DateFormatter().date(from: taskDict.dueAt)
          let task = await TasksStore.shared.createTask(
            description: description,
            dueAt: dueAt,
            priority: priority,
            tags: ["calendar", "onboarding"]
          )
          if task != nil { tasksSaved += 1 }
        }

        log(
          "CalendarReaderService: Synthesis complete — \(saveResult.saved) memories, \(tasksSaved) tasks, profile: \(profileSummary.prefix(80))"
        )
        return (saveResult.saved, tasksSaved, profileSummary)

      } catch {
        if attempt < maxAttempts {
          log("CalendarReaderService: Synthesis attempt \(attempt) failed, retrying: \(error)")
          try? await Task.sleep(nanoseconds: 800_000_000)
          continue
        }
        log("CalendarReaderService: Synthesis failed after \(attempt) attempts: \(error)")
        return (0, 0, "")
      }
    }
    return (0, 0, "")
  }

  func saveAsMemories(events: [CalendarEvent], limit: Int? = nil) async -> (saved: Int, failed: Int) {
    let eventsToSave = limit.map { Array(events.prefix($0)) } ?? events
    guard !eventsToSave.isEmpty else { return (0, 0) }

    let artifacts = eventsToSave.map { event in
      var parts = ["Calendar event — \(event.summary)"]
      if !event.startTime.isEmpty {
        parts.append("Starts: \(event.startTime)")
      }
      if !event.location.isEmpty {
        parts.append("Location: \(event.location)")
      }
      if !event.attendees.isEmpty {
        parts.append("With: \(event.attendees.prefix(5).joined(separator: ", "))")
      }

      return ImportEvidenceBatchItem(
        externalId: "google_calendar:\(event.id)",
        title: event.summary,
        snippet: parts.joined(separator: " | "),
        content: parts.joined(separator: " | "),
        metadata: [
          "import_kind": "event",
          "start_time": event.startTime,
          "location": event.location,
        ]
      )
    }
    let legacyMemories = eventsToSave.map { event in
      var parts = ["Calendar event — \(event.summary)"]
      if !event.startTime.isEmpty {
        parts.append("Starts: \(event.startTime)")
      }
      if !event.location.isEmpty {
        parts.append("Location: \(event.location)")
      }
      if !event.attendees.isEmpty {
        parts.append("With: \(event.attendees.prefix(5).joined(separator: ", "))")
      }
      return MemoryBatchItem(
        content: parts.joined(separator: " | "),
        tags: ["calendar", "onboarding", "event"],
        headline: event.summary,
        source: "google_calendar"
      )
    }

    let result = await OnboardingImportEvidenceService.save(
      artifacts,
      sourceType: "google_calendar",
      logPrefix: "CalendarReaderService",
      legacyMemories: legacyMemories
    )
    log("CalendarReaderService: Saved \(result.saved) events as import evidence (\(result.failed) failed)")
    return result
  }
}
