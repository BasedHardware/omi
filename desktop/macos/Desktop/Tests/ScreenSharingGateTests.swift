import CoreGraphics
import VoiceTurnDomain
import XCTest

@testable import Omi_Computer

/// One check decides whether chat, voice, and dictation may use the screen.
final class ScreenSharingGateTests: XCTestCase {
  func testSwitchOffWinsAndNeverLooksAtTheFrontApp() {
    XCTAssertEqual(
      ScreenSharingGate.currentBlock(
        sharingEnabled: false,
        frontAppName: {
          XCTFail("with sharing off not even the front app is read")
          return nil
        },
        isExcluded: { _ in false }),
      .sharingOff)
  }

  func testExcludedAppInFrontBlocksAndAnyOtherAppDoesNot() {
    let excluded: Set<String> = ["1Password"]
    XCTAssertEqual(
      ScreenSharingGate.currentBlock(
        sharingEnabled: true, frontAppName: { "1Password" }, isExcluded: excluded.contains),
      .appExcluded)
    XCTAssertNil(
      ScreenSharingGate.currentBlock(
        sharingEnabled: true, frontAppName: { "Notes" }, isExcluded: excluded.contains))
    XCTAssertNil(
      ScreenSharingGate.currentBlock(
        sharingEnabled: true, frontAppName: { nil }, isExcluded: excluded.contains))
  }

  func testTheListIsTheExcludedAppsSetting() {
    let settings = RewindSettings.shared
    let original = settings.excludedApps
    defer { settings.excludedApps = original }

    settings.excludedApps = ["Made Up App"]
    XCTAssertTrue(ScreenSharingGate.isAppExcluded("Made Up App"))
    settings.excludedApps = []
    XCTAssertFalse(ScreenSharingGate.isAppExcluded("Made Up App"))
  }

  /// Runs with the saved switch turned off, and puts the default (on) back.
  private func withSwitchOff(_ body: () throws -> Void) rethrows {
    let key = DefaultsKey.chatScreenshotSharingEnabled.rawValue
    // omi-test-quality: shared-defaults -- integration: every reader looks at the process-wide switch
    UserDefaults.standard.set(false, forKey: key)
    // omi-test-quality: shared-defaults -- integration: restore the default (on)
    defer { UserDefaults.standard.removeObject(forKey: key) }
    try body()
  }

  /// Every chat, voice, and dictation picture starts in `ScreenCaptureManager`, so the switch has to
  /// hold there even for a caller that forgets to ask first. Permission is granted in both halves,
  /// so only the switch can stop the picture.
  func testTheSavedSwitchStopsTheCaptureItself() throws {
    let picture = try onePixel()
    XCTAssertNotNil(
      ScreenCaptureManager.captureScreenImage(displayID: 1, block: nil, hasPermission: { true }, grab: { _ in picture })
    )
    withSwitchOff {
      XCTAssertNil(
        ScreenCaptureManager.captureScreenImage(
          displayID: 1, hasPermission: { true },
          grab: { _ in
            XCTFail("a picture was taken with sharing off")
            return picture
          }))
    }
  }

  func testTheSavedSwitchReachesEveryReader() throws {
    let card = ChatMessage(
      text: "card", sender: .ai, notificationContext: "source_app: Notes", notificationScreenshot: Data([1]))
    let provenance = FloatingBarNotificationContext(sourceTitle: "Focus", assistantId: "s", windowTitle: "Orchid")
    let evidence = heldEvidence()
    let turnID = evidence.descriptor.turnID

    XCTAssertNotNil(ChatTurnScreenPolicy.notificationMaterial(of: card).picture)
    XCTAssertTrue(ChatTurnScreenPolicy.mayAttachScreen(explicitRequest: false))
    XCTAssertTrue(provenance.provenanceLines().contains("window_title: Orchid"))
    XCTAssertNotNil(evidence.jpegForDelivery(activeTurnID: turnID))
    XCTAssertNil(AgentRuntimeProcess.screenSharingWireMessage(kernelHeard: true))

    try withSwitchOff {
      XCTAssertNil(ChatTurnScreenPolicy.notificationMaterial(of: card).picture)
      XCTAssertFalse(ChatTurnScreenPolicy.mayAttachScreen(explicitRequest: false))
      XCTAssertFalse(provenance.provenanceLines().contains("window_title: Orchid"))
      XCTAssertNil(evidence.jpegForDelivery(activeTurnID: turnID))
      XCTAssertNotEqual(ChatToolExecutor.physicalExecutionPrecondition(toolName: "semantic_search"), .satisfied)
      let message = try XCTUnwrap(AgentRuntimeProcess.screenSharingWireMessage(kernelHeard: true))
      XCTAssertEqual(message["type"] as? String, "screen_sharing_state")
      XCTAssertEqual(message["enabled"] as? Bool, false)
      XCTAssertNil(AgentRuntimeProcess.screenSharingWireMessage(kernelHeard: false), "said once")
    }
  }

  // MARK: - Typed questions

  func testACardLeavesItsContextAndPictureBehindWhenSharingIsOff() {
    let card = ChatMessage(
      text: "card", sender: .ai, notificationContext: "source_app: Notes", notificationScreenshot: Data([1]))
    let on = ChatTurnScreenPolicy.notificationMaterial(of: card, sharingEnabled: true)
    XCTAssertEqual(on.context, "source_app: Notes")
    XCTAssertEqual(on.picture, Data([1]))
    let off = ChatTurnScreenPolicy.notificationMaterial(of: card, sharingEnabled: false)
    XCTAssertNil(off.context)
    XCTAssertNil(off.picture)
  }

  func testOnlyAQuestionAboutTheScreenStillGetsAnAnswerAboutItWhenSharingIsOff() {
    XCTAssertTrue(ChatTurnScreenPolicy.mayAttachScreen(explicitRequest: false, sharingEnabled: true))
    XCTAssertFalse(ChatTurnScreenPolicy.mayAttachScreen(explicitRequest: false, sharingEnabled: false))
    XCTAssertTrue(
      ChatTurnScreenPolicy.mayAttachScreen(explicitRequest: true, sharingEnabled: false),
      "it carries the reason there is no picture")
  }

  func testAReplyToACardNamesNoAppWindowOrActivityWhenSharingIsOff() {
    let context = FloatingBarNotificationContext(
      sourceTitle: "Focus", assistantId: "suggestion", sourceApp: "Notes", windowTitle: "Orchid ledger",
      contextSummary: "reading a ledger", currentActivity: "bookkeeping", reasoning: "the ledger is open",
      detail: "Call the florist", provenanceRef: "item-1")
    let on = context.provenanceLines(sharingEnabled: true)
    XCTAssertEqual(
      Array(on.dropFirst()),
      [
        "notification_title: Focus", "assistant_id: suggestion", "source_app: Notes", "window_title: Orchid ledger",
        "context_summary: reading a ledger", "current_activity: bookkeeping", "reasoning: the ledger is open",
        "detail: Call the florist", "provenance_ref: item-1",
      ])
    XCTAssertEqual(
      Array(context.provenanceLines(sharingEnabled: false).dropFirst()),
      [
        "notification_title: Focus", "assistant_id: suggestion", "detail: Call the florist", "provenance_ref: item-1",
      ])
  }

  // MARK: - Dictation

  func testDictationReadsNoWindowOnceSharingIsOffOrTheFoundAppIsExcluded() async {
    typealias Window = (appName: String?, windowTitle: String?, windowID: CGWindowID?)
    func read(blocks: [ScreenSharingBlock?], excluded: Set<String> = []) async -> Window? {
      var remaining = blocks
      return await PTTContextVocabularyProvider.windowToRead(
        block: { remaining.removeFirst() },
        isExcluded: { excluded.contains($0) },
        findWindow: { ("Vault", "Secrets", 7) })
    }
    let allowed = await read(blocks: [nil, nil])
    XCTAssertEqual(allowed?.windowID, 7)
    let offBefore = await read(blocks: [.sharingOff])
    XCTAssertNil(offBefore)
    let offMeanwhile = await read(blocks: [nil, .sharingOff])
    XCTAssertNil(offMeanwhile, "the switch went off while the window was looked up")
    let switchedMeanwhile = await read(blocks: [nil, .appExcluded])
    XCTAssertNil(switchedMeanwhile)
    let foundExcluded = await read(blocks: [nil, nil], excluded: ["Vault"])
    XCTAssertNil(foundExcluded, "the app came to the front after the first check")
  }

  // MARK: - Think deeper

  func testThinkDeeperDropsTheScreenWhenItIsBlockedAtTheLastMoment() {
    func material(_ block: ScreenSharingBlock?, excluded: Set<String> = [], contextSharedScreen: Bool = true)
      -> (jpegs: [Data], screenContext: String?, kernelContext: String)
    {
      RealtimeHubTools.escalationScreenMaterial(
        jpegs: [Data([1])], screenContext: "orchid", capturedApp: "Vault", kernelContext: "earlier turns",
        contextSharedScreen: contextSharedScreen, block: block, isExcluded: excluded.contains)
    }
    let allowed = material(nil)
    XCTAssertEqual(allowed.jpegs, [Data([1])])
    XCTAssertEqual(allowed.screenContext, "orchid")
    XCTAssertEqual(allowed.kernelContext, "earlier turns")

    for blocked in [material(.sharingOff), material(.appExcluded), material(nil, excluded: ["Vault"])] {
      XCTAssertTrue(blocked.jpegs.isEmpty)
      XCTAssertNil(blocked.screenContext)
    }
    XCTAssertEqual(material(.sharingOff).kernelContext, "", "written while the screen could still be shared")
    XCTAssertEqual(material(.sharingOff, contextSharedScreen: false).kernelContext, "earlier turns")
    XCTAssertEqual(material(.appExcluded).kernelContext, "earlier turns")
  }

  // MARK: - Voice

  /// The picture is held from key-down. Turning the switch off before the model asks for it means
  /// the model gets "sharing is off" instead.
  @MainActor
  func testTurningTheSwitchOffDuringAVoiceTurnKeepsTheHeldPicture() throws {
    let coordinator = VoiceTurnCoordinator.shared
    coordinator.reset()
    defer { coordinator.reset() }
    let controller = RealtimeHubController()
    let evidence = heldEvidence(turnID: RealtimeAutomationTurnHarness.begin(on: coordinator))
    controller.installScreenEvidence(evidence)
    let turnID = evidence.descriptor.turnID
    XCTAssertNotNil(controller.screenEvidence?.jpegForDelivery(activeTurnID: coordinator.activeTurnID))
    XCTAssertNil(controller.sharingOffScreenshotResult(for: turnID))

    try withSwitchOff {
      XCTAssertNil(controller.screenEvidence?.jpegForDelivery(activeTurnID: coordinator.activeTurnID))
      let answer = try XCTUnwrap(controller.sharingOffScreenshotResult(for: turnID))
      XCTAssertTrue(answer.contains("screenshot_sharing_disabled"), answer)
      XCTAssertFalse(answer.contains(Data([1, 2, 3]).base64EncodedString()))
    }
  }

  #if DEBUG
    /// A picture leaves only as the screenshot tool's result. Holding one at key-down must not send
    /// it along with an ordinary voice question.
    @MainActor
    func testHoldingAPictureSendsNothingToTheVoiceSession() async {
      let coordinator = VoiceTurnCoordinator.shared
      coordinator.reset()
      defer { coordinator.reset() }
      let controller = RealtimeHubController()
      let session = RealtimeHubSession(
        provider: .gemini, auth: .byokKey("fixture"), instructions: "fixture", delegate: controller)
      controller.session = session
      controller.sessionProvider = .gemini
      session.markReadyForTesting()
      session.beginInputTurn()

      controller.installScreenEvidence(heldEvidence(turnID: RealtimeAutomationTurnHarness.begin(on: coordinator)))
      XCTAssertNotNil(controller.screenEvidence, "the picture is held for the screenshot tool")

      let snapshot = await session.inputLifecycleSnapshot()
      XCTAssertTrue(snapshot.activityOpen, "a frame sent now would go out")
      XCTAssertEqual(snapshot.pendingVideoFrameCount, 0)
      XCTAssertEqual(session.sentVideoFramesForTesting, [])
    }
  #endif

  // MARK: - Fixtures

  private func heldEvidence(turnID: VoiceTurnID = VoiceTurnID()) -> RealtimeScreenEvidence {
    RealtimeScreenEvidence(
      descriptor: RealtimeScreenEvidenceDescriptor(
        evidenceID: "held", turnID: turnID, capturedAt: Date(), target: .frontmostDisplay,
        frontmostApp: "Notes", frontmostBundleID: "com.example.notes", windowID: 1, displayID: 1,
        imageByteCount: 3, imageDigest: "digest"),
      preOverlayImage: nil,
      jpeg: Data([1, 2, 3]),
      encodingFinished: true)
  }

  private func onePixel() throws -> CGImage {
    let context = try XCTUnwrap(
      CGContext(
        data: nil, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
    return try XCTUnwrap(context.makeImage())
  }
}
