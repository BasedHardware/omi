@preconcurrency import AVFoundation
@preconcurrency import AppKit
import Foundation
import OmiSupport

/// Coordinates the capture → storage → database → OCR pipeline for Rewind
actor RewindIndexer {
  static let shared = RewindIndexer()

  /// Capture provenance is sampled once per session so every new row carries
  /// a stable canonical-memory identity plus a user-facing computer name.
  private let currentComputerName = Host.current().localizedName
  /// Resolved on first frame write, not at actor init: `ClientDeviceService`
  /// may read the login Keychain, and `RewindIndexer.shared` is touched by
  /// owner-transition finalization (RuntimeOwnerIdentity) that tests and
  /// headless automation run before any UI/keychain unlock exists. The device
  /// id is stable for the process lifetime, so deferring the read preserves
  /// provenance while keeping init keychain-free.
  private var cachedClientDeviceId: String?
  private var currentClientDeviceId: String {
    if let cachedClientDeviceId { return cachedClientDeviceId }
    let resolved = ClientDeviceService.shared.clientDeviceId
    cachedClientDeviceId = resolved
    return resolved
  }

  private var isInitialized = false
  private var isInitializing = false
  /// The effective-owner fence sets this before releasing storage for owner A
  /// and clears it only after the database targets the committed next owner.
  /// Frames arriving in that window are dropped instead of recreating A paths.
  private var ownerTransitionSuspended = false

  /// OCR frequency: only run OCR every Nth frame to reduce CPU
  private var framesSinceLastOCR = 0
  private let ocrEveryNthFrame = 3
  /// The last kept frame, while its text has not been read.
  private var unreadScreenshot: Screenshot?

  /// OCR stats for periodic logging
  private var statsTotalFrames = 0
  private var statsOCRRan = 0
  private var statsSkippedFrequency = 0
  private var statsSkippedDedup = 0
  private var statsLastLogTime = Date()
  private let statsLogInterval: TimeInterval = 60

  /// Drop repeated static captures, but keep periodic anchors so long-running
  /// unchanged screens still appear in the timeline.
  private let frameDedupeMaxInterval: TimeInterval = 30.0
  private var lastEncodedFrameSignature: FrameDedupeSignature?
  private var lastEncodedFrameTimestamp: Date?

  /// Backoff state for initialization retries
  private var initFailureCount = 0
  private var nextRetryTime: Date = .distantPast
  private static let maxBackoffSeconds: Double = 300  // Cap at 5 minutes

  /// Retention enforcement: prune screenshots/video older than the user's
  /// `rewindRetentionDays` setting. `.distantPast` means the first frame after
  /// launch runs cleanup immediately; afterwards it runs at most every 6h.
  private var lastRetentionCleanupAt: Date = .distantPast
  private let retentionCleanupInterval: TimeInterval = 6 * 60 * 60
  private var isRetentionCleanupRunning = false

  // MARK: - Initialization

  private init() {}

  /// Both capture variants use this boundary after storing OCR. The caller schedules
  /// it off the capture path; no plan fetch or engine asset request blocks capture.
  nonisolated static func indexScreenshotEmbeddings(
    id: Int64, timestamp: Date, ocrText: String, appName: String, windowTitle: String?,
    ownerSnapshot: RewindCaptureOwnerSnapshot,
    runtime: LocalEmbeddingRuntime = .makeDefault(),
    policy: @Sendable (LocalEmbeddingRuntime.Selection, LocalEmbeddingKillSwitches) -> ScreenEmbeddingPolicy = {
      ScreenEmbeddingPolicy.cached(localRoute: $0, killSwitches: $1)
    },
    cloud: OCREmbeddingService = .shared,
    localIndexer: LocalEmbeddingIndexer = .shared,
    record: @Sendable (ScreenEmbeddingPolicy) -> Void = { $0.recordRoute() }
  ) async {
    guard ownerSnapshot.isCurrent() else { return }
    let selection = await runtime.selectEngine()
    guard ownerSnapshot.isCurrent(), !Task.isCancelled else { return }
    let decision = policy(selection, runtime.killSwitches)
    record(decision)
    if decision.shouldEmbedWithGemini {
      await cloud.embedScreenshot(
        id: id, timestamp: timestamp, ocrText: ocrText, appName: appName,
        windowTitle: windowTitle, ownerSnapshot: ownerSnapshot)
    }
    if decision.shouldIndexLocally, case .engine(let engine) = selection {
      await localIndexer.indexScreenshot(
        id: id, ocrText: ocrText, appName: appName, windowTitle: windowTitle,
        owner: ownerSnapshot, runtime: runtime, engine: engine)
    }
  }

  /// Reset the indexer state so it re-initializes on the next frame.
  /// Called during sign-out to avoid stale `isInitialized = true` after the database is closed.
  func reset() {
    resetInitializationState()
    log("RewindIndexer: Reset (will re-initialize on next frame)")
  }

  func suspendForOwnerTransition() {
    RewindCaptureOwnerGeneration.beginTransition()
    ownerTransitionSuspended = true
    unreadScreenshot = nil
    resetInitializationState()
    log("RewindIndexer: Suspended for effective-owner transition")
  }

  func resumeAfterOwnerTransition() {
    ownerTransitionSuspended = false
    RewindCaptureOwnerGeneration.endTransition()
    log("RewindIndexer: Resumed after effective-owner transition")
  }

  func isOwnerTransitionSuspendedForTesting() -> Bool {
    ownerTransitionSuspended
  }

  private func resetInitializationState() {
    isInitialized = false
    isInitializing = false
    initFailureCount = 0
    nextRetryTime = .distantPast
    lastEncodedFrameSignature = nil
    lastEncodedFrameTimestamp = nil
  }

  /// Initialize all Rewind services
  func initialize() async throws {
    guard !ownerTransitionSuspended else {
      throw RewindError.storageError("Rewind initialization is suspended during an effective-owner transition")
    }
    let databaseIsInitialized = await RewindDatabase.shared.isInitialized
    guard !(isInitialized && databaseIsInitialized), !isInitializing else { return }
    // RewindDatabase can close itself after repeated I/O/corruption errors.
    // Its readiness, not this cached flag, is authoritative.
    isInitialized = false
    isInitializing = true
    defer { isInitializing = false }

    log("RewindIndexer: Initializing...")

    // Initialize database
    try await RewindDatabase.shared.initialize()

    // Initialize storage
    try await RewindStorage.shared.initialize()
    await retryPendingExcludedVideoChunkCleanups()

    isInitialized = true
    initFailureCount = 0
    log("RewindIndexer: Initialized successfully")

    // Set up power monitor to backfill OCR when AC reconnects
    setupPowerMonitorCallback()

    Task(priority: .utility) {
      await RewindDatabase.shared.buildFrameIndexesIfNeeded()
    }

    // Kick off OCR embedding backfill in background
    Task(priority: .background) {
      await OCREmbeddingService.shared.backfillIfNeeded()
    }
    Task(priority: .background) {
      await LocalEmbeddingIndexer.shared.backfillIfNeeded()
    }

    // Reduce ocrDataJson float precision for existing rows (one-time migration)
    Task(priority: .background) {
      await RewindDatabase.shared.reduceOCRDataPrecisionIfNeeded()
    }
  }

  /// Try to initialize with exponential backoff. Returns true if initialized.
  private func ensureInitialized() async -> Bool {
    guard !ownerTransitionSuspended else { return false }
    let databaseIsInitialized = await RewindDatabase.shared.isInitialized
    if isInitialized && databaseIsInitialized { return true }

    // RewindDatabase can close itself after recovery while this actor retains
    // its cached initialized flag; only the database can confirm readiness.
    if isInitialized { isInitialized = false }

    // Check backoff timer - skip if too soon after last failure
    if Date() < nextRetryTime {
      return false
    }

    do {
      try await initialize()
      return true
    } catch {
      initFailureCount += 1
      // Exponential backoff: 2s, 4s, 8s, 16s, ... capped at 5 minutes
      let backoffSeconds = min(pow(2.0, Double(initFailureCount)), Self.maxBackoffSeconds)
      nextRetryTime = Date().addingTimeInterval(backoffSeconds)

      // First 3 failures: log as errors (logError) for diagnostics.
      // After that: log locally only (log) to avoid flooding the log with a known-dead DB.
      if initFailureCount <= 3 {
        logError(
          "RewindIndexer: Failed to initialize (attempt \(initFailureCount), next retry in \(Int(backoffSeconds))s): \(error)"
        )
      } else if initFailureCount % 10 == 0 {
        log(
          "RewindIndexer: Still failing to initialize (attempt \(initFailureCount), next retry in \(Int(backoffSeconds))s)"
        )
      }
      return false
    }
  }

  // MARK: - OCR Stats

  private enum OCROutcome { case ran, skippedFrequency, skippedDedup }

  private func recordOCROutcome(_ outcome: OCROutcome) {
    statsTotalFrames += 1
    switch outcome {
    case .ran: statsOCRRan += 1
    case .skippedFrequency: statsSkippedFrequency += 1
    case .skippedDedup: statsSkippedDedup += 1
    }

    let now = Date()
    if now.timeIntervalSince(statsLastLogTime) >= statsLogInterval {
      let parts = [
        "\(statsTotalFrames) frames", "\(statsOCRRan) OCR'd", "\(statsSkippedFrequency) skipped (frequency)",
        "\(statsSkippedDedup) skipped (dedup)",
      ]
      log("RewindIndexer: Last \(Int(statsLogInterval))s — \(parts.joined(separator: ", "))")
      statsTotalFrames = 0
      statsOCRRan = 0
      statsSkippedFrequency = 0
      statsSkippedDedup = 0
      statsLastLogTime = now
    }
  }

  private func makeFrameDedupeSignature(cgImage: CGImage, appName: String, windowTitle: String?) -> FrameDedupeSignature
  {
    FrameDedupeSignature(
      fingerprint: RewindOCRService.dHash(of: cgImage),
      width: cgImage.width,
      height: cgImage.height,
      appName: appName,
      windowTitle: windowTitle
    )
  }

  private func shouldSkipFrameForDedupe(_ signature: FrameDedupeSignature, timestamp: Date) async -> Bool {
    guard await VideoChunkEncoder.shared.hasFinalizedChunkForDedupe() else {
      return false
    }

    guard let lastSignature = lastEncodedFrameSignature,
      let lastTimestamp = lastEncodedFrameTimestamp,
      signature == lastSignature
    else {
      return false
    }

    return timestamp.timeIntervalSince(lastTimestamp) <= frameDedupeMaxInterval
  }

  private func markFrameEncodedForDedupe(_ signature: FrameDedupeSignature, timestamp: Date) {
    lastEncodedFrameSignature = signature
    lastEncodedFrameTimestamp = timestamp
  }

  /// The frame just captured matches the last one kept, whose text the every-third-frame
  /// rule passed over. Later copies of a still page are dropped before that rule counts
  /// them, so read it now: at most one extra read per page, and none while the screen changes.
  private func readTextOfStillFrame(_ cgImage: CGImage, snapshot: RewindCaptureExclusionSnapshot) async {
    guard let screenshot = unreadScreenshot, let id = screenshot.id else { return }
    unreadScreenshot = nil
    if await RewindOCRService.shared.shouldSkipOCR(for: cgImage) { return }
    framesSinceLastOCR = 0
    recordOCROutcome(.ran)
    do {
      let result = try await Task(priority: .utility) {
        try await RewindOCRService.shared.extractTextWithBounds(from: cgImage)
      }.value
      guard !ownerTransitionSuspended, RewindCaptureExclusionGeneration.isCurrent(snapshot) else { return }
      try await RewindDatabase.shared.updateOCRResult(id: id, ocrResult: result)
      guard !result.fullText.isEmpty else { return }
      Task(priority: .utility) {
        await Self.indexScreenshotEmbeddings(
          id: id, timestamp: screenshot.timestamp, ocrText: result.fullText, appName: screenshot.appName,
          windowTitle: screenshot.windowTitle, ownerSnapshot: snapshot.ownerSnapshot)
      }
    } catch {
      logError("RewindIndexer: OCR failed for a still frame", error: error)
    }
  }

  // MARK: - Frame Processing

  /// Process a captured frame from ProactiveAssistantsPlugin
  func processFrame(
    _ frame: CapturedFrame,
    exclusionSnapshot: RewindCaptureExclusionSnapshot? = nil
  ) async {
    // Ensure initialized with backoff
    guard await ensureInitialized() else { return }
    guard let snapshot = exclusionSnapshot ?? RewindCaptureExclusionGeneration.snapshot(appName: frame.appName),
      snapshot.appName == frame.appName,
      RewindCaptureExclusionGeneration.isCurrent(snapshot)
    else { return }
    scheduleRetentionCleanupIfDue()

    do {
      // Convert JPEG to CGImage for video encoding.
      // Wrap in autoreleasepool so the NSImage and its internal Obj-C
      // representations are released promptly instead of accumulating.
      let cgImage: CGImage? = autoreleasepool {
        guard let nsImage = NSImage(data: frame.jpegData) else { return nil }
        return nsImage.cgImage(forProposedRect: nil, context: nil, hints: nil)
      }

      guard let cgImage = cgImage else {
        logError("RewindIndexer: Failed to create CGImage from frame data")
        return
      }

      let dedupeSignature = makeFrameDedupeSignature(
        cgImage: cgImage, appName: frame.appName, windowTitle: frame.windowTitle)
      if await shouldSkipFrameForDedupe(dedupeSignature, timestamp: frame.captureTime) {
        await readTextOfStillFrame(cgImage, snapshot: snapshot)
        return
      }

      // Add frame to video encoder
      let encodedFrame = try await encodeFrameIfCurrent(
        image: cgImage, timestamp: frame.captureTime, snapshot: snapshot)

      // Frame was dropped by encoder (e.g. aspect ratio debounce) — skip DB insert
      // since there's no video chunk to load later
      guard let encodedFrame = encodedFrame else { return }
      guard !ownerTransitionSuspended else { return }

      // OCR gating: throttle frequency, deduplicate, then check battery
      var ocrText: String?
      var ocrDataJson: String?
      var isIndexed = false
      var textUnread = false

      framesSinceLastOCR += 1
      if framesSinceLastOCR < ocrEveryNthFrame {
        recordOCROutcome(.skippedFrequency)
        isIndexed = true
        textUnread = true
      } else if await RewindOCRService.shared.shouldSkipOCR(for: cgImage) {
        recordOCROutcome(.skippedDedup)
        isIndexed = true
      } else {
        framesSinceLastOCR = 0
        recordOCROutcome(.ran)
        do {
          let ocrResult = try await Task(priority: .utility) {
            try await RewindOCRService.shared.extractTextWithBounds(from: cgImage)
          }.value
          ocrText = ocrResult.fullText
          if let data = try? JSONEncoder().encode(ocrResult) {
            ocrDataJson = String(data: data, encoding: .utf8)
          }
          isIndexed = true
        } catch {
          logError("RewindIndexer: OCR failed for frame: \(error)")
        }
      }

      // Persist the JPEG we already have so the timeline can show this frame before its
      // video chunk finalizes (video storage wins once the chunk is readable).
      let livePath =
        (try? await RewindStorage.shared.saveLiveScreenshot(
          jpegData: frame.jpegData, timestamp: frame.captureTime)) ?? ""

      // Create database record with video reference and OCR results
      let screenshot = Screenshot(
        timestamp: frame.captureTime,
        appName: frame.appName,
        windowTitle: frame.windowTitle,
        imagePath: livePath,
        videoChunkPath: encodedFrame.videoChunkPath,
        frameOffset: encodedFrame.frameOffset,
        ocrText: ocrText,
        ocrDataJson: ocrDataJson,
        isIndexed: isIndexed,
        deviceName: currentComputerName,
        clientDeviceId: currentClientDeviceId
      )

      guard !ownerTransitionSuspended else { return }
      let inserted = try await insertScreenshotIfCurrent(screenshot, snapshot: snapshot)
      await RewindDatabase.shared.reportQuerySuccess()
      guard RewindCaptureExclusionGeneration.isCurrent(snapshot) else { return }
      markFrameEncodedForDedupe(dedupeSignature, timestamp: frame.captureTime)
      unreadScreenshot = textUnread ? inserted : nil

      // Embed OCR text for semantic search (non-blocking)
      if let ocrText = ocrText, !ocrText.isEmpty, let id = inserted.id {
        Task(priority: .utility) {
          await Self.indexScreenshotEmbeddings(
            id: id, timestamp: frame.captureTime, ocrText: ocrText, appName: frame.appName,
            windowTitle: frame.windowTitle,
            ownerSnapshot: snapshot.ownerSnapshot)
        }
      }

      // Notify that a new frame was captured (for live UI updates)
      DispatchQueue.main.async {
        NotificationCenter.default.post(name: .rewindFrameCaptured, object: nil)
      }

    } catch {
      if await discardAbandonedVideoChunkIfNeeded(error) {
        return
      }
      logError("RewindIndexer: Failed to process frame", error: error)
      await RewindDatabase.shared.reportQueryError(error)
    }
  }

  /// JPEG-encode a frame and stash it as a live preview for the still-unfinalized video chunk.
  /// Returns "" when encoding or storage is unavailable — the frame then stays hidden until its
  /// chunk finalizes, exactly as before live previews existed.
  private static func saveLiveJPEG(cgImage: CGImage, timestamp: Date) async -> String {
    let data = NSMutableData()
    guard
      let destination = CGImageDestinationCreateWithData(data as CFMutableData, "public.jpeg" as CFString, 1, nil)
    else { return "" }
    CGImageDestinationAddImage(
      destination, cgImage, [kCGImageDestinationLossyCompressionQuality: 0.8] as CFDictionary)
    guard CGImageDestinationFinalize(destination) else { return "" }
    return
      (try? await RewindStorage.shared.saveLiveScreenshot(jpegData: data as Data, timestamp: timestamp))
      ?? ""
  }

  /// Process a frame directly from a CGImage (macOS 14+ path, avoids JPEG decode round-trip)
  func processFrame(
    cgImage: CGImage,
    appName: String,
    windowTitle: String?,
    captureTime: Date,
    exclusionSnapshot: RewindCaptureExclusionSnapshot? = nil
  ) async {
    guard await ensureInitialized() else { return }
    guard let snapshot = exclusionSnapshot ?? RewindCaptureExclusionGeneration.snapshot(appName: appName),
      snapshot.appName == appName,
      RewindCaptureExclusionGeneration.isCurrent(snapshot)
    else { return }
    scheduleRetentionCleanupIfDue()

    do {
      let dedupeSignature = makeFrameDedupeSignature(cgImage: cgImage, appName: appName, windowTitle: windowTitle)
      if await shouldSkipFrameForDedupe(dedupeSignature, timestamp: captureTime) {
        await readTextOfStillFrame(cgImage, snapshot: snapshot)
        return
      }

      // Add frame to video encoder (CGImage directly, no decode needed)
      let encodedFrame = try await encodeFrameIfCurrent(
        image: cgImage, timestamp: captureTime, snapshot: snapshot)

      // Frame was dropped by encoder (e.g. aspect ratio debounce) — skip DB insert
      guard let encodedFrame = encodedFrame else { return }
      guard !ownerTransitionSuspended else { return }

      // OCR gating: throttle frequency, deduplicate, then check battery
      var ocrText: String?
      var ocrDataJson: String?
      var isIndexed = false
      var textUnread = false

      framesSinceLastOCR += 1
      if framesSinceLastOCR < ocrEveryNthFrame {
        recordOCROutcome(.skippedFrequency)
        isIndexed = true
        textUnread = true
      } else if await RewindOCRService.shared.shouldSkipOCR(for: cgImage) {
        recordOCROutcome(.skippedDedup)
        isIndexed = true
      } else {
        framesSinceLastOCR = 0
        recordOCROutcome(.ran)
        do {
          let ocrResult = try await Task(priority: .utility) {
            try await RewindOCRService.shared.extractTextWithBounds(from: cgImage)
          }.value
          ocrText = ocrResult.fullText
          if let data = try? JSONEncoder().encode(ocrResult) {
            ocrDataJson = String(data: data, encoding: .utf8)
          }
          isIndexed = true
        } catch {
          logError("RewindIndexer: OCR failed for CGImage frame: \(error)")
        }
      }

      // Persist a JPEG so the timeline can show this frame before its video chunk finalizes
      // (video storage wins once the chunk is readable).
      let livePath = await Self.saveLiveJPEG(cgImage: cgImage, timestamp: captureTime)

      let screenshot = Screenshot(
        timestamp: captureTime,
        appName: appName,
        windowTitle: windowTitle,
        imagePath: livePath,
        videoChunkPath: encodedFrame.videoChunkPath,
        frameOffset: encodedFrame.frameOffset,
        ocrText: ocrText,
        ocrDataJson: ocrDataJson,
        isIndexed: isIndexed,
        deviceName: currentComputerName,
        clientDeviceId: currentClientDeviceId
      )

      guard !ownerTransitionSuspended else { return }
      let inserted = try await insertScreenshotIfCurrent(screenshot, snapshot: snapshot)
      await RewindDatabase.shared.reportQuerySuccess()
      guard RewindCaptureExclusionGeneration.isCurrent(snapshot) else { return }
      markFrameEncodedForDedupe(dedupeSignature, timestamp: captureTime)
      unreadScreenshot = textUnread ? inserted : nil

      // Embed OCR text for semantic search (non-blocking)
      if let ocrText = ocrText, !ocrText.isEmpty, let id = inserted.id {
        Task(priority: .utility) {
          await Self.indexScreenshotEmbeddings(
            id: id, timestamp: captureTime, ocrText: ocrText, appName: appName, windowTitle: windowTitle,
            ownerSnapshot: snapshot.ownerSnapshot)
        }
      }

      DispatchQueue.main.async {
        NotificationCenter.default.post(name: .rewindFrameCaptured, object: nil)
      }

    } catch {
      if await discardAbandonedVideoChunkIfNeeded(error) {
        return
      }
      logError(
        "RewindIndexer: Failed to process CGImage frame",
        error: error,
        context: StorageFailureDiagnostics.context(
          pathClass: "video-chunk",
          containingURL: DesktopLocalProfile.applicationSupportURL(),
          databaseURL: nil,
          error: error,
          appIsTerminating: RewindDatabase.isTerminationInProgress))
      await RewindDatabase.shared.reportQueryError(error)
    }
  }

  // MARK: - Cleanup

  /// Enforce the data-retention window if a cleanup is due. Throttled to once
  /// per `retentionCleanupInterval` and fire-and-forget so frame ingestion is
  /// never blocked by deletion. Called from the frame pipeline; the first frame
  /// after launch prunes anything past the retention setting.
  private func scheduleRetentionCleanupIfDue() {
    guard Date().timeIntervalSince(lastRetentionCleanupAt) >= retentionCleanupInterval else { return }
    lastRetentionCleanupAt = Date()
    Task { await self.runCleanup() }
  }

  /// Run cleanup to remove old screenshots
  func runCleanup() async {
    guard !isRetentionCleanupRunning else {
      log("RewindIndexer: Cleanup already in progress, skipping")
      return
    }
    isRetentionCleanupRunning = true
    defer { isRetentionCleanupRunning = false }

    let retentionDays = RewindSettings.shared.retentionDays

    // "Keep everything" is the absence of a cutoff, not a very old one. Returning here — before
    // the database is even opened — is what lets a Rewind timeline be all-time: there is no pass
    // that could delete the oldest day out from under it.
    guard let cutoffDate = RewindSettings.retentionCutoff(retentionDays: retentionDays) else {
      return
    }

    do {
      // Ensure recovery has a chance to run if a previous cleanup closed the DB
      // after a corruption/I/O error.
      try await RewindDatabase.shared.initialize()

      // Delete from database and get paths to delete
      let deleteResult = try await RewindDatabase.shared.deleteScreenshotsOlderThan(cutoffDate)

      // Delete legacy JPEG files
      if !deleteResult.imagePaths.isEmpty {
        await RewindStorage.shared.deleteScreenshots(relativePaths: deleteResult.imagePaths)
      }

      // Delete orphaned video chunks (all frames deleted)
      if !deleteResult.orphanedVideoChunks.isEmpty {
        await RewindStorage.shared.deleteVideoChunks(relativePaths: deleteResult.orphanedVideoChunks)
      }

      // Clean up empty directories
      try await RewindStorage.shared.cleanupEmptyDirectories()

      let totalDeleted = deleteResult.imagePaths.count + deleteResult.orphanedVideoChunks.count
      if totalDeleted > 0 {
        log(
          "RewindIndexer: Cleaned up \(deleteResult.imagePaths.count) old JPEGs and \(deleteResult.orphanedVideoChunks.count) video chunks"
        )
      }

    } catch {
      logError("RewindIndexer: Cleanup failed: \(error)")
    }
  }

  /// Stop the indexer and return whether pending video frames flushed successfully.
  @discardableResult
  func stop() async -> Bool {
    // Flush any pending video frames before stopping
    do {
      _ = try await RewindStorage.shared.flushCurrentVideoChunk()
    } catch {
      _ = await discardAbandonedVideoChunkIfNeeded(error)
      logError("RewindIndexer: Failed to flush video chunk", error: error)
      return false
    }

    log("RewindIndexer: Stopped")
    return true
  }

  // MARK: - OCR Backfill (battery → AC)

  private var isBackfilling = false

  /// Run OCR on screenshots that were skipped due to battery
  func backfillUnindexedScreenshots() async {
    guard !isBackfilling else {
      log("RewindIndexer: Backfill already in progress, skipping")
      return
    }
    guard await ensureInitialized() else { return }

    isBackfilling = true
    defer { isBackfilling = false }

    log("RewindIndexer: Starting OCR backfill for battery-skipped screenshots...")
    var totalProcessed = 0
    let batchSize = 10

    do {
      while true {
        if PowerMonitor.cachedBatteryState() {
          log("RewindIndexer: Backfill paused — back on battery after \(totalProcessed) screenshots")
          return
        }

        let pending = try await RewindDatabase.shared.getBatterySkippedScreenshots(limit: batchSize)
        if pending.isEmpty { break }

        for screenshot in pending {
          if PowerMonitor.cachedBatteryState() {
            log("RewindIndexer: Backfill paused — back on battery after \(totalProcessed) screenshots")
            return
          }

          guard let id = screenshot.id else { continue }

          let outcome = await Self.backfillBatterySkippedRow(
            id: id,
            loadImageData: { try await RewindStorage.shared.loadScreenshotData(for: screenshot) },
            recognize: { cgImage in
              try await Task(priority: .utility) {
                try await RewindOCRService.shared.extractTextWithBounds(from: cgImage)
              }.value
            },
            save: { ocrResult in
              try await RewindDatabase.shared.updateOCRResult(id: id, ocrResult: ocrResult)
            },
            clearSkipped: { try? await RewindDatabase.shared.clearSkippedForBattery(id: id) }
          )
          if outcome == .indexed {
            totalProcessed += 1
          }

          // Small delay to avoid hogging CPU
          try? await Task.sleep(nanoseconds: 100_000_000)  // 100ms
        }
      }

      log("RewindIndexer: OCR backfill complete — processed \(totalProcessed) screenshots")
    } catch {
      logError("RewindIndexer: OCR backfill failed: \(error)")
    }
  }

  enum BatteryBackfillOutcome: Equatable {
    case indexed
    case cleared
  }

  /// OCRs one battery-skipped screenshot. Every outcome other than `.indexed`
  /// clears `skippedForBattery`, so a permanently broken row (missing file,
  /// corrupted chunk, undecodable image) cannot be re-queried forever.
  static func backfillBatterySkippedRow(
    id: Int64,
    loadImageData: @Sendable () async throws -> Data,
    recognize: @Sendable (CGImage) async throws -> OCRResult,
    save: @Sendable (OCRResult) async throws -> Void,
    clearSkipped: @Sendable () async -> Void
  ) async -> BatteryBackfillOutcome {
    do {
      let imageData = try await loadImageData()
      // Release the decoded bitmap per row instead of accumulating it across the loop.
      let cgImage = autoreleasepool {
        NSImage(data: imageData)?.cgImage(forProposedRect: nil, context: nil, hints: nil)
      }
      guard let cgImage else {
        logError("RewindIndexer: Backfill skipping undecodable screenshot \(id) (\(imageData.count) bytes)")
        await clearSkipped()
        return .cleared
      }

      let ocrResult = try await recognize(cgImage)
      try await save(ocrResult)
      return .indexed
    } catch RewindError.screenshotNotFound {
      // Screenshot/video file is permanently missing — clear skippedForBattery so we don't retry forever
      await clearSkipped()
    } catch let RewindError.corruptedVideoChunk(path) {
      log("RewindIndexer: Skipping corrupted chunk \(path) for screenshot \(id)")
      await clearSkipped()
    } catch {
      logError("RewindIndexer: Backfill OCR failed for screenshot \(id): \(error)")
      // Clear flag to prevent infinite retry loop for permanently broken screenshots
      await clearSkipped()
    }
    return .cleared
  }

  /// Set up PowerMonitor callback for OCR backfill on AC reconnect
  func setupPowerMonitorCallback() {
    Task { @MainActor in
      PowerMonitor.shared.onACReconnected = {
        Task {
          await RewindIndexer.shared.backfillUnindexedScreenshots()
          await LocalEmbeddingIndexer.shared.backfillIfNeeded()
        }
      }
    }
  }

  // MARK: - Statistics

  /// Get indexer statistics
  func getStats() async -> (total: Int, indexed: Int, storageSize: Int64)? {
    do {
      let dbStats = try await RewindDatabase.shared.getStats()
      let storageSize = try await RewindStorage.shared.getTotalStorageSize()
      return (dbStats.total, dbStats.indexed, storageSize)
    } catch {
      logError("RewindIndexer: Failed to get stats: \(error)")
      return nil
    }
  }

  // MARK: - Database Rebuild

  /// Rebuild database from existing video files
  /// This scans all video chunks and recreates database entries
  /// - Parameter progressCallback: Called with progress (0.0 to 1.0) as rebuild proceeds
  func rebuildFromVideoFiles(progressCallback: @escaping (Double) -> Void) async throws {
    log("RewindIndexer: Starting database rebuild from video files...")

    // Ensure initialized
    if !isInitialized {
      try await initialize()
    }

    // Get all video chunk files
    let videoChunks = try await RewindStorage.shared.getAllVideoChunks()
    let totalChunks = videoChunks.count

    if totalChunks == 0 {
      log("RewindIndexer: No video chunks found to rebuild from")
      progressCallback(1.0)
      return
    }

    log("RewindIndexer: Found \(totalChunks) video chunks to process")

    var processedChunks = 0
    var totalFrames = 0
    var failureSummary = RewindRebuildFailureSummary(totalChunks: totalChunks)

    for chunkInfo in videoChunks {
      defer {
        processedChunks += 1
        progressCallback(Double(processedChunks) / Double(totalChunks))
      }

      // Recorded since the reset: its rows hold the app name and text a rebuild cannot restore.
      if (try? await RewindDatabase.shared.hasDescribedScreenshots(videoChunkPath: chunkInfo.relativePath)) == true {
        continue
      }

      let screenshots: [Screenshot]
      do {
        screenshots = try await Self.reconstructedScreenshots(from: chunkInfo)
      } catch RewindChunkExtractionError.unparseablePath {
        failureSummary.record(.unparseablePath)
        log("RewindIndexer: Cannot rebuild chunk with an unparseable path: \(chunkInfo.relativePath)")
        continue
      } catch RewindChunkExtractionError.zeroFrames {
        failureSummary.record(.zeroFrames)
        log("RewindIndexer: Cannot rebuild zero-frame chunk: \(chunkInfo.relativePath)")
        continue
      } catch RewindChunkExtractionError.invalidTimeline {
        failureSummary.record(.invalidTimeline)
        log("RewindIndexer: Cannot rebuild chunk with an invalid sample timeline: \(chunkInfo.relativePath)")
        continue
      } catch {
        failureSummary.record(.videoRead)
        log("RewindIndexer: Failed to read chunk \(chunkInfo.relativePath): \(error)")
        continue
      }

      do {
        // Replacement is transactional and idempotent: a retry neither
        // duplicates rows nor destroys the previous complete chunk when a
        // reconstructed insert fails.
        totalFrames += try await RewindDatabase.shared.replaceScreenshotsForVideoChunk(
          path: chunkInfo.relativePath,
          screenshots: screenshots
        )
      } catch {
        failureSummary.record(.databaseWrite)
        log("RewindIndexer: Failed to commit chunk \(chunkInfo.relativePath): \(error)")
      }
    }

    if totalFrames > 0 {
      Task(priority: .utility) { await self.backfillUnindexedScreenshots() }
    }

    if failureSummary.hasFailures {
      let message = failureSummary.message
      logError("RewindIndexer: \(message)")
      throw RewindError.storageError(message)
    }

    log("RewindIndexer: Rebuild complete - processed \(totalChunks) chunks, \(totalFrames) frames")
  }

  /// Reconstruct screenshot rows from the chunk's actual encoded sample timeline.
  /// Sample ordinal remains the durable `frameOffset` contract used by playback;
  /// presentation time preserves variable/low-cadence capture timing.
  static func reconstructedScreenshots(from chunkInfo: VideoChunkInfo) async throws -> [Screenshot] {
    // Parse the chunk's capture time from its relative path (the day lives in
    // the parent directory: "<yyyy-MM-dd>/chunk_HHmmss_<epochMillis>_<unique>.mp4").
    guard let timestamp = Self.parseChunkTimestamp(relativePath: chunkInfo.relativePath) else {
      throw RewindChunkExtractionError.unparseablePath
    }

    let presentationTimes = try await readVideoSamplePresentationTimes(at: chunkInfo.fullPath)
    return presentationTimes.enumerated().map { frameOffset, presentationTime in
      Screenshot(
        timestamp: timestamp.addingTimeInterval(presentationTime),
        appName: "Unknown",
        windowTitle: nil,
        imagePath: "",
        videoChunkPath: chunkInfo.relativePath,
        frameOffset: frameOffset,
        ocrText: nil,
        ocrDataJson: nil,
        isIndexed: false,
        // The queue of frames whose text is still to be read.
        skippedForBattery: true,
        // Historical video chunks do not carry authoritative device provenance.
        deviceName: nil,
        clientDeviceId: nil
      )
    }
  }

  /// Validate a decoded sample timeline before it becomes durable database state.
  /// Video samples must be non-empty and strictly increase from a finite,
  /// non-negative presentation time.
  @discardableResult
  static func validateVideoSampleTimeline(_ presentationTimes: [TimeInterval]) throws -> [TimeInterval] {
    guard !presentationTimes.isEmpty else {
      throw RewindChunkExtractionError.zeroFrames
    }

    var previous: TimeInterval?
    for presentationTime in presentationTimes {
      guard presentationTime.isFinite,
        presentationTime >= 0,
        previous.map({ presentationTime > $0 }) ?? true
      else {
        throw RewindChunkExtractionError.invalidTimeline
      }
      previous = presentationTime
    }
    return presentationTimes
  }

  /// Read compressed video samples directly so rebuild count and timing come
  /// from the file rather than `duration × nominalFrameRate`, which invents rows
  /// for low-cadence and variable-frame-rate chunks.
  private static func readVideoSamplePresentationTimes(at path: URL) async throws -> [TimeInterval] {
    let asset = AVURLAsset(url: path)
    guard let videoTrack = try await asset.loadTracks(withMediaType: .video).first else {
      throw RewindChunkExtractionError.zeroFrames
    }

    let reader = try AVAssetReader(asset: asset)
    let output = AVAssetReaderTrackOutput(track: videoTrack, outputSettings: nil)
    output.alwaysCopiesSampleData = false

    guard reader.canAdd(output) else {
      throw RewindError.storageError("AVFoundation cannot add rebuild video track output")
    }
    reader.add(output)

    guard reader.startReading() else {
      let message = reader.error?.localizedDescription ?? "unknown error"
      throw RewindError.storageError("AVFoundation rebuild reader failed to start: \(message)")
    }

    var presentationTimes: [TimeInterval] = []
    while let sampleBuffer = output.copyNextSampleBuffer() {
      defer { CMSampleBufferInvalidate(sampleBuffer) }
      let sampleCount = CMSampleBufferGetNumSamples(sampleBuffer)
      // AVAssetReader may surface zero-sample marker buffers around
      // compressed HEVC media. They carry no screenshot identity; skip
      // them and let the final non-empty validation reject files that
      // contain no actual video samples.
      guard sampleCount > 0 else { continue }

      for sampleIndex in 0..<sampleCount {
        var timing = CMSampleTimingInfo(
          duration: .invalid,
          presentationTimeStamp: .invalid,
          decodeTimeStamp: .invalid
        )
        guard
          CMSampleBufferGetSampleTimingInfo(
            sampleBuffer,
            at: sampleIndex,
            timingInfoOut: &timing
          ) == 0
        else {
          reader.cancelReading()
          throw RewindChunkExtractionError.invalidTimeline
        }
        presentationTimes.append(CMTimeGetSeconds(timing.presentationTimeStamp))
      }
    }

    if reader.status == .failed {
      let message = reader.error?.localizedDescription ?? "unknown error"
      throw RewindError.storageError("AVFoundation rebuild reader failed: \(message)")
    }
    if reader.status == .cancelled {
      throw RewindError.storageError("AVFoundation rebuild reader was cancelled")
    }

    return try validateVideoSampleTimeline(presentationTimes)
  }

  /// Parse a chunk's capture timestamp from its stored relative path.
  ///
  /// New format (VideoChunkEncoder.generateChunkPath):
  ///   "<yyyy-MM-dd>/chunk_<HHmmss>_<epochMillis>_<unique>.<ext>" — collision-proof capture-time filename.
  /// Legacy flat format: "chunk_<YYYYMMDD>_<HHMMSS>.hevc".
  ///
  /// Current paths carry an absolute epoch timestamp. Legacy day/time paths use
  /// local-time DateFormatters, so parse those in the current time zone. Pure +
  /// static so rebuild parsing is testable.
  static func parseChunkTimestamp(relativePath: String) -> Date? {
    let parts = relativePath.split(separator: "/").map(String.init)
    let filename = parts.last ?? relativePath

    // New format: day directory + "chunk_HHmmss[_<epochMillis>_<unique>].<ext>".
    if parts.count >= 2, let captureTime = captureTimeComponentsFromChunkFilename(filename) {
      if let epochMilliseconds = captureTime.epochMilliseconds {
        return Date(timeIntervalSince1970: Double(epochMilliseconds) / 1_000)
      }

      let dayStr = parts[parts.count - 2]
      let formatter = DateFormatter()
      formatter.locale = Locale(identifier: "en_US_POSIX")
      formatter.timeZone = .current
      formatter.dateFormat = captureTime.milliseconds == nil ? "yyyy-MM-dd'T'HHmmss" : "yyyy-MM-dd'T'HHmmss_SSS"
      let fractionalPart = captureTime.milliseconds.map { "_\($0)" } ?? ""
      if let date = formatter.date(from: "\(dayStr)T\(captureTime.clockTime)\(fractionalPart)") {
        return date
      }
    }

    // Legacy flat format: chunk_YYYYMMDD_HHMMSS.hevc
    return parseLegacyChunkTimestamp(filename)
  }

  /// Extract capture-time components from current and legacy day-directory
  /// filenames. Current chunks use `chunk_HHmmss_<epochMillis>_<unique>.<ext>`;
  /// legacy `chunk_HHmmss.<ext>` files and a short-lived millisecond format
  /// remain readable.
  private static func captureTimeComponentsFromChunkFilename(
    _ filename: String
  ) -> (clockTime: String, milliseconds: String?, epochMilliseconds: Int64?)? {
    guard filename.hasPrefix("chunk_") else { return nil }
    let afterPrefix = filename.dropFirst("chunk_".count)
    let stem = afterPrefix.split(separator: ".").first.map(String.init) ?? String(afterPrefix)
    let components = stem.split(separator: "_", maxSplits: 1, omittingEmptySubsequences: false)
    guard let time = components.first,
      time.count == 6,
      time.allSatisfy({ $0.isNumber })
    else {
      return nil
    }

    guard components.count == 2 else {
      return (String(time), nil, nil)
    }

    let suffix = components[1].split(separator: "_", maxSplits: 1, omittingEmptySubsequences: false)
    guard !suffix.isEmpty, !suffix[0].isEmpty else {
      return nil
    }

    if suffix.count == 1 {
      // A previous short-lived path shape used only a UUID suffix.
      guard UUID(uuidString: String(suffix[0])) != nil else {
        return nil
      }
      return (String(time), nil, nil)
    }

    guard suffix.count == 2,
      !suffix[1].isEmpty,
      UUID(uuidString: String(suffix[1])) != nil
    else {
      return nil
    }

    if suffix[0].count >= 12, suffix[0].allSatisfy({ $0.isNumber }) {
      guard let epochMilliseconds = Int64(suffix[0])
      else {
        return nil
      }
      return (String(time), nil, epochMilliseconds)
    }

    // A short-lived path shape used milliseconds instead of an absolute time.
    // Keep it readable at local-time precision while current paths use epoch
    // milliseconds to avoid repeated-hour ambiguity during DST fall-back.
    guard suffix[0].count == 3, suffix[0].allSatisfy({ $0.isNumber }) else {
      return (String(time), nil, nil)
    }
    return (String(time), String(suffix[0]), nil)
  }

  private static func parseLegacyChunkTimestamp(_ filename: String) -> Date? {
    // Expected format: chunk_YYYYMMDD_HHMMSS.hevc
    guard filename.hasPrefix("chunk_"),
      filename.hasSuffix(".hevc"),
      filename.count == 26
    else { return nil }  // "chunk_" (6) + 8 + "_" (1) + 6 + ".hevc" (5) = 26

    let startIndex = filename.index(filename.startIndex, offsetBy: 6)
    let dateEndIndex = filename.index(startIndex, offsetBy: 8)
    let timeStartIndex = filename.index(dateEndIndex, offsetBy: 1)
    let timeEndIndex = filename.index(timeStartIndex, offsetBy: 6)

    let dateStr = String(filename[startIndex..<dateEndIndex])
    let timeStr = String(filename[timeStartIndex..<timeEndIndex])

    // Validate that both parts are numeric
    guard dateStr.allSatisfy({ $0.isNumber }),
      timeStr.allSatisfy({ $0.isNumber })
    else { return nil }

    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.dateFormat = "yyyyMMddHHmmss"
    return formatter.date(from: dateStr + timeStr)
  }

}

enum RewindShutdownFlush {
  static func flush(timeout: TimeInterval, context: String) -> Bool {
    let state = RewindFlushState()
    let semaphore = DispatchSemaphore(value: 0)
    Task.detached(priority: .userInitiated) {
      state.setFlushed(await RewindIndexer.shared.stop())
      semaphore.signal()
    }

    if semaphore.wait(timeout: .now() + timeout) == .timedOut {
      logError("\(context): Timed out flushing Rewind chunk")
      return false
    }

    if !state.didFlush {
      logError("\(context): Failed to flush Rewind chunk")
    }
    return state.didFlush
  }
}

private final class RewindFlushState: @unchecked Sendable {
  private let lock = NSLock()
  private var flushed = false

  var didFlush: Bool {
    lock.lock()
    defer { lock.unlock() }
    return flushed
  }

  func setFlushed(_ value: Bool) {
    lock.lock()
    flushed = value
    lock.unlock()
  }
}

private struct FrameDedupeSignature: Equatable {
  let fingerprint: UInt64
  let width: Int
  let height: Int
  let appName: String
  let windowTitle: String?
}

enum RewindChunkExtractionError: Error, Equatable {
  case unparseablePath
  case zeroFrames
  case invalidTimeline
}

enum RewindRebuildFailureKind: CaseIterable, Hashable {
  case unparseablePath
  case zeroFrames
  case invalidTimeline
  case videoRead
  case databaseWrite

  var summaryLabel: String {
    switch self {
    case .unparseablePath: return "unparseable_path"
    case .zeroFrames: return "zero_frames"
    case .invalidTimeline: return "invalid_timeline"
    case .videoRead: return "video_read"
    case .databaseWrite: return "database_write"
    }
  }
}

/// Fixed-cardinality failure accounting for a best-effort rebuild. The thrown
/// summary never grows with the number of chunks and never includes paths or raw
/// error payloads; detailed per-chunk diagnostics remain in the local log.
struct RewindRebuildFailureSummary {
  let totalChunks: Int
  private(set) var counts: [RewindRebuildFailureKind: Int] = [:]

  mutating func record(_ kind: RewindRebuildFailureKind) {
    counts[kind, default: 0] += 1
  }

  var failedChunkCount: Int {
    counts.values.reduce(0, +)
  }

  var hasFailures: Bool {
    failedChunkCount > 0
  }

  var message: String {
    let committedChunks = max(0, totalChunks - failedChunkCount)
    let categorySummary = RewindRebuildFailureKind.allCases.compactMap { kind -> String? in
      guard let count = counts[kind], count > 0 else { return nil }
      return "\(kind.summaryLabel)=\(count)"
    }.joined(separator: ", ")
    return "Rebuild committed \(committedChunks) of \(totalChunks) video chunks; "
      + "\(failedChunkCount) failed (\(categorySummary))"
  }
}
