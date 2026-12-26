import XCTest

@testable import Omi_Computer

/// The app and keyword lists are stored whole in the account and edited on several Macs.
@MainActor
final class SettingsAppRulesSyncTests: XCTestCase {
  private struct Unavailable: Error {}

  /// One account's settings on the server.
  @MainActor private final class Account {
    var excluded: [String]?
    var allowed: [String]?
    var keywords: [String]?
    var offline = false
    var writes: [AssistantSettingsResponse] = []
    var beforeWrite: (() async -> Void)?
    var refusal: Error?

    func read() throws -> AssistantSettingsResponse {
      if offline { throw Unavailable() }
      return AssistantSettingsResponse(
        task: TaskSettingsResponse(allowedApps: allowed, browserKeywords: keywords),
        memory: MemorySettingsResponse(excludedApps: excluded))
    }

    func write(_ value: AssistantSettingsResponse) async throws -> AssistantSettingsResponse {
      if offline { throw Unavailable() }
      if let refusal { throw refusal }
      writes.append(value)
      await beforeWrite?()
      if let apps = value.memory?.excludedApps { excluded = apps }
      if let apps = value.task?.allowedApps { allowed = apps }
      if let words = value.task?.browserKeywords { keywords = words }
      return value
    }
  }

  private let authority = RuntimeOwnerAuthorizationAuthority()
  private var ownerID = "app-rules-\(UUID().uuidString)"
  private var usedOwners: [String] = []
  private var saved: [String: Any?] = [:]
  private let localOwnerKey = "assistantSettings.appRules.localOwner"
  private var memory: MemoryAssistantSettings { .shared }
  private var tasks: TaskAssistantSettings { .shared }

  override func setUp() async throws {
    for key in ["memoryExcludedApps", "taskAllowedApps", "taskBrowserKeywords", localOwnerKey] {
      saved[key] = UserDefaults.standard.object(forKey: key)
      store(nil, key)
    }
    usedOwners = [ownerID]
  }

  override func tearDown() async throws {
    for (key, value) in saved { store(value, key) }
    for owner in usedOwners {
      store(nil, "assistantSettings.appRules.\(owner)")
      store(nil, "assistantSettings.unsent.\(owner)")
    }
  }

  private func store(_ value: Any?, _ key: String) {
    // omi-test-quality: shared-defaults -- integration: the lists live in settings singletons that read the shared domain
    UserDefaults.standard.set(value, forKey: key)
  }

  private func mac(_ account: Account) -> SettingsSyncManager {
    SettingsSyncManager(
      captureAuthorization: { self.authority.capture(ownerID: self.ownerID, expectedOwnerID: nil) },
      authorizationIsCurrent: { self.authority.isCurrent($0, ownerID: self.ownerID) },
      readSettings: { _ in try account.read() },
      writeSettings: { value, _ in try await account.write(value) },
      refreshVoice: {})
  }

  private func signIn(_ id: String) {
    authority.beginTransition()
    ownerID = id
    authority.endTransition(ownerID: id)
    usedOwners.append(id)
  }

  func testAnAppExcludedFromMemoriesSurvivesTheNextPull() async {
    let account = Account()
    account.excluded = ["Notes"]
    let sync = mac(account)
    await sync.syncFromServer()

    await sync.setMemoryExtractionExcluded(true, app: "Bank")?.value
    await sync.syncFromServer()
    XCTAssertEqual(memory.excludedApps, ["Bank", "Notes"])

    await sync.setMemoryExtractionExcluded(false, app: "Notes")?.value
    await sync.syncFromServer()
    XCTAssertEqual(memory.excludedApps, ["Bank"])
    XCTAssertEqual(account.excluded, ["Bank"])
    XCTAssertTrue(account.writes.allSatisfy { $0.memory?.enabled == nil })
  }

  func testTaskAppsAndBrowserKeywordsReachTheAccount() async {
    let account = Account()
    let sync = mac(account)
    await sync.setTaskExtractionAllowed(true, app: "Fixture App")?.value
    await sync.setBrowserKeyword("fixture keyword", listed: true)?.value

    XCTAssertEqual(account.allowed?.contains("Fixture App"), true)
    XCTAssertEqual(
      Set(account.allowed ?? []), TaskAssistantSettings.defaultAllowedApps.union(["Fixture App"]),
      "an account without a list starts from what this Mac shows")
    XCTAssertEqual(account.keywords?.contains("fixture keyword"), true)
    XCTAssertEqual(account.writes.count, 2)
    XCTAssertNil(account.writes.first?.task?.browserKeywords)
    XCTAssertNil(account.writes.last?.task?.allowedApps)
  }

  func testRemovingTheLastExclusionOfflineKeepsTheOneAddedOnAnotherMac() async {
    let account = Account()
    account.excluded = ["Notes"]
    let sync = mac(account)
    await sync.syncFromServer()
    account.offline = true
    await sync.setMemoryExtractionExcluded(false, app: "Notes")?.value
    XCTAssertEqual(memory.excludedApps, [])

    account.excluded = ["Notes", "Bank"]
    account.offline = false
    await mac(account).syncFromServer()

    XCTAssertEqual(account.excluded, ["Bank"])
    XCTAssertEqual(memory.excludedApps, ["Bank"])
  }

  func testTwoQuickChangesAreSentInOrder() async {
    let account = Account()
    let (started, signalStarted) = AsyncStream<Void>.makeStream()
    let (allowed, allow) = AsyncStream<Void>.makeStream()
    account.beforeWrite = {
      guard account.writes.count == 1 else { return }
      signalStarted.yield(())
      for await _ in allowed { break }
    }
    let sync = mac(account)
    let first = sync.setMemoryExtractionExcluded(true, app: "Notes")
    for await _ in started { break }
    let second = sync.setMemoryExtractionExcluded(true, app: "Bank")
    let third = sync.setMemoryExtractionExcluded(false, app: "Notes")
    for _ in 0..<50 { await Task.yield() }
    XCTAssertEqual(account.writes.count, 1, "the next write waits for the one under way")
    allow.yield(())
    for task in [first, second, third] { await task?.value }

    XCTAssertEqual(account.excluded, ["Bank"])
    XCTAssertEqual(memory.excludedApps, ["Bank"])
  }

  func testOnlyRemovingAnExclusionHereTakesItAwayHere() async {
    let account = Account()
    let sync = mac(account)
    await sync.setMemoryExtractionExcluded(true, app: "Bank")?.value
    await sync.syncFromServer()

    // Another Mac's late write, or a removal there: the account no longer lists Bank.
    account.excluded = ["Notes"]
    await sync.syncFromServer()
    await sync.syncFromServer()
    XCTAssertEqual(memory.excludedApps, ["Bank", "Notes"])
    XCTAssertEqual(account.excluded, ["Notes"], "a removal on the other Mac is not undone in the account")

    // Someone else signs in here for a while.
    let alice = ownerID
    signIn("app-rules-bob-\(UUID().uuidString)")
    await mac(Account()).syncFromServer()
    XCTAssertEqual(memory.excludedApps, [])
    signIn(alice)
    await mac(account).syncFromServer()
    XCTAssertEqual(memory.excludedApps, ["Bank", "Notes"])

    await mac(account).setMemoryExtractionExcluded(false, app: "Bank")?.value
    await mac(account).setMemoryExtractionExcluded(false, app: "Notes")?.value
    await mac(account).syncFromServer()
    XCTAssertEqual(memory.excludedApps, [])
    XCTAssertEqual(account.excluded, [])
  }

  func testExcludingAndUndoingItOfflineDoesNotUndoAnotherMacsExclusion() async {
    let account = Account()
    account.excluded = ["Notes"]
    let sync = mac(account)
    await sync.syncFromServer()
    account.offline = true
    await sync.setMemoryExtractionExcluded(true, app: "Bank")?.value
    await sync.setMemoryExtractionExcluded(false, app: "Bank")?.value
    account.excluded = ["Notes", "Bank"]
    account.offline = false

    await sync.syncFromServer()

    XCTAssertEqual(account.excluded, ["Notes", "Bank"])
    XCTAssertEqual(memory.excludedApps, ["Bank", "Notes"])
  }

  func testChoicesFromTheReleasedAppThatWereNeverSentStayExcluded() async {
    memory.excludedApps = ["Bank"]
    let shipped = TaskAssistantSettings.defaultAllowedApps.sorted()
    tasks.allowedApps = Set(shipped.dropFirst())
    let account = Account()
    account.excluded = ["Notes"]
    account.allowed = shipped + ["Added Elsewhere"]
    let sync = mac(account)

    await sync.syncFromServer()
    await sync.syncFromServer()

    XCTAssertEqual(memory.excludedApps, ["Bank", "Notes"])
    XCTAssertEqual(Set(account.excluded ?? []), ["Bank", "Notes"])
    XCTAssertEqual(tasks.allowedApps, Set(shipped.dropFirst() + ["Added Elsewhere"]))
    XCTAssertEqual(Set(account.allowed ?? []), Set(shipped.dropFirst() + ["Added Elsewhere"]))
  }

  func testAFreshMacTakesTheAccountsLists() async {
    let account = Account()
    account.excluded = ["Notes"]
    account.allowed = ["Mail"]
    await mac(account).syncFromServer()
    XCTAssertEqual(memory.excludedApps, ["Notes"])
    XCTAssertEqual(tasks.allowedApps, ["Mail"])
    XCTAssertTrue(account.writes.isEmpty)
  }

  func testOnePersonsListsDoNotReachTheNextAccount() async {
    let alice = Account()
    alice.excluded = ["Notes"]
    await mac(alice).syncFromServer()
    alice.offline = true
    await mac(alice).setMemoryExtractionExcluded(true, app: "Alice's Bank")?.value

    signIn("app-rules-bob-\(UUID().uuidString)")
    let bob = Account()
    bob.excluded = ["Photos"]
    let bobsMac = mac(bob)
    await bobsMac.syncFromServer()
    await bobsMac.setMemoryExtractionExcluded(true, app: "Mail")?.value

    XCTAssertEqual(Set(bob.excluded ?? []), ["Photos", "Mail"])
    XCTAssertEqual(memory.excludedApps, ["Photos", "Mail"])
  }

  func testAnExclusionTheServerRefusesStaysOnThisMac() async {
    let account = Account()
    account.excluded = ["Notes"]
    let sync = mac(account)
    await sync.syncFromServer()
    account.refusal = APIError.httpError(statusCode: 422, detail: nil)
    await sync.setMemoryExtractionExcluded(true, app: "Bank")?.value
    await sync.setMemoryExtractionExcluded(false, app: "Notes")?.value
    await sync.syncFromServer()

    XCTAssertEqual(memory.excludedApps, ["Bank", "Notes"])
  }
}
