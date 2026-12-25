import OmiSupport
import PostHog
import XCTest

@testable import Omi_Computer

/// The PostHog SDK keeps the last person across launches and ignores `identify` for anyone else, so a Mac
/// could go on sending events under a deleted account. The SDK is real here, its events are recorded and dropped.
@MainActor
final class AnalyticsIdentityTests: XCTestCase {
  private var auth: AuthService!
  private var originalPhase: AuthSessionPhase = .signedOut
  private let sent = SentEvents()
  private var owners: [String] = []

  override func setUp() async throws {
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

    let config = PostHogConfig(
      projectToken: "analytics-identity-\(UUID().uuidString)", host: "https://posthog.invalid")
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

  override func tearDown() async throws {
    PostHogManager.shared.stopForTests()
    let cleanupAttempt = auth.beginSessionAttempt()
    _ = try? await auth.commitSignedOutSession(attempt: cleanupAttempt, phase: .signedOut)
    auth = nil
    await RewindDatabase.shared.close()
    clearAuthDefaults()
    for owner in owners {
      try? FileManager.default.removeItem(
        at: DesktopLocalProfile.applicationSupportURL().appendingPathComponent("users/\(owner)", isDirectory: true))
    }
    AuthState.shared.transition(to: originalPhase)
  }

  func testNothingIsSentUnderADeletedAccount() async throws {
    let deleted = try await signIn("deleted")
    PostHogManager.shared.track("before")
    XCTAssertEqual(sent.owner(of: "before"), deleted)

    sent.clear()
    auth.recordAcceptedAccountDeletion(ownerID: deleted)
    PostHogManager.shared.track("stopping the recording")
    try await auth.signOut(acceptedAccountDeletion: true)
    PostHogManager.shared.track("signed-out screen")
    let next = try await signIn("next")
    PostHogManager.shared.track("next account")

    XCTAssertFalse(sent.mentions(deleted))
    XCTAssertEqual(sent.owner(of: "next account"), next)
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

    await auth.invalidateSession(reason: .postRefreshHTTP401)
    XCTAssertEqual(AuthState.shared.sessionPhase, .needsReauth)
    PostHogManager.shared.track("needs a new sign-in")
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

    sent.clear()
    auth.tokenRefreshHooks = AuthService.TokenRefreshHooks(dataForRequest: { _ in
      let body =
        "{\"id_token\":\"fresh\",\"refresh_token\":\"fresh\",\"expires_in\":\"3600\",\"user_id\":\"\(current)\"}"
      return (
        Data(body.utf8),
        HTTPURLResponse(
          url: URL(string: "https://securetoken.googleapis.com/v1/token")!, statusCode: 200, httpVersion: nil,
          headerFields: nil)!
      )
    })
    await auth.retryRestoredSession()
    XCTAssertEqual(AuthState.shared.sessionPhase, .authenticated)
    PostHogManager.shared.track("after the launch")
    XCTAssertFalse(sent.mentions("old-account"))
    XCTAssertEqual(sent.owner(of: "after the launch"), current)
  }

  func testASignedOutMacThatStillCarriesAnOldAccountDropsItAtLaunch() async throws {
    PostHogSDK.shared.identify("old-account")
    UserDefaults.standard.set("old-account", forKey: .authUserId)
    sent.clear()
    await auth.configure()
    XCTAssertEqual(AuthState.shared.sessionPhase, .needsReauth)
    PostHogManager.shared.track("needs a new sign-in")
    XCTAssertFalse(sent.mentions("old-account"))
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
      .authTokenUserId, .acceptedAccountDeletionOwnerId,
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
