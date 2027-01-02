import Foundation
#if canImport(MetricKit) && os(iOS)
import MetricKit
#endif
#if canImport(FirebaseCore) && canImport(FirebaseCrashlytics)
import FirebaseCore
import FirebaseCrashlytics
#endif

/// Daily app-attributed power/exit metrics and OS diagnostics from MetricKit
/// (SCA-7048, SCA-11884).
///
/// Holds bounded, strictly allow-listed, non-PII summaries persisted in a tiny
/// atomic disk ring under Application Support so launch crash loops do not drop
/// OS-delivered payloads before Dart boots to drain them:
/// - `take()` drains daily `MXMetricPayload` summaries (power + single-build
///   `applicationExitMetrics` counts including Jetsam/watchdog/memory pressure)
///   for `MetricKit Daily Power`.
/// - `takeDiagnostics()` drains `MXDiagnosticPayload` summaries (crash, hang,
///   CPU exception, disk-write exception, app-launch diagnostics; immediate
///   delivery on iOS 15+) for `MetricKit Diagnostic`.
/// - `flushCrashlyticsDiagnostics()` forwards unreported `MXDiagnosticPayload`
///   summaries natively as deidentified Crashlytics `ExceptionModel` non-fatals
///   when MetricKit consent and Firebase Crashlytics collection are both active,
///   so launch crash loops report even if Dart never completes startup.
///
/// Summaries never cross a consent or account boundary: `setCollection(false)`
/// and `clear()` wipe both RAM and disk rings immediately.
@available(iOS 13.0, *)
final class OmiMetricKitSubscriber: NSObject {
  struct CrashlyticsDiagnosticReport: Equatable {
    let id: String
    let name: String
    let reason: String
    let frames: [(symbol: String, file: String)]

    static func == (lhs: CrashlyticsDiagnosticReport, rhs: CrashlyticsDiagnosticReport) -> Bool {
      lhs.id == rhs.id &&
        lhs.name == rhs.name &&
        lhs.reason == rhs.reason &&
        lhs.frames.count == rhs.frames.count &&
        zip(lhs.frames, rhs.frames).allSatisfy { $0.symbol == $1.symbol && $0.file == $1.file }
    }
  }

  static let shared = OmiMetricKitSubscriber()
  static let maxPayloads = 3
  static let maxDiagnostics = 5
  static let maxPostHogFrames = 12
  static let maxCrashlyticsFrames = 24
  static let maxPersistedAgeMs: Int64 = 7 * 24 * 60 * 60 * 1000
  static let collectionKey = "omi.metrickit.collection_enabled_v1"

  private static let metricsFileName = "metrics_v1.json"
  private static let diagnosticsFileName = "diagnostics_v1.json"
  private static let crashlyticsPendingFileName = "crashlytics_pending_v1.json"

  private let lock = NSLock()
  private let ioQueue = DispatchQueue(label: "com.omi.metrickit.io", qos: .utility)
  private let defaults: UserDefaults
  private let storageDirectory: URL?
  private let nowProvider: () -> Date
  private let crashlyticsReady: () -> Bool
  private let crashlyticsReporter: (CrashlyticsDiagnosticReport) -> Void
  private var pending: [[String: Any]] = []
  private var pendingDiagnostics: [[String: Any]] = []
  private var pendingCrashlytics: [[String: Any]] = []
  private var diskResetGeneration: UInt64 = 0
  private var registered = false
  private var collecting: Bool

  init(
    defaults: UserDefaults = .standard,
    storageDirectory: URL? = OmiMetricKitSubscriber.defaultStorageDirectory(),
    now: @escaping () -> Date = Date.init,
    crashlyticsReady: (() -> Bool)? = nil,
    crashlyticsReporter: ((CrashlyticsDiagnosticReport) -> Void)? = nil
  ) {
    self.defaults = defaults
    self.storageDirectory = storageDirectory
    self.nowProvider = now
    self.crashlyticsReady = crashlyticsReady ?? Self.defaultCrashlyticsReady
    self.crashlyticsReporter = crashlyticsReporter ?? Self.defaultCrashlyticsReporter
    // Matches the Dart analytics default (on until the user opts out).
    collecting = defaults.object(forKey: Self.collectionKey) as? Bool ?? true
    super.init()
    let nowMs = CheckedIntegerConversion.epochMs(now())
    let dir = storageDirectory
    let initiallyCollecting = collecting
    ioQueue.async { [weak self] in
      guard let self else { return }
      if !initiallyCollecting {
        Self.deleteAllFiles(in: dir)
        return
      }
      let loadedMetrics = Self.loadRing(from: dir, fileName: Self.metricsFileName, limit: Self.maxPayloads, nowMs: nowMs)
      let loadedDiags = Self.loadRing(
        from: dir, fileName: Self.diagnosticsFileName, limit: Self.maxDiagnostics, nowMs: nowMs
      )
      let loadedCrash = Self.loadRing(
        from: dir, fileName: Self.crashlyticsPendingFileName, limit: Self.maxDiagnostics, nowMs: nowMs
      )
      self.lock.lock()
      if self.collecting && self.diskResetGeneration == 0 {
        if !loadedMetrics.isEmpty {
          self.pending = Array((loadedMetrics + self.pending).suffix(Self.maxPayloads))
        }
        if !loadedDiags.isEmpty {
          self.pendingDiagnostics = Array((loadedDiags + self.pendingDiagnostics).suffix(Self.maxDiagnostics))
        }
        if !loadedCrash.isEmpty {
          self.pendingCrashlytics = Array((loadedCrash + self.pendingCrashlytics).suffix(Self.maxDiagnostics))
        }
      }
      self.lock.unlock()
    }
  }

  /// Waits for pending background disk I/O to settle (used before draining and in tests).
  func waitForDiskIO() {
    ioQueue.sync {}
  }

  private static func defaultStorageDirectory() -> URL? {
    FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
      .appendingPathComponent("omi_metrickit", isDirectory: true)
  }

  /// Off drops arriving payloads and wipes RAM + disk queues; the choice survives relaunch.
  func setCollection(_ enabled: Bool) {
    lock.lock()
    collecting = enabled
    if !enabled {
      diskResetGeneration &+= 1
      pending = []
      pendingDiagnostics = []
      pendingCrashlytics = []
    }
    lock.unlock()
    if !enabled {
      scheduleSyncAll()
    }
    try? SafeDefaults.store(.bool(enabled), forKey: Self.collectionKey, in: defaults)
    if enabled {
      flushCrashlyticsDiagnostics()
    }
  }

  /// Empties RAM + disk queues (identity change); collection stays as it was.
  func clear() {
    lock.lock()
    diskResetGeneration &+= 1
    pending = []
    pendingDiagnostics = []
    pendingCrashlytics = []
    lock.unlock()
    scheduleSyncAll()
    // The previous owner's files must be gone before this returns, or a kill lets the next launch report them.
    waitForDiskIO()
  }

  /// Idempotent. Call early in launch: MetricKit delivers on its own schedule.
  func register() {
    lock.lock()
    let first = !registered
    registered = true
    lock.unlock()
    #if canImport(MetricKit) && os(iOS)
    if first { MXMetricManager.shared.add(self) }
    #else
    _ = first
    #endif
  }

  /// Keeps only the newest `maxPayloads` metric summaries in RAM + disk ring.
  func enqueue(_ summaries: [[String: Any]]) {
    guard !summaries.isEmpty else { return }
    var shouldSync = false
    lock.lock()
    if collecting {
      pending.append(contentsOf: summaries)
      if pending.count > Self.maxPayloads {
        pending.removeFirst(pending.count - Self.maxPayloads)
      }
      shouldSync = true
    }
    lock.unlock()
    if shouldSync {
      scheduleSyncMetrics()
    }
  }

  /// Keeps only the newest `maxDiagnostics` diagnostic summaries in RAM + disk ring,
  /// and attempts native Crashlytics non-fatal forwarding if Crashlytics is ready.
  func enqueueDiagnostics(_ summaries: [[String: Any]]) {
    guard !summaries.isEmpty else { return }
    var shouldSync = false
    lock.lock()
    if collecting {
      pendingDiagnostics.append(contentsOf: summaries)
      if pendingDiagnostics.count > Self.maxDiagnostics {
        pendingDiagnostics.removeFirst(pendingDiagnostics.count - Self.maxDiagnostics)
      }
      pendingCrashlytics.append(contentsOf: summaries)
      if pendingCrashlytics.count > Self.maxDiagnostics {
        pendingCrashlytics.removeFirst(pendingCrashlytics.count - Self.maxDiagnostics)
      }
      shouldSync = true
    }
    lock.unlock()
    if shouldSync {
      scheduleSyncDiagnostics()
      scheduleSyncCrashlytics()
      flushCrashlyticsDiagnostics()
    }
  }

  /// Drains the metric queue. Each payload is handed to Dart at most once.
  func take() -> [[String: Any]] {
    waitForDiskIO()
    lock.lock()
    let drained = pending
    pending = []
    lock.unlock()
    if !drained.isEmpty {
      scheduleSyncMetrics()
    }
    return drained
  }

  /// Drains the diagnostic queue. Each summary is handed to Dart at most once.
  func takeDiagnostics() -> [[String: Any]] {
    waitForDiskIO()
    lock.lock()
    let drained = pendingDiagnostics
    pendingDiagnostics = []
    lock.unlock()
    if !drained.isEmpty {
      scheduleSyncDiagnostics()
    }
    return drained
  }

  /// Forwards any queued `MXDiagnosticPayload` summaries natively to Crashlytics
  /// once Firebase Crashlytics is initialized and enabled. Safe to call repeatedly.
  func flushCrashlyticsDiagnostics() {
    waitForDiskIO()
    lock.lock()
    let allowed = collecting
    let candidates = pendingCrashlytics
    lock.unlock()

    guard allowed, !candidates.isEmpty else { return }
    guard crashlyticsReady() else { return }

    var reportedIds = Set<String>()
    for entry in candidates.prefix(Self.maxDiagnostics) {
      guard let report = Self.buildCrashlyticsReport(from: entry) else { continue }
      crashlyticsReporter(report)
      reportedIds.insert(report.id)
    }

    var shouldSync = false
    lock.lock()
    if collecting {
      pendingCrashlytics.removeAll { entry in
        guard let id = entry["diagnostic_id"] as? String else { return true }
        return reportedIds.contains(id)
      }
      shouldSync = true
    }
    lock.unlock()

    if shouldSync {
      scheduleSyncCrashlytics()
    }
  }

  private func scheduleSyncAll() {
    scheduleSyncMetrics()
    scheduleSyncDiagnostics()
    scheduleSyncCrashlytics()
  }

  private func scheduleSyncMetrics() {
    ioQueue.async { [weak self] in
      guard let self else { return }
      self.lock.lock()
      let allowed = self.collecting
      let snapshot = self.pending
      self.lock.unlock()
      if !allowed || snapshot.isEmpty {
        Self.deleteFile(in: self.storageDirectory, fileName: Self.metricsFileName)
      } else {
        Self.persistRing(snapshot, to: self.storageDirectory, fileName: Self.metricsFileName)
      }
    }
  }

  private func scheduleSyncDiagnostics() {
    ioQueue.async { [weak self] in
      guard let self else { return }
      self.lock.lock()
      let allowed = self.collecting
      let snapshot = self.pendingDiagnostics
      self.lock.unlock()
      if !allowed || snapshot.isEmpty {
        Self.deleteFile(in: self.storageDirectory, fileName: Self.diagnosticsFileName)
      } else {
        Self.persistRing(snapshot, to: self.storageDirectory, fileName: Self.diagnosticsFileName)
      }
    }
  }

  private func scheduleSyncCrashlytics() {
    ioQueue.async { [weak self] in
      guard let self else { return }
      self.lock.lock()
      let allowed = self.collecting
      let snapshot = self.pendingCrashlytics
      self.lock.unlock()
      if !allowed || snapshot.isEmpty {
        Self.deleteFile(in: self.storageDirectory, fileName: Self.crashlyticsPendingFileName)
      } else {
        Self.persistRing(snapshot, to: self.storageDirectory, fileName: Self.crashlyticsPendingFileName)
      }
    }
  }

  // MARK: - Sanitization & Parsing (PII-free allow-lists)

  /// Extracts ONLY the structured Apple termination namespace and code
  /// (e.g. `SPRINGBOARD` / `0x8badf00d`, `RUNNINGBOARD` / `0xdead10cc`, `SIGNAL` / `6`).
  /// Discards freeform messages, file paths, and trailing exception text.
  static func parseTerminationReason(_ raw: String?) -> (namespace: String, code: String)? {
    guard let raw, !raw.isEmpty else { return nil }
    let firstLine = raw.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
    guard !firstLine.isEmpty else { return nil }
    let pattern = #"Namespace\s+([A-Za-z0-9_.-]{1,32})\s*,\s*Code\s+(0[xX][0-9A-Fa-f]{1,16}|-?[0-9]{1,20})"#
    guard let regex = try? NSRegularExpression(pattern: pattern),
          let match = regex.firstMatch(in: firstLine, range: NSRange(firstLine.startIndex..., in: firstLine)),
          match.numberOfRanges >= 3,
          let nsRange = Range(match.range(at: 1), in: firstLine),
          let codeRange = Range(match.range(at: 2), in: firstLine)
    else { return nil }
    return (namespace: String(firstLine[nsRange]), code: String(firstLine[codeRange]).lowercased())
  }

  struct ParsedFrame: Equatable {
    let binary: String
    let offset: Int64
    let uuid: String?

    var formatted: String {
      "\(binary)+0x\(String(offset, radix: 16))"
    }
  }

  /// Walks Apple's `MXCallStackTree` JSON representation, selecting the attributed
  /// thread (or first thread) and following the dominant `subFrames` branch up to
  /// `maxFrames`. Returns only sanitized binary basename, non-negative text-segment
  /// offset, and validated UUID — zero paths, raw pointers, or identifiers.
  static func parseCallStackTreeJSON(_ data: Data, maxFrames: Int = maxCrashlyticsFrames) -> [ParsedFrame] {
    guard maxFrames > 0, !data.isEmpty, data.count <= 512 * 1024,
          // omi-perf-allow: swift-sync-json-on-main -- invoked from MXMetricManagerSubscriber background callback
          let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let callStacks = root["callStacks"] as? [[String: Any]],
          !callStacks.isEmpty
    else { return [] }

    let chosenStack = callStacks.first(where: { ($0["threadAttributed"] as? Bool) == true }) ?? callStacks[0]
    guard let rootFrames = chosenStack["callStackRootFrames"] as? [[String: Any]], !rootFrames.isEmpty else {
      return []
    }

    var result: [ParsedFrame] = []
    var currentList: [[String: Any]]? = rootFrames
    while let list = currentList, !list.isEmpty, result.count < maxFrames {
      let node = bestFrame(in: list)
      if let parsed = parseSingleFrame(node) {
        result.append(parsed)
      }
      currentList = node["subFrames"] as? [[String: Any]]
    }
    return result
  }

  private static func bestFrame(in frames: [[String: Any]]) -> [String: Any] {
    var best = frames[0]
    var bestSamples = int64Value(best["sampleCount"]) ?? -1
    for candidate in frames.dropFirst() {
      let samples = int64Value(candidate["sampleCount"]) ?? -1
      if samples > bestSamples {
        best = candidate
        bestSamples = samples
      }
    }
    return best
  }

  private static func parseSingleFrame(_ node: [String: Any]) -> ParsedFrame? {
    guard let rawBinary = node["binaryName"] as? String,
          let binary = sanitizeBinaryName(rawBinary),
          let offset = int64Value(node["offsetIntoBinaryTextSegment"]),
          offset >= 0
    else { return nil }
    let uuid = sanitizeUUID(node["binaryUUID"] as? String)
    return ParsedFrame(binary: binary, offset: offset, uuid: uuid)
  }

  static func sanitizeBinaryName(_ raw: String?) -> String? {
    guard let raw else { return nil }
    // Keep only the last path segment in case a full path ever appears.
    let base = raw.split(whereSeparator: { $0 == "/" || $0 == "\\" }).last.map(String.init) ?? ""
    let filtered = String(base.unicodeScalars.filter { scalar in
      (scalar >= "A" && scalar <= "Z") ||
        (scalar >= "a" && scalar <= "z") ||
        (scalar >= "0" && scalar <= "9") ||
        scalar == "." || scalar == "_" || scalar == "-" || scalar == "+"
    }.prefix(64))
    return filtered.isEmpty ? nil : filtered
  }

  static func sanitizeUUID(_ raw: String?) -> String? {
    guard let raw else { return nil }
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard trimmed.count >= 32, trimmed.count <= 40,
          trimmed.unicodeScalars.allSatisfy({
            ($0 >= "0" && $0 <= "9") || ($0 >= "a" && $0 <= "f") || ($0 >= "A" && $0 <= "F") || $0 == "-"
          })
    else { return nil }
    return trimmed.uppercased()
  }

  static func sanitizeVersionToken(_ raw: String?, maxLength: Int = 48) -> String? {
    guard let raw else { return nil }
    let filtered = String(raw.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.filter { scalar in
      (scalar >= "A" && scalar <= "Z") ||
        (scalar >= "a" && scalar <= "z") ||
        (scalar >= "0" && scalar <= "9") ||
        scalar == "." || scalar == "_" || scalar == "-" || scalar == " " || scalar == "(" || scalar == ")"
    }.prefix(maxLength))
    return filtered.isEmpty ? nil : filtered
  }

  static func buildCrashlyticsReport(from summary: [String: Any]) -> CrashlyticsDiagnosticReport? {
    guard let kind = summary["kind"] as? String, !kind.isEmpty else { return nil }
    let id = (summary["diagnostic_id"] as? String) ?? UUID().uuidString
    var parts: [String] = []
    if let ns = summary["termination_namespace"] as? String { parts.append("ns=\(ns)") }
    if let code = summary["termination_code"] as? String { parts.append("code=\(code)") }
    if let exc = int64Value(summary["exception_type"]) { parts.append("exc=\(exc)") }
    if let excCode = int64Value(summary["exception_code"]) { parts.append("exc_code=\(excCode)") }
    if let sig = int64Value(summary["signal"]) { parts.append("sig=\(sig)") }
    if let hangMs = int64Value(summary["hang_duration_ms"]) { parts.append("hang_ms=\(hangMs)") }
    if let launchMs = int64Value(summary["launch_duration_ms"]) { parts.append("launch_ms=\(launchMs)") }
    if let cpuMs = int64Value(summary["cpu_time_ms"]) { parts.append("cpu_ms=\(cpuMs)") }
    if let writeBytes = int64Value(summary["disk_write_bytes"]) { parts.append("disk_bytes=\(writeBytes)") }
    if let build = summary["app_build"] as? String { parts.append("build=\(build)") }
    if let os = summary["os_version"] as? String { parts.append("os=\(os)") }
    if let uuid = summary["top_uuid"] as? String { parts.append("top_uuid=\(uuid)") }
    let reason = parts.isEmpty ? "metrickit_\(kind)" : parts.joined(separator: " ")

    var frames: [(symbol: String, file: String)] = []
    let topUUID = summary["top_uuid"] as? String
    if let rawFrames = summary["frames"] as? [String] {
      for (index, frame) in rawFrames.prefix(Self.maxCrashlyticsFrames).enumerated() {
        let binary = frame.split(separator: "+", maxSplits: 1).first.map(String.init) ?? "unknown"
        let file = (index == 0 ? topUUID : nil) ?? binary
        frames.append((symbol: frame, file: file))
      }
    }
    return CrashlyticsDiagnosticReport(id: id, name: "MetricKit.\(kind)", reason: reason, frames: frames)
  }

  // MARK: - Native Crashlytics Bridge

  private static func crashlyticsPlistAllowsCollection() -> Bool {
    let info = Bundle.main.infoDictionary ?? [:]
    if (info["FirebaseCrashlyticsCollectionEnabled"] as? Bool) == false { return false }
    if (info["FirebaseDataCollectionDefaultEnabled"] as? Bool) == false { return false }
    return true
  }

  private static func defaultCrashlyticsReady() -> Bool {
    #if canImport(FirebaseCore) && canImport(FirebaseCrashlytics)
    guard crashlyticsPlistAllowsCollection(),
          FirebaseApp.app() != nil,
          Crashlytics.crashlytics().isCrashlyticsCollectionEnabled()
    else { return false }
    return true
    #else
    return false
    #endif
  }

  private static func defaultCrashlyticsReporter(_ report: CrashlyticsDiagnosticReport) {
    #if canImport(FirebaseCore) && canImport(FirebaseCrashlytics)
    let model = ExceptionModel(name: report.name, reason: report.reason)
    if !report.frames.isEmpty {
      model.stackTrace = report.frames.map { StackFrame(symbol: $0.symbol, file: $0.file, line: 0) }
    }
    Crashlytics.crashlytics().record(exceptionModel: model)
    #else
    _ = report
    #endif
  }

  // MARK: - Disk Ring Persistence (Bounded, Atomic, No Hot-Path Overhead)

  private static var atomicWriteOptions: Data.WritingOptions {
    #if os(iOS)
    return [.atomic, .completeFileProtectionUntilFirstUserAuthentication]
    #else
    return [.atomic]
    #endif
  }

  private static func loadRing(
    from directory: URL?,
    fileName: String,
    limit: Int,
    nowMs: Int64
  ) -> [[String: Any]] {
    guard let directory else { return [] }
    let url = directory.appendingPathComponent(fileName)
    guard FileManager.default.fileExists(atPath: url.path) else { return [] }
    guard let data = try? Data(contentsOf: url),
          data.count <= 64 * 1024,
          // omi-perf-allow: swift-sync-json-on-main -- private helper invoked exclusively on background ioQueue
          let raw = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]]
    else {
      try? FileManager.default.removeItem(at: url)
      return []
    }
    let minEndMs = nowMs > maxPersistedAgeMs ? nowMs - maxPersistedAgeMs : 0
    let fresh = raw.filter { item in
      guard let endMs = int64Value(item["window_end_ms"]) else { return false }
      return endMs >= minEndMs
    }
    if fresh.isEmpty {
      try? FileManager.default.removeItem(at: url)
      return []
    }
    return Array(fresh.suffix(limit))
  }

  private static func persistRing(_ items: [[String: Any]], to directory: URL?, fileName: String) {
    guard let directory else { return }
    let url = directory.appendingPathComponent(fileName)
    do {
      try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
      // omi-perf-allow: swift-sync-json-on-main -- private helper invoked exclusively on background ioQueue
      let data = try SafeJSON.data(withJSONObject: items)
      guard data.count <= 64 * 1024 else { return }
      try data.write(to: url, options: atomicWriteOptions)
    } catch {
      // Never crash app startup or MetricKit callback on disk errors.
    }
  }

  private static func deleteFile(in directory: URL?, fileName: String) {
    guard let directory else { return }
    let url = directory.appendingPathComponent(fileName)
    try? FileManager.default.removeItem(at: url)
  }

  private static func deleteAllFiles(in directory: URL?) {
    deleteFile(in: directory, fileName: metricsFileName)
    deleteFile(in: directory, fileName: diagnosticsFileName)
    deleteFile(in: directory, fileName: crashlyticsPendingFileName)
  }

  // MARK: - Helpers

  private static func milliseconds(_ value: Measurement<UnitDuration>?) -> Int64? {
    guard let value else { return nil }
    return nonNegative(value.converted(to: .milliseconds).value)
  }

  private static func bytes(_ value: Measurement<UnitInformationStorage>?) -> Int64? {
    guard let value else { return nil }
    return nonNegative(value.converted(to: .bytes).value)
  }

  private static func nonNegative(_ value: Double) -> Int64? {
    guard value >= 0 else { return nil }
    return CheckedIntegerConversion.int64(value.rounded())
  }

  private static func nonNegativeCount(_ value: Int) -> Int64? {
    guard value >= 0 else { return nil }
    return Int64(value)
  }

  private static func int64Value(_ raw: Any?) -> Int64? {
    if let value = raw as? Int64 { return value }
    if let value = raw as? Int { return Int64(value) }
    if let value = raw as? NSNumber {
      // Reject booleans bridged as NSNumber.
      if CFGetTypeID(value) == CFBooleanGetTypeID() { return nil }
      return value.int64Value
    }
    return nil
  }
}

#if canImport(MetricKit) && os(iOS)
@available(iOS 13.0, *)
extension OmiMetricKitSubscriber: MXMetricManagerSubscriber {
  func didReceive(_ payloads: [MXMetricPayload]) {
    enqueue(payloads.compactMap(Self.summary))
  }

  @available(iOS 14.0, *)
  func didReceive(_ payloads: [MXDiagnosticPayload]) {
    let summaries = payloads.flatMap(Self.diagnosticSummaries)
    enqueueDiagnostics(summaries)
  }

  /// Allow-listed counters only; no identifiers, metadata or diagnostics.
  /// Unknown or unsupported values are omitted (null in Dart), never zero.
  static func summary(_ payload: MXMetricPayload) -> [String: Any]? {
    let start = payload.timeStampBegin
    let end = payload.timeStampEnd
    guard end > start,
          let startMs = CheckedIntegerConversion.int64(start.timeIntervalSince1970 * 1000),
          let endMs = CheckedIntegerConversion.int64(end.timeIntervalSince1970 * 1000)
    else { return nil }
    var out: [String: Any] = ["window_start_ms": startMs, "window_end_ms": endMs]
    out["cpu_time_ms"] = milliseconds(payload.cpuMetrics?.cumulativeCPUTime)
    if let network = payload.networkTransferMetrics {
      out["cellular_up_bytes"] = bytes(network.cumulativeCellularUpload)
      out["cellular_down_bytes"] = bytes(network.cumulativeCellularDownload)
      out["wifi_up_bytes"] = bytes(network.cumulativeWifiUpload)
      out["wifi_down_bytes"] = bytes(network.cumulativeWifiDownload)
    }
    if let time = payload.applicationTimeMetrics {
      out["fg_time_ms"] = milliseconds(time.cumulativeForegroundTime)
      out["bg_time_ms"] = milliseconds(time.cumulativeBackgroundTime)
      out["bg_audio_time_ms"] = milliseconds(time.cumulativeBackgroundAudioTime)
      out["bg_location_time_ms"] = milliseconds(time.cumulativeBackgroundLocationTime)
    }
    out["disk_write_bytes"] = bytes(payload.diskIOMetrics?.cumulativeLogicalWrites)
    // Only attach single-build exit counts so upgrade days do not mix versions.
    if #available(iOS 14.0, *), !payload.includesMultipleApplicationVersions,
       let exits = payload.applicationExitMetrics {
      let fg = exits.foregroundExitData
      let bg = exits.backgroundExitData
      out["exit_fg_normal"] = nonNegativeCount(fg.cumulativeNormalAppExitCount)
      out["exit_fg_memory_limit"] = nonNegativeCount(fg.cumulativeMemoryResourceLimitExitCount)
      out["exit_fg_bad_access"] = nonNegativeCount(fg.cumulativeBadAccessExitCount)
      out["exit_fg_abnormal"] = nonNegativeCount(fg.cumulativeAbnormalExitCount)
      out["exit_fg_illegal_instruction"] = nonNegativeCount(fg.cumulativeIllegalInstructionExitCount)
      out["exit_fg_watchdog"] = nonNegativeCount(fg.cumulativeAppWatchdogExitCount)
      out["exit_bg_normal"] = nonNegativeCount(bg.cumulativeNormalAppExitCount)
      out["exit_bg_memory_limit"] = nonNegativeCount(bg.cumulativeMemoryResourceLimitExitCount)
      out["exit_bg_bad_access"] = nonNegativeCount(bg.cumulativeBadAccessExitCount)
      out["exit_bg_abnormal"] = nonNegativeCount(bg.cumulativeAbnormalExitCount)
      out["exit_bg_illegal_instruction"] = nonNegativeCount(bg.cumulativeIllegalInstructionExitCount)
      out["exit_bg_watchdog"] = nonNegativeCount(bg.cumulativeAppWatchdogExitCount)
      out["exit_bg_cpu_limit"] = nonNegativeCount(bg.cumulativeCPUResourceLimitExitCount)
      out["exit_bg_memory_pressure"] = nonNegativeCount(bg.cumulativeMemoryPressureExitCount)
      out["exit_bg_suspended_locked_file"] = nonNegativeCount(bg.cumulativeSuspendedWithLockedFileExitCount)
      out["exit_bg_assertion_timeout"] = nonNegativeCount(bg.cumulativeBackgroundTaskAssertionTimeoutExitCount)
    }
    return out
  }

  /// Extracts bounded, strictly PII-free diagnostic summaries from one `MXDiagnosticPayload`.
  @available(iOS 14.0, *)
  static func diagnosticSummaries(_ payload: MXDiagnosticPayload) -> [[String: Any]] {
    guard let startMs = CheckedIntegerConversion.int64(payload.timeStampBegin.timeIntervalSince1970 * 1000),
          let endMs = CheckedIntegerConversion.int64(payload.timeStampEnd.timeIntervalSince1970 * 1000),
          endMs >= startMs
    else { return [] }

    var results: [[String: Any]] = []
    func appendSummary(_ item: [String: Any]) {
      guard results.count < Self.maxDiagnostics else { return }
      results.append(item)
    }

    for diag in payload.crashDiagnostics ?? [] {
      var out = baseDiagnosticSummary(kind: "crash", diagnostic: diag, startMs: startMs, endMs: endMs)
      if let excType = diag.exceptionType { out["exception_type"] = excType.int64Value }
      if let excCode = diag.exceptionCode { out["exception_code"] = excCode.int64Value }
      if let sig = diag.signal { out["signal"] = sig.int64Value }
      if let parsed = parseTerminationReason(diag.terminationReason) {
        out["termination_namespace"] = parsed.namespace
        out["termination_code"] = parsed.code
      }
      attachFrames(from: diag.callStackTree, to: &out)
      appendSummary(out)
    }

    for diag in payload.hangDiagnostics ?? [] {
      var out = baseDiagnosticSummary(kind: "hang", diagnostic: diag, startMs: startMs, endMs: endMs)
      out["hang_duration_ms"] = milliseconds(diag.hangDuration)
      attachFrames(from: diag.callStackTree, to: &out)
      appendSummary(out)
    }

    for diag in payload.cpuExceptionDiagnostics ?? [] {
      var out = baseDiagnosticSummary(kind: "cpu_exception", diagnostic: diag, startMs: startMs, endMs: endMs)
      out["cpu_time_ms"] = milliseconds(diag.totalCPUTime)
      out["sampled_time_ms"] = milliseconds(diag.totalSampledTime)
      attachFrames(from: diag.callStackTree, to: &out)
      appendSummary(out)
    }

    for diag in payload.diskWriteExceptionDiagnostics ?? [] {
      var out = baseDiagnosticSummary(kind: "disk_write_exception", diagnostic: diag, startMs: startMs, endMs: endMs)
      out["disk_write_bytes"] = bytes(diag.totalWritesCaused)
      attachFrames(from: diag.callStackTree, to: &out)
      appendSummary(out)
    }

    if #available(iOS 16.0, *) {
      for diag in payload.appLaunchDiagnostics ?? [] {
        var out = baseDiagnosticSummary(kind: "app_launch", diagnostic: diag, startMs: startMs, endMs: endMs)
        out["launch_duration_ms"] = milliseconds(diag.launchDuration)
        attachFrames(from: diag.callStackTree, to: &out)
        appendSummary(out)
      }
    }

    return results
  }

  @available(iOS 14.0, *)
  private static func baseDiagnosticSummary(
    kind: String,
    diagnostic: MXDiagnostic,
    startMs: Int64,
    endMs: Int64
  ) -> [String: Any] {
    var out: [String: Any] = [
      "diagnostic_id": UUID().uuidString,
      "kind": kind,
      "window_start_ms": startMs,
      "window_end_ms": endMs,
    ]
    if let appVersion = sanitizeVersionToken(diagnostic.applicationVersion, maxLength: 32) {
      out["app_version"] = appVersion
    }
    if let appBuild = sanitizeVersionToken(diagnostic.metaData.applicationBuildVersion, maxLength: 32) {
      out["app_build"] = appBuild
    }
    if let osVersion = sanitizeVersionToken(diagnostic.metaData.osVersion, maxLength: 48) {
      out["os_version"] = osVersion
    }
    if #available(iOS 17.0, *) {
      out["is_testflight"] = diagnostic.metaData.isTestFlightApp
      out["low_power_mode"] = diagnostic.metaData.lowPowerModeEnabled
    }
    return out
  }

  @available(iOS 14.0, *)
  private static func attachFrames(from tree: MXCallStackTree, to out: inout [String: Any]) {
    let parsed = parseCallStackTreeJSON(tree.jsonRepresentation(), maxFrames: Self.maxCrashlyticsFrames)
    guard !parsed.isEmpty else { return }
    out["top_binary"] = parsed[0].binary
    out["top_offset"] = parsed[0].offset
    if let uuid = parsed[0].uuid {
      out["top_uuid"] = uuid
    }
    out["frames"] = parsed.prefix(Self.maxPostHogFrames).map(\.formatted)
  }
}
#endif
