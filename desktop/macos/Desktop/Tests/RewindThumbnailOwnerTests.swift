import AppKit
import XCTest

@testable import Omi_Computer

/// Decoded screenshot pictures are scoped to the open account.
@MainActor
final class RewindThumbnailOwnerTests: XCTestCase {
  private let ownerA = "thumbnail-owner-a-\(UUID().uuidString)"
  private let ownerB = "thumbnail-owner-b-\(UUID().uuidString)"
  private var userDir: URL?

  override func setUp() async throws {
    userDir = try await RewindStorageTestIsolation.setUp(userIdPrefix: "thumbnail-owner").userDir
  }

  override func tearDown() async throws {
    do { try await RewindStorage.shared.resetForOwnerTransition() } catch { XCTFail("\(error)") }
    // Without this the next suite in this process waits for the storage until the whole batch times out.
    await RewindStorageTestIsolation.tearDown(userDir: userDir)
    for owner in [ownerA, ownerB] {
      try? FileManager.default.removeItem(at: RewindStorageTestIsolation.userDirectory(for: owner))
    }
  }

  func testThumbnailsBelongToTheOpenAccount() async throws {
    let loader = RewindThumbnailLoader.shared
    let taken = Date(timeIntervalSince1970: 1_700_000_000)

    let pathA = try await open(ownerA, storing: picture(width: 40, height: 20), taken: taken)
    let screenshot = Screenshot(id: 1, timestamp: taken, appName: "Fixture", imagePath: pathA)
    let first = await loader.thumbnail(for: screenshot)
    XCTAssertEqual(first.map { $0.size.width > $0.size.height }, true)
    XCTAssertNotNil(loader.cached(screenshot))

    let pathB = try await open(ownerB, storing: picture(width: 20, height: 40), taken: taken)
    XCTAssertEqual(pathB, pathA)
    XCTAssertNil(loader.cached(screenshot))
    let next = await loader.thumbnail(for: screenshot)
    XCTAssertEqual(next.map { $0.size.width < $0.size.height }, true)

    NotificationCenter.default.post(name: .runtimeOwnerDidChange, object: nil)
    XCTAssertNil(loader.cached(screenshot), "an account change drops every decoded picture")
  }

  private func open(_ owner: String, storing jpeg: Data, taken: Date) async throws -> String {
    try await RewindStorage.shared.resetForOwnerTransition()
    await RewindDatabase.shared.configure(userId: owner)
    try await RewindDatabase.shared.initialize()
    try await RewindStorage.shared.initialize()
    return try await RewindStorage.shared.saveScreenshot(jpegData: jpeg, timestamp: taken)
  }

  private func picture(width: Int, height: Int) throws -> Data {
    let bitmap = try XCTUnwrap(
      NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height, bitsPerSample: 8, samplesPerPixel: 4,
        hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
    return try XCTUnwrap(bitmap.representation(using: .jpeg, properties: [:]))
  }
}
