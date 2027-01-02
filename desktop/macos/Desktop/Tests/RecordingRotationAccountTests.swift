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

  #if DEBUG
    // A finalizer can build its request between test cases. Keep the synthetic
    // device for the whole suite so those requests also stay out of Keychain.
    nonisolated(unsafe) private static var previousInstallId: String?

    override class func setUp() {
      super.setUp()
      previousInstallId = ClientDeviceService.shared.replaceInstallIdForTesting(UUID().uuidString)
    }

    override class func tearDown() {
      ClientDeviceService.shared.replaceInstallIdForTesting(previousInstallId)
      super.tearDown()
    }
  #endif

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
    // As a sign-out does: a token refresh still running must not save this account into the next test.
    AuthService.shared.beginSessionAttempt()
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
      if cut == .fourHourLimitAfterAConversation { _ = await state.finishConversation(allowEmptyRotation: true) }
      let connection = try XCTUnwrap(state.transcriptionService)

      // Alice is signed out and Bob is not in yet: nobody owns what is heard now.
      await Self.signIn(bob) {
        XCTAssertNil(RecordingOwnerScope.session)
        await self.perform(cut, on: state)
        XCTAssertFalse(state.isTranscribing, "\(cut): no part may start without the recording's account")
        XCTAssertNil(state.transcriptionService, "\(cut): no connection without an expected owner")
        XCTAssertFalse(connection.shouldReconnect)
      }
    }
  }

  func testAnEngineChangeDuringAnAccountChangeEndsTheRecording() async throws {
    let state = try await startRecording()
    let connection = try XCTUnwrap(state.transcriptionService)
    state.sttSession.activeMode = .local

    await Self.signIn(bob) {
      state.handleLocalSTTModelLoadFailure()
      await self.wait { !state.sttSession.fallbackInProgress }
      XCTAssertFalse(state.isTranscribing)
      XCTAssertNil(state.transcriptionService)
      XCTAssertFalse(connection.shouldReconnect)
    }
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
    let (gate, release) = AsyncStream<Void>.makeStream()
    state.sessionCreationTask = Task {
      for await _ in gate {}
      return aliceRow
    }
    state.handleBackendSegments([segment("alice's opening words")])
    let rotation = Task { await state.finishConversation(allowEmptyRotation: true) }
    await wait { state.sessionCreationTask == nil }

    await Self.signIn(bob, deadline: 0.01)
    XCTAssertFalse(state.isTranscribing)
    // Bob records before Alice's row is known.
    state.recordingGeneration &+= 1
    state.isTranscribing = true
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
    let account = try XCTUnwrap(RecordingOwnerScope.session)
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
      let next = try XCTUnwrap(state.transcriptionService, "\(cut)")
      XCTAssertFalse(next === connection, "\(cut)")
      XCTAssertEqual(next.account, account, "\(cut)")
      XCTAssertTrue(next.shouldReconnect, "\(cut)")
      XCTAssertTrue(RuntimeOwnerIdentity.isAuthorizationCurrent(account), "\(cut)")
      let nextRow = await state.sessionCreationTask?.value
      XCTAssertNotNil(nextRow, "\(cut)")
      XCTAssertNotEqual(nextRow, row, "\(cut)")
      XCTAssertEqual(state.currentSessionId, nextRow, "\(cut)")
      let finished = try await TranscriptionStorage.shared.getSession(id: row)
      XCTAssertNotEqual(finished?.status, .recording, "\(cut)")
      XCTAssertEqual(next.stop(), heard, "\(cut): nothing heard is lost or sent twice")
    }
  }

  func testAmbientReconnectAfterLeaseExpiryCarriesAudioIntoFreshBinding() async throws {
    let state = try await startRecording()
    let old = try XCTUnwrap(state.transcriptionService)
    let originalID = try XCTUnwrap(state.currentClientConversationId)
    let row = try XCTUnwrap(state.currentSessionId)
    #if DEBUG
      old.connectHookForTesting = {}
    #endif
    old.handleWebSocketOpen()
    old.handleDisconnection()
    var held = Data()
    for index in 0..<(310 * 10) {
      let chunk = Data(repeating: UInt8(index % 251), count: 3200)
      held.append(chunk)
      old.sendAudio(chunk)
    }
    await old.rotateExpiredAmbientConnection(now: Date().addingTimeInterval(90))
    XCTAssertTrue(state.transcriptionService === old)
    await old.rotateExpiredAmbientConnection(now: Date().addingTimeInterval(310))
    let next = try XCTUnwrap(state.transcriptionService)
    XCTAssertFalse(old === next)
    XCTAssertFalse(old.shouldReconnect)
    XCTAssertNotEqual(state.currentClientConversationId, originalID)
    _ = await state.sessionCreationTask?.value
    let nextRow = try XCTUnwrap(state.currentSessionId)
    XCTAssertNotEqual(nextRow, row)
    let session = try await TranscriptionStorage.shared.getSession(id: nextRow)
    XCTAssertEqual(session?.clientConversationId, next.clientConversationId)
    XCTAssertEqual(next.stop(), held)
  }

  func testMeetingHandoffKeepsAudioInOrderUnlessSleepEndsRecording() async throws {
    let account = try XCTUnwrap(RecordingOwnerScope.session)
    for sleeps in [false, true] {
      let state = try await startRecording()
      let row = try XCTUnwrap(state.currentSessionId)
      let old = try XCTUnwrap(state.transcriptionService)
      let mixer = try XCTUnwrap(state.audioMixer)
      state.startCloudMixer()
      mix(1, into: mixer)
      // The row is still being written, so the opening words wait for it.
      state.currentSessionId = nil
      let (gate, release) = AsyncStream<Void>.makeStream()
      state.sessionCreationTask = Task {
        for await _ in gate {}
        return row
      }
      state.handleBackendSegments([segment("opening words")])
      let rotation = Task {
        await state.finishConversation(
          finalizationReason: .meetingStarted, allowEmptyRotation: true, nextConversationRole: .meeting)
      }
      await wait { state.sessionCreationTask == nil }

      #if DEBUG
        // Keep the replacement offline until we inspect its queue. No DNS or
        // token-refresh callback may decide the timing of this handoff.
        state.transcriptionService?.connectHookForTesting = {}
      #endif
      mix(2, into: mixer)
      // A full capture rebuild replaces the mixer without ending the recording.
      mixer.stop()
      state.audioMixer = AudioMixer()
      state.startCloudMixer()
      mix(3, into: try XCTUnwrap(state.audioMixer))
      if sleeps {
        let slept = await state.stopCaptureForSleep()
        XCTAssertFalse(state.isTranscribing)
        await slept?.value
        state.startTranscription(userInitiated: false, launchContext: .wake)
      }
      release.finish()
      _ = await rotation.value

      XCTAssertTrue(state.isTranscribing, "sleeps=\(sleeps)")
      XCTAssertEqual(state.transcriptionService?.account, account)
      let nextRow = await state.sessionCreationTask?.value
      XCTAssertNotNil(nextRow)
      XCTAssertNotEqual(nextRow, row)
      let next = try XCTUnwrap(state.transcriptionService)
      XCTAssertFalse(next === old)
      XCTAssertTrue(old.stop().isEmpty)
      let meeting = try await TranscriptionStorage.shared.getSession(id: XCTUnwrap(nextRow))
      XCTAssertNotEqual(next.clientConversationId, old.clientConversationId)
      XCTAssertEqual(meeting?.clientConversationId, next.clientConversationId)
      if !sleeps {
        XCTAssertEqual(meeting?.conversationRole, .meeting)
      }
      state.startCloudMixer()
      mix(4, into: try XCTUnwrap(state.audioMixer))
      let expected: [UInt8] = sleeps ? [4] : [1, 2, 3, 4]
      XCTAssertEqual(next.stop(), expected.reduce(into: Data()) { $0.append(Data(repeating: $1, count: 3200)) })
      let words = try await TranscriptionStorage.shared.getSegments(sessionId: row)
      XCTAssertEqual(words.map(\.text), ["opening words"], "sleeps=\(sleeps)")
    }
  }

  #if DEBUG
    func testCaptureStartsWithoutAConnectionAndTheFirstSoundConnects() async throws {
      let state = makeState()
      var captureStarts = 0
      state.audioCaptureStartOverrideForTesting = { captureStarts += 1 }
      state.startTranscription(userInitiated: false)
      let service = try XCTUnwrap(state.transcriptionService)
      let connected = expectation(description: "the first sound opens the socket")
      service.connectHookForTesting = { connected.fulfill() }

      await wait { captureStarts == 1 }
      XCTAssertFalse(service.connected)
      XCTAssertNil(service.connectTask, "nothing was heard, so nothing connects")

      state.startCloudMixer()
      mix(1, into: try XCTUnwrap(state.audioMixer))
      await fulfillment(of: [connected], timeout: 5)
      service.isConnected = true
      service.handleDisconnection()
      XCTAssertEqual(captureStarts, 1, "a reconnect leaves the running capture alone")
      XCTAssertEqual(service.stop(), Data(repeating: 1, count: 3200))
    }

    func testPartialAudioBeforeMeetingGoesOnlyToTheOldSocket() async throws {
      let state = makeState()
      let account = try XCTUnwrap(RecordingOwnerScope.session)
      let old = try TranscriptionService(account: account)
      state.transcriptionService = old
      state.audioMixer = AudioMixer()
      var retired = Data()
      old.audioFrameSinkForTesting = {
        retired.append($0)
        return true
      }
      old.isConnected = true
      state.startCloudMixer()
      let mixer = try XCTUnwrap(state.audioMixer)
      let tail = Data(repeating: 7, count: 1600)
      mixer.setMicAudio(tail)

      try state.handOffCloudAudio(
        account: account, clientConversationId: "next", role: .meeting, reason: .meetingStarted)
      let next = try XCTUnwrap(state.transcriptionService)
      mix(8, into: mixer)
      mix(9, into: mixer)
      XCTAssertEqual(retired, tail)
      XCTAssertEqual(next.stop(), Data(repeating: 8, count: 3200) + Data(repeating: 9, count: 3200))
    }
  #endif

  func testStopOrSignOutDuringHandoffDiscardsAudio() async throws {
    for signOut in [false, true] {
      let state = try await startRecording()
      let mixer = try XCTUnwrap(state.audioMixer)
      state.startCloudMixer()
      let row = state.currentSessionId
      state.currentSessionId = nil
      let (gate, release) = AsyncStream<Void>.makeStream()
      state.sessionCreationTask = Task {
        for await _ in gate {}
        return row
      }
      let rotation = Task { await state.finishConversation(allowEmptyRotation: true) }
      await wait { state.sessionCreationTask == nil }
      mix(5, into: mixer)
      let pending = state.transcriptionService
      if signOut {
        await Self.signIn(bob, deadline: 0.01)
      } else {
        state.stopTranscription()
      }
      release.finish()
      _ = await rotation.value
      XCTAssertFalse(state.isTranscribing)
      XCTAssertNil(state.transcriptionService)
      XCTAssertEqual(pending?.shouldReconnect, false)
      XCTAssertEqual(pending?.stop(), Data())
      await state.waitForStopWrites()
    }
  }

  private func mix(_ byte: UInt8, into mixer: AudioMixer) {
    mixer.setMicAudio(Data(repeating: byte, count: 3200))
    mixer.setSystemAudio(Data(repeating: 0, count: 3200))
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
    state.audioCaptureStartOverrideForTesting = {}
    states.append(state)
    return state
  }

  /// A cloud recording that has heard nothing yet, with its row written. No microphone opens.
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
    _ owner: String, deadline: TimeInterval = 10, during: (@MainActor @Sendable () async -> Void)? = nil
  ) async {
    do {
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        allowAutomationOverride: true,
        plannedNextOwner: { _, _ in owner },
        quiesceCapture: {
          await during?()
          await AppState.current?.quiesceCaptureForOwnerTransition(deadline: deadline)
        },
        quiesceVoice: { _, _ in },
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
