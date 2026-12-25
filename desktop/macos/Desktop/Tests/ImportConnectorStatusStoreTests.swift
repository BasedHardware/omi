import Combine
import XCTest

@testable import Omi_Computer

@MainActor
final class ImportConnectorStatusStoreTests: XCTestCase {
  func testSuccessfulZeroCountImportStaysConnectedAcrossStoreReloads() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "email" }) else {
      XCTFail("email connector is not registered")
      return
    }
    let syncedAt = Date(timeIntervalSince1970: 1_700_000_000)
    let store = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user")

    store.markSynced(
      connectorID: "email",
      sourceCount: 0,
      memoryCount: 0,
      lastDeltaCount: 0,
      syncedAt: syncedAt)

    let immediate = store.snapshot(for: connector)
    let reloaded = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user").snapshot(
      for: connector)

    XCTAssertTrue(immediate.isConnected)
    XCTAssertEqual(immediate.actionTitle, "Sync now")
    XCTAssertEqual(immediate.primaryText, "0 emails")
    XCTAssertTrue(reloaded.isConnected)
    XCTAssertEqual(reloaded.primaryText, "0 emails")
  }

  func testLocalFilesStartNotConnectedWithoutSuccessfulScan() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "local-files" }) else {
      XCTFail("local-files connector is not registered")
      return
    }
    let snapshot = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user").snapshot(
      for: connector)

    XCTAssertFalse(snapshot.isConnected)
    XCTAssertEqual(snapshot.actionTitle, "Connect")
    XCTAssertEqual(snapshot.primaryText, "Not connected")
  }

  func testSuccessfulZeroFileScanStaysConnectedAcrossStoreReloads() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "local-files" }) else {
      XCTFail("local-files connector is not registered")
      return
    }
    let syncedAt = Date(timeIntervalSince1970: 1_700_000_000)
    let store = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user")

    store.markSynced(
      connectorID: "local-files",
      sourceCount: 0,
      memoryCount: nil,
      lastDeltaCount: 0,
      availabilityText: "On-device index",
      syncedAt: syncedAt)

    let immediate = store.snapshot(for: connector)
    let reloaded = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user").snapshot(
      for: connector)

    XCTAssertTrue(immediate.isConnected)
    XCTAssertEqual(immediate.actionTitle, "Sync now")
    XCTAssertEqual(immediate.primaryText, "0 files indexed")
    XCTAssertTrue(reloaded.isConnected)
    XCTAssertEqual(reloaded.primaryText, "0 files indexed")
  }

  func testAvailabilityTextAloneDoesNotMarkConnectorConnected() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "apple-notes" }) else {
      XCTFail("apple-notes connector is not registered")
      return
    }
    defaults.set(
      "Private notes accessible",
      forKey: ScopedDefaultsKey.importConnectorAvailabilityText(connectorID: "apple-notes")
    )

    let store = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user")
    let snapshot = store.snapshot(for: connector)
    let reloaded = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user").snapshot(
      for: connector)

    XCTAssertFalse(snapshot.isConnected)
    XCTAssertFalse(reloaded.isConnected)
  }

  func testPersistedAppleNotesSyncDoesNotProveCurrentAccess() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    let store = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user")
    guard let connector = ImportConnector.all.first(where: { $0.id == "apple-notes" }) else {
      XCTFail("apple-notes connector is not registered")
      return
    }

    store.markSynced(connectorID: "apple-notes", sourceCount: 1)
    XCTAssertTrue(store.snapshot(for: connector).isConnected)

    store.setSessionUserID("other-user")
    store.setSessionUserID("test-user")

    XCTAssertFalse(store.snapshot(for: connector).isConnected)
  }

  func testPositiveCountWithoutSuccessfulSyncDoesNotMarkConnectorConnected() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "calendar" }) else {
      XCTFail("calendar connector is not registered")
      return
    }

    defaults.set(3, forKey: ScopedDefaultsKey.importConnectorSourceCount(connectorID: "calendar"))
    let snapshot = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user").snapshot(
      for: connector)

    XCTAssertFalse(snapshot.isConnected)
    XCTAssertEqual(snapshot.actionTitle, "Connect")
  }

  func testLegacyManualImportCountStillMarksConnectorConnected() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "chatgpt" }) else {
      XCTFail("chatgpt connector is not registered")
      return
    }

    defaults.set(4, forKey: DefaultsKey.onboardingChatGPTImportedMemories)
    let snapshot = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user").snapshot(
      for: connector)

    XCTAssertTrue(snapshot.isConnected)
    XCTAssertEqual(snapshot.actionTitle, "Update")
  }

  func testConnectorMetricsAreScopedToTheSignedInAccount() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "email" }) else {
      XCTFail("email connector is not registered")
      return
    }

    let userAStore = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "user-a")
    userAStore.markSynced(connectorID: "email", sourceCount: 12)

    let userBStore = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "user-b")
    XCTAssertFalse(userBStore.snapshot(for: connector).isConnected)

    let reloadedUserAStore = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "user-a")
    XCTAssertTrue(reloadedUserAStore.snapshot(for: connector).isConnected)
    XCTAssertEqual(reloadedUserAStore.snapshot(for: connector).primaryText, "12 emails")
  }

  func testMarkDisconnectedClearsPersistedCalendarConnectionMetrics() {
    let testDefaults = makeDefaults()
    let defaults = testDefaults.defaults
    defer { defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "calendar" }) else {
      XCTFail("calendar connector is not registered")
      return
    }
    let store = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user")
    var didEmitSync = false
    let cancellable = store.connectorDidSync.sink { _ in didEmitSync = true }
    store.markSynced(
      connectorID: "calendar",
      sourceCount: 178,
      memoryCount: 192,
      lastDeltaCount: 178
    )
    didEmitSync = false

    store.markDisconnected(connectorID: "calendar")

    let immediate = store.snapshot(for: connector)
    let reloaded = ImportConnectorStatusStore(defaults: defaults, sessionUserID: "test-user").snapshot(
      for: connector)
    XCTAssertFalse(immediate.isConnected)
    XCTAssertEqual(immediate.actionTitle, "Connect")
    XCTAssertEqual(immediate.primaryText, "Not connected")
    XCTAssertFalse(reloaded.isConnected)
    XCTAssertEqual(reloaded.primaryText, "Not connected")
    XCTAssertFalse(didEmitSync, "disconnect must not masquerade as a successful sync")
    _ = cancellable
  }

  func testCalendarThatSyncedOnceNeedsReconnectWhenItsSignInDied() async {
    let testDefaults = makeDefaults()
    defer { testDefaults.defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "calendar" }) else {
      XCTFail("calendar connector is not registered")
      return
    }
    var answer: ConnectionStatus? = .needsAttention(action: "Reconnect")
    let store = ImportConnectorStatusStore(
      defaults: testDefaults.defaults,
      sessionUserID: "test-user",
      readServerStatus: { $0 == "calendar" ? answer : nil })
    store.markSynced(connectorID: "calendar", sourceCount: 12)
    XCTAssertEqual(store.snapshot(for: connector).status, .connected)

    await store.refreshServerStatuses()
    XCTAssertEqual(store.snapshot(for: connector).status, .needsAttention(action: "Reconnect"))
    XCTAssertEqual(store.snapshot(for: connector).actionTitle, "Reconnect")
    XCTAssertTrue(store.hasEverSynced(connectorID: "calendar"))

    // Signed in again, for example on the phone.
    answer = nil
    await store.refreshServerStatuses()
    XCTAssertEqual(store.snapshot(for: connector).status, .connected)
    XCTAssertEqual(store.snapshot(for: connector).actionTitle, "Sync now")
  }

  func testStatusReadOvertakenByAFreshSyncIsIgnored() async {
    let testDefaults = makeDefaults()
    defer { testDefaults.defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "calendar" }) else {
      XCTFail("calendar connector is not registered")
      return
    }
    var duringRead: () -> Void = {}
    let store = ImportConnectorStatusStore(
      defaults: testDefaults.defaults,
      sessionUserID: "test-user",
      readServerStatus: { _ in
        duringRead()
        return .needsAttention(action: "Reconnect")
      })
    duringRead = { store.markSynced(connectorID: "calendar", sourceCount: 12) }

    await store.refreshServerStatuses()

    XCTAssertEqual(store.snapshot(for: connector).status, .connected)
  }

  func testFailedStatusReadKeepsTheLastKnownStatus() async {
    let testDefaults = makeDefaults()
    defer { testDefaults.defaults.removePersistentDomain(forName: testDefaults.suiteName) }
    guard let connector = ImportConnector.all.first(where: { $0.id == "x" }) else {
      XCTFail("x connector is not registered")
      return
    }
    var isOffline = false
    let store = ImportConnectorStatusStore(
      defaults: testDefaults.defaults,
      sessionUserID: "test-user",
      readServerStatus: { connectorID in
        if isOffline { throw URLError(.notConnectedToInternet) }
        return connectorID == "x" ? .notConnected : nil
      })
    store.markSynced(connectorID: "x", sourceCount: 3)
    await store.refreshServerStatuses()
    XCTAssertEqual(store.snapshot(for: connector).status, .notConnected)

    isOffline = true
    await store.refreshServerStatuses()
    XCTAssertEqual(store.snapshot(for: connector).status, .notConnected)
  }

  func testCalendarDisconnectRemainsAvailableForBackendGrantWithoutLocalSync() {
    XCTAssertTrue(
      ImportConnectorSheet.shouldShowCalendarDisconnect(
        localSyncConnected: false,
        backendGrantConnected: true))
    XCTAssertTrue(
      ImportConnectorSheet.shouldShowCalendarDisconnect(
        localSyncConnected: true,
        backendGrantConnected: false))
    XCTAssertFalse(
      ImportConnectorSheet.shouldShowCalendarDisconnect(
        localSyncConnected: false,
        backendGrantConnected: false))
  }

  private func makeDefaults() -> (defaults: UserDefaults, suiteName: String) {
    let suiteName = "ImportConnectorStatusStoreTests.\(UUID().uuidString)"
    guard let defaults = UserDefaults(suiteName: suiteName) else {
      XCTFail("could not create isolated UserDefaults suite")
      return (UserDefaults.standard, suiteName)
    }
    return (defaults, suiteName)
  }
}
