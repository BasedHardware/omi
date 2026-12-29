import OmiWAL
import XCTest

@testable import Omi_Computer

/// Pendant audio is uploaded, and deleted, only for the account stored with it.
@MainActor
final class PendantAudioOwnerTests: XCTestCase {
  private let alice = "pendant-alice"
  private let bob = "pendant-bob"
  private var root = FileManager.default.temporaryDirectory
  private var owner: RuntimeOwnerAuthorityTestFixture?
  private var uploads: [String] = []

  override func setUp() async throws {
    root = FileManager.default.temporaryDirectory
      .appendingPathComponent("pendant-audio-owner-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: audio, withIntermediateDirectories: true)
    AccountCutoverControlManager.shared.resetForTesting()
    AccountCutoverControlManager.shared.apply(.legacyDefault)
    owner = RuntimeOwnerAuthorityTestFixture()
    await owner?.establish(authOwnerID: alice)
  }

  override func tearDown() async throws {
    await owner?.restore()
    AccountCutoverControlManager.shared.resetForTesting()
    try? FileManager.default.removeItem(at: root)
  }

  func testAudioWithoutAnOwnerIsNeitherUploadedNorDeleted() async throws {
    let service = try makeService(owners: [nil, nil])

    await syncAndWaitForMetadata(service)
    try await deleteAccount(alice)

    XCTAssertEqual(uploads, [])
    XCTAssertTrue(service.wals.isEmpty)
    XCTAssertEqual(try filesOnDisk(), ["0.bin", "1.bin"])
  }

  func testOwnedAudioIsUploadedAndDeletedOnlyForItsOwner() async throws {
    let service = try makeService(owners: [alice, bob, nil])

    await syncAndWaitForMetadata(service)
    try await deleteAccount(alice)

    XCTAssertEqual(uploads, ["0.bin"])
    XCTAssertEqual(service.wals.map(\.status), [.synced])
    XCTAssertEqual(try filesOnDisk(), ["1.bin", "2.bin"])
  }

  func testAccountChangeStopsTheRemainingUploads() async throws {
    let service = try makeService(owners: [alice, alice])
    let upload = try XCTUnwrap(service.uploadLocalFilesHandler)
    service.uploadLocalFilesHandler = { [owner, bob] url in
      await owner?.establish(authOwnerID: bob)
      return try await upload(url)
    }

    await syncAndWaitForMetadata(service)

    XCTAssertEqual(uploads, ["0.bin"])
    XCTAssertEqual(service.wals.last?.status, .miss)
  }

  func testNewAudioKeepsItsAccountUnlessTheAccountChanged() async throws {
    let service = try makeService(owners: [])
    service.startRecording(device: "pendant", codec: "opus")
    service.addFrame(Data([1]))
    service.createWalFromCurrentFramesForTesting()
    service.addFrame(Data([2]))
    await owner?.establish(authOwnerID: bob)
    service.addFrame(Data([3]))
    service.stopRecording()
    await service.waitForFrameWriteForTesting()

    XCTAssertEqual(service.ownerID, alice)
    XCTAssertEqual(service.wals.count, 2)
    let files = try service.wals.map { try XCTUnwrap(service.getWalFilePath($0)) }
    XCTAssertEqual(
      try files.map { try Data(contentsOf: $0) }, [Data([1]), Data([2])].map { WALService.encodeFrames([$0]) })
    XCTAssertTrue(WALOwnerStores.store(for: bob, root: root).wals.isEmpty)
  }

  // MARK: - Helpers

  private var audio: URL { root.appendingPathComponent("wals", isDirectory: true) }

  private func filesOnDisk() throws -> [String] {
    let files = try XCTUnwrap(FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil))
    return files.compactMap { ($0 as? URL)?.lastPathComponent }.filter { $0.hasSuffix(".bin") }.sorted()
  }

  private func syncAndWaitForMetadata(_ service: WALService) async {
    await service.syncToCloud()
    // Upload completion queues an atomic metadata replacement in the directory we delete.
    service.waitForWalMetadataWritesForTesting()
  }

  private func deleteAccount(_ id: String) async throws {
    try await RewindDatabase.shared.applyAcceptedAccountDeletionLocalDataPolicy(
      ownerID: id, accepted: true, profileRoot: root, includeLegacyStorage: false)
  }

  private func makeService(owners: [String?]) throws -> WALService {
    for account in [alice, bob, nil] {
      let directory = account.flatMap { WALOwnerStores.directory(for: $0, root: root) } ?? audio
      try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
      let entries = try owners.enumerated().filter { $0.element == account }.map { index, _ in
        try Data([1]).write(to: directory.appendingPathComponent("\(index).bin"))
        return WALEntry(
          timerStart: Int(Date().timeIntervalSince1970) + index, codec: "opus", status: .miss,
          storage: .disk, filePath: "\(index).bin", device: "pendant", deviceModel: "Omi")
      }
      try JSONEncoder().encode(WALMetadata(wals: entries)).write(to: directory.appendingPathComponent("wals.json"))
    }
    let service = WALOwnerStores.store(for: alice, root: root)
    service.uploadLocalFilesHandler = { [weak self] url in
      self?.uploads.append(url.lastPathComponent)
      return .done(
        SyncLocalFilesResultResponse(
          newMemories: [], updatedMemories: [], failedSegments: 0, totalSegments: 1, errors: []))
    }
    return service
  }
}
