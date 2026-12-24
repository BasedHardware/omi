import AVFoundation
import CryptoKit
import XCTest

@testable import Omi_Computer

final class ListenRecoveryTests: XCTestCase {
  private let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  private let key = SymmetricKey(size: .bits256)
  private let pcm = Data(repeating: 42, count: 3200)

  override func tearDownWithError() throws {
    try FileManager.default.removeItem(at: root)
  }

  private func store(_ user: String = "first") throws -> ListenRecovery {
    try ListenRecovery(root: root, owner: user) { [key] _ in key }
  }

  private func folder(_ user: String = "first") -> URL {
    let hash = SHA256.hash(data: Data(user.utf8)).map { String(format: "%02x", $0) }.joined()
    return root.appendingPathComponent(hash)
  }

  func testConsentRestartSwitchPlaybackDeleteAndRetention() throws {
    let first = try store()
    XCTAssertFalse(first.enabled)
    XCTAssertThrowsError(try first.prepare())
    XCTAssertThrowsError(try first.append(pcm))
    try first.setEnabled(true)
    try first.prepare()
    try first.append(pcm)
    XCTAssertTrue(try first.clips().isEmpty)
    XCTAssertTrue(first.recording)
    try first.pause()
    first.close()
    XCTAssertThrowsError(try first.append(pcm))
    let reopened = try store()
    let id = try XCTUnwrap(reopened.clips().first?.id)
    let disk = try Data(contentsOf: folder().appendingPathComponent(id))
    XCTAssertNil(disk.range(of: pcm))
    XCTAssertTrue(reopened.paused)
    let second = try store("second")
    XCTAssertFalse(second.enabled)
    XCTAssertFalse(second.paused)
    XCTAssertTrue(try second.clips().isEmpty)
    XCTAssertThrowsError(try second.recover(id))
    XCTAssertThrowsError(try second.delete(id))
    XCTAssertThrowsError(try second.recover("../" + folder().lastPathComponent + "/" + id))
    let wav = try reopened.recover(id)
    XCTAssertEqual(wav.dropFirst(44), pcm)
    XCTAssertEqual(try AVAudioPlayer(data: wav).duration, 0.1, accuracy: 0.001)
    try reopened.delete(id)
    XCTAssertTrue(try reopened.clips().isEmpty)
    XCTAssertTrue(reopened.paused)
    try reopened.prepare()
    try reopened.append(pcm)
    reopened.close()
    try ListenRecovery.sweep(root, now: Date().addingTimeInterval(86401))
    XCTAssertTrue(try reopened.clips().isEmpty)
    XCTAssertTrue(reopened.paused)
  }

  func testTornWriteAndWrongKey() throws {
    let writer = try store()
    try writer.setEnabled(true)
    try writer.prepare()
    try writer.append(pcm)
    try writer.append(pcm)
    writer.close()
    let id = try XCTUnwrap(writer.clips().first?.id)
    let file = folder().appendingPathComponent(id)
    let encrypted = try Data(contentsOf: file)
    try encrypted.dropLast(8).write(to: file)
    XCTAssertEqual(try writer.recover(id).dropFirst(44), pcm)
    let wrong = try ListenRecovery(root: root, owner: "first") { _ in SymmetricKey(size: .bits256) }
    XCTAssertThrowsError(try wrong.recover(id))
    var damaged = encrypted
    damaged[20] ^= 1
    try damaged.write(to: file)
    XCTAssertThrowsError(try writer.recover(id))
  }

  func testPriorDraftIsProtectedWithoutOptingUserIn() throws {
    let writer = try store()
    try writer.setEnabled(true)
    try writer.prepare()
    try writer.append(pcm)
    writer.close()
    let id = try XCTUnwrap(writer.clips().first?.id)
    let wav = try writer.recover(id)
    try writer.delete(id)
    try writer.setEnabled(false)
    let file = folder().appendingPathComponent(id).deletingPathExtension().appendingPathExtension("wav")
    try wav.write(to: file)
    try ListenRecovery.sweep(root) { _ in self.key }
    XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
    XCTAssertFalse(writer.enabled)
    XCTAssertEqual(try writer.recover(id), wav)
  }
}
