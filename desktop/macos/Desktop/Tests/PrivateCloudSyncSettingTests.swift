import XCTest
import os

@testable import Omi_Computer

@MainActor
final class PrivateCloudSyncSettingTests: XCTestCase {
  private struct Unavailable: Error {}

  func testWaitsForAuthoritativeReadBeforeAcceptingAnEdit() async throws {
    let setting = PrivateCloudSyncSetting()
    let (readStarted, signalReadStarted) = AsyncStream<Void>.makeStream()
    let (readResult, completeRead) = AsyncStream<Bool>.makeStream()
    let load = Task {
      await setting.load {
        signalReadStarted.yield(())
        var results = readResult.makeAsyncIterator()
        guard let value = await results.next() else { throw Unavailable() }
        return value
      }
    }
    var reads = readStarted.makeAsyncIterator()
    _ = await reads.next()
    XCTAssertEqual(setting.phase, .loading)

    await setting.save(
      false,
      write: { _ in XCTFail("An unread setting must not send a write") },
      read: { throw Unavailable() })
    completeRead.yield(false)
    await load.value
    XCTAssertEqual(setting.phase, .ready(false))
  }

  func testReloadWaitsUntilNewOwnerCanAuthorizeTheRead() async {
    let setting = PrivateCloudSyncSetting()
    let fence = EffectiveOwnerTransitionFence.shared
    let owner = OSAllocatedUnfairLock(initialState: "owner-a")
    let authority = RuntimeOwnerAuthorizationAuthority()
    XCTAssertNotNil(authority.capture(ownerID: "owner-a", expectedOwnerID: nil))
    let (changed, notifyOwnerChange) = AsyncStream<Void>.makeStream()
    let (allowed, allowTransitionToFinish) = AsyncStream<Void>.makeStream()
    let transition = Task {
      await fence.performEffectiveOwnerTransition(
        currentOwner: { owner.withLock { $0 } },
        plannedNextOwner: { _ in "owner-b" },
        beginAuthorizationRevocation: { _ in authority.beginTransition() },
        endAuthorizationRevocation: { authority.endTransition(ownerID: "owner-b") },
        quiescePreviousOwner: { _, _ in },
        prepareLocalStorageTransition: { _, _ in },
        transition: { owner.withLock { $0 = "owner-b" } },
        retargetLocalStorage: { _, _ in },
        ownerDidChange: {
          notifyOwnerChange.yield(())
          var permission = allowed.makeAsyncIterator()
          _ = await permission.next()
        })
    }
    var changes = changed.makeAsyncIterator()
    _ = await changes.next()
    XCTAssertNil(authority.capture(ownerID: "owner-b", expectedOwnerID: nil))

    let pendingLoad = Task {
      await setting.loadAfterOwnerTransition(capture: {
        guard let snapshot = authority.capture(ownerID: owner.withLock({ $0 }), expectedOwnerID: nil) else {
          throw Unavailable()
        }
        return snapshot
      }) { authorization in
        XCTAssertEqual(authorization.ownerID, "owner-b")
        return false
      }
    }
    await fence.waitUntilMutationIsPending()
    XCTAssertEqual(setting.phase, .loading)
    allowTransitionToFinish.yield(())
    await transition.value
    await pendingLoad.value
    XCTAssertEqual(setting.phase, .ready(false))
  }

  func testRefreshCannotReapplyOnDuringSaveAndReopeningReadsOff() async {
    let setting = PrivateCloudSyncSetting()
    await setting.load { true }

    let (writeStarted, signalWriteStarted) = AsyncStream<Bool>.makeStream()
    let (writeResult, completeWrite) = AsyncStream<Void>.makeStream()
    var stored = true
    let save = Task {
      await setting.save(
        false,
        write: { value in
          signalWriteStarted.yield(value)
          var results = writeResult.makeAsyncIterator()
          _ = await results.next()
          stored = value
        },
        read: {
          XCTFail("A confirmed write needs no read")
          return stored
        })
    }
    var writes = writeStarted.makeAsyncIterator()
    let pendingValue = await writes.next()
    XCTAssertEqual(pendingValue, false)
    XCTAssertEqual(setting.phase, .saving(false))

    await setting.load {
      XCTFail("A refresh during a write could read the old setting")
      return stored
    }
    await setting.save(
      true,
      write: { _ in XCTFail("No second write while saving") },
      read: { throw Unavailable() })

    completeWrite.yield(())
    await save.value
    XCTAssertEqual(setting.phase, .ready(false))
    await setting.load { stored }
    XCTAssertEqual(setting.phase, .ready(false))
  }

  func testLoadAndSaveFailuresCanBeRetried() async {
    let setting = PrivateCloudSyncSetting()
    await setting.load { throw Unavailable() }
    XCTAssertEqual(setting.phase, .loadFailed)

    await setting.load { true }
    await setting.save(false, write: { _ in throw Unavailable() }, read: { throw Unavailable() })
    XCTAssertEqual(setting.phase, .saveFailed(true))

    var attemptedValue: Bool?
    await setting.save(false, write: { attemptedValue = $0 }, read: { throw Unavailable() })
    XCTAssertEqual(attemptedValue, false)
    XCTAssertEqual(setting.phase, .ready(false))
  }

  func testChangeSavedWithoutAnAnswerIsReady() async {
    for value in [true, false] {
      let setting = PrivateCloudSyncSetting()
      var stored = !value
      await setting.load { stored }
      await setting.save(
        value,
        write: {
          stored = $0
          throw Unavailable()
        },
        read: { stored })
      XCTAssertEqual(setting.phase, .ready(value))
    }
  }

  func testUnsavedChangeShowsWhatTheServerHas() async {
    let setting = PrivateCloudSyncSetting()
    await setting.load { true }
    await setting.save(false, write: { _ in throw Unavailable() }, read: { true })
    XCTAssertEqual(setting.phase, .saveFailed(true))

    // Another device has turned it off since this one last asked.
    await setting.save(false, write: { _ in throw Unavailable() }, read: { false })
    XCTAssertEqual(setting.phase, .ready(false))
    await setting.save(true, write: { _ in throw Unavailable() }, read: { false })
    XCTAssertEqual(setting.phase, .saveFailed(false))
  }
}
