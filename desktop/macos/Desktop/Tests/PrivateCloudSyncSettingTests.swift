import XCTest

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

    await setting.save(false) { _ in XCTFail("An unread setting must not send a write") }
    completeRead.yield(false)
    await load.value
    XCTAssertEqual(setting.phase, .ready(false))
  }

  func testRefreshCannotReapplyOnDuringSaveAndReopeningReadsOff() async {
    let setting = PrivateCloudSyncSetting()
    await setting.load { true }

    let (writeStarted, signalWriteStarted) = AsyncStream<Bool>.makeStream()
    let (writeResult, completeWrite) = AsyncStream<Void>.makeStream()
    var stored = true
    let save = Task {
      await setting.save(false) { value in
        signalWriteStarted.yield(value)
        var results = writeResult.makeAsyncIterator()
        _ = await results.next()
        stored = value
      }
    }
    var writes = writeStarted.makeAsyncIterator()
    let pendingValue = await writes.next()
    XCTAssertEqual(pendingValue, false)
    XCTAssertEqual(setting.phase, .saving(false))

    await setting.load {
      XCTFail("A refresh during a write could read the old setting")
      return stored
    }
    await setting.save(true) { _ in XCTFail("No second write while saving") }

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
    await setting.save(false) { _ in throw Unavailable() }
    XCTAssertEqual(setting.phase, .saveFailed(true))

    var attemptedValue: Bool?
    await setting.save(false) { attemptedValue = $0 }
    XCTAssertEqual(attemptedValue, false)
    XCTAssertEqual(setting.phase, .ready(false))
  }
}
