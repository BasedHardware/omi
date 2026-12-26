import XCTest

@testable import Omi_Computer

/// A Settings switch that is read again while its save runs must end on the person's last choice.
@MainActor
final class AccountSwitchSyncTests: XCTestCase {
  private final class Account {
    var value = true
    var reads = 0
    var writes: [Bool] = []
    var ownerID = "first"
  }

  /// Holds a request until the test lets it answer.
  private final class Gate: Sendable {
    private let (stream, continuation) = AsyncStream.makeStream(of: Void.self)
    func open() { continuation.finish() }
    func wait() async { for await _ in stream {} }
  }

  private func settle() async { for _ in 0..<20 { await Task.yield() } }

  func testAReadAskedForDuringASaveWaitsForIt() async throws {
    let account = Account()
    let sync = AccountSwitchSync(currentOwnerID: { "owner" })
    let gate = Gate()
    var shown = false
    sync.save { _ in
      await gate.wait()
      account.value = false
    }
    let load = Task {
      try await sync.load {
        account.reads += 1
        return account.value
      } apply: {
        shown = $0
      }
    }
    await settle()
    XCTAssertEqual(account.reads, 0, "The account still holds the old value while the save runs")

    shown = true
    gate.open()
    try await load.value
    XCTAssertFalse(shown)
    XCTAssertEqual(account.reads, 1)
  }

  func testAReadThatBeganBeforeATapIsThrownAwayAndRepeated() async throws {
    let account = Account()
    let sync = AccountSwitchSync(currentOwnerID: { "owner" })
    let gate = Gate()
    var applied: [Bool] = []
    let load = Task {
      try await sync.load {
        let answer = account.value
        account.reads += 1
        if account.reads == 1 { await gate.wait() }
        return answer
      } apply: {
        applied.append($0)
      }
    }
    await settle()
    XCTAssertEqual(account.reads, 1)

    await sync.save { _ in account.value = false }.value
    gate.open()
    try await load.value
    XCTAssertEqual(applied, [false], "The answer from before the save must never be applied")
  }

  func testTapsAreWrittenInOrderAndOnlyTheLastOwnsTheSwitch() async {
    let account = Account()
    let sync = AccountSwitchSync(currentOwnerID: { "owner" })
    let gate = Gate()
    var latest: [Bool] = []
    sync.save { isLatest in
      await gate.wait()
      account.writes.append(false)
      latest.append(isLatest())
    }
    let second = sync.save { isLatest in
      account.writes.append(true)
      latest.append(isLatest())
    }
    await settle()
    XCTAssertEqual(account.writes, [])
    gate.open()
    await second.value
    XCTAssertEqual(account.writes, [false, true])
    XCTAssertEqual(latest, [false, true])
  }

  func testAWaitingTapIsNotWrittenToTheNextAccount() async {
    let account = Account()
    let sync = AccountSwitchSync(currentOwnerID: { account.ownerID })
    let gate = Gate()
    sync.save { _ in await gate.wait() }
    let second = sync.save { _ in account.writes.append(true) }
    account.ownerID = "second"
    gate.open()
    await second.value
    XCTAssertEqual(account.writes, [])
  }

  func testAnAnswerForThePreviousAccountIsNeverApplied() async {
    let account = Account()
    let sync = AccountSwitchSync(currentOwnerID: { account.ownerID })
    let gate = Gate()
    var applied: [Bool] = []
    let load = Task {
      try await sync.load {
        account.reads += 1
        await gate.wait()
        return true
      } apply: {
        applied.append($0)
      }
    }
    await settle()
    XCTAssertEqual(account.reads, 1)
    account.ownerID = "second"
    gate.open()
    let result = await load.result
    XCTAssertThrowsError(try result.get())
    XCTAssertEqual(applied, [])
  }

  func testTheNextAccountDoesNotWaitForASaveOfThePreviousOne() async throws {
    let account = Account()
    let sync = AccountSwitchSync(currentOwnerID: { account.ownerID })
    let gate = Gate()
    let old = sync.save { _ in await gate.wait() }
    await settle()

    account.ownerID = "second"
    var applied: [Bool] = []
    try await sync.load {
      false
    } apply: {
      applied.append($0)
    }
    XCTAssertEqual(applied, [false])

    // Its own save still holds back its own read, also once the old save has ended.
    let ownGate = Gate()
    sync.save { _ in
      await ownGate.wait()
      account.value = false
    }
    gate.open()
    await old.value
    let load = Task {
      try await sync.load {
        account.value
      } apply: {
        applied.append($0)
      }
    }
    await settle()
    XCTAssertEqual(applied, [false])
    ownGate.open()
    try await load.value
    XCTAssertEqual(applied, [false, false])
  }
}
