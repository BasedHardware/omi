import OmiSupport
import PostHog
import XCTest

@testable import Omi_Computer

/// The PostHog SDK keeps the last person across launches and ignores `identify` for anyone else, so a Mac
/// could go on sending events under a deleted account. The SDK is real here, its events are recorded and dropped.
@MainActor
final class AnalyticsIdentityTests: XCTestCase {
  private var auth = AuthService()
  private var originalPhase: AuthSessionPhase = .signedOut
  private let sent = SentEvents()
  private var owners: [String] = []
  private var project = ""
  private var priorEnvironment: [String: String?] = [:]
  /// A closed port instead of the real backend: its 401 to a made-up token would end the test's session.
  private let environment = [
    "FIREBASE_API_KEY": "test-firebase-api-key",
    "OMI_PYTHON_API_URL": "http://127.0.0.1:9/",
    "OMI_DESKTOP_API_URL": "http://127.0.0.1:9/",
  ]

  override func setUp() async throws {
    for (name, value) in environment {
      let prior = getenv(name).flatMap { String(validatingCString: $0) }
      priorEnvironment.updateValue(prior, forKey: name)
      setenv(name, value, 1)
    }
    originalPhase = AuthState.shared.sessionPhase
    clearAuthDefaults()
    auth = AuthService()
    auth.firebaseAuthAvailability = FirebaseAuthAvailability(configuredAuth: { nil })
    auth.tokenStorageHooks = AuthService.TokenStorageHooks(
      usesKeychainTokenStorage: { false },
      allowsUserDefaultsFallback: { true },
      readKeychainString: { _, _ in nil },
      writeKeychainString: { _, _, _ in true },
      deleteKeychainString: { _, _ in },
      recordsFallbackTelemetry: false)
    await RewindDatabase.shared.close()

    project = "analytics-identity-\(UUID().uuidString)"
    launchAnalytics()
  }

  override func tearDown() async throws {
    PostHogManager.shared.stopForTests()
    let cleanupAttempt = auth.beginSessionAttempt()
    _ = try? await auth.commitSignedOutSession(attempt: cleanupAttempt, phase: .signedOut)
    await RewindDatabase.shared.close()
    clearAuthDefaults()
    for owner in owners {
      try? FileManager.default.removeItem(
        at: DesktopLocalProfile.applicationSupportURL().appendingPathComponent("users/\(owner)", isDirectory: true))
    }
    AuthState.shared.transition(to: originalPhase)
    for (name, value) in priorEnvironment {
      if let value { setenv(name, value, 1) } else { unsetenv(name) }
    }
  }

  func testNothingIsSentUnderADeletedAccount() async throws {
    let deleted = try await signIn("deleted")
    PostHogManager.shared.track("before")
    XCTAssertEqual(sent.owner(of: "before"), deleted)
    finishScreenTask(of: deleted)
    XCTAssertEqual(sent.owner(of: "Screen Task Frame Terminal"), deleted)
    XCTAssertEqual(sent.owner(of: "Screen Task Delivery Completed"), deleted)

    sent.clear()
    auth.recordAcceptedAccountDeletion(ownerID: deleted)
    PostHogManager.shared.track("stopping the recording")
    finishScreenTask(of: deleted)
    try await auth.signOut(acceptedAccountDeletion: true)
    PostHogManager.shared.track("signed-out screen")
    let next = try await signIn("next")
    PostHogManager.shared.track("next account")
    finishScreenTask(of: deleted)

    XCTAssertFalse(sent.mentions(deleted))
    XCTAssertEqual(sent.owner(of: "next account"), next)
    XCTAssertEqual(sent.owner(of: "Screen Task Frame Terminal"), "screen-task-unowned")
  }

  /// A crash or a failed cleanup leaves the accepted deletion to the next launch.
  func testADeletionFinishedAtTheNextLaunchSendsNothingEither() async throws {
    let deleted = try await signIn("deleted")
    UserDefaults.standard.set(deleted, forKey: .acceptedAccountDeletionOwnerId)
    sent.clear()

    await auth.configure()
    PostHogManager.shared.track("signed-out screen")

    XCTAssertFalse(sent.mentions(deleted))
  }

  /// The next account signed in before the cleanup of the deleted one was done.
  func testADeletionOvertakenByASignInLeavesTheNextAccountAlone() async throws {
    let deleted = try await signIn("deleted")
    auth.recordAcceptedAccountDeletion(ownerID: deleted)
    let next = try await signIn("next")
    let users = DesktopLocalProfile.applicationSupportURL().appendingPathComponent("users", isDirectory: true)
    for owner in [deleted, next] {
      let folder = users.appendingPathComponent(owner, isDirectory: true)
      try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
      try Data(owner.utf8).write(to: folder.appendingPathComponent("kept.txt"))
    }

    let needsSignOut = await auth.acceptedDeletionNeedsSignOut()

    XCTAssertFalse(needsSignOut)
    XCTAssertEqual(UserDefaults.standard.string(forKey: .authUserId), next)
    XCTAssertFalse(FileManager.default.fileExists(atPath: users.appendingPathComponent(deleted).path))
    XCTAssertTrue(FileManager.default.fileExists(atPath: users.appendingPathComponent("\(next)/kept.txt").path))
    XCTAssertNil(UserDefaults.standard.string(forKey: .acceptedAccountDeletionOwnerId))
    PostHogManager.shared.track("next account")
    XCTAssertEqual(sent.owner(of: "next account"), next)
  }

  /// While anything of the deleted account is left, the next launch has to know about it.
  func testADeletionOvertakenByASignInIsTriedAgainUntilNothingIsLeft() async throws {
    let deleted = try await signIn("deleted")
    auth.recordAcceptedAccountDeletion(ownerID: deleted)
    let next = try await signIn("next")
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
    let drafts = ChatDraftStore(rootURL: root, writeDelay: 60, ownerIDProvider: { deleted })
    drafts.setText("not sent yet", for: .floatingMain)
    drafts.flush()
    let folder = try XCTUnwrap(
      FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil).first)
    try FileManager.default.setAttributes([.immutable: true], ofItemAtPath: folder.path)
    defer {
      try? FileManager.default.setAttributes([.immutable: false], ofItemAtPath: folder.path)
      try? FileManager.default.removeItem(at: root)
    }

    var needsSignOut = await auth.acceptedDeletionNeedsSignOut(drafts: drafts)
    XCTAssertFalse(needsSignOut)
    XCTAssertEqual(UserDefaults.standard.string(forKey: .authUserId), next)
    XCTAssertEqual(UserDefaults.standard.string(forKey: .acceptedAccountDeletionOwnerId), deleted)

    try FileManager.default.setAttributes([.immutable: false], ofItemAtPath: folder.path)
    needsSignOut = await auth.acceptedDeletionNeedsSignOut(drafts: drafts)
    XCTAssertFalse(needsSignOut)
    XCTAssertFalse(FileManager.default.fileExists(atPath: folder.path))
    XCTAssertNil(UserDefaults.standard.string(forKey: .acceptedAccountDeletionOwnerId))
  }

  func testSigningOutIsTheLastEventOfAnAccount() async throws {
    let first = try await signIn("first")
    sent.clear()
    try await auth.signOut()
    XCTAssertEqual(sent.owner(of: "Signed Out"), first)

    sent.clear()
    PostHogManager.shared.track("signed-out screen")
    let next = try await signIn("next")
    PostHogManager.shared.track("next account")
    XCTAssertFalse(sent.mentions(first))
    XCTAssertEqual(sent.owner(of: "next account"), next)
  }

  /// This is how a Mac learns that its account was deleted on another device.
  func testAMacThatLosesItsSessionStopsUsingTheAccount() async throws {
    let first = try await signIn("first")
    sent.clear()

    answerRefresh(status: 400, #"{"error":{"message":"USER_NOT_FOUND"}}"#)
    _ = try? await auth.getIdToken(forceRefresh: true)
    XCTAssertEqual(AuthState.shared.sessionPhase, .needsReauth)
    PostHogManager.shared.track("needs a new sign-in")
    finishScreenTask(of: first)  // capture goes on after a lost session
    for _ in 0..<1000 where sent.owner(of: "desktop_health_event") == nil { await Task.yield() }
    XCTAssertNotNil(sent.owner(of: "desktop_health_event"))
    XCTAssertFalse(sent.mentions(first))
    XCTAssertEqual(sent.properties(of: "needs a new sign-in")["platform"] as? String, "macos")

    let next = try await signIn("next")
    PostHogManager.shared.track("next account")
    XCTAssertFalse(sent.mentions(first))
    XCTAssertEqual(sent.owner(of: "next account"), next)
  }

  func testTheSamePersonKeepsTheirIDAfterALostSession() async throws {
    let owner = try await signIn("same")
    await auth.invalidateSession(reason: .definitiveRefreshFailure)
    try await signIn(as: owner)
    PostHogManager.shared.track("back again")
    XCTAssertEqual(sent.owner(of: "back again"), owner)
  }

  /// Installed Macs already carry the old id into this version, signed out or signed in as somebody else.
  func testAMacThatStillCarriesAnOldAccountIsCorrectedAtLaunch() async throws {
    let current = try await signIn("current")
    PostHogSDK.shared.reset()
    PostHogSDK.shared.identify("old-account")
    PostHogManager.shared.track("before")
    XCTAssertEqual(sent.owner(of: "before"), "old-account")

    answerRefresh(
      status: 200, #"{"id_token":"fresh","refresh_token":"fresh","expires_in":"3600","user_id":"\#(current)"}"#)
    await auth.retryRestoredSession()
    XCTAssertEqual(AuthState.shared.sessionPhase, .authenticated)
    sent.clear()  // an event on its way before the correction still has the old id
    PostHogManager.shared.track("after the launch")
    XCTAssertFalse(sent.mentions("old-account"))
    XCTAssertEqual(sent.owner(of: "after the launch"), current)
  }

  func testASignedOutMacThatStillCarriesAnOldAccountDropsItAtLaunch() {
    PostHogSDK.shared.identify("old-account")
    PostHogManager.shared.stopForTests()
    sent.clear()
    launchAnalytics()
    PostHogManager.shared.track("App Launched")
    XCTAssertNotNil(sent.owner(of: "App Launched"))
    XCTAssertFalse(sent.mentions("old-account"))
  }

  func testOnlyAnotherPersonIsDropped() async throws {
    XCTAssertFalse(PostHogManager.shared.forgetPerson(), "nobody is signed in")
    PostHogSDK.shared.identify("old-account")
    let next = try await signIn("next")
    PostHogManager.shared.track("next account")
    XCTAssertEqual(sent.owner(of: "next account"), next)
    XCTAssertFalse(PostHogManager.shared.forgetPerson(unless: next))
  }

  private func launchAnalytics() {
    let config = PostHogConfig(projectToken: project, host: "https://posthog.invalid")
    config.captureApplicationLifecycleEvents = false
    config.captureScreenViews = false
    config.preloadFeatureFlags = false
    config.urlSessionConfiguration = PostHogFlagRequestBlocker.sessionConfiguration()
    let sent = sent
    config.setBeforeSend { event in
      sent.add(event)
      return nil
    }
    PostHogManager.shared.start(config)
  }

  private func finishScreenTask(of owner: String) {
    PostHogManager.shared.screenTaskFrameTerminal(ownerID: owner, properties: [:])
    PostHogManager.shared.screenTaskDeliveryCompleted(
      ownerID: owner, completion: .init(provenance: .init(extractor: "legacy"), status: "pending"), deferred: true)
  }

  private func answerRefresh(status: Int, _ body: String) {
    auth.tokenRefreshHooks = AuthService.TokenRefreshHooks(dataForRequest: { request in
      let url = try XCTUnwrap(request.url)
      return (
        Data(body.utf8),
        try XCTUnwrap(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
      )
    })
  }

  private func signIn(_ name: String) async throws -> String {
    let owner = "\(name)-\(UUID().uuidString)"
    owners.append(owner)
    try await signIn(as: owner)
    return owner
  }

  private func signIn(as owner: String) async throws {
    let committed = try await auth.commitSignedInSession(
      tokens: .init(idToken: "id-\(owner)", refreshToken: "refresh-\(owner)", expiresIn: 3600, localId: owner),
      email: "analytics-identity@example.test",
      attempt: auth.beginSessionAttempt())
    XCTAssertTrue(committed)
    AnalyticsManager.shared.identify()
  }

  private func clearAuthDefaults() {
    for key in [
      DefaultsKey.authIsSignedIn, .authUserEmail, .authUserId, .authIdToken, .authRefreshToken, .authTokenExpiry,
      .authTokenUserId, .acceptedAccountDeletionOwnerId, .preAccountStorageHasNoOwner,
    ] {
      UserDefaults.standard.removeObject(forKey: key)
    }
  }
}

private final class SentEvents: @unchecked Sendable {
  private let lock = NSLock()
  private var events: [(name: String, owner: String, properties: [String: Any])] = []

  func add(_ event: PostHogEvent) {
    lock.withLock { events.append((event.event, event.distinctId, event.properties)) }
  }
  func clear() { lock.withLock { events = [] } }
  func owner(of name: String) -> String? { lock.withLock { events.last { $0.name == name }?.owner } }
  func properties(of name: String) -> [String: Any] {
    lock.withLock { events.last { $0.name == name }?.properties ?? [:] }
  }
  func mentions(_ id: String) -> Bool {
    lock.withLock { events.contains { $0.owner == id || "\($0.properties)".contains(id) } }
  }
}
