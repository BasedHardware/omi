import OmiWAL
import XCTest

@testable import Omi_Computer

#if DEBUG
  /// Pendant audio stays on disk under the account that recorded it and is
  /// offered for upload only while that account is signed in.
  @MainActor
  final class WALOwnerStoresTests: XCTestCase {
    private var root = URL(fileURLWithPath: NSTemporaryDirectory())
    private let owners = RuntimeOwnerAuthorityTestFixture()

    override func setUp() async throws {
      root = FileManager.default.temporaryDirectory
        .appendingPathComponent("wal-owner-stores-\(UUID().uuidString)", isDirectory: true)
      try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }

    override func tearDown() async throws {
      await owners.restore()
      try? FileManager.default.removeItem(at: root)
    }

    func testARecordingStaysWithItsAccountAcrossAccountChanges() async throws {
      await owners.establish(authOwnerID: "wal-owner-a")
      let storeA = WALOwnerStores.store(for: "wal-owner-a", root: root)
      var uploads: [URL] = []
      storeA.uploadLocalFilesHandler = { url in
        uploads.append(url)
        return .queued(jobId: "job-a")
      }
      storeA.startRecording(device: "pendant", codec: "opus")
      storeA.addFrame(Data([1, 2, 3]))

      await owners.establish(authOwnerID: "wal-owner-b")
      let storeB = WALOwnerStores.store(for: "wal-owner-b", root: root)
      storeB.addFrame(Data([4, 5, 6]))
      storeA.stopRecording()
      await storeA.waitForFrameWriteForTesting()
      storeA.waitForWalMetadataWritesForTesting()

      let recorded = try XCTUnwrap(storeA.wals.first)
      let file = try XCTUnwrap(storeA.getWalFilePath(recorded))
      XCTAssertEqual(
        file.deletingLastPathComponent().path,
        root.appendingPathComponent("users/wal-owner-a/wals").path)
      XCTAssertTrue(FileManager.default.fileExists(atPath: file.path))
      XCTAssertTrue(storeB.wals.isEmpty)

      await storeA.syncToCloud()
      await storeB.syncToCloud()
      XCTAssertTrue(uploads.isEmpty, "only the signed-in account's recordings are uploaded")
      XCTAssertEqual(storeA.wals.first?.status, .miss)
      XCTAssertTrue(FileManager.default.fileExists(atPath: file.path))

      await owners.establish(authOwnerID: "wal-owner-a")
      XCTAssertTrue(WALOwnerStores.store(for: "wal-owner-a", root: root) === storeA)
      try await storeA.uploadWalToCloudForTesting(recorded)
      XCTAssertEqual(uploads, [file])
      XCTAssertEqual(storeA.wals.first?.status, .uploaded)
    }

    func testTheEarlierSharedFolderIsLeftAsItIs() async throws {
      let shared = root.appendingPathComponent("wals", isDirectory: true)
      try FileManager.default.createDirectory(at: shared, withIntermediateDirectories: true)
      let audio = shared.appendingPathComponent("audio_earlier.bin")
      try Data([7, 8, 9]).write(to: audio)
      let entry = WALEntry(
        timerStart: 1_700_000_000, codec: "opus", status: .miss, storage: .disk,
        filePath: audio.lastPathComponent, seconds: 60, device: "pendant", deviceModel: "Omi")
      let index = try JSONEncoder().encode(WALMetadata(wals: [entry]))
      try index.write(to: shared.appendingPathComponent("wals.json"))

      await owners.establish(authOwnerID: "wal-owner-a")
      let store = WALOwnerStores.store(for: "wal-owner-a", root: root)
      await store.syncToCloud()

      XCTAssertTrue(store.wals.isEmpty)
      XCTAssertEqual(try Data(contentsOf: audio), Data([7, 8, 9]))
      XCTAssertEqual(try Data(contentsOf: shared.appendingPathComponent("wals.json")), index)
    }

    func testNothingIsKeptWithoutAnAccount() async throws {
      for owner in [nil, "", "..", "a/b"] as [String?] {
        let store = WALOwnerStores.store(for: owner, root: root)
        store.startRecording(device: "pendant", codec: "opus")
        store.addFrame(Data([1]))
        store.stopRecording()
        XCTAssertFalse(store.acceptsRecordings)
        XCTAssertTrue(store.wals.isEmpty)
      }
      XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [])
    }
  }
#endif
