import Foundation
import XCTest

@testable import Omi_Computer

/// Preferences are kept per account: each one finds its own again.
final class AccountSettingsTests: XCTestCase {
  private var suite = ""
  private var defaults = UserDefaults()
  private var sharedFolder = URL(fileURLWithPath: "/")
  private let apiKey = "dev_openai_api_key"
  private let otherApiKey = "dev_gemini_api_key"
  private let vaultPath = "memoryExportObsidianVaultPath"
  private let appearance = "appearance"
  private let prompt = "memoryAnalysisPrompt"
  private let promptMarker = "assistantPrompt.unsyncedOversizedOwner.memory"

  override func setUpWithError() throws {
    suite = "AccountSettingsTests.\(UUID().uuidString)"
    defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
    sharedFolder = FileManager.default.temporaryDirectory.appendingPathComponent(suite, isDirectory: true)
    // Deleting an account also drops its token.
    DesktopKeychainStore.backendOverride = .keychain
    DesktopKeychainStore.keychainOperationsOverride = .init(
      readString: { _, _ in .missing }, setString: { _, _, _ in true }, delete: { _, _ in })
  }

  override func tearDown() {
    DesktopKeychainStore.resetTestHooks()
    try? FileManager.default.removeItem(at: sharedFolder)
    defaults.removePersistentDomain(forName: suite)
  }

  private func sourceCount(_ owner: String? = nil) -> String {
    "appsImportConnectorSourceCount.\(owner.map { "user.\($0)." } ?? "")calendar"
  }

  private func erase(_ ownerID: String) {
    AccountSettings.erase(ownerID, defaults: defaults, sharedFolder: sharedFolder)
  }

  /// Writes `mcp.json` and a skill to the folder of the account in place.
  private func writeOwnFiles() throws -> (servers: URL, skill: URL) {
    let folder = AccountSettings.folder(in: sharedFolder, defaults: defaults)
    let skill = folder.appendingPathComponent("skills/one/SKILL.md")
    try FileManager.default.createDirectory(
      at: skill.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data("skill".utf8).write(to: skill)
    let servers = folder.appendingPathComponent("mcp.json")
    try Data("{}".utf8).write(to: servers)
    return (servers, skill)
  }

  private func exists(_ url: URL) -> Bool { FileManager.default.fileExists(atPath: url.path) }

  @discardableResult
  private func signIn(
    _ next: String?, after previous: String? = nil, accountsHere: [String] = [], installedApp: Bool = true,
    otherAppsAccount: String? = nil, removeGrants: () -> Void = {}
  ) -> Bool {
    AccountSettings.handOver(
      from: previous, to: next, sharedFolder: sharedFolder, defaults: defaults, domain: suite,
      accountsHere: accountsHere, claimsSharedFolder: installedApp, otherAppsAccount: otherAppsAccount,
      removeGrants: removeGrants)
  }

  /// Preferences of a second Omi app on the same Mac.
  private func withOtherApp(
    _ body: (UserDefaults, _ start: (_ previous: String?, _ next: String) -> Void) throws -> Void
  ) throws {
    let otherSuite = suite + ".other"
    let other = try XCTUnwrap(UserDefaults(suiteName: otherSuite))
    defer { other.removePersistentDomain(forName: otherSuite) }
    try body(other) { previous, next in
      AccountSettings.handOver(
        from: previous, to: next, sharedFolder: sharedFolder, defaults: other, domain: otherSuite,
        accountsHere: [], claimsSharedFolder: true, otherAppsAccount: "a")
    }
  }

  func testEachAccountFindsItsOwnSettings() {
    XCTAssertFalse(signIn("a"))
    defaults.set("key-a", forKey: apiKey)
    defaults.set("vault-a", forKey: vaultPath)
    defaults.set("dark", forKey: appearance)

    XCTAssertFalse(signIn(nil, after: "a"))
    XCTAssertEqual(defaults.string(forKey: vaultPath), "vault-a", "signing out leaves settings in place")

    XCTAssertTrue(signIn("b"))
    XCTAssertNil(defaults.string(forKey: apiKey))
    XCTAssertNil(defaults.string(forKey: vaultPath))
    XCTAssertEqual(defaults.string(forKey: appearance), "dark", "settings of the Mac stay")
    defaults.set("key-b", forKey: apiKey)

    XCTAssertTrue(signIn("a", after: "b"))
    XCTAssertEqual(defaults.string(forKey: apiKey), "key-a")
    XCTAssertEqual(defaults.string(forKey: vaultPath), "vault-a")
    XCTAssertFalse(signIn("a", after: "a"), "the same person again changes nothing")

    XCTAssertTrue(signIn("b", after: "a"))
    XCTAssertEqual(defaults.string(forKey: apiKey), "key-b")
  }

  func testProviderKeysAreInPlaceOnlyWhileTheirAccountIsSignedIn() {
    signIn("a")
    defaults.set("key-a", forKey: apiKey)
    defaults.set("a", forKey: .byokOwnerUid)
    defaults.set([BYOKProvider.openai.rawValue: "print"], forKey: DefaultsKey.byokEnrolledFingerprints.rawValue)

    signIn(nil, after: "a")
    for key in AccountSettings.providerKeys { XCTAssertNil(defaults.object(forKey: key), key) }
    signIn(nil)
    defaults.set("nobody", forKey: otherApiKey)
    signIn(nil)
    defaults.set("nobody", forKey: otherApiKey)

    XCTAssertFalse(signIn("a"))
    XCTAssertEqual(defaults.string(forKey: apiKey), "key-a")
    XCTAssertEqual(defaults.string(forKey: .byokOwnerUid), "a")
    XCTAssertEqual(
      defaults.dictionary(forKey: DefaultsKey.byokEnrolledFingerprints.rawValue) as? [String: String],
      [BYOKProvider.openai.rawValue: "print"])
    XCTAssertNil(defaults.string(forKey: otherApiKey), "a key without an owner is given to nobody")
    XCTAssertNil(defaults.object(forKey: AccountSettings.savedProviderKeysKey(for: "a")))

    defaults.removeObject(forKey: apiKey)
    signIn(nil, after: "a")
    signIn("a")
    XCTAssertNil(defaults.string(forKey: apiKey), "a key that was removed stays removed")
  }

  func testProviderKeysSurviveASignOutThatWasInterrupted() {
    signIn("a")
    defaults.set("rest", forKey: otherApiKey)
    defaults.set(
      [apiKey: "key-a", otherApiKey: "rest"], forKey: AccountSettings.savedProviderKeysKey(for: "a"))

    signIn(nil)
    XCTAssertNil(defaults.string(forKey: otherApiKey))
    XCTAssertTrue(signIn("b"))
    XCTAssertNil(defaults.string(forKey: apiKey))
    XCTAssertTrue(signIn("a", after: "b"))
    XCTAssertEqual(defaults.string(forKey: apiKey), "key-a")
    XCTAssertEqual(defaults.string(forKey: otherApiKey), "rest")
  }

  func testEarlierProviderKeysArePutAsideWhileNobodyIsSignedIn() {
    defaults.set("key", forKey: apiKey)
    signIn(nil, accountsHere: ["a", "b"])
    XCTAssertNil(defaults.string(forKey: apiKey))
    signIn("a")
    XCTAssertNil(defaults.string(forKey: apiKey), "nobody knows whose it is")
    XCTAssertEqual(
      defaults.dictionary(forKey: AccountSettings.savedProviderKeysKey(for: "unknown"))?[apiKey] as? String, "key")
  }

  func testRetentionAndExcludedAppsStayForAnAccountWithoutSettings() {
    signIn("a")
    defaults.set(3, forKey: .rewindRetentionDays)
    defaults.set(["Bank"], forKey: .rewindExcludedApps)

    signIn("b", after: "a")
    XCTAssertEqual(defaults.integer(forKey: .rewindRetentionDays), 3)
    XCTAssertEqual(defaults.stringArray(forKey: .rewindExcludedApps), ["Bank"])

    defaults.set(30, forKey: .rewindRetentionDays)
    signIn("a", after: "b")
    XCTAssertEqual(defaults.integer(forKey: .rewindRetentionDays), 3)
    signIn("b", after: "a")
    XCTAssertEqual(defaults.integer(forKey: .rewindRetentionDays), 30)
  }

  func testKeysThatNameTheirAccountStayInPlace() {
    signIn("a", accountsHere: ["a"])
    for owner in ["a", "b"] { defaults.set(3, forKey: sourceCount(owner)) }
    defaults.set(4, forKey: sourceCount())

    signIn("b", after: "a")
    for owner in ["a", "b"] {
      XCTAssertEqual(defaults.integer(forKey: sourceCount(owner)), 3)
    }
    XCTAssertNil(defaults.object(forKey: sourceCount()), "an earlier count has an account")
  }

  func testAPromptKeepsItsMarkers() {
    signIn("a")
    defaults.set("a long prompt", forKey: prompt)
    defaults.set("a", forKey: promptMarker)
    signIn("b", after: "a")
    defaults.removeObject(forKey: promptMarker)
    signIn("a", after: "b")
    XCTAssertEqual(defaults.string(forKey: prompt), "a long prompt")
    XCTAssertEqual(defaults.string(forKey: promptMarker), "a")
  }

  func testAnInterruptedExchangeStartsOver() {
    signIn("a")
    defaults.set("key-a", forKey: apiKey)
    signIn("b", after: "a")
    defaults.set("key-b", forKey: apiKey)
    signIn("a", after: "b")
    // Stopped after "a" was put aside and before "b" was complete.
    defaults.set([apiKey: "key-a"], forKey: AccountSettings.savedKey(for: "a"))
    defaults.set("", forKey: AccountSettings.holderKey)

    XCTAssertTrue(signIn("b"))
    XCTAssertEqual(defaults.string(forKey: apiKey), "key-b")
    XCTAssertTrue(signIn("a", after: "b"))
    XCTAssertEqual(defaults.string(forKey: apiKey), "key-a")
  }

  func testEarlierSettingsBelongToTheOnlyAccountOfThisMac() {
    defaults.set("key", forKey: apiKey)
    XCTAssertFalse(signIn("a", accountsHere: ["a"]))
    XCTAssertEqual(defaults.string(forKey: apiKey), "key")
    XCTAssertEqual(defaults.string(forKey: AccountSettings.firstHolderKey), "a")
  }

  func testEarlierSettingsOfAnotherAccountAreKeptForIt() {
    defaults.set("key", forKey: apiKey)
    XCTAssertTrue(signIn("b", accountsHere: ["a"]))
    XCTAssertNil(defaults.string(forKey: apiKey))
    XCTAssertTrue(signIn("a", after: "b"))
    XCTAssertEqual(defaults.string(forKey: apiKey), "key")
  }

  func testEarlierSettingsOfUnknownOriginAreKeptButGivenToNobody() {
    defaults.set("key", forKey: apiKey)
    XCTAssertTrue(signIn("b", accountsHere: ["a", "b"]))
    XCTAssertNil(defaults.string(forKey: apiKey))
    XCTAssertEqual(
      defaults.dictionary(forKey: AccountSettings.savedKey(for: "unknown"))?[apiKey] as? String, "key")
    XCTAssertEqual(defaults.string(forKey: AccountSettings.firstHolderKey), "")
  }

  func testADeletedAccountLeavesNoSettings() {
    signIn("a")
    defaults.set("key-a", forKey: apiKey)
    erase("a")
    XCTAssertNil(defaults.string(forKey: apiKey))

    signIn("b", after: "a")
    defaults.set("key-b", forKey: apiKey)
    signIn("c", after: "b")
    erase("b")
    signIn("b", after: "c")
    XCTAssertNil(defaults.string(forKey: apiKey))

    defaults.set("key-b", forKey: apiKey)
    signIn(nil, after: "b")
    erase("b")
    signIn("b")
    XCTAssertNil(defaults.string(forKey: apiKey), "neither do keys that were put aside")
  }

  func testRetentionStaysWhenAnAccountIsDeleted() {
    signIn("a")
    defaults.set(0, forKey: .rewindRetentionDays)
    defaults.set(["Bank"], forKey: .rewindExcludedApps)
    erase("a")
    signIn("b", after: nil)
    XCTAssertEqual(defaults.object(forKey: .rewindRetentionDays) as? Int, 0)
    XCTAssertEqual(defaults.stringArray(forKey: .rewindExcludedApps), ["Bank"])
  }

  func testADeletedAccountLeavesNoServers() throws {
    signIn("a")
    let first = try writeOwnFiles()
    signIn("b", after: "a")
    let second = try writeOwnFiles()
    XCTAssertNotEqual(first.servers, second.servers)

    erase("b")
    XCTAssertFalse(exists(second.servers))
    XCTAssertFalse(exists(second.skill))
    XCTAssertTrue(exists(first.servers), "another account's servers stay")

    signIn("a")
    erase("a")
    XCTAssertFalse(exists(first.servers))
    XCTAssertTrue(exists(first.skill), "the shared folder also holds files that people put there themselves")
  }

  func testASharedFolderStaysWithItsFirstAccount() {
    XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: defaults), sharedFolder)
    signIn("a")
    XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: defaults), sharedFolder)
    signIn("b", after: "a")
    XCTAssertEqual(
      AccountSettings.folder(in: sharedFolder, defaults: defaults).path, sharedFolder.path + "/accounts/b")
    signIn("a", after: "b")
    XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: defaults), sharedFolder)
  }

  func testAnotherOmiAppLeavesTheSharedFolderToItsAccount() throws {
    signIn("a")
    let first = try writeOwnFiles()
    try withOtherApp { other, start in
      start(nil, "b")
      let folder = AccountSettings.folder(in: sharedFolder, defaults: other)
      XCTAssertEqual(folder.path, sharedFolder.path + "/accounts/b")
      XCTAssertFalse(exists(folder), "an account that is new here starts without files")
      AccountSettings.erase("b", defaults: other, sharedFolder: sharedFolder)
      XCTAssertTrue(exists(first.servers))
      XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: defaults), sharedFolder)
    }
  }

  func testAnAccountInAnotherOmiAppKeepsItsServersAndSkills() throws {
    let shared = try writeOwnFiles()
    try LocalMcpStore.upsertServer(
      "one", entry: ["url": "https://example.com", "headers": ["X-Key": "k"], "auth": ["refresh_token": "r"]],
      in: shared.servers)
    signIn("a", after: "a", otherAppsAccount: "b")
    try withOtherApp { other, start in
      start("b", "b")
      let folder = AccountSettings.folder(in: sharedFolder, defaults: other)
      XCTAssertEqual(folder.path, sharedFolder.path + "/accounts/b")
      let servers = folder.appendingPathComponent("mcp.json")
      let copy = try XCTUnwrap(LocalMcpStore.readAllServers(in: servers)["one"] as? [String: Any])
      XCTAssertEqual(copy["url"] as? String, "https://example.com")
      XCTAssertEqual(copy["headers"] as? [String: String], ["X-Key": "k"])
      XCTAssertNil(copy["auth"], "a sign-in that renews itself works in one file only")
      let original = LocalMcpStore.readAllServers(in: shared.servers)["one"] as? [String: Any]
      XCTAssertNotNil(original?["auth"])
      let mode = try FileManager.default.attributesOfItem(atPath: servers.path)[.posixPermissions] as? Int
      XCTAssertEqual(mode, 0o600)
      XCTAssertTrue(exists(folder.appendingPathComponent("skills/one/SKILL.md")))

      erase("a")
      XCTAssertFalse(exists(shared.servers))
      XCTAssertTrue(exists(servers), "a deletion in one app leaves the other app's account alone")
      try FileManager.default.removeItem(at: servers)
      start("b", "b")
      XCTAssertFalse(exists(servers), "the copy is made once")
    }
  }

  func testWhatTheFirstAccountAddsLaterStaysItsOwn() throws {
    let shared = try writeOwnFiles()
    try LocalMcpStore.upsertServer("before", entry: ["command": "one"], in: shared.servers)
    signIn("a", after: "a", otherAppsAccount: "b")
    try LocalMcpStore.upsertServer("later", entry: ["command": "two", "env": ["KEY": "a"]], in: shared.servers)
    let later = sharedFolder.appendingPathComponent("skills/later", isDirectory: true)
    try FileManager.default.createDirectory(at: later, withIntermediateDirectories: true)
    try withOtherApp { other, start in
      start("b", "b")
      let folder = AccountSettings.folder(in: sharedFolder, defaults: other)
      let servers = LocalMcpStore.readAllServers(in: folder.appendingPathComponent("mcp.json"))
      XCTAssertEqual(Array(servers.keys), ["before"])
      XCTAssertTrue(exists(folder.appendingPathComponent("skills/one")))
      XCTAssertFalse(exists(folder.appendingPathComponent("skills/later")))
    }
  }

  func testNoCopyIsMadeWithoutAnotherAccount() throws {
    _ = try writeOwnFiles()
    signIn("a", after: "a", otherAppsAccount: "a")
    XCTAssertFalse(exists(sharedFolder.appendingPathComponent("accounts")))
  }

  func testSomeoneNewIsNotGivenWhatTheOtherAppsAccountUsed() throws {
    let shared = try writeOwnFiles()
    signIn("x", otherAppsAccount: "b")
    XCTAssertEqual(
      AccountSettings.folder(in: sharedFolder, defaults: defaults).path, sharedFolder.path + "/accounts/x")
    XCTAssertFalse(exists(sharedFolder.appendingPathComponent("accounts")))
    try withOtherApp { other, start in
      start("b", "b")
      XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: other), sharedFolder)
      XCTAssertTrue(exists(shared.servers))
    }
  }

  func testSomeoneNewWaitsForTheOtherAppToNameItsAccount() throws {
    _ = try writeOwnFiles()
    signIn("x", otherAppsAccount: "")
    XCTAssertEqual(
      AccountSettings.folder(in: sharedFolder, defaults: defaults).path, sharedFolder.path + "/accounts/x")
    XCTAssertFalse(exists(sharedFolder.appendingPathComponent(".account")))
  }

  func testTheSamePersonInBothAppsKeepsTheFolder() throws {
    _ = try writeOwnFiles()
    signIn("x", otherAppsAccount: "x")
    XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: defaults), sharedFolder)
  }

  func testACopyThatFailedIsMadeAtTheNextStart() throws {
    _ = try writeOwnFiles()
    let accounts = sharedFolder.appendingPathComponent("accounts")
    try Data().write(to: accounts)
    signIn("a", after: "a", otherAppsAccount: "b")
    XCTAssertFalse(exists(sharedFolder.appendingPathComponent(".account")), "nobody is left without its files")
    XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: defaults), sharedFolder)

    try FileManager.default.removeItem(at: accounts)
    signIn("a", after: "a", otherAppsAccount: "b")
    XCTAssertTrue(exists(accounts.appendingPathComponent("b/skills/one/SKILL.md")))
    XCTAssertTrue(exists(sharedFolder.appendingPathComponent(".account")))
  }

  func testTheAccountOfTheOtherAppIsReadFromItsPreferences() {
    let user = DefaultsKey.authUserId.rawValue
    XCTAssertEqual(AccountSettings.account(of: [user: "b"], accountsThere: ["b", "c"]), "b")
    XCTAssertEqual(AccountSettings.account(of: [AccountSettings.holderKey: "b"], accountsThere: ["b", "c"]), "b")
    XCTAssertEqual(AccountSettings.account(of: [user: ""], accountsThere: ["c"]), "c", "signed out")
    XCTAssertEqual(AccountSettings.account(of: [:], accountsThere: ["b", "c"]), "")
  }

  func testKeysEnteredInAnOlderVersionStayWithTheirAccount() {
    signIn("a")
    defaults.set("key-a", forKey: apiKey)
    defaults.set("a", forKey: .byokOwnerUid)
    // An older version exchanges nothing, but binds the keys to who is signed in.
    defaults.set("key-b", forKey: apiKey)
    defaults.set("b", forKey: .byokOwnerUid)
    defaults.set("vault-a", forKey: vaultPath)

    signIn("b", after: "b")
    XCTAssertEqual(defaults.string(forKey: apiKey), "key-b")
    XCTAssertNil(defaults.string(forKey: vaultPath))
    signIn("a", after: "b")
    XCTAssertNil(defaults.string(forKey: apiKey), "a key of another account is never put in place")
    signIn("b", after: "a")
    XCTAssertEqual(defaults.string(forKey: apiKey), "key-b")
  }

  func testConnectionsOfTheMacEndBeforeTheNextAccountIsRecorded() {
    signIn("a")
    var recorded: [String?] = []
    let end = { recorded.append(self.defaults.string(forKey: AccountSettings.holderKey)) }
    signIn("a", after: "a", removeGrants: end)
    XCTAssertEqual(recorded, [], "the same person keeps them")
    signIn("b", after: "a", removeGrants: end)
    XCTAssertEqual(recorded, [""])
  }

  func testUnfinishedSetupDoesNotGoOnForAnotherAccount() {
    signIn("a")
    defaults.set("founder", forKey: .onboardingRole)
    defaults.set(4, forKey: "onboardingStep")
    signIn(nil, after: "a")
    signIn("a")
    XCTAssertEqual(defaults.string(forKey: .onboardingRole), "founder", "the same person goes on")
    signIn("b")
    XCTAssertNil(defaults.string(forKey: .onboardingRole))
    XCTAssertEqual(defaults.integer(forKey: "onboardingStep"), 0)
  }

  func testLinkedSkillsWorkInTheCopy() throws {
    let shared = try writeOwnFiles()
    let elsewhere = sharedFolder.appendingPathComponent("elsewhere/two", isDirectory: true)
    try FileManager.default.createDirectory(at: elsewhere, withIntermediateDirectories: true)
    try Data("two".utf8).write(to: elsewhere.appendingPathComponent("SKILL.md"))
    for (name, target) in ["sibling": "one", "outside": "../elsewhere/two", "broken": "none"] {
      try FileManager.default.createSymbolicLink(
        atPath: sharedFolder.appendingPathComponent("skills/\(name)").path, withDestinationPath: target)
    }
    signIn("a", after: "a", otherAppsAccount: "b")
    try withOtherApp { other, start in
      start("b", "b")
      let skills = AccountSettings.folder(in: sharedFolder, defaults: other).appendingPathComponent("skills")
      XCTAssertEqual(
        try Data(contentsOf: skills.appendingPathComponent("outside/SKILL.md")), Data("two".utf8))
      try Data("changed".utf8).write(to: skills.appendingPathComponent("sibling/SKILL.md"))
      XCTAssertEqual(
        try Data(contentsOf: skills.appendingPathComponent("one/SKILL.md")), Data("changed".utf8),
        "a link to another skill leads to its copy")
      XCTAssertEqual(try Data(contentsOf: shared.skill), Data("skill".utf8))
      XCTAssertEqual(
        try FileManager.default.contentsOfDirectory(atPath: skills.path).sorted(), ["one", "outside", "sibling"])
    }
  }

  func testAnAccountThatWasSignedOutKeepsItsSkillsToo() throws {
    let shared = try writeOwnFiles()
    try Data("{".utf8).write(to: shared.servers)
    signIn("a", after: "a", otherAppsAccount: "b")
    try withOtherApp { other, start in
      start(nil, "b")
      let folder = AccountSettings.folder(in: sharedFolder, defaults: other)
      XCTAssertTrue(exists(folder.appendingPathComponent("skills/one/SKILL.md")))
      XCTAssertFalse(exists(folder.appendingPathComponent("mcp.json")), "a file that can't be read is not copied")
    }
  }

  func testTheFolderIsNamedOnceAndCompletely() throws {
    let ownerFile = sharedFolder.appendingPathComponent(".account")
    signIn("a", installedApp: false)
    XCTAssertFalse(exists(ownerFile), "a development build does not name the account")
    XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: defaults), sharedFolder)

    signIn("a", after: "a")
    XCTAssertEqual(try String(contentsOf: ownerFile, encoding: .utf8), "a")
    try withOtherApp { _, start in start("b", "b") }
    XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: sharedFolder.path), [".account"])

    try Data("a\n".utf8).write(to: ownerFile)
    XCTAssertEqual(AccountSettings.folder(in: sharedFolder, defaults: defaults), sharedFolder, "edited by hand")
  }

  func testADeletedAccountLeavesNoKeysThatNameIt() {
    signIn("a")
    let history = "home-omi-device-account-history.user.a"
    defaults.set(true, forKey: history)
    for owner in ["a", "b"] { defaults.set(3, forKey: sourceCount(owner)) }
    erase("a")
    XCTAssertNil(defaults.object(forKey: sourceCount("a")))
    XCTAssertNil(defaults.object(forKey: history))
    XCTAssertEqual(defaults.integer(forKey: sourceCount("b")), 3)
    XCTAssertEqual(defaults.string(forKey: AccountSettings.holderKey), "")
  }

  func testAccountsWithLocalDataLeavesOutTheAnonymousFolder() throws {
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(suite, isDirectory: true)
    defer { try? FileManager.default.removeItem(at: root) }
    XCTAssertEqual(AccountSettings.accountsWithLocalData(root: root), [])
    for name in ["anonymous", ".hidden", "a"] {
      try FileManager.default.createDirectory(
        at: root.appendingPathComponent("users/\(name)", isDirectory: true), withIntermediateDirectories: true)
    }
    XCTAssertEqual(AccountSettings.accountsWithLocalData(root: root), ["a"])
  }

  @MainActor
  func testThePairedDeviceFollowsTheAccount() async {
    let center = NotificationCenter()
    signIn("a")
    defaults.set("pendant-a", forKey: .pairedDeviceId)
    let provider = DeviceProvider(
      bluetoothManager: ReliabilityBluetoothManager(), userDefaults: defaults, notificationCenter: center,
      connectionFactory: { device, generation in
        SessionConnectionDouble(device: device, sessionGeneration: generation)
      },
      storageDataChecker: { nil }, autoReconnectEnabled: false)
    let connect = Task { if let device = provider.pairedDevice { await provider.connect(to: device) } }
    await waitForBluetoothReliabilityCondition { provider.isConnected }

    signIn("b", after: "a")
    center.post(name: .accountSettingsDidChange, object: nil)
    await waitForBluetoothReliabilityCondition { provider.pairedDevice == nil && !provider.isConnected }
    await connect.value
    XCTAssertNil(defaults.string(forKey: .pairedDeviceId))
    XCTAssertFalse(provider.hasScheduledDisconnectNotification)

    signIn("a", after: "b")
    center.post(name: .accountSettingsDidChange, object: nil)
    await waitForBluetoothReliabilityCondition { provider.pairedDevice?.id == "pendant-a" }
  }

  @MainActor
  func testChatReadsTheWorkspaceThatIsStoredNow() {
    // omi-test-quality: shared-defaults -- integration: ChatProvider keeps the workspace in standard defaults
    let standard = UserDefaults.standard
    let original = standard.string(forKey: .aiChatWorkingDirectory)
    defer { standard.set(original, forKey: .aiChatWorkingDirectory) }
    let provider = ChatProvider()
    provider.workingDirectory = "/tmp/a"
    standard.set("/tmp/b", forKey: .aiChatWorkingDirectory)
    NotificationCenter.default.post(name: .runtimeOwnerDidChange, object: nil)
    XCTAssertNil(provider.workingDirectory, "the one that was in use ends with its session")
    XCTAssertEqual(provider.aiChatWorkingDirectory, "/tmp/b")
  }
}
