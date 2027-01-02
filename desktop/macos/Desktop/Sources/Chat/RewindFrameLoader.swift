import AppKit
import Foundation

/// A Rewind frame with its bytes loaded, ready to hand to a model request or
/// stage as a chat attachment.
struct LoadedRewindFrame: Equatable {
  let data: Data
  let appName: String
  let windowTitle: String?
  let timestamp: Date
}

/// Loads Rewind frames for chat surfaces that need "the screen" without
/// photographing Omi itself.
///
/// The periodic capture already skips Omi and the user's excluded apps, but
/// that guarantee is only forward-looking: removing an app from the exclusion
/// list never purges its existing rows (`RewindSettings.excludedApps` writes
/// defaults and generation markers only, and the store has no delete-by-app),
/// so pre-exclusion password-manager rows persist in the database. Exclusion
/// is therefore re-applied at READ time, here, where every consumer of frames
/// for chat funnels through.
@MainActor
final class RewindFrameLoader {
  static let shared = RewindFrameLoader()

  /// Names Omi ships under. `RewindSettings.defaultExcludedApps` already lists
  /// these, but that list is user-editable and a frame of Omi describing
  /// itself is the exact defect this loader exists to prevent, so they are
  /// filtered unconditionally rather than trusted to the setting.
  static let omiAppNames: Set<String> = [
    "Omi Computer", "Omi Beta", "Omi", "Omi Dev",
  ]

  struct Environment: Sendable {
    /// Newest-first rows from the Rewind store.
    var recentScreenshots: @Sendable (_ limit: Int) async throws -> [Screenshot]
    /// Path of the video chunk still being written; its frames cannot be
    /// decoded mid-write.
    var activeChunkPath: @Sendable () async -> String?
    /// Decodes one row's bytes (JPEG), retrying after storage initialization.
    var loadData: @Sendable (Screenshot) async throws -> Data
    /// The user's capture exclusion list.
    var excludedApps: @Sendable () -> Set<String>

    /// Computed rather than stored: every access re-wraps the same static
    /// dependencies, and a stored global of even a Sendable closure type is
    /// the kind of shared mutable state this loader exists to avoid.
    static var live: Environment {
      Environment(
        recentScreenshots: { limit in
          // The store opens lazily — on a fresh install where the capture loop
          // has never run, nothing else may have opened it, and the row query
          // would throw not-initialized and read as "no frames". Idempotent
          // and a no-op when the pool is already open for this owner.
          try await RewindDatabase.shared.initialize()
          return try await RewindDatabase.shared.getRecentScreenshots(limit: limit)
        },
        activeChunkPath: { await VideoChunkEncoder.shared.currentChunkPath },
        loadData: { screenshot in
          try await ScreenContextWorkContextBuilder.loadScreenshotDataEnsuringStorage(for: screenshot)
        },
        excludedApps: { RewindSettings.shared.excludedApps }
      )
    }
  }

  private let environment: Environment

  init(environment: Environment = .live) {
    self.environment = environment
  }

  // MARK: - Summon boundary

  /// The screen as the user left it, captured at the instant Omi's window
  /// took the front. This is the one frame the Rewind store can never have:
  /// the periodic capture excludes Omi, so once Omi is frontmost the newest
  /// stored frame only ages, and frames captured just before the summon sit
  /// in the active video chunk, which cannot be decoded mid-write. Held in
  /// memory only — it reaches the model when the user asks a screen question
  /// from main chat, the same class of evidence as the turn-scoped live
  /// capture.
  private var summonBoundary: LoadedRewindFrame?
  private var summonBoundaryOwnerID: String?

  /// Capture-and-hold the pre-summon screen. Call at the summon boundary,
  /// *before* Omi's window orders front. The pixels are grabbed synchronously
  /// (the display still shows the outgoing app); the JPEG encode is off-main
  /// and the frame is published only if the owner hasn't switched meanwhile.
  /// Capture and encode are injectable so hermetic tests can arm the
  /// boundary without a window server.
  /// Nothing is captured while screen sharing is off or an excluded app is in front, and the
  /// frame held from an earlier summon is dropped.
  @MainActor
  func recordSummonBoundary(
    sharingBlock: @Sendable () -> ScreenSharingBlock? = { ScreenSharingGate.currentBlock() },
    granted: @escaping @Sendable () -> Bool = { CGPreflightScreenCaptureAccess() },
    capture: @escaping @Sendable () -> CGImage? = { ScreenCaptureManager.captureScreenImage() },
    encode: @escaping @Sendable (CGImage) -> Data? = { ScreenCaptureManager.jpegData(from: $0, quality: 0.7) }
  ) {
    guard sharingBlock() == nil else {
      summonBoundary = nil
      return
    }
    guard granted() else { return }
    let outgoingAppName = NSWorkspace.shared.frontmostApplication?.localizedName ?? ""
    let capturedAt = Date()
    let ownerID = RuntimeOwnerIdentity.currentOwnerId()
    guard let image = capture() else { return }
    Task.detached(priority: .userInitiated) { [weak self] in
      guard let jpeg = encode(image) else { return }
      await MainActor.run { [weak self] in
        guard let self, RuntimeOwnerIdentity.currentOwnerId() == ownerID else { return }
        self.storeSummonBoundary(
          LoadedRewindFrame(
            data: jpeg,
            appName: outgoingAppName,
            windowTitle: nil,
            timestamp: capturedAt
          ),
          ownerID: ownerID
        )
      }
    }
  }

  /// Publish point for the boundary frame; also the seam hermetic tests arm.
  @MainActor
  func storeSummonBoundary(_ frame: LoadedRewindFrame, ownerID: String? = RuntimeOwnerIdentity.currentOwnerId()) {
    summonBoundary = frame
    summonBoundaryOwnerID = ownerID
  }

  /// The recorded boundary for the *current* owner, if any. Owner match is
  /// equality, not presence: a signed-out install has a nil owner on both
  /// sides of the comparison, and its boundary is as valid as anyone's.
  @MainActor
  func currentSummonBoundary() -> LoadedRewindFrame? {
    guard summonBoundaryOwnerID == RuntimeOwnerIdentity.currentOwnerId(),
      let summonBoundary,
      !environment.excludedApps().contains(summonBoundary.appName)
    else { return nil }
    return summonBoundary
  }

  /// Waits — bounded — for a boundary recorded at or after `date` to finish
  /// publishing. The summon that captures the boundary encodes its JPEG off
  /// main, so a summoner that immediately wants the referent pixels (the
  /// first-real-app card) polls here instead of taking a second, racy capture
  /// of a screen its own summon is about to cover. A boundary older than
  /// `date` belongs to an earlier summon and is never returned; when the wait
  /// expires — Omi already frontmost, capture denied, encode failed — the
  /// caller falls back like the send-time policy does.
  @MainActor
  func awaitSummonBoundary(
    recordedAfter date: Date,
    timeoutNanoseconds: UInt64 = 2_000_000_000
  ) async -> LoadedRewindFrame? {
    let deadline = DispatchTime.now().uptimeNanoseconds + timeoutNanoseconds
    while DispatchTime.now().uptimeNanoseconds <= deadline {
      if let boundary = currentSummonBoundary(), boundary.timestamp >= date { return boundary }
      try? await Task.sleep(nanoseconds: 50_000_000)
    }
    return nil
  }

  /// Whether a row may ever be surfaced: not Omi itself, not a capture-excluded
  /// app (privacy — exclusion is not retroactive), and not a frame inside the
  /// video chunk still being written.
  func isAttachable(_ screenshot: Screenshot, activeChunkPath: String?) -> Bool {
    guard !Self.omiAppNames.contains(screenshot.appName) else { return false }
    guard !environment.excludedApps().contains(screenshot.appName) else { return false }
    if screenshot.usesVideoStorage, let chunk = screenshot.videoChunkPath, chunk == activeChunkPath {
      return false
    }
    return true
  }

  /// Newest-first attachable rows, metadata only — no decode. Cheap enough to
  /// consult per send for a staleness decision, and the picker's row source.
  func attachableRows(limit: Int) async -> [Screenshot] {
    let rows = (try? await environment.recentScreenshots(limit)) ?? []
    let activeChunk = await environment.activeChunkPath()
    return rows.filter { isAttachable($0, activeChunkPath: activeChunk) }
  }

  /// The newest attachable row, metadata only.
  func latestAttachableRow(limit: Int = 25) async -> Screenshot? {
    await attachableRows(limit: limit).first
  }

  /// The newest attachable frame with its bytes loaded. A row whose bytes fail
  /// to load falls through to the next older one; rows are newest-first, so
  /// the first one past the age bound ends the search.
  func loadLatestAttachableFrame(
    limit: Int = 25,
    maxAgeSeconds: TimeInterval? = nil,
    now: Date = Date()
  ) async -> LoadedRewindFrame? {
    for row in await attachableRows(limit: limit) {
      if let maxAgeSeconds, now.timeIntervalSince(row.timestamp) > maxAgeSeconds { return nil }
      guard let data = try? await environment.loadData(row) else { continue }
      return LoadedRewindFrame(
        data: data,
        appName: row.appName,
        windowTitle: row.windowTitle,
        timestamp: row.timestamp
      )
    }
    return nil
  }

  /// Bytes for a row the user picked.
  ///
  /// The decode suspends, and exclusion is re-applied at read time because it
  /// is not retroactive in the store — so the row must still be attachable
  /// *after* the bytes arrive, not just when the caller picked it. A row whose
  /// app the user excluded (or whose chunk became active) while the decode ran
  /// yields no pixels.
  func loadData(for row: Screenshot) async -> Data? {
    guard let data = try? await environment.loadData(row) else { return nil }
    let activeChunk = await environment.activeChunkPath()
    guard isAttachable(row, activeChunkPath: activeChunk) else { return nil }
    return data
  }

  /// Bytes for a row the picker offered by id. Re-reads the newest rows to
  /// resolve the id: the query is a bounded indexed read, and the picker's
  /// rows are metadata only, so this keeps the row model free of storage
  /// types.
  func loadData(forRowID rowID: Int64, limit: Int = 25) async -> Data? {
    guard
      let row = await attachableRows(limit: limit).first(where: { $0.id == rowID })
    else { return nil }
    return await loadData(for: row)
  }
}
