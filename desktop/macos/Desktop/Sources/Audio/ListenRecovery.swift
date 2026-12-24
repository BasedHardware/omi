import CryptoKit
import Foundation

/// Local-copy mode is opt-in. The user's WAV survives socket and process
/// lifetimes. A send completion never grants permission to truncate it.
final class ListenRecovery: @unchecked Sendable {
  let file: URL
  private let owner: String
  private let marker: URL
  private let limit: Int
  private let lock = NSLock()
  private var handle: FileHandle?
  private var bytes = 0
  private var blocked = false

  init(root: URL, owner: String, budget: Int = 1 << 30) throws {
    self.owner = owner
    let key = SHA256.hash(data: Data(owner.utf8)).map { String(format: "%02x", $0) }.joined()
    let directory = root.appendingPathComponent(key, isDirectory: true)
    let fm = FileManager.default
    try fm.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    marker = directory.appendingPathComponent("paused")
    let stamp = Int64(Date().timeIntervalSince1970 * 1000)
    file = directory.appendingPathComponent("\(stamp)-\(UUID().uuidString).wav")
    var remaining = budget - 44
    for url in try fm.contentsOfDirectory(at: directory, includingPropertiesForKeys: [.fileSizeKey])
    where url.pathExtension == "wav" {
      remaining -= try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? budget
    }
    limit = remaining
  }

  func matches(_ user: String) -> Bool { owner == user }

  var paused: Bool {
    lock.withLock { blocked || FileManager.default.fileExists(atPath: marker.path) }
  }

  func pause() throws {
    try lock.withLock {
      blocked = true
      try Data([1]).write(to: marker, options: .atomic)
    }
  }

  func confirm(status: Int, data: Data) throws -> Bool {
    struct Capacity: Decodable { let available: Bool }
    guard status == 200, try JSONDecoder().decode(Capacity.self, from: data).available else { return false }
    try lock.withLock {
      if FileManager.default.fileExists(atPath: marker.path) {
        try FileManager.default.removeItem(at: marker)
      }
      blocked = false
    }
    return true
  }

  func append(_ pcm: Data) throws {
    guard !pcm.isEmpty else { return }
    try lock.withLock {
      guard pcm.count.isMultiple(of: 2), bytes + pcm.count <= limit else {
        throw CocoaError(.fileWriteOutOfSpace)
      }
      if handle == nil {
        try Data().write(to: file, options: .withoutOverwriting)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
        handle = try FileHandle(forWritingTo: file)
      }
      guard let handle else { throw CocoaError(.fileWriteUnknown) }
      try handle.seek(toOffset: UInt64(44 + bytes))
      try handle.write(contentsOf: pcm)
      bytes += pcm.count
      var header = Data("RIFF".utf8)
      func add<T: FixedWidthInteger>(_ value: T) {
        withUnsafeBytes(of: value.littleEndian) { header.append(contentsOf: $0) }
      }
      add(UInt32(36 + bytes))
      header.append(Data("WAVEfmt ".utf8))
      add(UInt32(16))
      add(UInt16(1))
      add(UInt16(1))
      add(UInt32(16000))
      add(UInt32(32000))
      add(UInt16(2))
      add(UInt16(16))
      header.append(Data("data".utf8))
      add(UInt32(bytes))
      try handle.seek(toOffset: 0)
      try handle.write(contentsOf: header)
      try handle.synchronize()
    }
  }
}
