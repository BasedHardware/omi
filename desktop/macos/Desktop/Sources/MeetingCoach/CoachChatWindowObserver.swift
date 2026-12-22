import AppKit
import Foundation
import ScreenCaptureKit

// Owns chat-window task detection: OCR of one user-selected window, read only while selected.
// Captures for a replaced or stopped window are fenced off, and unchanged frames are not re-read.

struct CoachWindowSource: Identifiable, Equatable, Sendable {
  let windowID: CGWindowID
  let pid: pid_t
  let appBundleID: String
  let appName: String
  var title: String

  var id: CGWindowID { windowID }
  var label: String { title.isEmpty ? appName : "\(appName): \(title)" }

  func withTitle(_ newTitle: String) -> CoachWindowSource {
    CoachWindowSource(windowID: windowID, pid: pid, appBundleID: appBundleID, appName: appName, title: newTitle)
  }
}

enum CoachWindowCapture: Equatable, Sendable {
  case text(String, windowTitle: String? = "")
  case skipped
  case windowGone
  case permissionDeclined
  case failed
}

enum CoachWindowStatus: Equatable, Sendable {
  case off
  case watching
  case windowGone
  case permissionDeclined
  case captureFailed
  case modelFailed

  var message: String? {
    switch self {
    case .off, .watching: nil
    case .windowGone: "The chat window closed. Choose it again to keep watching."
    case .permissionDeclined: "macOS asked to confirm screen access. Approve it, then choose the window again."
    case .captureFailed: "Could not read the chat window. Watching stopped."
    case .modelFailed: "The local model could not read the chat. Watching stopped."
    }
  }
}

/// Lock-backed generation counter: a revoked or replaced source invalidates every
/// in-flight capture, including the check inside the database write.
final class CoachGenerationFence: @unchecked Sendable {
  private let lock = NSLock()
  private var value = 0

  func advance() -> Int {
    lock.withLock {
      value += 1
      return value
    }
  }
  func isCurrent(_ generation: Int) -> Bool { lock.withLock { value == generation } }
}

/// Reads exactly one user-chosen window, every few seconds, while the user keeps it on.
/// No screenshot is stored, no other window is ever substituted, and a failure stops
/// watching instead of retrying.
@MainActor
final class CoachChatWindowObserver: ObservableObject {
  static let cadence: Duration = .seconds(5)
  static let maxTextCharacters = 4_000

  @Published private(set) var source: CoachWindowSource?
  @Published private(set) var status: CoachWindowStatus = .off
  @Published private(set) var lastFoundCount = 0
  @Published private(set) var lastErrorMessage: String?

  private let store: CoachStore
  var makeExtractor: @MainActor () -> CoachCommitmentExtractor
  private var activeExtractor: CoachCommitmentExtractor
  private let capture: @Sendable (CoachWindowSource) async -> CoachWindowCapture
  private let fence = CoachGenerationFence()
  private var loop: Task<Void, Never>?
  private var lastFrame: String?
  var onProposals: (@MainActor () -> Void)?

  init(
    store: CoachStore, extractor: CoachCommitmentExtractor,
    capture: @escaping @Sendable (CoachWindowSource) async -> CoachWindowCapture = CoachChatWindowObserver.ocr
  ) {
    self.store = store
    self.makeExtractor = { extractor }
    self.activeExtractor = extractor
    self.capture = capture
  }

  func watch(_ source: CoachWindowSource) {
    let generation = select(source)
    loop = Task { [weak self] in
      while !Task.isCancelled {
        guard let self, await self.pass(generation: generation) else { return }
        try? await Task.sleep(for: Self.cadence)
      }
    }
  }

  /// Makes `source` the only watched window and returns its generation; every
  /// capture still in flight for an earlier source is fenced off.
  func select(_ source: CoachWindowSource) -> Int {
    let generation = fence.advance()
    loop?.cancel()
    loop = nil
    activeExtractor = makeExtractor()
    self.source = source
    status = .watching
    lastErrorMessage = nil
    lastFrame = nil
    lastFoundCount = 0
    return generation
  }

  func stop() {
    _ = fence.advance()
    loop?.cancel()
    loop = nil
    source = nil
    status = .off
    lastErrorMessage = nil
    lastFrame = nil
  }

  /// One capture, OCR, and extraction. Returns whether watching continues.
  func pass(generation: Int, now: Date = Date()) async -> Bool {
    guard fence.isCurrent(generation), let currentSource = source else { return false }
    var extractor = activeExtractor
    extractor.persona = makeExtractor().persona
    let result = await capture(currentSource)
    guard fence.isCurrent(generation) else { return false }
    let text: String
    let observedTitle: String?
    switch result {
    case .text(let captured, let windowTitle):
      text = captured
      observedTitle = windowTitle
    case .skipped: return true
    case .windowGone: return halt(.windowGone)
    case .permissionDeclined: return halt(.permissionDeclined)
    case .failed: return halt(.captureFailed)
    }
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return true }
    let activeSource: CoachWindowSource
    if self.source?.windowID == currentSource.windowID, self.source?.pid == currentSource.pid {
      let resolvedTitle: String
      if let observedTitle {
        resolvedTitle = observedTitle.isEmpty ? currentSource.title : observedTitle
      } else {
        // Live title could not be verified for this window; fail closed to app-only scope so text is never attributed to a stale room.
        resolvedTitle = ""
      }
      if resolvedTitle != currentSource.title {
        let updated = currentSource.withTitle(resolvedTitle)
        self.source = updated
        activeSource = updated
      } else {
        activeSource = currentSource
      }
    } else {
      activeSource = currentSource
    }
    let frameKey = "\(activeSource.label)\n\(text)"
    guard frameKey != lastFrame else { return true }
    lastFrame = frameKey
    let evidence = CoachEvidence(
      id: UUID().uuidString, label: activeSource.label, text: String(text.suffix(Self.maxTextCharacters)))
    let roomKey = CoachCandidate.chatSourceKey(appBundleID: activeSource.appBundleID, roomTitle: activeSource.title)
    let priors =
      (try? store.priorCandidates(
        sourceKey: roomKey, legacyAppKey: "chat:\(activeSource.appBundleID)", sourceLabel: activeSource.label)) ?? []
    let proposals: [CoachProposal]
    do {
      proposals = try await extractor.extract(from: [evidence], priorCandidates: priors, now: now)
    } catch {
      guard fence.isCurrent(generation) else { return false }
      let provider: CoachModelProvider =
        extractor.model is LocalServerCoachModel ? .localServer : .appleFoundationModels
      lastErrorMessage = CoachModelError.failureMessage(for: error, provider: provider, operation: .watcher)
      return halt(.modelFailed)
    }
    let fence = fence
    let inserted =
      (try? store.insertChatProposals(
        appKey: activeSource.appBundleID, roomTitle: activeSource.title, sourceLabel: activeSource.label,
        captureId: evidence.id, capturedAt: now, proposals: proposals, isCurrent: { fence.isCurrent(generation) }))
      ?? 0
    guard fence.isCurrent(generation) else { return false }
    if inserted > 0 {
      lastFoundCount += inserted
      onProposals?()
    }
    return true
  }

  private func halt(_ status: CoachWindowStatus) -> Bool {
    _ = fence.advance()
    loop = nil
    self.status = status
    lastFrame = nil
    return false
  }

  // MARK: - System

  static var screenAccessGranted: Bool { CGPreflightScreenCaptureAccess() }

  /// Visible titled windows of other apps, for the explicit picker.
  static func availableWindows() async throws -> [CoachWindowSource] {
    let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
    let own = Bundle.main.bundleIdentifier
    return content.windows.compactMap { window in
      guard window.windowLayer == 0, window.frame.width >= 200, window.frame.height >= 150,
        let app = window.owningApplication, app.bundleIdentifier != own, !app.bundleIdentifier.isEmpty
      else { return nil }
      return CoachWindowSource(
        windowID: window.windowID, pid: app.processID, appBundleID: app.bundleIdentifier,
        appName: app.applicationName, title: window.title ?? "")
    }
    .sorted { ($0.appName, $0.title) < ($1.appName, $1.title) }
  }

  @Sendable static func ocr(_ source: CoachWindowSource) async -> CoachWindowCapture {
    let preTitle = Self.liveWindowTitle(windowID: source.windowID, pid: source.pid)
    switch await ScreenCaptureService().captureWindowCGImage(windowID: source.windowID, expectedOwnerPID: source.pid)
    {
    case .success(let image):
      let postTitle = Self.liveWindowTitle(windowID: source.windowID, pid: source.pid)
      // If the user switched rooms mid-screenshot, drop the ambiguous frame and wait for the next pass.
      guard postTitle == preTitle else { return .skipped }
      guard let result = try? await RewindOCRService.shared.extractTextWithBounds(from: image) else { return .failed }
      // When liveWindowTitle is nil, pass windowTitle: nil so pass() fails closed to app-level provenance rather than trusting a stale room title.
      return .text(result.fullText, windowTitle: postTitle)
    case .windowGone: return .windowGone
    case .permissionDeclined: return .permissionDeclined
    case .failed: return .failed
    }
  }

  private static func liveWindowTitle(windowID: CGWindowID, pid: pid_t) -> String? {
    guard
      let list = CGWindowListCopyWindowInfo([.optionIncludingWindow], windowID) as? [[String: Any]],
      let info = list.first,
      let ownerPID = info[kCGWindowOwnerPID as String] as? pid_t,
      ownerPID == pid
    else { return nil }
    if let name = info[kCGWindowName as String] as? String, !name.isEmpty {
      return name
    }
    return nil
  }
}
