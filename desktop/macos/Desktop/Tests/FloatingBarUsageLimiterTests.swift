import Combine
import XCTest

@testable import Omi_Computer

@MainActor
final class FloatingBarUsageLimiterTests: XCTestCase {

  private func makeQuota(
    plan: String = "Free",
    unit: String = "questions",
    used: Double = 0,
    limit: Double? = 30,
    percent: Double = 0,
    allowed: Bool = true,
    resetAt: Int? = nil,
    isOveragePlan: Bool? = nil
  ) throws -> APIClient.ChatUsageQuota {
    var json: [String: Any] = [
      "plan": plan,
      "plan_type": "basic",
      "unit": unit,
      "used": used,
      "percent": percent,
      "allowed": allowed,
    ]
    if let limit { json["limit"] = limit }
    if let resetAt { json["reset_at"] = resetAt }
    if let isOveragePlan { json["is_overage_plan"] = isOveragePlan }
    let data = try JSONSerialization.data(withJSONObject: json)
    return try JSONDecoder().decode(APIClient.ChatUsageQuota.self, from: data)
  }

  // MARK: - No quota snapshot

  func testNoQuotaAllowsQuery() {
    let limiter = FloatingBarUsageLimiter()
    XCTAssertFalse(limiter.isLimitReached)
    XCTAssertEqual(limiter.remainingQueries, .max)
    XCTAssertEqual(limiter.limitDescription, "your monthly free message limit")
  }

  // MARK: - Question-based quota (Free / Operator / Unlimited)

  func testBelowLimitAllowsQuery() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(plan: "Free", used: 10, limit: 30, percent: 33, allowed: true)
    limiter.applyQuota(quota)
    XCTAssertFalse(limiter.isLimitReached)
    XCTAssertEqual(limiter.remainingQueries, 20)
  }

  func testLimitEndsWithTheMonthItCounted() throws {
    let limiter = FloatingBarUsageLimiter()
    let now = Int(Date().timeIntervalSince1970)
    limiter.applyQuota(try makeQuota(used: 30, percent: 100, allowed: false, resetAt: now + 3600))
    XCTAssertTrue(limiter.isLimitReached)
    limiter.applyQuota(try makeQuota(used: 30, percent: 100, allowed: false, resetAt: now - 1))
    XCTAssertFalse(limiter.isLimitReached)
  }

  func testExactlyAtLimitBlocks() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(plan: "Free", used: 30, limit: 30, percent: 100, allowed: true)
    limiter.applyQuota(quota)
    XCTAssertTrue(limiter.isLimitReached)
    XCTAssertEqual(limiter.remainingQueries, 0)
  }

  func testRecordQueryPushesToLimit() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(plan: "Free", used: 29, limit: 30, percent: 96, allowed: true)
    limiter.applyQuota(quota)
    XCTAssertFalse(limiter.isLimitReached)
    XCTAssertEqual(limiter.remainingQueries, 1)

    limiter.recordQuery()
    XCTAssertTrue(limiter.isLimitReached)
    XCTAssertEqual(limiter.remainingQueries, 0)
  }

  func testQuotaAndOptimisticMutationsPublishObjectWillChange() throws {
    let limiter = FloatingBarUsageLimiter()
    var notificationCount = 0
    let cancellable = limiter.objectWillChange.sink { _ in notificationCount += 1 }
    defer { cancellable.cancel() }

    limiter.applyQuota(try makeQuota(plan: "Free", used: 29, limit: 30, percent: 96, allowed: true))
    XCTAssertGreaterThan(
      notificationCount,
      0,
      "a server quota update must invalidate already-rendered observers")
    let quotaNotificationCount = notificationCount

    limiter.recordQuery()

    XCTAssertEqual(
      notificationCount,
      quotaNotificationCount + 1,
      "an optimistic query mutation must invalidate observers immediately")
    XCTAssertTrue(limiter.isLimitReached)
  }

  func testServerDeniedBlocks() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(plan: "Free", used: 30, limit: 30, percent: 100, allowed: false)
    limiter.applyQuota(quota)
    XCTAssertTrue(limiter.isLimitReached)
  }

  // MARK: - Cost-based quota (Architect / Pro)

  func testCostUsdDoesNotApplyOptimisticDelta() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(
      plan: "Architect", unit: "cost_usd", used: 399, limit: 400, percent: 99, allowed: true)
    limiter.applyQuota(quota)
    XCTAssertFalse(limiter.isLimitReached)
    // recordQuery should NOT push to limit for cost_usd
    limiter.recordQuery()
    limiter.recordQuery()
    XCTAssertFalse(limiter.isLimitReached)
    XCTAssertEqual(limiter.remainingQueries, .max)
  }

  func testCostUsdServerDeniedBlocks() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(
      plan: "Architect", unit: "cost_usd", used: 420, limit: 400, percent: 105, allowed: false)
    limiter.applyQuota(quota)
    XCTAssertTrue(limiter.isLimitReached)
  }

  // MARK: - limitDescription

  func testLimitDescriptionQuestions() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(plan: "Free", used: 10, limit: 30, percent: 33, allowed: true)
    limiter.applyQuota(quota)
    XCTAssertEqual(limiter.limitDescription, "30 Free messages this month")
  }

  func testLimitDescriptionCostUsd() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(
      plan: "Architect", unit: "cost_usd", used: 50, limit: 400, percent: 12, allowed: true)
    limiter.applyQuota(quota)
    XCTAssertEqual(limiter.limitDescription, "your $400 Architect monthly spend limit")
  }

  // MARK: - applyQuota resets optimistic delta

  func testApplyQuotaResetsOptimisticDelta() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(plan: "Free", used: 10, limit: 30, percent: 33, allowed: true)
    limiter.applyQuota(quota)
    limiter.recordQuery()
    limiter.recordQuery()
    XCTAssertEqual(limiter.optimisticDelta, 2)

    let freshQuota = try makeQuota(plan: "Free", used: 12, limit: 30, percent: 40, allowed: true)
    limiter.applyQuota(freshQuota)
    XCTAssertEqual(limiter.optimisticDelta, 0)
    XCTAssertEqual(limiter.remainingQueries, 18)
  }

  // MARK: - reset() clears all state

  func testResetClearsAll() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(plan: "Plus", used: 500, limit: 500, percent: 100, allowed: false)
    limiter.applyQuota(quota)
    limiter.applyPlan(plan: .unlimited, status: .active)
    limiter.recordQuery()
    XCTAssertTrue(limiter.hasPaidPlan)

    limiter.reset()
    XCTAssertNil(limiter.serverQuota)
    XCTAssertEqual(limiter.optimisticDelta, 0)
    XCTAssertFalse(limiter.hasPaidPlan)
    XCTAssertFalse(limiter.isLimitReached)
    XCTAssertEqual(limiter.remainingQueries, .max)
  }

  // MARK: - applyPlan

  func testApplyPlanBasicIsNotPaid() {
    let limiter = FloatingBarUsageLimiter()
    limiter.applyPlan(plan: .basic, status: .active)
    XCTAssertFalse(limiter.hasPaidPlan)
  }

  func testApplyPlanUnknownIsNotPaidAndPreservesIdentityInCache() {
    let cacheKey = DefaultsKey.floatingBarCachedPlan
    let previousValue = UserDefaults.standard.object(forKey: cacheKey)
    defer {
      if let previousValue {
        UserDefaults.standard.set(previousValue, forKey: cacheKey)
      } else {
        UserDefaults.standard.removeObject(forKey: cacheKey)
      }
    }

    let limiter = FloatingBarUsageLimiter()
    let unknownPlan = SubscriptionPlanType(rawValue: "future_plan_123")
    limiter.applyPlan(plan: unknownPlan, status: .active)

    XCTAssertFalse(limiter.hasPaidPlan)
    XCTAssertEqual(
      UserDefaults.standard.string(forKey: cacheKey),
      unknownPlan.rawValue,
      "an unknown plan must not be persisted as Basic")
  }

  func testApplyPlanOperatorActiveIsPaid() {
    let limiter = FloatingBarUsageLimiter()
    limiter.applyPlan(plan: .operator, status: .active)
    XCTAssertTrue(limiter.hasPaidPlan)
  }

  func testApplyPaidPlanClearsStaleFreeQuota() throws {
    let limiter = FloatingBarUsageLimiter()
    let quota = try makeQuota(plan: "Free", used: 30, limit: 30, percent: 100, allowed: false)
    limiter.applyQuota(quota)
    XCTAssertTrue(limiter.isLimitReached)

    limiter.applyPlan(plan: .operator, status: .active)

    XCTAssertTrue(limiter.hasPaidPlan)
    XCTAssertNil(limiter.serverQuota)
    XCTAssertEqual(limiter.optimisticDelta, 0)
    XCTAssertFalse(limiter.isLimitReached)
  }

  func testApplyPlanInactiveIsNotPaid() {
    let limiter = FloatingBarUsageLimiter()
    limiter.applyPlan(plan: .operator, status: .inactive)
    XCTAssertFalse(limiter.hasPaidPlan)
  }

  // MARK: - Reset (CHAT-05: dev-resettable)

  func testResetClearsLimitReachedState() throws {
    // CHAT-05's second half: a dev bundle can reset the counter. Driving to the
    // limit then resetting must return to the unblocked baseline — the behavior the
    // non-prod `reset_usage_limiter` bridge action exposes so a harness can prove it
    // without spending real LLM calls.
    let limiter = FloatingBarUsageLimiter()
    limiter.applyQuota(try makeQuota(plan: "Free", used: 30, limit: 30, percent: 100, allowed: true))
    XCTAssertTrue(limiter.isLimitReached, "an at-limit quota blocks")

    limiter.reset()

    XCTAssertFalse(limiter.isLimitReached, "reset clears the reached limit (dev-resettable)")
    XCTAssertEqual(limiter.remainingQueries, .max, "reset returns to the no-quota baseline")
  }

  // MARK: - Overage plans are never blocked locally

  func testOveragePlanIsNotBlockedAtItsLimit() throws {
    // Operator/Neo/Architect bill the excess: enforce_chat_quota returns without
    // raising for them, so the server would have answered this send. Blocking on
    // `allowed == false` refused a request the backend never refused.
    let limiter = FloatingBarUsageLimiter()
    limiter.applyQuota(
      try makeQuota(
        plan: "Operator", used: 500, limit: 500, percent: 100, allowed: false,
        isOveragePlan: true))

    XCTAssertFalse(limiter.isLimitReached, "an overage plan past its allowance still sends")
  }

  func testHardCappedPlanIsStillBlockedAtItsLimit() throws {
    let limiter = FloatingBarUsageLimiter()
    limiter.applyQuota(
      try makeQuota(
        plan: "Free", used: 30, limit: 30, percent: 100, allowed: false, isOveragePlan: false))

    XCTAssertTrue(limiter.isLimitReached, "a hard-capped plan past its allowance is blocked")
  }

  func testMissingOverageFieldKeepsHardCapReading() throws {
    // A server predating `is_overage_plan` must not silently unblock every plan.
    let limiter = FloatingBarUsageLimiter()
    limiter.applyQuota(
      try makeQuota(plan: "Free", used: 30, limit: 30, percent: 100, allowed: false))

    XCTAssertTrue(limiter.isLimitReached)
  }
}
