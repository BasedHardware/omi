// Owns encrypted, account-scoped storage for desktop conversation audio.
// The pause marker survives recorder teardown, playback and clip deletion.

import CryptoKit
import Foundation
import Security

struct ListenRecoveryFailure: LocalizedError {
  var errorDescription: String? { "Recording stopped. Check local audio recovery in Transcription settings." }
}

/// One writer per capture, with storage shared by the account's settings card.
/// Only encrypted records reach disk. Playback never enters a Listen queue.
final class ListenRecovery: @unchecked Sendable {
  static var root: URL? {
    guard let path = ProcessInfo.processInfo.environment["OMI_LISTEN_RECOVERY_DIR"], !path.isEmpty else { return nil }
    return URL(fileURLWithPath: path, isDirectory: true)
  }

  private static let partSize = 300 * 32000
  private static let lock = NSLock()
  // All directory mutations and the active set are serialized by lock.
  nonisolated(unsafe) private static var active: [String: String] = [:]
  private let directory: URL
  private let budget: Int
  private let keyProvider: (String) throws -> SymmetricKey
  private var key: SymmetricKey?
  private var file: URL?
  private var handle: FileHandle?
  private var bytes = 0
  private var remaining = 0
  private var blocked = false
  private var closed = false
  private var marker: URL { directory.appendingPathComponent("paused") }
  private var ready: URL { directory.appendingPathComponent("ready") }
  private var consent: URL { directory.appendingPathComponent("consent") }
  private var fm: FileManager { .default }

  static func keychainKey(_ owner: String) throws -> SymmetricKey {
    let query: [CFString: Any] = [
      kSecClass: kSecClassGenericPassword,
      kSecAttrService: (Bundle.main.bundleIdentifier ?? "omi") + ".listen-recovery.v1",
      kSecAttrAccount: owner,
    ]
    var lookup = query
    lookup[kSecReturnData] = true
    var result: CFTypeRef?
    let status = SecItemCopyMatching(lookup as CFDictionary, &result)
    if status == errSecSuccess, let data = result as? Data, data.count == 32 {
      return SymmetricKey(data: data)
    }
    guard status == errSecItemNotFound else { throw CocoaError(.fileReadNoPermission) }
    let key = SymmetricKey(size: .bits256)
    var insert = query
    insert[kSecAttrAccessible] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
    insert[kSecValueData] = key.withUnsafeBytes { Data($0) }
    guard SecItemAdd(insert as CFDictionary, nil) == errSecSuccess else {
      throw CocoaError(.fileWriteNoPermission)
    }
    return key
  }

  private static func hash(_ user: String) -> String {
    SHA256.hash(data: Data(user.utf8)).map { String(format: "%02x", $0) }.joined()
  }

  init(
    root: URL, owner: String, budget: Int = 1 << 30,
    keyProvider: @escaping (String) throws -> SymmetricKey = ListenRecovery.keychainKey
  ) throws {
    guard !owner.isEmpty else { throw CocoaError(.fileReadNoPermission) }
    self.budget = budget
    self.keyProvider = keyProvider
    directory = root.appendingPathComponent(Self.hash(owner), isDirectory: true)
    try Self.lock.withLock {
      try fm.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
      guard try directory.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true else {
        throw CocoaError(.fileReadNoPermission)
      }
      try Self.clean(directory, now: Date(), keyProvider: keyProvider)
    }
  }

  func matches(_ user: String) -> Bool { Self.hash(user) == directory.lastPathComponent }

  var enabled: Bool { fm.fileExists(atPath: consent.path) }
  var paused: Bool { Self.lock.withLock { blocked || fm.fileExists(atPath: marker.path) } }
  var recording: Bool { Self.lock.withLock { Self.active.values.contains(directory.lastPathComponent) } }

  func setEnabled(_ value: Bool) throws {
    try Self.lock.withLock {
      if value {
        _ = try keyProvider(directory.lastPathComponent)
        try Data([1]).write(to: consent, options: .atomic)
      } else if enabled {
        try fm.removeItem(at: consent)
      }
    }
  }

  func prepare() throws {
    try Self.lock.withLock {
      guard enabled, !closed else { throw CocoaError(.fileWriteNoPermission) }
      key = try keyProvider(directory.lastPathComponent)
      // Preallocate the marker so refusal does not require a new file on a full disk.
      if !fm.fileExists(atPath: marker.path) && !fm.fileExists(atPath: ready.path) {
        try Data([1]).write(to: ready, options: .withoutOverwriting)
      }
    }
  }

  func pause() throws {
    try Self.lock.withLock {
      blocked = true
      if !fm.fileExists(atPath: marker.path) { try fm.moveItem(at: ready, to: marker) }
    }
  }

  func confirm(status: Int, data: Data) throws -> Bool {
    struct Capacity: Decodable { let available: Bool }
    guard status == 200, try JSONDecoder().decode(Capacity.self, from: data).available else { return false }
    return try Self.lock.withLock {
      guard !closed else { return false }
      if fm.fileExists(atPath: marker.path) { try fm.moveItem(at: marker, to: ready) }
      blocked = false
      return true
    }
  }

  private static func seal(_ pcm: Data, file: URL, offset: Int, key: SymmetricKey) throws -> Data {
    let aad = Data("\(file.lastPathComponent):\(offset)".utf8)
    let box = try AES.GCM.seal(pcm, using: key, authenticating: aad)
    guard let record = box.combined else { throw CocoaError(.fileWriteUnknown) }
    return withUnsafeBytes(of: UInt32(pcm.count).littleEndian) { Data($0) } + record
  }

  func append(_ pcm: Data) throws {
    guard !pcm.isEmpty else { return }
    try Self.lock.withLock {
      guard enabled, !closed, let key, pcm.count.isMultiple(of: 2), pcm.count <= Self.partSize else {
        throw CocoaError(.fileWriteNoPermission)
      }
      if bytes + pcm.count + 32 > Self.partSize { try finishPart() }
      if handle == nil {
        try Self.clean(directory, now: Date(), keyProvider: keyProvider)
        remaining = budget
        for url in try fm.contentsOfDirectory(at: directory, includingPropertiesForKeys: [.fileSizeKey])
        where url.pathExtension == "omir" {
          if Self.active[url.lastPathComponent] != nil {
            remaining -= Self.partSize + 32
          } else {
            remaining -= try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? budget
          }
        }
        guard remaining >= pcm.count + 32 else { throw CocoaError(.fileWriteOutOfSpace) }
        let stamp = Int64(Date().timeIntervalSince1970 * 1000)
        let next = directory.appendingPathComponent("\(stamp)-\(UUID().uuidString).omir")
        try Data().write(to: next, options: .withoutOverwriting)
        try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: next.path)
        handle = try FileHandle(forWritingTo: next)
        file = next
        Self.active[next.lastPathComponent] = directory.lastPathComponent
      }
      guard let file, let handle, remaining >= pcm.count + 32 else { throw CocoaError(.fileWriteOutOfSpace) }
      let frame = try Self.seal(pcm, file: file, offset: bytes, key: key)
      try handle.write(contentsOf: frame)
      try handle.synchronize()
      bytes += frame.count
      remaining -= frame.count
    }
  }

  private func finishPart() throws {
    defer {
      if let file { Self.active.removeValue(forKey: file.lastPathComponent) }
      file = nil
      handle = nil
      bytes = 0
    }
    try handle?.close()
  }

  func close() {
    Self.lock.withLock {
      closed = true
      key = nil
      try? finishPart()
    }
  }

  deinit { close() }

  struct Clip: Identifiable, Sendable {
    let id: String
    let date: Date
    fileprivate init?(_ url: URL) {
      let name = url.deletingPathExtension().lastPathComponent
      guard url.pathExtension == "omir", name.count == 50, let stamp = Int64(name.prefix(13)),
        UUID(uuidString: String(name.suffix(36))) != nil
      else { return nil }
      id = url.lastPathComponent
      date = Date(timeIntervalSince1970: Double(stamp) / 1000)
    }
  }

  private func listing() throws -> [Clip] {
    try Self.clean(directory, now: Date(), keyProvider: keyProvider)
    return try fm.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)
      .filter { Self.active[$0.lastPathComponent] == nil }.compactMap(Clip.init).sorted { $0.id < $1.id }
  }

  func clips() throws -> [Clip] { try Self.lock.withLock { try listing() } }

  private func localFile(_ id: String) throws -> URL {
    guard try listing().contains(where: { $0.id == id }) else { throw CocoaError(.fileReadNoPermission) }
    return directory.appendingPathComponent(id)
  }

  func delete(_ id: String) throws {
    try Self.lock.withLock { try fm.removeItem(at: localFile(id)) }
  }

  func recover(_ id: String) throws -> Data {
    let data = try Self.lock.withLock { try Data(contentsOf: localFile(id)) }
    let key = try keyProvider(directory.lastPathComponent)
    var pcm = Data()
    var p = 0
    // After a torn final write return only the authenticated prefix.
    while p + 4 <= data.count {
      let size = data.withUnsafeBytes {
        Int(UInt32(littleEndian: $0.loadUnaligned(fromByteOffset: p, as: UInt32.self)))
      }
      guard size > 0, size <= Self.partSize, size.isMultiple(of: 2) else { throw CocoaError(.fileReadCorruptFile) }
      let end = p + size + 32
      if end > data.count { break }
      let box = try AES.GCM.SealedBox(combined: data[(p + 4)..<end])
      pcm.append(try AES.GCM.open(box, using: key, authenticating: Data("\(id):\(p)".utf8)))
      p = end
    }
    guard !pcm.isEmpty else { throw CocoaError(.fileReadCorruptFile) }
    var wav = Data("RIFF".utf8)
    func add<T: FixedWidthInteger>(_ value: T) {
      withUnsafeBytes(of: value.littleEndian) { wav.append(contentsOf: $0) }
    }
    add(UInt32(36 + pcm.count))
    wav.append(Data("WAVEfmt ".utf8))
    add(UInt32(16))
    add(UInt16(1))
    add(UInt16(1))
    add(UInt32(16000))
    add(UInt32(32000))
    add(UInt16(2))
    add(UInt16(16))
    wav.append(Data("data".utf8))
    add(UInt32(pcm.count))
    wav.append(pcm)
    return wav
  }

  static func sweep(
    _ root: URL, now: Date = Date(),
    keyProvider: (String) throws -> SymmetricKey = keychainKey
  ) throws {
    try lock.withLock {
      let fm = FileManager.default
      guard fm.fileExists(atPath: root.path) else { return }
      for dir in try fm.contentsOfDirectory(
        at: root, includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey])
      where dir.lastPathComponent.count == 64 && dir.lastPathComponent.allSatisfy(\.isHexDigit) {
        let values = try dir.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        if values.isDirectory == true && values.isSymbolicLink != true {
          try clean(dir, now: now, keyProvider: keyProvider)
        }
      }
    }
  }

  private static func clean(_ dir: URL, now: Date, keyProvider: (String) throws -> SymmetricKey) throws {
    let fm = FileManager.default
    for url in try fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.isRegularFileKey, .isSymbolicLinkKey])
    where active[url.lastPathComponent] == nil {
      let clip = Clip(url)
      let name = url.deletingPathExtension().lastPathComponent
      let legacy = url.pathExtension == "wav" && name.count == 50 && UUID(uuidString: String(name.suffix(36))) != nil
      guard clip != nil || legacy, let stamp = Int64(name.prefix(13)) else { continue }
      let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
      guard values.isRegularFile == true && values.isSymbolicLink != true else {
        throw CocoaError(.fileReadNoPermission)
      }
      if Date(timeIntervalSince1970: Double(stamp) / 1000 + 86400) <= now {
        try fm.removeItem(at: url)
      } else if legacy {
        try migrate(url, stamp: stamp, key: keyProvider(dir.lastPathComponent))
      }
    }
  }

  // Earlier draft WAVs are split into bounded parts. Retry the same names
  // after a crash and remove the source only after all writes succeed.
  private static func migrate(_ url: URL, stamp: Int64, key: SymmetricKey) throws {
    let source = try FileHandle(forReadingFrom: url)
    defer { try? source.close() }
    guard let header = try source.read(upToCount: 44), header.count == 44, header.starts(with: Data("RIFF".utf8)),
      header[8..<12] == Data("WAVE".utf8)
    else { throw CocoaError(.fileReadCorruptFile) }
    let suffix = url.deletingPathExtension().lastPathComponent.suffix(36)
    var offset: Int64 = 0
    while let pcm = try source.read(upToCount: partSize), !pcm.isEmpty {
      guard pcm.count.isMultiple(of: 2) else { throw CocoaError(.fileReadCorruptFile) }
      let target = url.deletingLastPathComponent().appendingPathComponent("\(stamp + offset/32)-\(suffix).omir")
      try seal(pcm, file: target, offset: 0, key: key).write(to: target, options: .atomic)
      try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: target.path)
      offset += Int64(pcm.count)
    }
    guard offset > 0 else { throw CocoaError(.fileReadCorruptFile) }
    try FileManager.default.removeItem(at: url)
  }
}
