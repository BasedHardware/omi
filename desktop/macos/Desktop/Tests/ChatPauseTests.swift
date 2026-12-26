import AppKit
import OmiTheme
import SwiftUI
import XCTest

@testable import Omi_Computer

@MainActor
final class ChatPauseTests: XCTestCase {
  private let now = Date(timeIntervalSince1970: 1_759_000_000)
  private let serverMessage =
    "Chat is paused. You've used this month's chat questions. Chat is back on January 1."
  private let fallbackMessage =
    "Chat is paused. You've used all the questions included in your plan this month. Chat is back next month."

  private func quota(
    planType: String = "unlimited_v2", plan: String = "Omi Pro", used: Double = 1000, limit: Double = 1000,
    pause: Bool = true, upgradeLabel: String? = nil, resetAt: Int? = nil
  ) throws -> APIClient.ChatUsageQuota {
    var json: [String: Any] = [
      "plan": plan, "plan_type": planType, "unit": "questions", "used": used, "limit": limit,
      "percent": 100 * used / limit, "allowed": used < limit, "is_overage_plan": false,
    ]
    if let resetAt { json["reset_at"] = resetAt }
    if pause {
      var atCap: [String: Any] = [
        "state": "paused", "title": "Chat is paused", "body": "You've used this month's chat questions.",
        "reset_at": 4_102_444_800, "reset_line": "Chat is back on January 1.", "trigger": "usage_budget",
      ]
      if let upgradeLabel { atCap["upgrade_label"] = upgradeLabel }
      json["chat_at_cap"] = atCap
    }
    return try JSONDecoder().decode(
      APIClient.ChatUsageQuota.self, from: JSONSerialization.data(withJSONObject: json))
  }

  private func limiter(_ quota: APIClient.ChatUsageQuota) -> FloatingBarUsageLimiter {
    let limiter = FloatingBarUsageLimiter()
    limiter.applyQuota(quota)
    return limiter
  }

  private func popup(reason: String, _ quota: APIClient.ChatUsageQuota) -> UsageLimitPopupView {
    UsageLimitPopupView(
      reason: reason,
      pause: UsageLimitPopupView.pause(reason: reason, topPlanPause: limiter(quota).topPlanPause),
      onUpgrade: {}, onDismiss: {}, onBringYourOwnKeys: {})
  }

  private func bridgeError(_ quota: APIClient.ChatUsageQuota) -> BridgeError {
    .quotaExceeded(
      plan: quota.plan, unit: quota.unit, used: quota.used, limit: quota.limit, resetAtUnix: quota.resetAt,
      pause: quota.topPlanPause())
  }

  private func turnNotice(_ error: BridgeError, planPause: ChatPause? = nil) -> ChatTurnFailureNotice? {
    ChatTurnFailureNotice.forTurn(
      error: error, watchdogFired: false, toolStallAbortFired: false, timeoutMessage: nil,
      providerAuthMessage: "", planPause: planPause)
  }

  // MARK: - When it applies

  func testOnlyTheTopPlanHasNothingToUpgradeTo() throws {
    for plan in ["basic", "plus", "operator", "architect", "unlimited"] {
      XCTAssertNil(try quota(planType: plan).topPlanPause(), plan)
    }
    XCTAssertNil(try quota(upgradeLabel: "Upgrade to Something Bigger").topPlanPause())
    XCTAssertNotNil(try quota().topPlanPause())
  }

  func testProBelowTheLimitIsNotPaused() throws {
    XCTAssertNil(limiter(try quota(used: 999, pause: false)).topPlanPause)
  }

  func testFallbackNamesTheResetWhenTheServerSendsNoText() throws {
    // The new month starts at midnight UTC, which is still New Year's Eve in New York.
    let days = ["America/New_York": "December 31", "Europe/Berlin": "January 1"]
    for (zone, day) in days {
      let pause = try XCTUnwrap(
        quota(pause: false, resetAt: 1_798_761_600).topPlanPause(timeZone: XCTUnwrap(TimeZone(identifier: zone))))
      XCTAssertEqual(
        pause.message,
        "Chat is paused. You've used all the questions included in your plan this month. Chat is back on \(day).")
    }
  }

  /// An account whose month is lifted has no limit to show and stops for the day.
  func testTheDailyStopOfALiftedAccountSaysTomorrowAndNeverUpgrade() throws {
    let json = """
      {"plan": "Omi Pro", "plan_type": "unlimited_v2", "unit": "questions", "used": 1400, "limit": null,
       "percent": 0, "allowed": false, "is_overage_plan": false, "reset_at": 4102444800,
       "chat_at_cap": {"state": "paused", "title": "Chat is paused", "body": "You've reached today's limit.",
         "reset_at": 4102444800, "reset_line": "Chat is back tomorrow.", "trigger": "usage_budget"}}
      """
    let stopped = try JSONDecoder().decode(APIClient.ChatUsageQuota.self, from: Data(json.utf8))
    let message = "Chat is paused. You've reached today's limit. Chat is back tomorrow."
    XCTAssertTrue(limiter(stopped).isLimitReached)
    XCTAssertEqual(limiter(stopped).limitReachedMessage, message)
    XCTAssertEqual(bridgeError(stopped).localizedDescription, message)
    XCTAssertEqual(popup(reason: "chat", stopped).body_text, "You've reached today's limit. Chat is back tomorrow.")
    XCTAssertEqual(SettingsContentView.chatLimitText(stopped), message)
  }

  // MARK: - Refused send

  func testRefusedSendText() throws {
    XCTAssertEqual(limiter(try quota()).limitReachedMessage, serverMessage)
    XCTAssertEqual(limiter(try quota(pause: false)).limitReachedMessage, fallbackMessage)
    XCTAssertFalse(fallbackMessage.lowercased().contains("upgrade"))
    XCTAssertEqual(
      limiter(try quota(planType: "basic", plan: "Free", used: 30, limit: 30, pause: false)).limitReachedMessage,
      "You've reached 30 Free messages this month. Upgrade to keep chatting.")
  }

  func testRefusedSendNoticeKeepsPauseTextInAnyLanguageAndOffersNoRetry() {
    // "quota" is a plain French word and also the classifier's provider-busy keyword.
    let pause = ChatPause(
      title: "Le chat est en pause", body: "Vous avez atteint votre quota mensuel.",
      resetLine: "Le chat revient le 1 janvier.")
    let shown = AgentErrorClassifier.classify(pause.message, pause: pause)
    XCTAssertEqual(shown.userMessage, pause.message)
    XCTAssertFalse(shown.retryable)
    XCTAssertEqual(
      AgentErrorClassifier.classify("Response stopped.", pause: pause),
      AgentErrorClassifier.classify("Response stopped."))
  }

  func testABlockedMicSaysChatIsPausedOnlyOnTheTopPlan() throws {
    let pause = limiter(try quota()).topPlanPause
    XCTAssertEqual(PushToTalkMicButton.blockedHelp(pause: pause), serverMessage)
    XCTAssertEqual(
      PushToTalkMicButton.blockedAccessibilityLabel(pause: pause), "Voice input unavailable. \(serverMessage)")
    let free = limiter(try quota(planType: "basic", plan: "Free", used: 30, limit: 30, pause: false)).topPlanPause
    XCTAssertEqual(
      PushToTalkMicButton.blockedHelp(pause: free),
      "Monthly free message limit reached — click to see your options")
    XCTAssertEqual(
      PushToTalkMicButton.blockedAccessibilityLabel(pause: free),
      "Voice input unavailable, monthly message limit reached")
  }

  // MARK: - Popup

  func testPopupForProNamesThePauseAndTheReset() throws {
    for reason in ["chat", "floating_bar", "ptt", "realtime"] {
      let server = popup(reason: reason, try quota())
      XCTAssertEqual(server.headline, "Chat is paused", reason)
      XCTAssertEqual(
        server.body_text, "You've used this month's chat questions. Chat is back on January 1.", reason)
      let fallback = popup(reason: reason, try quota(pause: false))
      XCTAssertEqual(fallback.headline, "Chat is paused", reason)
      XCTAssertEqual(
        fallback.body_text,
        "You've used all the questions included in your plan this month. Chat is back next month.", reason)
    }
  }

  func testPopupForOlderPlansAndNonChatReasonsIsUnchanged() throws {
    let free = try quota(planType: "basic", plan: "Free", used: 30, limit: 30, pause: false)
    let expected = [
      "chat": "You've hit your monthly limit. Upgrade to keep chatting with Omi without restrictions.",
      "ptt": "You've hit your monthly limit. Upgrade to keep using Omi without restrictions.",
      "realtime": "You've hit your monthly limit. Upgrade to keep using Omi without restrictions.",
      "transcription": "You've hit your monthly limit. Upgrade to make sure your new recordings aren't lost.",
      "trial_expired": "You've hit your monthly limit. Upgrade to keep using Omi without restrictions.",
    ]
    for (reason, text) in expected {
      let view = popup(reason: reason, free)
      XCTAssertNil(view.pause, reason)
      XCTAssertEqual(view.headline, "You've hit your monthly limit", reason)
      XCTAssertEqual(view.body_text, text, reason)
    }
    for reason in ["transcription", "trial_expired", ""] {
      XCTAssertNil(popup(reason: reason, try quota()).pause, reason)
    }
  }

  // MARK: - Bridge error

  func testBridgeErrorTextAndItsTranscriptRow() throws {
    for (quota, text) in [(try quota(), serverMessage), (try quota(pause: false), fallbackMessage)] {
      let error = bridgeError(quota)
      XCTAssertEqual(error.errorDescription, text)
      let notice = try XCTUnwrap(turnNotice(error))
      XCTAssertEqual(notice.text, text)
      XCTAssertFalse(notice.retryable)
    }
    let free = bridgeError(try quota(planType: "basic", plan: "Free", used: 30, limit: 30, pause: false))
    XCTAssertEqual(
      free.errorDescription,
      "You've hit your Free plan limit (30 chat questions per month; 30 used). Upgrade in Settings → Plan and Usage, or wait until the next reset."
    )
    XCTAssertEqual(
      turnNotice(free)?.text,
      "You've reached your plan's chat limit. Upgrade in Settings → Plan and Usage, or wait until the next reset.")
  }

  func testAServerRefusalThisMacDidNotExpectSaysChatIsPaused() throws {
    let refused = BridgeError.agentError("402 Payment Required")
    XCTAssertTrue(ChatTurnFailureNotice.mayBePlanLimit(refused))
    XCTAssertFalse(ChatTurnFailureNotice.mayBePlanLimit(BridgeError.agentError("The network connection was lost.")))
    XCTAssertEqual(turnNotice(refused, planPause: limiter(try quota()).topPlanPause)?.text, serverMessage)
    XCTAssertEqual(turnNotice(refused)?.text, AgentErrorClassifier.billingFailureMessage)
  }

  func testASavedRefusalEndsAtItsReset() throws {
    let reset = Int(now.timeIntervalSince1970)
    XCTAssertTrue(try quota(resetAt: reset + 60).refuses(now: now))
    XCTAssertFalse(try quota(resetAt: reset - 60).refuses(now: now))
    XCTAssertTrue(try quota().refuses(now: now))
    XCTAssertFalse(try quota(used: 999, pause: false, resetAt: reset + 60).refuses(now: now))
  }

  func testTheVoiceProvidersOwnQuotaIsNotShownAsAProLimit() throws {
    XCTAssertFalse(limiter(try quota(used: 10, pause: false)).hasLimitToExplain)
    XCTAssertTrue(limiter(try quota()).hasLimitToExplain)
    XCTAssertTrue(
      limiter(try quota(planType: "basic", plan: "Free", used: 10, limit: 30, pause: false)).hasLimitToExplain)
  }

  func testNoSurfaceStaysBlockedAfterTheReset() throws {
    let now = Int(Date().timeIntervalSince1970)
    for plan in ["basic", "unlimited_v2"] {
      XCTAssertTrue(limiter(try quota(planType: plan, pause: false, resetAt: now + 60)).isLimitReached, plan)
      XCTAssertFalse(limiter(try quota(planType: plan, pause: false, resetAt: now - 60)).isLimitReached, plan)
    }
  }

  func testASendReadsTheQuotaAgainOnlyWhenTheSavedOneCannotDecide() throws {
    let now = Int(Date().timeIntervalSince1970)
    XCTAssertTrue(FloatingBarUsageLimiter().needsSyncBeforeSend)
    XCTAssertFalse(limiter(try quota(used: 10, pause: false, resetAt: now + 60)).needsSyncBeforeSend)
    XCTAssertTrue(limiter(try quota(used: 10, pause: false, resetAt: now - 60)).needsSyncBeforeSend)
    XCTAssertTrue(limiter(try quota(pause: false, resetAt: now + 60)).needsSyncBeforeSend)
  }

  /// No one is signed in here, so the re-read keeps the snapshot that was applied.
  func testOnlyAPlanLimitRefusalOnTheTopPlanIsExplainedAsAPause() async throws {
    let refused = BridgeError.agentError("402 Payment Required")
    let paused = await limiter(try quota()).pause(explaining: refused)
    XCTAssertEqual(paused?.message, serverMessage)
    let offline = await limiter(try quota())
      .pause(explaining: BridgeError.agentError("The network connection was lost."))
    XCTAssertNil(offline)
    let withinLimit = await limiter(try quota(used: 10, pause: false)).pause(explaining: refused)
    XCTAssertNil(withinLimit)
    let free = await limiter(try quota(planType: "basic", plan: "Free", used: 30, limit: 30, pause: false))
      .pause(explaining: refused)
    XCTAssertNil(free)
  }

  func testTheVoiceProvidersOwnQuotaOpensNoPopupForPro() async throws {
    let none = expectation(forNotification: .showUsageLimitPopup, object: nil)
    none.isInverted = true
    await limiter(try quota(used: 10, pause: false)).presentRealtimeLimit()
    await fulfillment(of: [none], timeout: 0.1)

    let shown = expectation(forNotification: .showUsageLimitPopup, object: nil)
    await limiter(try quota()).presentRealtimeLimit()
    await fulfillment(of: [shown], timeout: 1)
  }

  func testAnOpenPopupKeepsItsTextUntilTheNextOneOrAnotherAccount() throws {
    let state = AppState()
    let pause = try XCTUnwrap(quota().topPlanPause())
    state.triggerUsageLimitPopup(reason: "chat", pause: pause)
    XCTAssertTrue(state.showUsageLimitPopup)
    XCTAssertEqual(state.usageLimitPause, pause)

    state.triggerUsageLimitPopup(reason: "transcription")
    XCTAssertTrue(state.showUsageLimitPopup)
    XCTAssertNil(state.usageLimitPause)

    state.triggerUsageLimitPopup(reason: "chat", pause: pause)
    NotificationCenter.default.post(name: .runtimeOwnerDidChange, object: nil)
    XCTAssertFalse(state.showUsageLimitPopup)
    XCTAssertNil(state.usageLimitPause)
  }

  func testAnUnreadQuotaFallsBackToTheCachedPlan() throws {
    let defaults = try makeIsolatedDefaults()
    defaults.set(omiProPlanId, forKey: .floatingBarCachedPlan)
    XCTAssertTrue(FloatingBarUsageLimiter.isTopPlan(nil, defaults: defaults))
    XCTAssertFalse(FloatingBarUsageLimiter.isTopPlan(try quota(planType: "basic"), defaults: defaults))
    defaults.set("basic", forKey: .floatingBarCachedPlan)
    XCTAssertFalse(FloatingBarUsageLimiter.isTopPlan(nil, defaults: defaults))
  }

  // MARK: - Banner

  func testBannerForPro() throws {
    let server = try XCTUnwrap(
      ChatQuotaBanner.current(quota: quota(), optimisticDelta: 0, dismissed: [], now: now))
    XCTAssertEqual(server.title, "Chat is paused")
    XCTAssertEqual(server.summary, "Chat is back on January 1.")
    XCTAssertEqual(server.message, "You've used this month's chat questions. Chat is back on January 1.")

    let fallback = try XCTUnwrap(
      ChatQuotaBanner.current(
        quota: quota(pause: false, resetAt: 1_760_000_000), optimisticDelta: 0, dismissed: [], now: now))
    XCTAssertEqual(fallback.title, "Chat is paused")
    let day = try XCTUnwrap(quota(pause: false, resetAt: 1_760_000_000).topPlanPause()).resetLine
    XCTAssertEqual(fallback.summary, day)
    XCTAssertEqual(fallback.message, "You've used all the questions included in your plan this month. \(day)")

    let nearing = try XCTUnwrap(
      ChatQuotaBanner.current(
        quota: quota(used: 950, pause: false, resetAt: 1_760_000_000), optimisticDelta: 0, dismissed: [], now: now))
    XCTAssertEqual(nearing.title, "Almost at your monthly limit")
    XCTAssertEqual(nearing.message, "950 of 1000 Omi Pro questions used. Resets in 11 days.")
  }

  func testNoBannerFromBeforeTheReset() throws {
    for plan in ["basic", "unlimited_v2"] {
      XCTAssertNil(
        ChatQuotaBanner.current(
          quota: try quota(planType: plan, resetAt: Int(now.timeIntervalSince1970)), optimisticDelta: 0,
          dismissed: [], now: now), plan)
    }
  }

  func testBannerForAnOlderPlanIsUnchanged() throws {
    let free = try XCTUnwrap(
      ChatQuotaBanner.current(
        quota: quota(planType: "basic", plan: "Free", used: 30, limit: 30, pause: false, resetAt: 1_760_000_000),
        optimisticDelta: 0, dismissed: [], now: now))
    XCTAssertEqual(free.title, "Monthly limit reached")
    XCTAssertEqual(free.summary, "30 of 30 used")
    XCTAssertEqual(free.message, "30 of 30 Free questions used. Upgrade to keep chatting. Resets in 11 days.")
  }

  // MARK: - Settings

  func testSettingsUsageCardText() throws {
    XCTAssertEqual(SettingsContentView.chatLimitText(try quota()), serverMessage)
    XCTAssertEqual(SettingsContentView.chatLimitText(try quota(pause: false)), fallbackMessage)
    XCTAssertEqual(
      SettingsContentView.chatLimitText(try quota(planType: "operator", plan: "Operator")),
      "You've reached this month's limit. Upgrade your plan or wait until the next reset.")
  }

  // MARK: - Rendered views

  func testRendersPopupAndBannerForPro() throws {
    let quota = try quota()
    try render(popup(reason: "chat", quota), size: CGSize(width: 640, height: 460), name: "mac-popup-pro-at-limit")
    let banner = try XCTUnwrap(
      ChatQuotaBanner.current(quota: quota, optimisticDelta: 0, dismissed: [], now: now))
    try render(
      ChatQuotaBannerView(banner: banner, onViewPlan: {}, onDismiss: {}).padding(OmiSpacing.xl),
      size: CGSize(width: 720, height: 90), name: "mac-banner-pro-at-limit")
  }

  private func render(_ view: some View, size: CGSize, name: String) throws {
    // A hosted view, not ImageRenderer, which draws the glass and the dim as placeholders.
    let host = NSHostingView(
      rootView: view.frame(width: size.width, height: size.height)
        .background(Color(nsColor: .windowBackgroundColor)).environment(\.colorScheme, .light))
    host.appearance = NSAppearance(named: .aqua)
    host.frame = NSRect(origin: .zero, size: size)
    host.layoutSubtreeIfNeeded()
    let bitmap = try XCTUnwrap(
      NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: Int(size.width) * 2, pixelsHigh: Int(size.height) * 2,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0))
    bitmap.size = size
    host.cacheDisplay(in: host.bounds, to: bitmap)
    let png = try XCTUnwrap(bitmap.representation(using: .png, properties: [:]))
    if let dir = ProcessInfo.processInfo.environment["OMI_CHAT_PAUSE_RENDER_DIR"] {
      try png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
    }
  }
}
