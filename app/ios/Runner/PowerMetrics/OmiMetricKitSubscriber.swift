import Foundation
import MetricKit

/// Daily app-attributed power metrics from MetricKit (SCA-7048).
///
/// Holds at most `maxPayloads` bounded, non-PII summaries in memory. Nothing is
/// sent from native code: Dart drains them via `com.omi/phone_battery`
/// `takeMetricKitPayloads` and applies analytics consent, the settled-identity
/// fence and the power-telemetry kill switch before emitting
/// `MetricKit Daily Power`. Payloads not drained before the process exits are dropped.
///
/// Summaries never cross a consent or account boundary: Dart turns collection
/// off (which also empties the queue) whenever consent, a settled identity or
/// the kill switch is missing, and clears the queue on every identity change.
/// The gate is persisted so payloads MetricKit delivers at the next launch,
/// before Dart starts, are dropped instead of queued for a later opt-in.
@available(iOS 13.0, *)
final class OmiMetricKitSubscriber: NSObject, MXMetricManagerSubscriber {
  static let shared = OmiMetricKitSubscriber()
  static let maxPayloads = 3
  static let collectionKey = "omi.metrickit.collection_enabled_v1"

  private let lock = NSLock()
  private let defaults: UserDefaults
  private var pending: [[String: Any]] = []
  private var registered = false
  private var collecting: Bool

  init(defaults: UserDefaults = .standard) {
    self.defaults = defaults
    // Matches the Dart analytics default (on until the user opts out).
    collecting = defaults.object(forKey: Self.collectionKey) as? Bool ?? true
    super.init()
  }

  /// Off drops arriving payloads and empties the queue; the choice survives relaunch.
  func setCollection(_ enabled: Bool) {
    lock.lock()
    collecting = enabled
    if !enabled { pending = [] }
    lock.unlock()
    try? SafeDefaults.store(.bool(enabled), forKey: Self.collectionKey, in: defaults)
  }

  /// Empties the queue (identity change); collection stays as it was.
  func clear() {
    lock.lock()
    pending = []
    lock.unlock()
  }

  /// Idempotent. Call early in launch: MetricKit delivers on its own schedule.
  func register() {
    lock.lock()
    let first = !registered
    registered = true
    lock.unlock()
    if first { MXMetricManager.shared.add(self) }
  }

  func didReceive(_ payloads: [MXMetricPayload]) {
    enqueue(payloads.compactMap(Self.summary))
  }

  /// Keeps only the newest `maxPayloads` summaries.
  func enqueue(_ summaries: [[String: Any]]) {
    guard !summaries.isEmpty else { return }
    lock.lock()
    defer { lock.unlock() }
    guard collecting else { return }
    pending.append(contentsOf: summaries)
    if pending.count > Self.maxPayloads {
      pending.removeFirst(pending.count - Self.maxPayloads)
    }
  }

  /// Drains the queue. Each payload is handed to Dart exactly once.
  func take() -> [[String: Any]] {
    lock.lock()
    defer { lock.unlock() }
    let drained = pending
    pending = []
    return drained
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
    // Only attach single-build reports attributable to this fleet build.
    if #available(iOS 14.0, *), !payload.includesMultipleApplicationVersions,
       let build = Bundle.main.infoDictionary?["CFBundleVersion"] as? String,
       payload.metaData?.applicationBuildVersion == build,
       let exits = payload.applicationExitMetrics {
      let fg = exits.foregroundExitData
      let bg = exits.backgroundExitData
      out["ios_exits"] = [
        "fg_normal": fg.cumulativeNormalAppExitCount,
        "fg_memory_limit": fg.cumulativeMemoryResourceLimitExitCount,
        "fg_bad_access": fg.cumulativeBadAccessExitCount,
        "fg_abnormal": fg.cumulativeAbnormalExitCount,
        "fg_illegal_instruction": fg.cumulativeIllegalInstructionExitCount,
        "fg_watchdog": fg.cumulativeAppWatchdogExitCount,
        "bg_normal": bg.cumulativeNormalAppExitCount,
        "bg_memory_limit": bg.cumulativeMemoryResourceLimitExitCount,
        "bg_bad_access": bg.cumulativeBadAccessExitCount,
        "bg_abnormal": bg.cumulativeAbnormalExitCount,
        "bg_illegal_instruction": bg.cumulativeIllegalInstructionExitCount,
        "bg_watchdog": bg.cumulativeAppWatchdogExitCount,
        "bg_cpu_limit": bg.cumulativeCPUResourceLimitExitCount,
        "bg_memory_pressure": bg.cumulativeMemoryPressureExitCount,
        "bg_suspended_locked_file": bg.cumulativeSuspendedWithLockedFileExitCount,
        "bg_assertion_timeout": bg.cumulativeBackgroundTaskAssertionTimeoutExitCount,
      ]
    }
    return out
  }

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
}
