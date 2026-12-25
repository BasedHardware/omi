import OmiWAL
import XCTest

@testable import Omi_Computer

/// The files name no account. They are uploaded only from a Mac that has had one account.
@MainActor
final class PendantAudioOwnerTests: XCTestCase {
  private let alice = "pendant-alice"
  private let bob = "pendant-bob"
  private var root = FileManager.default.temporaryDirectory
  private var settings = UserDefaults.standard
  private var owner: RuntimeOwnerAuthorityTestFixture?
  private var uploads: [String] = []

  override func setUp() async throws {
    let name = "pendant-audio-owner-\(UUID().uuidString)"
    root = FileManager.default.temporaryDirectory.appendingPathComponent(name, isDirectory: true)
    settings = try XCTUnwrap(UserDefaults(suiteName: name))
    AccountCutoverControlManager.shared.resetForTesting()
    AccountCutoverControlManager.shared.apply(.legacyDefault)
    owner = RuntimeOwnerAuthorityTestFixture()
    await owner?.establish(authOwnerID: alice)
    try addAccount(alice)
    try FileManager.default.createDirectory(at: audio, withIntermediateDirectories: true)
    for file in ["one.bin", "two.bin"] { try Data([1]).write(to: audio.appendingPathComponent(file)) }
  }

  override func tearDown() async throws {
    await owner?.restore()
    AccountCutoverControlManager.shared.resetForTesting()
    settings.removePersistentDomain(forName: root.lastPathComponent)
    try? FileManager.default.removeItem(at: root)
  }

  func testTheOnlyAccountUploadsItsAudio() async throws {
    try addAccount("anonymous")
    leaveTaskListTrace(of: alice, version: 9)

    let service = makeService()
    await service.syncToCloud()

    XCTAssertEqual(uploads, ["one.bin", "two.bin"])
    XCTAssertEqual(service.wals.map(\.status), [.synced, .synced])
  }

  func testAudioStaysOnAMacWithTwoAccounts() async throws {
    try addAccount(bob)
    try await assertNothingLeaves()
  }

  func testAnAccountDeletedEarlierStillCounts() async throws {
    leaveTaskListTrace(of: bob, version: 3)
    try await assertNothingLeaves()
  }

  func testAccountChangeStopsTheRemainingUploads() async throws {
    let service = makeService()
    let upload = try XCTUnwrap(service.uploadLocalFilesHandler)
    service.uploadLocalFilesHandler = { [owner, bob] url in
      await owner?.establish(authOwnerID: bob)
      return try await upload(url)
    }

    await service.syncToCloud()

    XCTAssertEqual(uploads, ["one.bin"])
    XCTAssertEqual(service.wals.last?.status, .miss)
  }

  func testDeletingTheOnlyAccountDeletesItsAudio() async throws {
    try await deleteAccount(alice)
    XCTAssertFalse(FileManager.default.fileExists(atPath: audio.path))
  }

  func testDeletingOneOfTwoAccountsDoesNotHandItsAudioToTheOther() async throws {
    try addAccount(bob)
    try await deleteAccount(bob)
    try await assertNothingLeaves()
  }

  // MARK: - Helpers

  private var audio: URL { root.appendingPathComponent("wals", isDirectory: true) }

  private func addAccount(_ id: String) throws {
    try FileManager.default.createDirectory(
      at: root.appendingPathComponent("users/\(id)", isDirectory: true), withIntermediateDirectories: true)
  }

  private func leaveTaskListTrace(of id: String, version: Int) {
    let key = "tasksFullSyncCompleted_v\(version)_\(id)"
    settings.set(true, forKey: key)
  }

  private func deleteAccount(_ id: String) async throws {
    // Its own handle on the same settings: the database runs off the main actor.
    let name = root.lastPathComponent
    guard let settings = UserDefaults(suiteName: name) else { return XCTFail("no test settings") }
    try await RewindDatabase.shared.applyAcceptedAccountDeletionLocalDataPolicy(
      ownerID: id, accepted: true, profileRoot: root, includeLegacyStorage: false, settings: settings)
  }

  private func makeService() -> WALService {
    let service = WALService(settings: settings, walDirectoryForTesting: audio)
    service.setWalsForTesting(
      ["one.bin", "two.bin"].enumerated().map { index, file in
        WALEntry(
          timerStart: Int(Date().timeIntervalSince1970) + index, codec: "opus", status: .miss, storage: .disk,
          filePath: file,
          device: "pendant", deviceModel: "Omi")
      })
    service.uploadLocalFilesHandler = { [weak self] url in
      self?.uploads.append(url.lastPathComponent)
      return .done(
        SyncLocalFilesResultResponse(
          newMemories: [], updatedMemories: [], failedSegments: 0, totalSegments: 1, errors: []))
    }
    return service
  }

  private func assertNothingLeaves(line: UInt = #line) async throws {
    let service = makeService()
    await service.syncToCloud()
    XCTAssertEqual(uploads, [], line: line)
    XCTAssertEqual(service.wals.map(\.status), [.miss, .miss], line: line)
    for file in ["one.bin", "two.bin"] {
      XCTAssertTrue(
        FileManager.default.fileExists(atPath: audio.appendingPathComponent(file).path), "\(file) stays", line: line)
    }
  }
}
