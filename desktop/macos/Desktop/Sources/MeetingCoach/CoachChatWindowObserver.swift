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
  let title: String

  var id: CGWindowID { windowID }
  var label: String { title.isEmpty ? appName : "\(appName): \(title)" }
}

enum CoachWindowCapture: Equatable, Sendable {
  case text(String)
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
    case .modelFailed: "Apple Intelligence could not read the chat. Watching stopped."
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

  private let store: CoachStore
  private let extractor: CoachCommitmentExtractor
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
    self.extractor = extractor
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
    self.source = source
    status = .watching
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
    lastFrame = nil
  }

  /// One capture, OCR, and extraction. Returns whether watching continues.
  func pass(generation: Int, now: Date = Date()) async -> Bool {
    guard fence.isCurrent(generation), let source else { return false }
    let result = await capture(source)
    guard fence.isCurrent(generation) else { return false }
    let text: String
    switch result {
    case .text(let captured): text = captured
    case .windowGone: return halt(.windowGone)
    case .permissionDeclined: return halt(.permissionDeclined)
    case .failed: return halt(.captureFailed)
    }
    guard text != lastFrame else { return true }
    lastFrame = text
    let evidence = CoachEvidence(
      id: UUID().uuidString, label: source.label, text: String(text.suffix(Self.maxTextCharacters)))
    let proposals: [CoachProposal]
    do {
      proposals = try await extractor.extract(from: [evidence], now: now)
    } catch {
      guard fence.isCurrent(generation) else { return false }
      return halt(.modelFailed)
    }
    let fence = fence
    let inserted =
      (try? store.insertChatProposals(
        appKey: source.appBundleID, sourceLabel: source.label, captureId: evidence.id, capturedAt: now,
        proposals: proposals, isCurrent: { fence.isCurrent(generation) })) ?? 0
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
    switch await ScreenCaptureService().captureWindowCGImage(windowID: source.windowID, expectedOwnerPID: source.pid)
    {
    case .success(let image):
      guard let result = try? await RewindOCRService.shared.extractTextWithBounds(from: image) else { return .failed }
      return .text(result.fullText)
    case .windowGone: return .windowGone
    case .permissionDeclined: return .permissionDeclined
    case .failed: return .failed
    }
  }
}
