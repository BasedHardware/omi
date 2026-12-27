import Foundation
import GRDB
import XCTest

@testable import Omi_Computer

private final class UploadLog: URLProtocol {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var bodies: [String] = []

  static var uploads: [String] { lock.withLock { bodies } }
  static func reset() { lock.withLock { bodies = [] } }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
  override func stopLoading() {}

  override func startLoading() {
    let isUpload = request.url?.path == "/v1/conversations/from-segments"
    var number = 0
    if isUpload, let stream = request.httpBodyStream {
      stream.open()
      defer { stream.close() }
      var data = Data()
      var buffer = [UInt8](repeating: 0, count: 4096)
      while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 {
        data.append(buffer, count: count)
      }
      number = Self.lock.withLock {
        Self.bodies.append(String(decoding: data, as: UTF8.self))
        return Self.bodies.count
      }
    }
    guard let url = request.url,
      let response = HTTPURLResponse(
        url: url, statusCode: isUpload ? 200 : 404, httpVersion: nil, headerFields: nil)
    else { return }
    let body = isUpload ? #"{"id":"saved-\#(number)","status":"processing","discarded":false}"# : #"{"detail":"no"}"#
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: Data(body.utf8))
    client?.urlProtocolDidFinishLoading(self)
  }
}

/// Words spoken after a login ended by itself belong to the account only when it comes back
/// without anybody else in between. Otherwise they wait for an answer, out of reach.
@MainActor
final class SignedOutRecordingTests: XCTestCase {
  private static let keys: [DefaultsKey] = [
    .authIsSignedIn, .authUserEmail, .signInHistory, .signedOutRecordingNoticeShownAt, .disableSystemAudioCapture,
    .hasCompletedOnboarding,
  ]
  // omi-test-quality: shared-defaults -- integration: sign-in and the recorder read standard defaults
  private let defaults = UserDefaults.standard

  private let fixture = RuntimeOwnerAuthorityTestFixture()
  private var saved: [DefaultsKey: Any] = [:]
  private var phase = AuthSessionPhase.signedOut
  private var hadStartedCapture = false
  private var notices = 0
  private var tries = 0
  private var ownerA = ""
  private var ownerB = ""
  private lazy var state = AppState()
  private lazy var auth = AuthService()

  override func setUp() async throws {
    ownerA = "signed-out-a-\(UUID().uuidString)"
    ownerB = "signed-out-b-\(UUID().uuidString)"
    for key in Self.keys {
      saved[key] = defaults.object(forKey: key)
      defaults.removeObject(forKey: key)
    }
    phase = AuthState.shared.sessionPhase
    // The app has recorded before: only its first start waits for the meeting check.
    hadStartedCapture = CaptureLaunchContext.hasStartedCapture
    CaptureLaunchContext.hasStartedCapture = true
    SignedOutRecordingNotice.shared = SignedOutRecordingNotice(
      deliver: { [unowned self] shown in
        notices += 1
        shown()
      }, withdraw: {})
    UploadLog.reset()
    setenv("OMI_PYTHON_API_URL", "https://signed-out.test/", 1)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [UploadLog.self]
    let client = APIClient(session: URLSession(configuration: config))
    await client.setTestAuthHeader("Bearer test-token")
    await ConversationFinalizationService.shared.setAPIClientForTesting(client)
    await ConversationFinalizationService.shared.setLocalProjectionHooksForTesting(
      LocalProjectionTestHooks(flagEnabled: false, entitlement: .planGated, thermalState: .nominal, summarizer: nil))
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.hasCompletedOnboarding = true  // The notice is only for an app that is set up.
    state.localRotationRearmOverrideForTesting = {}
    auth.tokenStorageHooks = AuthService.TokenStorageHooks(
      usesKeychainTokenStorage: { false }, allowsUserDefaultsFallback: { true },
      readKeychainString: { _, _ in nil }, writeKeychainString: { _, _, _ in true },
      deleteKeychainString: { _, _ in }, recordsFallbackTelemetry: false)
    try await signIn(ownerA)
  }

  override func tearDown() async throws {
    await state.quiesceCaptureForOwnerTransition()
    _ = try await auth.commitSignedOutSession(attempt: auth.beginSessionAttempt(), phase: .signedOut)
    await ConversationFinalizationService.shared.setLocalProjectionHooksForTesting(nil)
    await ConversationFinalizationService.shared.setMeetingContextSyncForTesting(nil)
    await ConversationFinalizationService.shared.setAPIClientForTesting(nil)
    unsetenv("OMI_PYTHON_API_URL")
    await RewindDatabase.shared.close()
    await fixture.restore()
    RewindDatabase.currentUserId = nil
    AuthState.shared.transition(to: phase)
    CaptureLaunchContext.hasStartedCapture = hadStartedCapture
    SignedOutRecordingNotice.shared = SignedOutRecordingNotice()
    for key in Self.keys { defaults.set(saved[key], forKey: key) }
    for owner in [ownerA, ownerB] { try? FileManager.default.removeItem(at: folder(of: owner)) }
  }

  // MARK: - The account comes back

  func testSameAccountBackSavesEverything() async throws {
    try await recordAcrossLoginEnd()
    XCTAssertTrue(state.isTranscribing, "an ended login does not stop what this Mac can transcribe itself")
    let rows = try await sessions()
    XCTAssertEqual(rows.count, 2)
    XCTAssertNil(rows.first?.signedOutStretch)
    XCTAssertNotNil(rows.last?.signedOutStretch)
    XCTAssertEqual(rows.first?.finalizationReason, .sessionEnded)

    try await signIn(ownerA)
    XCTAssertTrue(state.isTranscribing)
    await stop()
    await ConversationFinalizationService.shared.recoverPendingFinalizations()

    XCTAssertEqual(uploaded(["before", "after"]), [["before"], ["after"]])
    let items = try await waiting()
    XCTAssertTrue(items.isEmpty)
    XCTAssertFalse(SignInHistory().recordedBeforeSignIn(of: ownerA))
  }

  func testRestartWhileSignedOutKeepsTheMark() async throws {
    try await recordAcrossLoginEnd()
    await stop()
    try await relaunch()
    let marks = try await sessions().map { $0.signedOutStretch != nil }
    XCTAssertEqual(marks, [false, true])

    try await signIn(ownerA)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["before", "after"]), [["before"], ["after"]])
  }

  // MARK: - Somebody else signs in

  func testAnotherAccountGetsNothingButTheLine() async throws {
    try await recordAcrossLoginEnd()
    try await signIn(ownerB)

    XCTAssertFalse(state.isTranscribing)
    let rows = try await sessions()
    XCTAssertTrue(rows.isEmpty)
    let items = try await waiting()
    XCTAssertTrue(items.isEmpty)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["before", "after"]), [["before"]], "saved for A before B came")

    XCTAssertTrue(SignInHistory().recordedBeforeSignIn(of: ownerB))
    XCTAssertFalse(SignInHistory().recordedBeforeSignIn(of: ownerA))
    SignInHistory().dismissRecordedBeforeSignIn(of: ownerA)
    XCTAssertTrue(SignInHistory().recordedBeforeSignIn(of: ownerB), "it is not A's to dismiss")
    SignInHistory().dismissRecordedBeforeSignIn(of: ownerB)
    XCTAssertFalse(SignInHistory().recordedBeforeSignIn(of: ownerB))
  }

  func testOnlyAMicrophoneThatIsOnCountsAsRecording() async throws {
    let first = try await beginRecording()
    state.isAwaitingMeeting = true
    try await endLogin()
    try await waitUntil { state.currentSessionId != nil && state.currentSessionId != first }
    try await signIn(ownerB)
    XCTAssertFalse(SignInHistory().recordedBeforeSignIn(of: ownerB), "it only waited for a meeting")

    let mode = AssistantSettings.shared.audioRecordingMode
    AssistantSettings.shared.audioRecordingMode = .always
    defaults.set(true, forKey: .disableSystemAudioCapture)
    defer {
      AssistantSettings.shared.audioRecordingMode = mode
      state.meetingDetector?.stop()
      state.meetingDetector = nil
    }
    try await endLogin()
    _ = try await beginRecording()
    XCTAssertFalse(SignInHistory().recordedBeforeSignIn(of: ownerA))
    await state.reconcileCapture()
    try await signIn(ownerA)
    XCTAssertTrue(SignInHistory().recordedBeforeSignIn(of: ownerA), "the microphone was turned on")
  }

  func testAfterAnotherAccountThePartWaitsForAnAnswer() async throws {
    try await recordThenVisitB()

    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before"], "chat and search read this database")
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["before", "after"]), [["before"]])

    // No answer: it is still there, still out of reach, on every later start.
    let first = try await waiting()
    XCTAssertEqual(first.count, 1)
    try await relaunch()
    try await signIn(ownerB)
    try await signIn(ownerA)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    let later = try await waiting()
    XCTAssertEqual(later, first)
    XCTAssertEqual(UploadLog.uploads.count, 1)
    let wordsLater = try await wordsInDatabase()
    XCTAssertEqual(wordsLater, ["before"])
  }

  func testKeepBringsThePartBack() async throws {
    try await recordThenVisitB()
    let item = try await onlyItem()
    XCTAssertEqual(item.duration, 60, accuracy: 2)

    let row = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
    await ConversationFinalizationService.shared.finalizeSession(id: row, reason: .retry)

    XCTAssertEqual(uploaded(["before", "after"]), [["before"], ["after"]])
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.backendSynced, true)
    XCTAssertEqual(files(of: ownerA), [])
    let items = try await waiting()
    XCTAssertTrue(items.isEmpty)
  }

  func testDeleteRemovesThePart() async throws {
    try await recordThenVisitB()
    let item = try await onlyItem()
    try await TranscriptionStorage.shared.deleteSignedOutRecording(item.id)

    XCTAssertEqual(files(of: ownerA), [])
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["before", "after"]), [["before"]])
  }

  func testDeletingTheAccountRemovesThePart() async throws {
    try await recordThenVisitB()
    XCTAssertEqual(files(of: ownerA).count, 1)
    try await RewindDatabase.shared.applyAcceptedAccountDeletionLocalDataPolicy(
      ownerID: ownerA, accepted: true,
      profileRoot: folder(of: ownerA).deletingLastPathComponent()
        .deletingLastPathComponent(), includeLegacyStorage: false)
    XCTAssertFalse(FileManager.default.fileExists(atPath: folder(of: ownerA).path))
  }

  func testALoginThatEndedBeforeTheUpdateIsStillTheAccountsOwn() async throws {
    // The version before kept no history. It left the account in the defaults.
    defaults.removeObject(forKey: .signInHistory)
    defaults.set(false, forKey: .authIsSignedIn)
    _ = try await beginRecording()
    try await say("after")
    try await signIn(ownerA)
    XCTAssertTrue(state.isTranscribing)
    try await say("later")
    await stop()

    let items = try await waiting()
    XCTAssertTrue(items.isEmpty)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["after", "later"]), [["after", "later"]])
  }

  func testARunningRecordingKeepsItsRowWhenTheHistoryIsLost() async throws {
    try await recordAcrossLoginEnd()
    defaults.set(Data("unreadable".utf8), forKey: .signInHistory)
    try await signIn(ownerA)
    try await relaunch()
    try await say("later")
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before", "after", "later"])

    await stop()
    let item = try await onlyItem()
    _ = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
    let kept = try await wordsInDatabase()
    XCTAssertEqual(kept, ["before", "after", "later"])
  }

  func testALaterPassTakesOutWhatIsStillInTheOpenDatabase() async throws {
    // Somebody else was signed in last, and the account in the database did not change.
    SignInHistory().noteSignedIn(ownerB)
    defaults.set(false, forKey: .authIsSignedIn)
    _ = try await beginRecording()
    try await say("after")
    await stop()
    try await signIn(ownerA)
    AccountCutoverControlManager.shared.resetForTesting()
    AccountCutoverControlManager.shared.apply(.legacyDefault)
    defer { AccountCutoverControlManager.shared.resetForTesting() }
    await TranscriptionRetryService.shared.processRetryQueue()

    XCTAssertEqual(files(of: ownerA).count, 1)
    let words = try await wordsInDatabase()
    XCTAssertTrue(words.isEmpty)
    XCTAssertTrue(UploadLog.uploads.isEmpty)
  }

  func testTheQuestionsOfAnAccountGoWithIt() async throws {
    try await recordThenVisitB()
    let store = SignedOutRecordingStore()
    await store.load()
    XCTAssertEqual(store.items.count, 1)

    try await signIn(ownerB)
    XCTAssertTrue(store.items.isEmpty, "before the store has loaded again")
    await store.load()
    XCTAssertTrue(store.items.isEmpty)
    try await signIn(ownerA)
    await store.load()
    XCTAssertEqual(store.items.count, 1)
  }

  func testWhatWasSettledStaysTheAccountsOwn() async throws {
    // A comes back, and only then somebody else signs in.
    try await recordAcrossLoginEnd()
    try await signIn(ownerA)
    try await say("later")
    try await signIn(ownerB)
    XCTAssertFalse(SignInHistory().recordedBeforeSignIn(of: ownerB), "A was signed in until B came")
    try await signIn(ownerA)

    let items = try await waiting()
    XCTAssertTrue(items.isEmpty)
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before", "after", "later"])
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["before", "after", "later"]), [["before"], ["after", "later"]])
  }

  func testAPartThatCannotBeMovedIsNeverUploaded() async throws {
    try await recordAcrossLoginEnd()
    await stop()
    let last = try await sessions().last?.id
    let row = try XCTUnwrap(last)
    // A file where the folder belongs, and an answer nobody can read.
    let blocked = folder(of: ownerA).appendingPathComponent("signed-out-recordings")
    try Data().write(to: blocked)
    try await signIn(ownerB)
    try await signIn(ownerA)

    let due = try await TranscriptionStorage.shared.getSessionsNeedingFinalization().map(\.id)
    XCTAssertFalse(due.contains(row), "it must not use up the uploads of an hour")
    let fields = "UPDATE transcription_sessions SET status = ?, retryCount = ?, finalizationStrategy = ? WHERE id = ?"
    try await edit(
      fields,
      [TranscriptionSessionStatus.failed.rawValue, 5, TranscriptionFinalizationStrategy.cloudReconcile.rawValue, row])
    let givenUp = try await TranscriptionStorage.shared.getExhaustedCloudSessionsWithLocalSegments().map(\.id)
    XCTAssertFalse(givenUp.contains(row))
    try await edit(
      fields,
      [
        TranscriptionSessionStatus.pendingUpload.rawValue, 0, TranscriptionFinalizationStrategy.localSegments.rawValue,
        row,
      ])
    try await edit(
      "UPDATE transcription_sessions SET conversationRole = ? WHERE id = ?",
      [TranscriptionConversationRole.meeting.rawValue, row])
    await ConversationFinalizationService.shared.setMeetingContextSyncForTesting { _ in
      XCTFail("its meeting must not be looked up")
    }
    await ConversationFinalizationService.shared.finalizeSession(id: row, reason: .retry)
    let claimed = try await TranscriptionStorage.shared.markSessionUploading(id: row)
    XCTAssertFalse(claimed)
    XCTAssertEqual(uploaded(["before", "after"]), [["before"]])
    let refused = await query("SELECT text FROM transcription_segments")
    XCTAssertTrue(refused.hasPrefix("Error: recordings can't be read right now."), refused)
    let copied = await query("INSERT INTO memories (content) SELECT text FROM transcription_segments")
    XCTAssertTrue(copied.hasPrefix("Error: recordings can't be read right now."), copied)
    let other = await query("SELECT COUNT(*) AS memories FROM memories")
    XCTAssertFalse(other.hasPrefix("Error"), other)
    let conversations = try await recapConversations()
    XCTAssertEqual(conversations, 1)

    try FileManager.default.removeItem(at: blocked)
    try FileManager.default.createDirectory(at: blocked, withIntermediateDirectories: true)
    let unreadable = blocked.appendingPathComponent("9-9-9.keep.json")
    try Data("{".utf8).write(to: unreadable)
    try await TranscriptionStorage.shared.setAsideSignedOutRecordings()
    try FileManager.default.removeItem(at: unreadable)
    _ = try await onlyItem()
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before"])
    let answer = await query("SELECT text FROM transcription_segments")
    XCTAssertTrue(answer.contains("before"), answer)
  }

  func testNothingOfAnOpenStretchCanBeUploaded() async throws {
    try await recordAcrossLoginEnd()
    await stop()
    let last = try await sessions().last?.id
    let row = try XCTUnwrap(last)
    let early = try await TranscriptionStorage.shared.markSessionUploading(id: row)
    XCTAssertFalse(early, "nobody knows yet who signs in")
    let due = try await TranscriptionStorage.shared.getSessionsNeedingFinalization().map(\.id)
    XCTAssertFalse(due.contains(row))
    let items = try await waiting()
    XCTAssertTrue(items.isEmpty, "there is nothing to ask yet")
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before", "after"])

    try await signIn(ownerA)
    let claimed = try await TranscriptionStorage.shared.markSessionUploading(id: row)
    XCTAssertTrue(claimed)
  }

  func testWhenTheHistoryCannotBeReadARecordingWithoutAMarkWaitsToo() async throws {
    _ = try await recordWithoutTheCut()
    await stop()
    let mark = try await sessions().last?.signedOutStretch
    XCTAssertNil(mark)
    defaults.set("not even data", forKey: .signInHistory)
    try await signIn(ownerA)
    try await relaunch()
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(UploadLog.uploads.count, 0)
    _ = try await onlyItem()

    // What begins after that is like any other recording.
    state.conversationRotationInFlight = false
    _ = try await beginRecording()
    try await say("later")
    await stop()
    try await relaunch()
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["before", "after", "later"]), [["later"]])
    _ = try await onlyItem()
  }

  func testAfterAChosenSignOutTheSameAccountIsAsked() async throws {
    try await recordAcrossLoginEnd()
    await stop()
    let signedOut = try await auth.commitSignedOutSession(attempt: auth.beginSessionAttempt(), phase: .signedOut)
    XCTAssertTrue(signedOut)
    try await signIn(ownerA)

    _ = try await onlyItem()
    XCTAssertFalse(SignInHistory().recordedBeforeSignIn(of: ownerA), "the question already says it")
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["before", "after"]), [["before"]])
  }

  // MARK: - A cut that comes late or not at all

  func testTheCutWaitsForARotationThatIsRunning() async throws {
    let row = try await beginRecording()
    try await say("before")
    state.conversationRotationInFlight = true
    state.waitBeforeNextCut = { [unowned self] in
      tries += 1
      if tries == 2 { state.conversationRotationInFlight = false }
    }
    try await endLogin()
    try await waitUntil { state.currentSessionId != nil && state.currentSessionId != row }

    XCTAssertEqual(tries, 2)
    let marks = try await sessions().map { $0.signedOutStretch != nil }
    XCTAssertEqual(marks, [false, true])
  }

  func testARecordingStoppedBeforeTheCutWaitsAsAWhole() async throws {
    let row = try await recordWithoutTheCut()
    await stop()
    try await edit(
      "UPDATE transcription_sessions SET finishedAt = ? WHERE id = ?", [Date().addingTimeInterval(6), row])
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertNil(stored?.signedOutStretch)
    SignInHistory().noteSignedIn(ownerB, at: Date().addingTimeInterval(7))
    try await signIn(ownerA)

    let item = try await onlyItem()
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertTrue(UploadLog.uploads.isEmpty)

    let kept = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
    try await relaunch()
    await ConversationFinalizationService.shared.finalizeSession(id: kept, reason: .retry)
    XCTAssertEqual(uploaded(["before", "after"]), [["before", "after"]], "asked once")
  }

  func testLastWordsThatArriveAfterTheCutWereSaidBefore() async throws {
    try await recordAcrossLoginEnd()
    await stop()
    // The model needs a moment for the last words. This row was closed in time.
    try await edit(
      "UPDATE transcription_segments SET createdAt = ? WHERE text = 'before'", [Date().addingTimeInterval(1)])
    try await edit("UPDATE transcription_sessions SET backendSynced = 0 WHERE signedOutStretch IS NULL", [])
    try await signIn(ownerB)
    try await signIn(ownerA)

    _ = try await onlyItem()
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before"])
  }

  // MARK: - Crashes

  func testCrashWhileSignedOutWaitsAndCanBeKept() async throws {
    try await recordAcrossLoginEnd()
    try await crash()
    try await signIn(ownerB)
    try await signIn(ownerA)

    let item = try await onlyItem()
    let row = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
    let stored = try await TranscriptionStorage.shared.getSession(id: row)
    XCTAssertEqual(stored?.status, .pendingUpload, "a recording that was still running is finished first")
    await ConversationFinalizationService.shared.finalizeSession(id: row, reason: .retry)
    XCTAssertEqual(uploaded(["before", "after"]), [["before"], ["after"]])
  }

  func testCrashBeforeTheSplitCountsAsSignedOut() async throws {
    let row = try await recordWithoutTheCut()
    let mark = try await TranscriptionStorage.shared.getSession(id: row)?.signedOutStretch
    XCTAssertNil(mark)
    try await crash()
    try await signIn(ownerB)
    try await signIn(ownerA)

    _ = try await onlyItem()
    let words = try await wordsInDatabase()
    XCTAssertTrue(words.isEmpty)
  }

  func testCrashWhileSettingAsideLeavesOneCopy() async throws {
    let (item, _) = try await setAsideButLeaveTheRow()
    try await relaunch()

    let again = try await onlyItem()
    XCTAssertEqual(again, item)
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before"])
  }

  func testKeepCoversARowThatIsStillThere() async throws {
    let (item, row) = try await setAsideButLeaveTheRow()
    let kept = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
    XCTAssertEqual(kept, row)
    let items = try await waiting()
    XCTAssertTrue(items.isEmpty, "asked once")
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before", "after"])
  }

  func testDeleteCoversARowThatIsStillThere() async throws {
    let (item, _) = try await setAsideButLeaveTheRow()
    try await TranscriptionStorage.shared.deleteSignedOutRecording(item.id)
    let items = try await waiting()
    XCTAssertTrue(items.isEmpty, "asked once")
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before"])
  }

  func testKeepWorksWhenAPassTookTheFileFirst() async throws {
    try await recordThenVisitB()
    let item = try await onlyItem()
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    let started = expectation(description: "the database is busy")
    let busy = DispatchSemaphore(value: 0)
    let writing = Task {
      try await pool.write { _ in
        started.fulfill()
        busy.wait()
      }
    }
    await fulfillment(of: [started], timeout: 10)
    let keeping = Task { try await TranscriptionStorage.shared.keepSignedOutRecording(item.id) }
    let name = "\(item.id).keep.json"
    do {
      try await waitUntil { files(of: ownerA) == [name] }
      try FileManager.default.removeItem(
        at: folder(of: ownerA).appendingPathComponent("signed-out-recordings/\(name)"))
    } catch {
      busy.signal()
      throw error
    }
    busy.signal()
    try await writing.value
    _ = try await keeping.value

    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before", "after"])
  }

  func testAKeepThatCannotBeStoredAsksAgain() async throws {
    try await recordThenVisitB()
    let item = try await onlyItem()
    try await edit(
      """
      CREATE TRIGGER full BEFORE INSERT ON transcription_sessions BEGIN SELECT RAISE(ABORT, 'full'); END
      """, [])
    do {
      _ = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
      XCTFail("nothing was stored")
    } catch {}
    XCTAssertEqual(files(of: ownerA), ["\(item.id).json"])

    try await edit("DROP TRIGGER full", [])
    let again = try await onlyItem()
    XCTAssertEqual(again, item)
    _ = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before", "after"])
  }

  func testAKeepThatFailsAfterAPassBroughtThePartBackIsAKeep() async throws {
    try await recordThenVisitB()
    let item = try await onlyItem()
    let file = folder(of: ownerA).appendingPathComponent("signed-out-recordings/\(item.id).json")
    let copy = try Data(contentsOf: file)
    let row = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
    // The file is there again, and its row can't be written.
    try copy.write(to: file)
    try await edit(
      """
      CREATE TRIGGER full BEFORE UPDATE ON transcription_sessions BEGIN SELECT RAISE(ABORT, 'full'); END
      """, [])
    let again = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id)
    XCTAssertEqual(again, row)
    XCTAssertEqual(files(of: ownerA), [])
    try await edit("DROP TRIGGER full", [])
  }

  func testAKeptFileStaysUntilItsRowIsSafe() async throws {
    try await recordThenVisitB()
    let item = try await onlyItem()
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    let started = expectation(description: "somebody reads the state before")
    let reading = DispatchSemaphore(value: 0)
    let reader = Task {
      try await pool.read { db in
        _ = try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM transcription_sessions")
        started.fulfill()
        reading.wait()
      }
    }
    await fulfillment(of: [started], timeout: 10)
    let kept = await Task { try await TranscriptionStorage.shared.keepSignedOutRecording(item.id) }.result
    let left = files(of: ownerA)
    reading.signal()
    try await reader.value
    _ = try kept.get()
    XCTAssertEqual(left, ["\(item.id).keep.json"])

    let items = try await waiting()
    XCTAssertTrue(items.isEmpty)
    XCTAssertEqual(files(of: ownerA), [])
    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before", "after"])
  }

  func testCrashWhileKeepingBringsBackOneCopy() async throws {
    try await recordThenVisitB()
    let item = try await onlyItem()
    let file = folder(of: ownerA).appendingPathComponent("signed-out-recordings/\(item.id)")
    try FileManager.default.moveItem(
      at: file.appendingPathExtension("json"), to: file.appendingPathExtension("keep.json"))
    let copy = try Data(contentsOf: file.appendingPathExtension("keep.json"))
    try await relaunch()
    // And once more with the row already back.
    try copy.write(to: file.appendingPathExtension("keep.json"))
    try await relaunch()

    let words = try await wordsInDatabase()
    XCTAssertEqual(words, ["before", "after"])
    XCTAssertEqual(files(of: ownerA), [])
    try await signIn(ownerA)
    await ConversationFinalizationService.shared.recoverPendingFinalizations()
    XCTAssertEqual(uploaded(["before", "after"]), [["before"], ["after"]])
  }

  func testAnAnswerCountsOnlyForTheAccountThatWasAsked() async throws {
    try await recordThenVisitB()
    let store = SignedOutRecordingStore()
    await store.load()
    let item = try XCTUnwrap(store.items.first)
    XCTAssertEqual(item.owner, ownerA)
    let name = ["\(item.id).json"]

    // B is signed in, and recording, by the time the taps on A's screen arrive.
    try await signIn(ownerB)
    let row = try await beginRecording()
    try await say("B's words")
    await store.keep(item) { XCTFail("nothing was saved") }
    await store.delete(item)
    XCTAssertEqual(files(of: ownerA), name)
    XCTAssertEqual(files(of: ownerB), [])

    // The account changes after the answer was taken.
    let late = await RecordingOwnerScope.task(for: ownerA) { () -> [Bool] in
      await ConversationFinalizationService.shared.finalizeSession(id: row, reason: .retry)
      var refused: [Bool] = []
      do { try await TranscriptionStorage.shared.deleteSignedOutRecording(item.id) } catch {
        refused.append(error is CancellationError)
      }
      do { _ = try await TranscriptionStorage.shared.keepSignedOutRecording(item.id) } catch {
        refused.append(error is CancellationError)
      }
      return refused
    }.value
    XCTAssertEqual(late, [true, true])
    XCTAssertEqual(files(of: ownerA), name)
    let running = try await sessions().first
    XCTAssertEqual(running?.status, .recording, "B's own row is left alone")
    XCTAssertEqual(uploaded(["after", "B's words"]).flatMap { $0 }, [])

    try await signIn(ownerA)
    await store.load()
    var saved = 0
    await store.keep(try XCTUnwrap(store.items.first)) { saved += 1 }
    XCTAssertEqual(saved, 1)
    XCTAssertEqual(uploaded(["before", "after"]).last, ["after"])
    XCTAssertEqual(files(of: ownerA), [])
  }

  func testAPartOnDiskIsForThisMacUserOnly() async throws {
    let directory = folder(of: ownerA).appendingPathComponent("signed-out-recordings", isDirectory: true)
    try FileManager.default.createDirectory(
      at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o755])
    let (item, _) = try await setAsideButLeaveTheRow()
    let file = directory.appendingPathComponent("\(item.id).json")
    func permissions(_ url: URL) throws -> Int? {
      try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
    }
    XCTAssertEqual(try permissions(directory), 0o700)
    XCTAssertEqual(try permissions(file), 0o600)

    // A draft from a crash, or a link somebody put in its place, is never written through.
    let elsewhere = folder(of: ownerA).appendingPathComponent("elsewhere")
    try Data("mine".utf8).write(to: elsewhere)
    try FileManager.default.removeItem(at: file)
    try FileManager.default.createSymbolicLink(
      at: file.appendingPathExtension("draft"), withDestinationURL: elsewhere)
    let again = try await onlyItem()
    XCTAssertEqual(again, item)
    XCTAssertEqual(files(of: ownerA), ["\(item.id).json"])
    XCTAssertEqual(try permissions(file), 0o600)
    XCTAssertEqual(try Data(contentsOf: elsewhere), Data("mine".utf8))

    let outside = directory.deletingLastPathComponent().appendingPathComponent("outside.json")
    try Data("mine".utf8).write(to: outside)
    for name in ["../outside", "", ".", "a/b", "a\0b"] {
      do {
        try await TranscriptionStorage.shared.deleteSignedOutRecording(name)
        XCTFail("\(name) is no recording")
      } catch {}
    }
    XCTAssertTrue(FileManager.default.fileExists(atPath: outside.path))
  }

  // MARK: - Whose a stretch is

  func testEveryChangeOfTheStoredAccountIsNoted() async throws {
    let changes: [(name: String, asks: Bool, change: () async throws -> Void)] = [
      ("the same account", false, {}),
      (
        "another account is restored", true,
        { [self] in
          let done = await auth.saveAuthState(
            isSignedIn: true, email: nil, userId: ownerB, attempt: auth.beginSessionAttempt())
          XCTAssertTrue(done)
        }
      ),
      (
        "another account is filled in", true,
        { [self] in
          let done = await auth.persistAuthenticatedOwner(ownerB, attempt: auth.beginSessionAttempt())
          XCTAssertTrue(done)
        }
      ),
      (
        "no account is found", true,
        { [self] in
          let done = await auth.saveAuthState(
            isSignedIn: false, email: nil, userId: nil, attempt: auth.beginSessionAttempt())
          XCTAssertTrue(done)
        }
      ),
      (
        "the stored session is cleared", true,
        { [self] in
          let done = await auth.clearPersistedAuthState(attempt: auth.beginSessionAttempt())
          XCTAssertTrue(done)
        }
      ),
      (
        "a chosen sign-out", true,
        { [self] in
          let done = try await auth.commitSignedOutSession(attempt: auth.beginSessionAttempt(), phase: .signedOut)
          XCTAssertTrue(done)
        }
      ),
    ]
    for (name, asks, change) in changes {
      try await signIn(ownerA)
      defaults.removeObject(forKey: .signInHistory)
      let ended = try await auth.commitLightInvalidatedSession(attempt: auth.beginSessionAttempt())
      XCTAssertTrue(ended)
      let mark = try XCTUnwrap(SignInHistory().markForRecording(), name)
      try await change()
      try await signIn(ownerA)
      let state = SignInHistory().state
      XCTAssertEqual(state.settled.contains(mark), !asks, name)
      XCTAssertEqual(state.foreign.map(\.id).contains(mark), asks, name)
      XCTAssertNil(state.open, name)
    }
  }

  func testAStretchBelongsToTheAccountOnBothSidesOfIt() throws {
    let defaults = try makeIsolatedDefaults()
    let history = SignInHistory(defaults: defaults)
    func signIn(_ owner: String) {
      history.noteSignedIn(owner)
      defaults.set(true, forKey: .authIsSignedIn)
    }
    func recordAfterTheLoginEnds(_ owner: String) throws -> String {
      history.noteLoginEnded(ownerID: owner)
      defaults.set(false, forKey: .authIsSignedIn)
      return try XCTUnwrap(history.markForRecording(listening: true))
    }

    let unknown = try XCTUnwrap(history.markForRecording(listening: true))
    history.noteSignedIn("a")
    XCTAssertEqual(history.state.foreign.map(\.id), [unknown])
    XCTAssertFalse(history.recordedBeforeSignIn(of: "a"), "the question already says it")
    for (next, settled) in [("a", true), ("b", false)] {
      defaults.removeObject(forKey: .signInHistory)
      defaults.set("a", forKey: .authUserId)
      let mark = try XCTUnwrap(history.markForRecording(), "the login ended in a version without a history")
      defaults.set(next, forKey: .authUserId)
      history.noteSignedIn(next)
      XCTAssertEqual(history.state.settled, settled ? [mark] : [])
      XCTAssertEqual(history.state.foreign.map(\.id), settled ? [] : [mark])
    }
    defaults.removeObject(forKey: .authUserId)
    defaults.removeObject(forKey: .signInHistory)

    history.noteSignedIn("a")
    let between = try XCTUnwrap(history.markForRecording(), "the new session is not stored yet")
    signIn("a")
    XCTAssertEqual(history.state.settled, [between])
    defaults.removeObject(forKey: .signInHistory)
    signIn("a")
    XCTAssertNil(history.markForRecording(), "somebody is signed in")
    let first = try recordAfterTheLoginEnds("a")
    XCTAssertEqual(history.markForRecording(), first, "one mark for the whole time")
    XCTAssertEqual(history.state.settled, [], "nobody has ended it yet")
    XCTAssertEqual(history.state.open?.id, first)
    signIn("a")
    XCTAssertEqual(history.state.settled, [first])
    let second = try recordAfterTheLoginEnds("a")
    signIn("b")
    XCTAssertEqual(history.state.settled, [first])
    XCTAssertEqual(history.state.foreign.map(\.id), [second])
    XCTAssertTrue(history.recordedBeforeSignIn(of: "b"))
    history.dismissRecordedBeforeSignIn(of: "b")
    signIn("a")
    XCTAssertEqual(history.state.settled, [first], "A comes after B, not after itself")

    // The defaults still name A, but whether B was here can't be told any more.
    defaults.set("a", forKey: .authUserId)
    defaults.set(false, forKey: .authIsSignedIn)
    for unreadable in [Data("unreadable".utf8), "text"] as [Any] {
      defaults.set(unreadable, forKey: .signInHistory)
      let lost = history.state
      XCTAssertNil(lost.owner)
      XCTAssertEqual(lost.settled, [], "then every marked recording waits")
      XCTAssertEqual(lost.foreign.count, 1, "and what began before that")
      XCTAssertEqual(history.state, lost, "once, not again on every look")
      let mark = try XCTUnwrap(history.markForRecording())
      history.noteSignedIn("a")
      XCTAssertEqual(history.state.settled, [])
      XCTAssertEqual(history.state.foreign.last?.id, mark)
    }
  }

  // MARK: - Recordings that need the server

  #if DEBUG
    func testServerRecordingStopsWhenThisMacCannotTranscribeIt() async throws {
      let row = try await beginRecording(mode: .cloud, language: Self.serverOnly)
      let service = try connect()
      try await endLogin()
      try await waitUntil { !state.isTranscribing }
      await state.waitForStopWrites()

      XCTAssertFalse(state.isTranscribing)
      XCTAssertNil(state.transcriptionService)
      service.cleanupAndReconnect()
      XCTAssertNil(service.reconnectTaskForTesting, "a stopped connection never comes back")
      XCTAssertEqual(notices, 1, "the person is told at once")
      let stored = try await TranscriptionStorage.shared.getSession(id: row)
      XCTAssertEqual(stored?.finalizationReason, .sessionEnded)
      XCTAssertNil(stored?.signedOutStretch, "everything in it was said while signed in")
    }

    func testServerRecordingGoesOnOnThisMacWhereItCan() async throws {
      try XCTSkipUnless(AppState.isAppleSilicon, "an Intel Mac has no model to move to")
      state.microphoneAuthorizationForTesting = .denied
      _ = try await beginRecording(mode: .cloud)
      _ = try connect()
      try await endLogin()
      try await waitUntil { state.transcriptionService == nil }

      XCTAssertTrue(state.sttSession.sessionForceLocal, "the next start uses the model on this Mac")
      XCTAssertEqual(notices, 0)
    }

    func testARecordingThatNeedsTheServerDoesNotStartSignedOut() async throws {
      state.microphoneAuthorizationForTesting = .authorized
      state.sttSession.beginLocalToCloudFallback()
      try await endLogin()
      state.startTranscription(source: .microphone, userInitiated: false)

      XCTAssertFalse(state.isTranscribing)
      XCTAssertNil(state.transcriptionService)
      XCTAssertEqual(notices, 1, "the person is told at once")
      let rows = try await sessions()
      XCTAssertTrue(rows.isEmpty)
    }

    /// The app was opened again after the login had ended.
    func testTheFirstStartAfterALaunchTellsThePersonToo() async throws {
      CaptureLaunchContext.hasStartedCapture = false
      state.microphoneAuthorizationForTesting = .authorized
      state.sttSession.beginLocalToCloudFallback()
      try await endLogin()
      state.startTranscription(source: .microphone, userInitiated: false)

      try await waitUntil { self.notices == 1 }
      XCTAssertFalse(state.isTranscribing)
      let rows = try await sessions()
      XCTAssertTrue(rows.isEmpty)
    }

    /// Losing the network or a refresh that will be tried again is not the end of a login.
    func testATroubledConnectionDoesNotEndTheLogin() async throws {
      setenv("FIREBASE_API_KEY", "test-firebase-api-key", 1)
      defer { unsetenv("FIREBASE_API_KEY") }
      let row = try await beginRecording(mode: .cloud, language: Self.serverOnly)
      _ = try connect()
      var ended = 0
      let observer = NotificationCenter.default.addObserver(forName: .sessionDidInvalidate, object: nil, queue: nil) {
        _ in MainActor.assumeIsolated { ended += 1 }
      }
      defer { NotificationCenter.default.removeObserver(observer) }

      let answers: [@Sendable () throws -> Int] = [
        { throw URLError(.notConnectedToInternet) }, { throw URLError(.timedOut) }, { 500 }, { 503 },
      ]
      for answer in answers {
        auth.tokenRefreshHooks = AuthService.TokenRefreshHooks(dataForRequest: { request in
          let status = try answer()
          let url = try XCTUnwrap(request.url)
          return (
            Data(#"{"error":"later"}"#.utf8),
            try XCTUnwrap(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
          )
        })
        _ = try? await auth.getIdToken(forceRefresh: true)
      }

      XCTAssertEqual(ended, 0)
      XCTAssertFalse(AppState.loginHasEnded)
      XCTAssertTrue(state.isTranscribing)
      XCTAssertNotNil(state.transcriptionService)
      XCTAssertEqual(state.currentSessionId, row)
    }
  #endif

  func testAfterAnEndedLoginOnlyThisMacTranscribes() {
    var session = STTSessionState()
    func mode(ended: Bool, _ language: STTLanguageCapability.Selection = .english) -> STTSessionState.ResolvedMode {
      session.resolveMode(
        audioSource: .microphone, isAppleSilicon: true, debugForceCloud: false, wakeWordNeedsRecognizableName: true,
        loginHasEnded: ended, language: language)
    }
    XCTAssertEqual(mode(ended: false), .cloud)
    XCTAssertEqual(mode(ended: true), .local)
    XCTAssertEqual(mode(ended: true, Self.serverOnly), .cloud)
    session.beginLocalToCloudFallback()
    XCTAssertEqual(mode(ended: true), .cloud, "the model on this Mac does not load")
  }

  // MARK: - Helpers

  private static let serverOnly = STTLanguageCapability.Selection(effective: "ko", primary: "ko")

  private func folder(of owner: String) -> URL { RewindStorageTestIsolation.userDirectory(for: owner) }

  private func files(of owner: String) -> [String] {
    (try? FileManager.default.contentsOfDirectory(
      atPath: folder(of: owner).appendingPathComponent("signed-out-recordings").path)) ?? []
  }

  private func signIn(_ owner: String) async throws {
    let tokens = AuthService.FirebaseTokenResult(
      idToken: "id", refreshToken: "refresh", expiresIn: 3600, localId: owner)
    let signedIn = try await auth.commitSignedInSession(
      tokens: tokens, email: "person@example.test", attempt: auth.beginSessionAttempt())
    XCTAssertTrue(signedIn)
    AuthState.shared.transition(to: .authenticated)
    try await RewindDatabase.shared.initialize()
  }

  private func endLogin() async throws {
    let ended = try await auth.commitLightInvalidatedSession(attempt: auth.beginSessionAttempt())
    XCTAssertTrue(ended)
    XCTAssertTrue(AppState.loginHasEnded)
    // What `AuthSessionCoordinator.invalidateSession` sends once the session is over.
    NotificationCenter.default.post(name: .sessionDidInvalidate, object: nil)
  }

  /// "before" and "after" stay in one row: the app cannot cut the recording in time.
  private func recordWithoutTheCut() async throws -> Int64 {
    let row = try await beginRecording()
    try await say("before")
    state.conversationRotationInFlight = true
    state.waitBeforeNextCut = {}
    try await endLogin()
    try await say("after", at: Date().addingTimeInterval(1))
    return row
  }

  /// The file was on disk, but the row could not be taken out.
  private func setAsideButLeaveTheRow() async throws -> (item: SignedOutRecordings.Item, row: Int64) {
    try await recordAcrossLoginEnd()
    await stop()
    let marked = try await sessions().last
    let row = try XCTUnwrap(marked)
    let id = try XCTUnwrap(row.id)
    try await signIn(ownerB)
    try await signIn(ownerA)
    let item = try await onlyItem()
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    try await pool.write { db in
      try row.insert(db)
      try TranscriptionSegmentRecord(
        sessionId: id, speaker: 0, text: "after", startTime: 0, endTime: 1, segmentOrder: 0
      ).insert(db)
    }
    return (item, id)
  }

  private func edit(_ sql: String, _ arguments: StatementArguments) async throws {
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    try await pool.write { try $0.execute(sql: sql, arguments: arguments) }
  }

  /// "before" while signed in, "after" once the login has ended by itself.
  private func recordAcrossLoginEnd() async throws {
    _ = try await beginRecording()
    try await say("before")
    let first = state.currentSessionId
    try await endLogin()
    try await waitUntil { state.currentSessionId != nil && state.currentSessionId != first }
    // The first part is saved in the background; an account change in the middle would only delay it.
    try await waitUntil { UploadLog.uploads.count == 1 }
    try await waitUntil { try await self.sessions().first?.backendSynced == true }
    try await say("after")
  }

  private func recordThenVisitB() async throws {
    try await recordAcrossLoginEnd()
    await stop()
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    try await pool.write { db in
      try db.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ? WHERE signedOutStretch IS NOT NULL",
        arguments: [Date().addingTimeInterval(-60)])
    }
    try await signIn(ownerB)
    try await signIn(ownerA)
  }

  private func beginRecording(
    mode: STTSessionState.ResolvedMode = .local, language: STTLanguageCapability.Selection = .english
  ) async throws -> Int64 {
    state.recordingGeneration &+= 1
    state.sttSession.beginRecording(
      audioSource: .microphone, isAppleSilicon: true, debugForceCloud: mode == .cloud, language: language)
    state.isTranscribing = true
    state.recordingStartTime = Date()
    state.speakerSegments = []
    state.captureAttempt = CaptureAttemptOutcomeState(mode: "always", intent: .auto)
    let row = try await TranscriptionStorage.shared.startSession(
      source: "desktop", finalizationStrategy: mode == .cloud ? .cloudReconcile : .localSegments,
      captureAttemptId: state.captureAttempt?.attemptId)
    state.currentSessionId = row
    return row
  }

  #if DEBUG
    private func connect() throws -> TranscriptionService {
      let service = try TranscriptionService(language: "en")
      service.connectHookForTesting = {}
      service.start(onSegments: { _ in }, onEvent: { _ in })
      state.transcriptionService = service
      return service
    }
  #endif

  private func say(_ text: String, at date: Date? = nil) async throws {
    state.handleBackendSegments([
      TranscriptionService.BackendSegment(
        id: text, text: text, speaker: "SPEAKER_00", speaker_id: 0, is_user: true, person_id: nil,
        start: 0, end: 1, translations: nil)
    ])
    await state.flushTranscriptPersistence()
    guard let date else { return }
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    try await pool.write { db in
      try db.execute(
        sql: "UPDATE transcription_segments SET createdAt = ? WHERE text = ?", arguments: [date, text])
    }
  }

  private func stop() async {
    await state.stopCaptureWithoutFinalizing(reason: .userStop)?.value
    await state.waitForStopWrites()
  }

  /// The app ends without finishing the recording that runs.
  private func crash() async throws {
    state.clearTranscriptionState(finalizationReason: .sessionEnded, runFinalizer: false, finishSession: false)
    state.isTranscribing = false
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    try await pool.write { db in
      try db.execute(
        sql: "UPDATE transcription_sessions SET startedAt = ? WHERE status = 'recording'",
        arguments: [Date().addingTimeInterval(-60)])
    }
    try await relaunch()
  }

  private func relaunch() async throws {
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    try await RewindDatabase.shared.initialize()
  }

  private func sessions() async throws -> [TranscriptionSessionRecord] {
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    return try await pool.read { try TranscriptionSessionRecord.order(Column("id")).fetchAll($0) }
  }

  private func wordsInDatabase() async throws -> [String] {
    let pool = try await TranscriptionStorage.shared.ensureInitialized()
    return try await pool.read { try String.fetchAll($0, sql: "SELECT text FROM transcription_segments ORDER BY id") }
  }

  /// What the chat gets for this statement.
  private func query(_ sql: String) async -> String {
    await ChatToolExecutor.execute(
      ToolCall(name: "execute_sql", arguments: ["query": sql], thoughtSignature: nil), expectedOwnerID: ownerA)
  }

  private func recapConversations() async throws -> Int {
    let recap = await ChatToolExecutor.execute(
      ToolCall(name: "get_daily_recap", arguments: ["days_ago": 0], thoughtSignature: nil), expectedOwnerID: ownerA)
    let object = try JSONSerialization.jsonObject(with: Data(recap.utf8)) as? [String: Any]
    let sections = try XCTUnwrap(object?["sections"] as? [[String: Any]], recap)
    let section = try XCTUnwrap(sections.first { $0["name"] as? String == "conversations" })
    return try XCTUnwrap(section["total"] as? Int)
  }

  private func waiting() async throws -> [SignedOutRecordings.Item] {
    try await TranscriptionStorage.shared.signedOutRecordings()
  }

  private func onlyItem() async throws -> SignedOutRecordings.Item {
    let items = try await waiting()
    XCTAssertEqual(items.count, 1)
    return try XCTUnwrap(items.first)
  }

  /// Which of these words each upload carried.
  private func uploaded(_ words: [String]) -> [[String]] {
    UploadLog.uploads.map { body in words.filter { body.contains("\"\($0)\"") } }
  }

  private func waitUntil(_ condition: () async throws -> Bool) async throws {
    for _ in 0..<1000 {
      if try await condition() { return }
      // omi-test-quality: wall-clock-wait -- bounded poll: the next row and its upload are unobserved tasks
      try await Task.sleep(for: .milliseconds(10))
    }
    XCTFail("did not happen")
  }
}
