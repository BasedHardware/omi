import Foundation
import OSLog

enum OmiLogPathResolver {
  static func launchID(processID: Int32) -> String { "pid-\(processID)" }

  static func logPath(
    isNonProduction: Bool,
    bundleIdentifier: String?,
    processID: Int32
  ) -> String {
    // Stable and Omi Beta can run at the same time; interleaving one shared log file
    // would corrupt both transcripts, so each production identity owns its own path.
    guard isNonProduction else {
      return bundleIdentifier == AppBuild.betaProductionBundleIdentifier
        ? "/tmp/omi-beta.log" : "/tmp/omi.log"
    }
    let rawBundleID = bundleIdentifier?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "unknown"
    let safeBundleID = rawBundleID.replacingOccurrences(
      of: #"[^A-Za-z0-9._-]+"#,
      with: "-",
      options: .regularExpression)
    return "/private/tmp/omi-dev-\(safeBundleID)-\(processID).log"
  }
}

private let logBundleIdentifier = Bundle.main.bundleIdentifier ?? "unknown"
private let logProcessID = getpid()

private let logFile: String = OmiLogPathResolver.logPath(
  isNonProduction: AppBuild.isNonProduction,
  bundleIdentifier: logBundleIdentifier,
  processID: logProcessID)
private let logLaunchID = OmiLogPathResolver.launchID(processID: logProcessID)
/// The on-disk app-log path for the current build. Single source of truth for
/// the log location so callers (feedback export, diagnostics bundle) don't
/// re-derive it. Owner-only permissions are enforced by `ensureLogFileOwnerOnly`.
func omiLogFilePath() -> String { logFile }
func omiLogLaunchID() -> String { logLaunchID }

private let logQueue = DispatchQueue(label: "me.omi.logger", qos: .utility)
private let logFailureDiagnostics = Logger(subsystem: "me.omi.desktop", category: "file-logger")
private let dateFormatter: DateFormatter = {
  let formatter = DateFormatter()
  formatter.dateFormat = "HH:mm:ss.SSS"  // Added milliseconds for perf tracking
  return formatter
}()

/// Appends to a file using Foundation's throwing APIs. Legacy `FileHandle.write(_:)`
/// raises an Objective-C exception for I/O failures, which aborts a Swift process.
enum OmiLogFileAppender {
  static func append(
    _ data: Data,
    to file: URL,
    openFile: (URL) throws -> FileHandle = { try FileHandle(forWritingTo: $0) },
    seekToEnd: (FileHandle) throws -> Void = { try $0.seekToEnd() },
    write: (FileHandle, Data) throws -> Void = { try $0.write(contentsOf: $1) },
    close: (FileHandle) throws -> Void = { try $0.close() }
  ) -> Result<Void, Error> {
    var handle: FileHandle?
    do {
      let openedHandle = try openFile(file)
      handle = openedHandle
      try seekToEnd(openedHandle)
      try write(openedHandle, data)
      try close(openedHandle)
      return .success(())
    } catch {
      // A failed seek or write can leave the handle open; closing is best-effort
      // here because the original I/O failure is the useful diagnostic.
      if let handle {
        try? close(handle)
      }
      return .failure(error)
    }
  }
}

/// Bounds diagnostics when every file write fails (for example, on a full disk).
/// Instances are confined to the serial log queue.
final class OmiLogFileFailureReporter: @unchecked Sendable {
  private var didReport = false
  private let emit: (Error) -> Void

  init(emit: @escaping (Error) -> Void) {
    self.emit = emit
  }

  func report(_ error: Error) {
    guard !didReport else { return }
    didReport = true
    emit(error)
  }
}

/// Records a local-log failure without recursing into the unavailable file logger.
private func reportLogFileWriteFailure(_ error: Error) {
  let nsError = error as NSError
  let diagnostic = "Local log write failed; dropped entry (domain=\(nsError.domain), code=\(nsError.code))"
  logFailureDiagnostics.error("\(diagnostic, privacy: .public)")
}

private let logFileFailureReporter = OmiLogFileFailureReporter(emit: reportLogFileWriteFailure)

/// Append data to the log file on a background queue (non-blocking)
private func appendToLogFile(_ line: String) {
  guard let data = (line + "\n").data(using: .utf8) else { return }
  logQueue.async {
    writeToLogFile(data)
  }
}

/// Append data to the log file synchronously (blocks caller until written).
/// Use for critical events that must survive imminent app termination (e.g. Sparkle updates).
private func appendToLogFileSync(_ line: String) {
  guard let data = (line + "\n").data(using: .utf8) else { return }
  logQueue.sync {
    writeToLogFile(data)
  }
}

/// Create the file at `path` (if missing) or tighten an existing file so it is
/// readable and writable only by its owner (0600).
///
/// The log lives in the shared, world-*writable* `/tmp` directory and can contain
/// UIDs, request context, and operational detail, so other local users must not
/// be able to read it (BL-024 / SET-06). Because any local user can pre-create
/// the path, we refuse to adopt anything that isn't a regular file owned by the
/// current user: a symlink, a non-regular node, or someone else's file is removed
/// and recreated owner-only, so we never chmod a symlink target or hand our logs
/// to a file we don't control. Uses `lstat` (not `stat`) so a symlink is judged
/// on its own, not its target. Idempotent and safe to call repeatedly. Returns
/// whether the path is now a regular, owner-only file under our control.
@discardableResult
func ensureLogFileOwnerOnly(atPath path: String) -> Bool {
  let fileManager = FileManager.default
  var info = stat()
  if lstat(path, &info) == 0 {
    let isRegularFile = (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG)
    let isOwnedByUs = info.st_uid == getuid()
    if isRegularFile && isOwnedByUs {
      // Tighten files created by older builds (or a create without attributes).
      return (try? fileManager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path)) != nil
    }
    // Symlink, non-regular node, or another user's file — never adopt it. In
    // sticky `/tmp` we may be unable to remove an attacker-owned file; then we
    // report failure (the caller keeps retrying) rather than trusting it.
    guard (try? fileManager.removeItem(atPath: path)) != nil else { return false }
  }
  return fileManager.createFile(atPath: path, contents: nil, attributes: [.posixPermissions: 0o600])
}

/// Guards the one-time permission normalization. Mutated only on the serial
/// `logQueue` (every writer hops through it), so it needs no extra locking.
private nonisolated(unsafe) var didEnsureLogFilePermissions = false

private func ensureLogParentDirectories() -> Bool {
  // Non-production logs live as owner-only files directly under private tmp.
  // Do not chmod `/private/tmp`: it is shared infrastructure owned by macOS.
  true
}

private func logLine(timestamp: String, category: String, message: String) -> String {
  return
    "[\(timestamp)] [\(category)] [bundle_id=\(logBundleIdentifier) pid=\(logProcessID)] \(message)"
}

func writeToLogFile(
  _ data: Data,
  to file: URL,
  appendFile: (Data, URL) -> Result<Void, Error>,
  reportFailure: (Error) -> Void
) {
  if case .failure(let error) = appendFile(data, file) {
    reportFailure(error)
  }
}

/// Shared file-write implementation (must be called on logQueue)
private func writeToLogFile(_ data: Data) {
  if !didEnsureLogFilePermissions {
    // Latch only when normalization actually succeeds, so a transient failure
    // (e.g. a racing create) is retried on the next write instead of leaving
    // the log permanently world-readable.
    didEnsureLogFilePermissions =
      ensureLogParentDirectories()
      && ensureLogFileOwnerOnly(atPath: logFile)
  }
  if FileManager.default.fileExists(atPath: logFile) {
    writeToLogFile(
      data,
      to: URL(fileURLWithPath: logFile),
      appendFile: { data, file in OmiLogFileAppender.append(data, to: file) },
      reportFailure: { logFileFailureReporter.report($0) })
  } else {
    // Recreate owner-only if the file was removed mid-session.
    let created = FileManager.default.createFile(
      atPath: logFile, contents: data, attributes: [.posixPermissions: 0o600])
    if !created {
      logFileFailureReporter.report(CocoaError(.fileWriteUnknown))
    }
  }
}

// MARK: - Performance Logging

/// Log a performance event with timing info - writes to omi.log with [perf] tag
func logPerf(_ message: String, duration: Double? = nil, cpu: Bool = false) {
  guard !DesktopLogPrivacy.suppressContent else { return }
  if let sink = DesktopLogPrivacy.sink {
    sink(message)
    return
  }
  let timestamp = dateFormatter.string(from: Date())
  var parts = [logLine(timestamp: timestamp, category: "perf", message: message)]

  if let duration = duration {
    parts.append(String(format: "(%.1fms)", duration * 1000))
  }

  if cpu {
    // Get actual CPU via rusage
    var usage = rusage()
    if getrusage(RUSAGE_SELF, &usage) == 0 {
      let userTime = Double(usage.ru_utime.tv_sec) + Double(usage.ru_utime.tv_usec) / 1_000_000
      let sysTime = Double(usage.ru_stime.tv_sec) + Double(usage.ru_stime.tv_usec) / 1_000_000
      parts.append(String(format: "[cpu: user=%.2fs sys=%.2fs]", userTime, sysTime))
    }
  }

  let line = parts.joined(separator: " ")
  print(line)
  fflush(stdout)

  appendToLogFile(line)
}

/// Timer for measuring operation duration
class PerfTimer {
  private let name: String
  private let start: CFAbsoluteTime
  private let logCPU: Bool

  init(_ name: String, logCPU: Bool = false) {
    self.name = name
    self.start = CFAbsoluteTimeGetCurrent()
    self.logCPU = logCPU
  }

  func stop() {
    let duration = CFAbsoluteTimeGetCurrent() - start
    logPerf(name, duration: duration, cpu: logCPU)
  }
}

/// Runs an async block and logs how long it took.
func measurePerfAsync<T>(_ name: String, logCPU: Bool = false, _ block: @Sendable () async -> T) async -> T {
  let timer = PerfTimer(name, logCPU: logCPU)
  let result = await block()
  timer.stop()
  return result
}

/// Write to log file synchronously — guaranteed to persist even if the app terminates immediately after.
/// Use sparingly (blocks the calling thread); prefer `log()` for normal logging.
func logSync(_ message: String) {
  guard !DesktopLogPrivacy.suppressContent else { return }
  if let sink = DesktopLogPrivacy.sink {
    sink(message)
    return
  }
  let timestamp = dateFormatter.string(from: Date())
  let line = logLine(timestamp: timestamp, category: "app", message: message)
  print(line)
  fflush(stdout)

  appendToLogFileSync(line)
}

/// Write to log file and stdout
func log(_ message: String) {
  guard !DesktopLogPrivacy.suppressContent else { return }
  if let sink = DesktopLogPrivacy.sink {
    sink(message)
    return
  }
  let timestamp = dateFormatter.string(from: Date())
  let line = logLine(timestamp: timestamp, category: "app", message: message)
  print(line)
  fflush(stdout)

  // Free-form messages stay in the local log. Cloud incidents carry a bounded,
  // redacted diagnostic attachment when an error is captured instead.

  appendToLogFile(line)
}

/// Bounded, non-PII fields that may accompany a shared `logError` diagnostic.
/// Callers must construct these from enums, booleans, and numeric measurements;
/// paths, exception messages, identifiers, and user content do not belong here.
/// `Sendable` because these are produced on whichever actor detected the
/// failure and consumed on another (`AgentRuntimeProcess` -> `@MainActor`
/// ChatProvider). The element type is `any Sendable` rather than `Any` so the
/// compiler enforces the scalar-only contract above at every construction site.
struct DesktopErrorDiagnosticContext: Sendable {
  let values: [String: any Sendable]

  init(_ values: [String: any Sendable]) {
    self.values = values
  }
}

/// Log an error to stdout and the local log file (plus the beta diagnostics trail).
func logError(
  _ message: String,
  error: Error? = nil,
  context: DesktopErrorDiagnosticContext? = nil,
  fileID: StaticString = #fileID,
  function: StaticString = #function
) {
  guard !DesktopLogPrivacy.suppressContent else { return }
  if let sink = DesktopLogPrivacy.sink {
    sink(error.map { "\(message): \($0.localizedDescription)" } ?? message)
    return
  }
  let timestamp = dateFormatter.string(from: Date())
  let errorDesc = error?.localizedDescription ?? ""
  let fullMessage = error != nil ? "\(message): \(errorDesc)" : message
  let line = logLine(timestamp: timestamp, category: "error", message: fullMessage)
  print(line)
  fflush(stdout)

  appendToLogFile(line)

  let enhancedBetaDiagnostics = BetaEnhancedDiagnosticsConfiguration.isEnabled
  DesktopDiagnosticsManager.shared.recordBetaLogError(
    message: message,
    error: error,
    failureDiagnostics: context?.values,
    enabled: enhancedBetaDiagnostics)
}
