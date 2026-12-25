import XCTest

@testable import Omi_Computer

/// A continuous recording belongs to the account it began in through every part it is cut into, and
/// a person with one account never notices the cut.
@MainActor
final class RecordingRotationAccountTests: XCTestCase {
  /// The three ways a running cloud recording moves on to its next part.
  private enum Cut: CaseIterable {
    case conversation
    case fourHourLimit
    /// The limit's timer is armed anew, by other code, once a conversation was finished.
    case fourHourLimitAfterAConversation
  }

  private let alice = "rotation-alice-\(UUID().uuidString)"
  private let bob = "rotation-bob-\(UUID().uuidString)"
  private var owners: RuntimeOwnerAuthorityTestFixture?
  private var states: [AppState] = []
  private var previousStorageHooks: AuthService.TokenStorageHooks?
  private var previousRefreshHooks: AuthService.TokenRefreshHooks?
  private var previousFirebaseKey: String?
  private var hadStartedCapture = false
  private var previousRecordingMode = AssistantSettings.AudioRecordingMode.off

  override func setUp() async throws {
    let owners = RuntimeOwnerAuthorityTestFixture()
    self.owners = owners
    await owners.establish(authOwnerID: alice)
    await Self.signIn(alice)
    // Both backends: the made-up token below must never reach a real one.
    setenv("OMI_PYTHON_API_URL", "https://rotation-account.test/", 1)
    setenv("OMI_DESKTOP_API_URL", "https://rotation-account.test/", 1)
    setenv("OMI_FORCE_CLOUD_STT", "1", 1)
    previousFirebaseKey = getenv("FIREBASE_API_KEY").flatMap { String(validatingCString: $0) }
    setenv("FIREBASE_API_KEY", "test-firebase-api-key", 1)
    // Finished parts stay queued: these tests are about the recording, not its upload.
    await ConversationFinalizationService.shared.setNetworkReachabilityForTesting { false }
    hadStartedCapture = CaptureLaunchContext.hasStartedCapture
    CaptureLaunchContext.hasStartedCapture = true
    previousRecordingMode = AssistantSettings.shared.audioRecordingMode
    AssistantSettings.shared.audioRecordingMode = .always
    makeEverySignInSlow()
  }

  override func tearDown() async throws {
    for state in states {
      state.recordingGeneration &+= 1
      state.stopAudioCapture()
    }
    states = []
    CaptureLaunchContext.hasStartedCapture = hadStartedCapture
    AssistantSettings.shared.audioRecordingMode = previousRecordingMode
    AuthService.shared.clearTokens()
    if let previousStorageHooks { AuthService.shared.tokenStorageHooks = previousStorageHooks }
    if let previousRefreshHooks { AuthService.shared.tokenRefreshHooks = previousRefreshHooks }
    await ConversationFinalizationService.shared.setNetworkReachabilityForTesting(nil)
    if let previousFirebaseKey {
      setenv("FIREBASE_API_KEY", previousFirebaseKey, 1)
    } else {
      unsetenv("FIREBASE_API_KEY")
    }
    unsetenv("OMI_FORCE_CLOUD_STT")
    unsetenv("OMI_DESKTOP_API_URL")
    unsetenv("OMI_PYTHON_API_URL")
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    await owners?.restore()
    await RewindDatabase.shared.configure(userId: nil)
    RewindDatabase.currentUserId = nil
    let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
    for owner in [alice, bob] {
      try? FileManager.default.removeItem(at: support.appendingPathComponent("Omi/\(owner)"))
    }
  }

  // MARK: - The account leaves

  func testARecordingCutDuringAnAccountChangeEndsThere() async throws {
    for cut in Cut.allCases {
      await Self.signIn(alice)
      let state = try await startRecording()
      let account = try XCTUnwrap(state.captureAccount)
      if cut == .fourHourLimitAfterAConversation { _ = await state.finishConversation(allowEmptyRotation: true) }

      // Alice is signed out and Bob is not in yet: nobody owns what is heard now.
      await Self.signIn(bob) {
        XCTAssertNil(OwnerBoundWork.accountToBind())
        await self.perform(cut, on: state)
      }

      XCTAssertFalse(state.isTranscribing, "\(cut): no part may start without the recording's account")
      XCTAssertNil(state.transcriptionService, "\(cut): no connection without an expected owner")
      XCTAssertEqual(state.captureAccount, account, "\(cut): the account from the start stays")
    }
  }

  func testAnEngineChangeDuringAnAccountChangeEndsTheRecording() async throws {
    let state = try await startRecording()
    let account = try XCTUnwrap(state.captureAccount)
    state.sttSession.activeMode = .local

    await Self.signIn(bob) {
      state.handleLocalSTTModelLoadFailure()
      await self.wait { !state.sttSession.fallbackInProgress }
    }

    XCTAssertFalse(state.isTranscribing)
    XCTAssertNil(state.transcriptionService)
    XCTAssertEqual(state.captureAccount, account, "no part may start without the recording's account")
  }

  func testWordsWaitingForTheirRowAtARotationStayWithTheirAccount() async throws {
    await Self.signIn(bob)
    let bobRow = try await makeRow("bob-live")
    await Self.signIn(alice)
    let aliceRow = try await makeRow("alice-live")
    XCTAssertEqual(aliceRow, bobRow, "the case needs two rows with one number")
    let state = makeState()
    state.sttSession.activeMode = .cloud
    state.isTranscribing = true
    state.captureAccount = OwnerBoundWork.accountToBind()
    let (gate, release) = AsyncStream<Void>.makeStream()
    state.sessionCreationTask = Task {
      for await _ in gate {}
      return aliceRow
    }
    state.handleBackendSegments([segment("alice's opening words")])
    let rotation = Task { await state.finishConversation(allowEmptyRotation: true) }
    await wait { state.sessionCreationTask == nil }

    await Self.signIn(bob)
    NotificationCenter.default.post(name: .runtimeOwnerDidChange, object: nil)
    XCTAssertFalse(state.isTranscribing)
    // Bob records before Alice's row is known.
    state.recordingGeneration &+= 1
    state.isTranscribing = true
    state.captureAccount = OwnerBoundWork.accountToBind()
    state.currentSessionId = bobRow
    release.finish()
    _ = await rotation.value
    await state.flushTranscriptPersistence()

    let words = try await TranscriptionStorage.shared.getSegments(sessionId: bobRow)
    XCTAssertEqual(words.map(\.text), [], "Alice's words must not land in Bob's row")
    XCTAssertTrue(state.isTranscribing)
    XCTAssertEqual(state.currentSessionId, bobRow)
  }

  // MARK: - One account

  /// The sign-in is slow, the socket never opens, and the token is refreshed during the cut. What was
  /// heard meanwhile goes to the next connection, which signs in as the same account.
  func testOneAccountKeepsRecordingThroughEveryCut() async throws {
    let account = try XCTUnwrap(OwnerBoundWork.accountToBind())
    for cut in Cut.allCases {
      let state = try await startRecording()
      if cut == .fourHourLimitAfterAConversation { _ = await state.finishConversation(allowEmptyRotation: true) }
      _ = await state.sessionCreationTask?.value
      let row = try XCTUnwrap(state.currentSessionId)
      let connection = try XCTUnwrap(state.transcriptionService)
      let heard = Data((0..<32_000).map { UInt8($0 % 251) })
      connection.sendAudio(heard)

      let refresh = Task {
        await Self.signIn(self.alice)
        return try await AuthService.shared.getIdToken(forceRefresh: true)
      }
      await perform(cut, on: state)
      _ = try await refresh.value

      XCTAssertTrue(state.isTranscribing, "\(cut)")
      XCTAssertEqual(state.captureAccount, account, "\(cut)")
      let next = try XCTUnwrap(state.transcriptionService, "\(cut)")
      XCTAssertFalse(next === connection, "\(cut)")
      XCTAssertEqual(next.account, account, "\(cut)")
      XCTAssertTrue(next.shouldReconnect, "\(cut)")
      XCTAssertFalse(state.stopRecordingIfItsAccountLeft(), "\(cut)")
      let nextRow = await state.sessionCreationTask?.value
      XCTAssertNotNil(nextRow, "\(cut)")
      XCTAssertNotEqual(nextRow, row, "\(cut)")
      XCTAssertEqual(state.currentSessionId, nextRow, "\(cut)")
      let finished = try await TranscriptionStorage.shared.getSession(id: row)
      XCTAssertNotEqual(finished?.status, .recording, "\(cut)")
      XCTAssertEqual(next.stop(), heard, "\(cut): nothing heard is lost or sent twice")
    }
  }

  func testAShortSleepWhileARotationWaitsLosesNothing() async throws {
    let account = try XCTUnwrap(OwnerBoundWork.accountToBind())
    for sleeps in [false, true] {
      let state = try await startRecording()
      let row = try XCTUnwrap(state.currentSessionId)
      // The row is still being written, so the opening words wait for it.
      state.currentSessionId = nil
      let (gate, release) = AsyncStream<Void>.makeStream()
      state.sessionCreationTask = Task {
        for await _ in gate {}
        return row
      }
      state.handleBackendSegments([segment("opening words")])
      let rotation = Task { await state.finishConversation(allowEmptyRotation: true) }
      await wait { state.sessionCreationTask == nil }

      if sleeps {
        let slept = await state.stopCaptureForSleep()
        XCTAssertFalse(state.isTranscribing)
        await slept?.value
        state.startTranscription(userInitiated: false, launchContext: .wake)
      }
      release.finish()
      _ = await rotation.value

      XCTAssertTrue(state.isTranscribing, "sleeps=\(sleeps)")
      XCTAssertEqual(state.captureAccount, account)
      XCTAssertEqual(state.transcriptionService?.account, account)
      let nextRow = await state.sessionCreationTask?.value
      XCTAssertNotNil(nextRow)
      XCTAssertNotEqual(nextRow, row)
      let words = try await TranscriptionStorage.shared.getSegments(sessionId: row)
      XCTAssertEqual(words.map(\.text), ["opening words"], "sleeps=\(sleeps)")
    }
  }

  // MARK: - Helpers

  private func perform(_ cut: Cut, on state: AppState) async {
    switch cut {
    case .conversation:
      _ = await state.finishConversation(allowEmptyRotation: true)
    case .fourHourLimit, .fourHourLimitAfterAConversation:
      let started = state.recordingStartTime
      state.maxRecordingTimer?.fire()
      // Cleared when this part ends; set again in the same step if another starts.
      await wait { state.recordingStartTime != started }
    }
  }

  private func wait(for condition: @MainActor () -> Bool) async {
    let deadline = Date().addingTimeInterval(20)
    while !condition() {
      guard Date() < deadline else { return XCTFail("timed out") }
      await Task.yield()
    }
  }

  private func makeState() -> AppState {
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.microphoneAuthorizationForTesting = .authorized
    states.append(state)
    return state
  }

  /// A cloud recording that is still connecting, with its row written. The microphone opens only
  /// once the connection does, so it stays closed.
  private func startRecording() async throws -> AppState {
    // Asking for a sign-in during an account change clears the previous account's token.
    try AuthService.shared.saveTokens(idToken: token, refreshToken: "refresh", expiresIn: 0, userId: alice)
    let state = makeState()
    state.startTranscription(userInitiated: false)
    XCTAssertTrue(state.isTranscribing)
    XCTAssertFalse(state.sttSession.useLocalSTT)
    _ = await state.sessionCreationTask?.value
    XCTAssertNotNil(state.currentSessionId)
    return state
  }

  private func makeRow(_ clientID: String) async throws -> Int64 {
    try await TranscriptionStorage.shared.startSession(
      source: "desktop", clientConversationId: clientID, finalizationStrategy: .cloudReconcile)
  }

  private func segment(_ text: String) -> TranscriptionService.BackendSegment {
    TranscriptionService.BackendSegment(
      id: text, text: text, speaker: "SPEAKER_00", speaker_id: 0, is_user: true, person_id: nil, start: 0, end: 1,
      translations: nil)
  }

  private var token: String { "h.\(Data(#"{"user_id":"\#(alice)"}"#.utf8).base64EncodedString()).s" }

  /// Alice's saved token has always expired, and each refresh takes a moment before it succeeds.
  private func makeEverySignInSlow() {
    let auth = AuthService.shared
    previousStorageHooks = auth.tokenStorageHooks
    previousRefreshHooks = auth.tokenRefreshHooks
    auth.tokenStorageHooks = AuthService.TokenStorageHooks(
      usesKeychainTokenStorage: { false }, allowsUserDefaultsFallback: { true }, readKeychainString: { _, _ in nil },
      writeKeychainString: { _, _, _ in false }, deleteKeychainString: { _, _ in }, recordsFallbackTelemetry: false)
    let reply = Data(
      #"{"id_token":"\#(token)","refresh_token":"refresh","expires_in":"3600","user_id":"\#(alice)"}"#.utf8)
    auth.tokenRefreshHooks = AuthService.TokenRefreshHooks(
      dataForRequest: { request in
        for _ in 0..<1_000 { await Task.yield() }
        let url = try XCTUnwrap(request.url)
        return (reply, try XCTUnwrap(HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)))
      })
  }

  /// The real account boundary, including the local database; only voice and the agent are left out.
  /// `during` runs while the previous account is out and the next one is not in yet.
  nonisolated private static func signIn(
    _ owner: String, during: (@MainActor @Sendable () async -> Void)? = nil
  ) async {
    do {
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        allowAutomationOverride: true,
        plannedNextOwner: { _, _ in owner },
        quiesceVoice: { _, _ in await during?() },
        revokeKernelOwner: { _, _ in },
        ownerDidChange: {},
        { defaults in
          // omi-test-quality: shared-defaults -- integration: the account boundary reads the shared domain
          defaults.set(owner, forKey: .authUserId)
          defaults.removeObject(forKey: .automationOwnerOverride)
        })
    } catch {
      XCTFail("account change failed: \(error)")
    }
  }
}
