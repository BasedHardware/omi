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

    await service.syncToCloud()
    try await deleteAccount(alice)

    XCTAssertEqual(uploads, [])
    XCTAssertEqual(service.wals.map(\.status), [.miss, .miss])
    XCTAssertEqual(try filesOnDisk(), ["0.bin", "1.bin"])
  }

  func testOwnedAudioIsUploadedAndDeletedOnlyForItsOwner() async throws {
    let service = try makeService(owners: [alice, bob, nil])

    await service.syncToCloud()
    try await deleteAccount(alice)

    XCTAssertEqual(uploads, ["0.bin"])
    XCTAssertEqual(service.wals.map(\.status), [.synced, .miss, .miss])
    XCTAssertEqual(try filesOnDisk(), ["1.bin", "2.bin"])
  }

  func testAccountChangeStopsTheRemainingUploads() async throws {
    let service = try makeService(owners: [alice, alice])
    let upload = try XCTUnwrap(service.uploadLocalFilesHandler)
    service.uploadLocalFilesHandler = { [owner, bob] url in
      await owner?.establish(authOwnerID: bob)
      return try await upload(url)
    }

    await service.syncToCloud()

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
    service.stopRecording()
    await service.waitForFrameWriteForTesting()

    XCTAssertEqual(service.wals.map(\.owner), [alice, nil])
  }

  // MARK: - Helpers

  private var audio: URL { root.appendingPathComponent("wals", isDirectory: true) }

  private func filesOnDisk() throws -> [String] {
    try FileManager.default.contentsOfDirectory(atPath: audio.path).filter { $0.hasSuffix(".bin") }.sorted()
  }

  private func deleteAccount(_ id: String) async throws {
    try await RewindDatabase.shared.applyAcceptedAccountDeletionLocalDataPolicy(
      ownerID: id, accepted: true, profileRoot: root, includeLegacyStorage: false)
  }

  private func makeService(owners: [String?]) throws -> WALService {
    let service = WALService(walDirectoryForTesting: audio)
    service.setWalsForTesting(
      try owners.enumerated().map { index, owner in
        try Data([1]).write(to: audio.appendingPathComponent("\(index).bin"))
        return WALEntry(
          timerStart: Int(Date().timeIntervalSince1970) + index, codec: "opus", owner: owner, status: .miss,
          storage: .disk, filePath: "\(index).bin", device: "pendant", deviceModel: "Omi")
      })
    service.saveWals()
    service.waitForWalMetadataWritesForTesting()
    service.uploadLocalFilesHandler = { [weak self] url in
      self?.uploads.append(url.lastPathComponent)
      return .done(
        SyncLocalFilesResultResponse(
          newMemories: [], updatedMemories: [], failedSegments: 0, totalSegments: 1, errors: []))
    }
    return service
  }
}
