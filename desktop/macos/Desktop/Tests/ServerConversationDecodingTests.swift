import XCTest

@testable import Omi_Computer

final class ServerConversationDecodingTests: XCTestCase {
  private func decodeConversation(
    _ extraFields: String, status: String = "completed", title: String = "Test conversation"
  ) throws -> ServerConversation {
    let json = """
      {
        "id": "conversation-1",
        "created_at": "2026-06-25T10:00:00Z",
        "started_at": "2026-06-25T10:00:00Z",
        "finished_at": "2026-06-25T10:01:00Z",
        "structured": {
          "title": "\(title)",
          "overview": "Overview",
          "emoji": "🧪",
          "category": "other",
          "action_items": [],
          "events": []
        },
        "status": "\(status)",
        "source": "desktop",
        "discarded": false,
        "deleted": false,
        "starred": false,
        "deferred": false
        \(extraFields)
      }
      """
    let decoder = JSONDecoder()
    decoder.dateDecodingStrategy = .iso8601
    return try decoder.decode(ServerConversation.self, from: Data(json.utf8))
  }

  private func decodeSearchResult(_ itemFields: String) throws -> ConversationSearchResult {
    let json = """
      {
        "items": [
          {
            "id": "conversation-1",
            "created_at": "2026-06-25T10:00:00+00:00",
            "started_at": null,
            "finished_at": null,
            "structured": {
              "title": "Search hit",
              "overview": "Overview",
              "emoji": "💬",
              "category": "other",
              "action_items": [],
              "events": []
            },
            "status": "completed",
            "discarded": false,
            "starred": false,
            "deferred": false
            \(itemFields)
          }
        ],
        "current_page": 1,
        "total_pages": 1,
        "per_page": 50
      }
      """
    let decoder = JSONDecoder()
    decoder.dateDecodingStrategy = .iso8601
    return try decoder.decode(ConversationSearchResult.self, from: Data(json.utf8))
  }

  /// Part of the recording was deleted: the server sends the words that remain, without the old name.
  func testNamelessListAndOfflineRowShowTheDateWithPreviouslyLoadedSegments() throws {
    let loaded = try decodeConversation(
      #", "transcript_segments": [{"id":"s","text":"The first sentence is about the garden","start":0,"end":2,"is_user":false}]"#
    )
    let list = try decodeConversation(#", "v3_derived": true"#, title: "")
    let row = ConversationReconciliationPolicy.retainingLoadedTranscript(server: list, current: loaded)
    let date = OmiDateFormat.range(list.createdAt, nil)
    XCTAssertEqual(row.displayTitle, date)
    let saved = TranscriptionSessionRecord.from(row)
    let restored = try JSONDecoder().decode(TranscriptionSessionRecord.self, from: JSONEncoder().encode(saved))
    let previous = try XCTUnwrap(loaded.transcriptSegments.first)
    let offline = try XCTUnwrap(
      restored.toServerConversation(segments: [.from(previous, sessionId: 1, segmentOrder: 0)]))
    XCTAssertEqual(offline.title, date)
    XCTAssertEqual(offline.displayTitle, date)
    XCTAssertFalse(offline.canReprocess)
  }

  func testWithheldNameIsNotAFailedTitle() throws {
    let words =
      ",\n\"transcript_segments\": [{\"id\": \"s\", \"text\": \"We ship the beta on Friday\", \"start\": 0, \"end\": 2, \"is_user\": false}]"
    let reduced = try decodeConversation(words + ",\n\"v3_derived\": true", title: "")
    XCTAssertEqual(reduced.displayState, .nameWithheld)
    XCTAssertEqual(reduced.displayTitle, OmiDateFormat.range(reduced.createdAt, nil))
    XCTAssertFalse(reduced.canReprocess)
    var starred = ConversationPendingMutation()
    starred.setStarred(true)
    XCTAssertEqual(ConversationReconciliationPolicy.apply(mutation: starred, to: reduced).displayState, .nameWithheld)

    // The cached row reads the same before the server answers, and loses the state when a name comes back.
    var cached = TranscriptionSessionRecord.from(reduced)
    XCTAssertEqual(cached.toServerConversation(segments: [])?.displayState, .nameWithheld)
    // An older answer still carries the name and summary written from the deleted part.
    let older = try decodeConversation(words)
    XCTAssertFalse(cached.hasHydratableServerFields(from: older))
    cached.hydrateMissingFields(from: older)
    XCTAssertEqual(cached.toServerConversation(segments: [])?.displayState, .nameWithheld)
    cached.updateFrom(try decodeConversation(words + ",\n\"v3_derived\": true"))
    XCTAssertEqual(cached.toServerConversation(segments: [])?.displayState, .titled("Test conversation"))

    // A name the server failed to write stays recoverable, and so does an older conversation.
    let failed = try decodeConversation(words + ",\n\"v3_derived\": true, \"summary_retryable\": true", title: "")
    XCTAssertEqual(failed.displayState, .untitledRecoverable)
    XCTAssertTrue(failed.canReprocess)
    XCTAssertEqual(try decodeConversation(words, title: "").displayState, .untitledRecoverable)
    XCTAssertEqual(try decodeConversation(words + ",\n\"v3_derived\": true").displayState, .titled("Test conversation"))
  }

  func testOptionalHomeStepDecodesWithoutChangingPipelineStatus() throws {
    let failed = try decodeConversation(",\n\"home_step\": \"failed\"", status: "processing")
    XCTAssertEqual(failed.homeStep, "failed")
    XCTAssertEqual(failed.status, .processing)
    XCTAssertEqual(failed.displayState, .failed)
    let legacy = try decodeConversation("", status: "processing")
    XCTAssertNil(legacy.homeStep)
    XCTAssertEqual(legacy.displayState, .processing)
    XCTAssertNil(try decodeConversation(",\n\"home_step\": null").homeStep)
  }

  func testTranscriptionFieldsDecodeAndAMalformedOneIsIgnored() throws {
    let late = try decodeConversation(
      ",\n\"home_step\": \"failed\", \"transcription_wait\": \"overdue\"")
    XCTAssertEqual(late.transcriptionWait, .delayed)
    let held = try decodeConversation(",\n\"transcription_admission\": \"allowance_held\"")
    XCTAssertEqual(held.transcriptionWait, .held)
    let malformed = try decodeConversation(",\n\"transcription_wait\": 7, \"transcription_admission\": {}")
    XCTAssertNil(malformed.transcriptionWait)
    XCTAssertEqual(malformed.displayState, .titled("Test conversation"))
  }

  func testUnknownStatusReadsAsUnknown() throws {
    let future = try decodeConversation("", status: "polishing")
    XCTAssertEqual(future.status, .unknown)
    XCTAssertEqual(future.displayState, .unknown)
    XCTAssertFalse(future.needsAttention)
  }

  func testOmittedTranscriptSegmentsAreMarkedOmitted() throws {
    let conversation = try decodeConversation("")

    XCTAssertTrue(conversation.transcriptSegments.isEmpty)
    XCTAssertFalse(conversation.transcriptSegmentsIncluded)
    XCTAssertEqual(conversation.transcriptPresenceState, .omittedFromResponse)
    XCTAssertTrue(conversation.shouldFetchDetailForTranscript)
  }

  func testCalendarIdentityDecodesFromExplicitMeetingContext() throws {
    let conversation = try decodeConversation(
      ",\n\"external_data\": {\"calendar_meeting_context\": {\"calendar_event_id\": \"event-1\", \"calendar_source\": \"system_calendar\", \"title\": \"Atlas planning\", \"participants\": [{\"name\": \"Sara\", \"email\": \"SARA@EXAMPLE.COM\"}]}}"
    )

    XCTAssertEqual(conversation.meetingIdentity?.eventID, "event-1")
    XCTAssertEqual(conversation.meetingIdentity?.title, "Atlas planning")
    XCTAssertEqual(conversation.meetingIdentity?.attendeeEmails, Set(["sara@example.com"]))
  }

  func testOmittedVisibilityUsesBackendPrivateDefaultForSiri() throws {
    let legacy = try decodeConversation("")
    let hidden = try decodeConversation(",\n\"visibility\": \"hidden\"")
    XCTAssertEqual(legacy.visibility, "private")
    XCTAssertEqual(hidden.visibility, "hidden")
  }

  func testExplicitNullVisibilityKeepsTheAppPageReadable() throws {
    XCTAssertEqual(try decodeConversation(",\n\"visibility\": null").visibility, "private")
  }

  func testExplicitEmptyTranscriptIsIncludedEmpty() throws {
    let conversation = try decodeConversation(",\n\"transcript_segments\": []")

    XCTAssertTrue(conversation.transcriptSegmentsIncluded)
    XCTAssertTrue(conversation.transcriptSegments.isEmpty)
    XCTAssertEqual(conversation.transcriptPresenceState, .includedEmpty)
    XCTAssertFalse(conversation.shouldFetchDetailForTranscript)
  }

  func testLockedOmittedTranscriptIsRedactedAndDoesNotFetchDetail() throws {
    let conversation = try decodeConversation(",\n\"is_locked\": true")

    XCTAssertFalse(conversation.transcriptSegmentsIncluded)
    XCTAssertTrue(conversation.transcriptSegments.isEmpty)
    XCTAssertEqual(conversation.transcriptPresenceState, .lockedOrRedacted)
    XCTAssertFalse(conversation.shouldFetchDetailForTranscript)
  }

  func testLockedExplicitEmptyTranscriptIsRedacted() throws {
    let conversation = try decodeConversation(",\n\"is_locked\": true,\n\"transcript_segments\": []")

    XCTAssertTrue(conversation.transcriptSegmentsIncluded)
    XCTAssertTrue(conversation.transcriptSegments.isEmpty)
    XCTAssertEqual(conversation.transcriptPresenceState, .lockedOrRedacted)
    XCTAssertFalse(conversation.shouldFetchDetailForTranscript)
  }

  func testIncludedTranscriptIsIncludedNonEmpty() throws {
    let conversation = try decodeConversation(
      ",\n\"transcript_segments\": [{\"id\": \"segment-1\", \"text\": \"hello\", \"speaker\": \"speaker_0\", \"is_user\": true, \"start\": 0, \"end\": 1}]"
    )

    XCTAssertTrue(conversation.transcriptSegmentsIncluded)
    XCTAssertEqual(conversation.transcriptSegments.count, 1)
    XCTAssertEqual(conversation.transcriptPresenceState, .includedNonEmpty)
    XCTAssertFalse(conversation.shouldFetchDetailForTranscript)
  }

  func testNullTranscriptSegmentsArePresentButEmpty() throws {
    let conversation = try decodeConversation(",\n\"transcript_segments\": null")

    XCTAssertTrue(conversation.transcriptSegmentsIncluded)
    XCTAssertTrue(conversation.transcriptSegments.isEmpty)
    XCTAssertEqual(conversation.transcriptPresenceState, .includedEmpty)
    XCTAssertFalse(conversation.shouldFetchDetailForTranscript)
  }

  func testConversationSearchResultDecodesCanonicalListRowWithOmittedTranscript() throws {
    let result = try decodeSearchResult("")

    XCTAssertEqual(result.items.count, 1)
    XCTAssertEqual(result.items[0].title, "Search hit")
    XCTAssertFalse(result.items[0].transcriptSegmentsIncluded)
    XCTAssertEqual(result.items[0].transcriptPresenceState, .omittedFromResponse)
    XCTAssertTrue(result.items[0].shouldFetchDetailForTranscript)
  }

  func testConversationSearchResultRejectsRawPartialTypesenseTranscriptShape() throws {
    XCTAssertThrowsError(
      try decodeSearchResult(
        ",\n\"transcript_segments\": [{\"person_id\": \"person-1\"}]"
      )
    )
  }

  func testLockStateParticipatesInConversationEquality() throws {
    let unlocked = try decodeConversation(",\n\"is_locked\": false,\n\"transcript_segments\": []")
    let locked = try decodeConversation(",\n\"is_locked\": true,\n\"transcript_segments\": []")

    XCTAssertNotEqual(unlocked, locked)
  }
}
