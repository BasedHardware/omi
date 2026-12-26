import XCTest

@testable import Omi_Computer

@MainActor
final class GoalGenerationServiceTests: XCTestCase {
  func testCanonicalAISuggestedSourceIsEligibleForCleanup() {
    XCTAssertTrue(GoalGenerationService.isAIGeneratedSource("ai_suggested"))
  }

  func testReleasedAISourceRemainsEligibleForCleanup() {
    XCTAssertTrue(GoalGenerationService.isAIGeneratedSource("ai"))
  }

  func testUserAndMissingSourcesAreNotEligibleForCleanup() {
    XCTAssertFalse(GoalGenerationService.isAIGeneratedSource("user"))
    XCTAssertFalse(GoalGenerationService.isAIGeneratedSource(nil))
  }

  func testOnlyActiveAIGoalsWithoutProgressAreEligibleForCleanup() throws {
    func goal(source: String, current: Double, active: Bool = true) throws -> Goal {
      let json: [String: Any] = [
        "id": "g", "title": "Read more", "goal_type": "numeric", "target_value": 10, "current_value": current,
        "min_value": 0, "max_value": 10, "is_active": active, "source": source,
        "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
      ]
      let decoder = JSONDecoder()
      decoder.dateDecodingStrategy = .iso8601
      return try decoder.decode(Goal.self, from: JSONSerialization.data(withJSONObject: json))
    }
    XCTAssertTrue(GoalGenerationService.isUntouchedAIGoal(try goal(source: "ai", current: 0)))
    XCTAssertFalse(GoalGenerationService.isUntouchedAIGoal(try goal(source: "ai", current: 3)))
    XCTAssertFalse(GoalGenerationService.isUntouchedAIGoal(try goal(source: "user", current: 0)))
    XCTAssertFalse(GoalGenerationService.isUntouchedAIGoal(try goal(source: "ai", current: 0, active: false)))
  }

  func testOnboardingGoalCallersUseCanonicalUserSource() throws {
    let sources = URL(fileURLWithPath: #filePath)
      .deletingLastPathComponent()
      .deletingLastPathComponent()
      .appendingPathComponent("Sources")
    let paged = try String(
      contentsOf: sources.appendingPathComponent("Onboarding/OnboardingPagedIntroCoordinator.swift"),
      encoding: .utf8
    )

    XCTAssertTrue(paged.contains("source: \"user\""))
    XCTAssertFalse(paged.contains("source: \"onboarding_step_flow\""))
  }
}
