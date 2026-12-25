import XCTest

@testable import Omi_Computer

@MainActor
final class SettingsSyncOrderingTests: XCTestCase {
  private struct Unavailable: Error {}
  private var originalEnabled = false
  private var originalHold: Any?

  override func setUp() async throws {
    originalEnabled = AssistantSettings.shared.screenAnalysisEnabled
    originalHold = UserDefaults.standard.object(forKey: .screenAnalysisHeldOffByUser)
  }

  override func tearDown() async throws {
    AssistantSettings.shared.screenAnalysisEnabled = originalEnabled
    // omi-test-quality: shared-defaults -- integration: restore the real capture preference owner after each test
    if let originalHold {
      UserDefaults.standard.set(originalHold, forKey: .screenAnalysisHeldOffByUser)
    } else {
      UserDefaults.standard.removeObject(forKey: .screenAnalysisHeldOffByUser)
    }
  }

  private final class Owner {
    var id = "capture-owner-a"
    let authority = RuntimeOwnerAuthorizationAuthority()
    func transition(to id: String) {
      authority.beginTransition()
      self.id = id
      authority.endTransition(ownerID: id)
    }
  }

  private func manager(
    owner: Owner = Owner(),
    read: @escaping (RuntimeOwnerAuthorizationSnapshot) async throws -> AssistantSettingsResponse,
    write:
      @escaping (AssistantSettingsResponse, RuntimeOwnerAuthorizationSnapshot) async throws -> AssistantSettingsResponse =
      { value, _ in value }
  ) -> SettingsSyncManager {
    SettingsSyncManager(
      captureAuthorization: { owner.authority.capture(ownerID: owner.id, expectedOwnerID: nil) },
      authorizationIsCurrent: { owner.authority.isCurrent($0, ownerID: owner.id) },
      readSettings: read, writeSettings: write, refreshVoice: {})
  }

  func testAnAppExcludedFromMemoriesSurvivesTheNextPull() async {
    let originalApps = MemoryAssistantSettings.shared.excludedApps
    defer { MemoryAssistantSettings.shared.excludedApps = originalApps }
    MemoryAssistantSettings.shared.excludedApps = ["Notes"]
    var account = ["Notes"]
    let sync = manager(
      read: { _ in AssistantSettingsResponse(memory: MemorySettingsResponse(excludedApps: account)) },
      write: { value, _ in
        XCTAssertNil(value.memory?.enabled)
        if let apps = value.memory?.excludedApps { account = apps }
        return value
      })

    await sync.setMemoryExtractionExcluded(true, app: "Bank")?.value
    await sync.syncFromServer()
    XCTAssertEqual(MemoryAssistantSettings.shared.excludedApps, ["Bank", "Notes"])

    await sync.setMemoryExtractionExcluded(false, app: "Notes")?.value
    await sync.syncFromServer()
    XCTAssertEqual(MemoryAssistantSettings.shared.excludedApps, ["Bank"])
  }

  func testTaskAppsAndBrowserKeywordsReachTheAccount() async {
    let settings = TaskAssistantSettings.shared
    let (apps, keywords) = (settings.allowedApps, settings.browserKeywords)
    defer {
      settings.allowedApps = apps
      settings.browserKeywords = keywords
    }
    var sent: [TaskSettingsResponse] = []
    let sync = manager(
      read: { _ in throw Unavailable() },
      write: { value, _ in
        if let task = value.task { sent.append(task) }
        return value
      })

    await sync.setTaskExtractionAllowed(true, app: "Fixture App")?.value
    await sync.setBrowserKeyword("fixture keyword", listed: true)?.value
    XCTAssertEqual(sent.first?.allowedApps?.contains("Fixture App"), true)
    XCTAssertNil(sent.first?.browserKeywords)
    XCTAssertEqual(sent.last?.browserKeywords?.contains("fixture keyword"), true)
    XCTAssertNil(sent.last?.allowedApps)
  }

  func testLateReadCannotUndoEitherExplicitCaptureChoice() async {
    for enabled in [true, false] {
      let (started, signalStarted) = AsyncStream<Void>.makeStream()
      let (response, complete) = AsyncStream<Bool>.makeStream()
      let sync = manager { _ in
        signalStarted.yield(())
        var replies = response.makeAsyncIterator()
        guard let value = await replies.next() else { throw Unavailable() }
        return SettingsSyncManager.screenAnalysisEnabledUpdate(value)
      }
      sync.setUserScreenAnalysisEnabled(!enabled, push: false)
      let read = Task { await sync.syncFromServer() }
      var starts = started.makeAsyncIterator()
      _ = await starts.next()
      sync.setUserScreenAnalysisEnabled(enabled, push: false)
      complete.yield(!enabled)
      await read.value
      XCTAssertEqual(AssistantSettings.shared.screenAnalysisEnabled, enabled)
      XCTAssertEqual(sync.isScreenAnalysisHeldOffByUser, !enabled)
    }
  }

  func testReadStartedDuringPatchCannotApplyOldValueEvenAfterWriteCompletes() async {
    let (writeStarted, signalWrite) = AsyncStream<Void>.makeStream()
    let (writeAllowed, allowWrite) = AsyncStream<Void>.makeStream()
    let (readStarted, signalRead) = AsyncStream<Void>.makeStream()
    let (readAllowed, allowRead) = AsyncStream<Void>.makeStream()
    var firstRead = true
    let sync = manager(
      read: { _ in
        if firstRead {
          firstRead = false
          signalRead.yield(())
          var replies = readAllowed.makeAsyncIterator()
          _ = await replies.next()
        }
        return SettingsSyncManager.screenAnalysisEnabledUpdate(false)
      },
      write: { value, _ in
        signalWrite.yield(())
        var permission = writeAllowed.makeAsyncIterator()
        _ = await permission.next()
        return value
      })
    sync.setUserScreenAnalysisEnabled(true, push: false)
    let write = sync.pushPartialUpdate(SettingsSyncManager.screenAnalysisEnabledUpdate(true))
    var writes = writeStarted.makeAsyncIterator()
    _ = await writes.next()
    let read = Task { await sync.syncFromServer() }
    var reads = readStarted.makeAsyncIterator()
    _ = await reads.next()
    allowWrite.yield(())
    await write?.value
    allowRead.yield(())
    await read.value
    XCTAssertTrue(AssistantSettings.shared.screenAnalysisEnabled)
    // A genuinely later account-side Off still wins once the write has settled.
    await sync.syncFromServer()
    XCTAssertFalse(AssistantSettings.shared.screenAnalysisEnabled)
    XCTAssertFalse(sync.isScreenAnalysisHeldOffByUser)
  }

  func testOldOwnerAndSameOwnerNewSessionCannotHydrateSettings() async {
    for newID in ["capture-owner-b", "capture-owner-a"] {
      let owner = Owner()
      let (started, signalStarted) = AsyncStream<Void>.makeStream()
      let (allowed, allowRead) = AsyncStream<Void>.makeStream()
      let sync = manager(owner: owner) { _ in
        signalStarted.yield(())
        var replies = allowed.makeAsyncIterator()
        _ = await replies.next()
        return SettingsSyncManager.screenAnalysisEnabledUpdate(false)
      }
      sync.setUserScreenAnalysisEnabled(true, push: false)
      let read = Task { await sync.syncFromServer() }
      var starts = started.makeAsyncIterator()
      _ = await starts.next()
      owner.transition(to: newID)
      allowRead.yield(())
      await read.value
      XCTAssertTrue(AssistantSettings.shared.screenAnalysisEnabled)
    }
  }

  func testFailedPushPreservesLocalIntentAndDoesNotBlockFreshReads() async {
    let sync = manager(
      read: { _ in SettingsSyncManager.screenAnalysisEnabledUpdate(false) },
      write: { _, _ in throw Unavailable() })
    for enabled in [false, true] {
      sync.setUserScreenAnalysisEnabled(enabled, push: false)
      await sync.pushPartialUpdate(SettingsSyncManager.screenAnalysisEnabledUpdate(enabled))?.value
      XCTAssertEqual(AssistantSettings.shared.screenAnalysisEnabled, enabled)
      XCTAssertEqual(sync.isScreenAnalysisHeldOffByUser, !enabled)
    }
    await sync.syncFromServer()
    XCTAssertFalse(AssistantSettings.shared.screenAnalysisEnabled)
    XCTAssertFalse(sync.isScreenAnalysisHeldOffByUser)
  }

  /// Turning a notification switch off while offline used to last until the next pull.
  func testAChoiceTheServerNeverGotSurvivesPullsAndIsSentAgain() async {
    let owner = Owner()
    owner.id = "unsent-settings-\(UUID().uuidString)"
    let originalMemory = MemoryAssistantSettings.shared.notificationsEnabled
    let originalTask = TaskAssistantSettings.shared.notificationsEnabled
    defer {
      MemoryAssistantSettings.shared.notificationsEnabled = originalMemory
      TaskAssistantSettings.shared.notificationsEnabled = originalTask
    }
    var offline = true
    var server = AssistantSettingsResponse(
      task: TaskSettingsResponse(notificationsEnabled: false),
      memory: MemorySettingsResponse(notificationsEnabled: true))
    let sync = manager(
      owner: owner, read: { _ in server },
      write: { value, _ in
        if offline { throw Unavailable() }
        XCTAssertNil(value.task, "only the changed field goes out")
        server.memory?.notificationsEnabled = value.memory?.notificationsEnabled
        return value
      })
    MemoryAssistantSettings.shared.notificationsEnabled = false
    TaskAssistantSettings.shared.notificationsEnabled = true
    await sync.pushPartialUpdate(
      AssistantSettingsResponse(memory: MemorySettingsResponse(notificationsEnabled: false)))?.value

    await sync.syncFromServer()
    XCTAssertFalse(MemoryAssistantSettings.shared.notificationsEnabled)
    XCTAssertFalse(TaskAssistantSettings.shared.notificationsEnabled, "other fields still follow the server")

    offline = false
    await sync.syncFromServer()
    XCTAssertEqual(server.memory?.notificationsEnabled, false)
    XCTAssertFalse(MemoryAssistantSettings.shared.notificationsEnabled)

    server.memory?.notificationsEnabled = true
    await sync.syncFromServer()
    XCTAssertTrue(MemoryAssistantSettings.shared.notificationsEnabled, "once sent, the server leads again")
  }

  func testNewerCaptureChoiceWaitsForInFlightPatchAndOwnsFinalServerState() async {
    for finalChoice in [false, true] {
      let (started, signalStarted) = AsyncStream<Void>.makeStream()
      let (allowed, allowWrite) = AsyncStream<Void>.makeStream()
      var serverValue: Bool?
      var writes: [Bool] = []
      let sync = manager(
        read: { _ in SettingsSyncManager.screenAnalysisEnabledUpdate(serverValue ?? false) },
        write: { value, _ in
          let choice = value.shared?.screenAnalysisEnabled ?? false
          writes.append(choice)
          if writes.count == 1 {
            signalStarted.yield(())
            var permission = allowed.makeAsyncIterator()
            _ = await permission.next()
          }
          serverValue = choice
          return value
        })
      sync.setUserScreenAnalysisEnabled(!finalChoice, push: false)
      let first = sync.pushPartialUpdate(SettingsSyncManager.screenAnalysisEnabledUpdate(!finalChoice))
      var starts = started.makeAsyncIterator()
      _ = await starts.next()
      sync.setUserScreenAnalysisEnabled(finalChoice, push: false)
      let queued = sync.pushPartialUpdate(SettingsSyncManager.screenAnalysisEnabledUpdate(finalChoice))
      allowWrite.yield(())
      await first?.value
      await queued?.value
      XCTAssertEqual(writes, [!finalChoice, finalChoice])
      XCTAssertEqual(serverValue, finalChoice)
      await sync.syncFromServer()
      XCTAssertEqual(AssistantSettings.shared.screenAnalysisEnabled, finalChoice)
      XCTAssertEqual(sync.isScreenAnalysisHeldOffByUser, !finalChoice)
    }
  }

  func testQueuedCaptureWriteCannotCrossOwnerTransition() async {
    let owner = Owner()
    let (started, signalStarted) = AsyncStream<Void>.makeStream()
    let (allowed, allowWrite) = AsyncStream<Void>.makeStream()
    var writes: [Bool] = []
    let sync = manager(
      owner: owner, read: { _ in AssistantSettingsResponse() },
      write: { value, authorization in
        XCTAssertEqual(authorization.ownerID, "capture-owner-a")
        writes.append(value.shared?.screenAnalysisEnabled ?? false)
        signalStarted.yield(())
        var permission = allowed.makeAsyncIterator()
        _ = await permission.next()
        return value
      })
    let first = sync.pushPartialUpdate(SettingsSyncManager.screenAnalysisEnabledUpdate(true))
    var starts = started.makeAsyncIterator()
    _ = await starts.next()
    let queued = sync.pushPartialUpdate(SettingsSyncManager.screenAnalysisEnabledUpdate(false))
    owner.transition(to: "capture-owner-b")
    allowWrite.yield(())
    await first?.value
    await queued?.value
    XCTAssertEqual(writes, [true])
  }
}
