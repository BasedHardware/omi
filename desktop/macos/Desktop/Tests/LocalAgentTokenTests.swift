import Foundation
import XCTest

@testable import Omi_Computer

/// Each account has its own local agent token.
@MainActor
final class LocalAgentTokenTests: XCTestCase {
  private let fixture = RuntimeOwnerAuthorityTestFixture()
  private let items = SecretItems()

  /// An in-memory secret store.
  private final class SecretItems: @unchecked Sendable {
    private let lock = NSLock()
    private var values: [String: String] = [:]
    subscript(account: String) -> String? {
      get { lock.withLock { values[account] } }
      set { lock.withLock { values[account] = newValue } }
    }
  }

  override func setUp() async throws {
    let items = items
    DesktopKeychainStore.backendOverride = .keychain
    DesktopKeychainStore.keychainOperationsOverride = .init(
      readString: { _, account in items[account].map { .found($0) } ?? .missing },
      setString: { value, _, account in
        items[account] = value
        return true
      },
      delete: { _, account in items[account] = nil })
  }

  override func tearDown() async throws {
    DesktopKeychainStore.resetTestHooks()
    // omi-test-quality: shared-defaults -- integration: the token settings read the owner from standard defaults
    UserDefaults.standard.removeObject(forKey: AccountSettings.firstHolderKey)
    await fixture.restore()
  }

  func testEachAccountHasItsOwnToken() async throws {
    // omi-test-quality: shared-defaults -- integration: the token settings read the owner from standard defaults
    UserDefaults.standard.set("token-owner-a", forKey: AccountSettings.firstHolderKey)
    items["local-agent-api-token"] = "omi_local_earlier"

    await fixture.establish(authOwnerID: "token-owner-b")
    XCTAssertNil(LocalAgentAPISettings.storedToken(), "the earlier token has another owner")
    let tokenB = try LocalAgentAPISettings.ensureToken()

    await fixture.establish(authOwnerID: "token-owner-a")
    XCTAssertEqual(LocalAgentAPISettings.storedToken(), "omi_local_earlier", "an existing setup keeps working")
    XCTAssertNil(items["local-agent-api-token"])
    XCTAssertNotEqual(tokenB, "omi_local_earlier")

    await fixture.establish(authOwnerID: "token-owner-b")
    XCTAssertEqual(LocalAgentAPISettings.storedToken(), tokenB)

    await fixture.establish(authOwnerID: nil)
    XCTAssertNil(LocalAgentAPISettings.storedToken(), "nobody is signed in")
  }

  func testADeletedAccountLeavesNoToken() async throws {
    // omi-test-quality: shared-defaults -- integration: the token settings read the owner from standard defaults
    UserDefaults.standard.set("token-owner-a", forKey: AccountSettings.firstHolderKey)
    await fixture.establish(authOwnerID: "token-owner-b")
    let tokenB = try LocalAgentAPISettings.ensureToken()
    items["local-agent-api-token"] = "omi_local_earlier"

    LocalAgentAPISettings.forgetToken(of: "token-owner-a")
    XCTAssertNil(items["local-agent-api-token"], "the earlier token was this account's")
    XCTAssertEqual(LocalAgentAPISettings.storedToken(), tokenB)

    LocalAgentAPISettings.forgetToken(of: "token-owner-b")
    XCTAssertNil(LocalAgentAPISettings.storedToken())
  }
}
