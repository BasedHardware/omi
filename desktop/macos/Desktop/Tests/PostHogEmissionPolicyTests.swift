import XCTest

@testable import Omi_Computer

final class PostHogEmissionPolicyTests: XCTestCase {
  func testProfileUpdatesAreScopedToTheCurrentAccount() {
    var policy = PostHogEmissionPolicy()
    let base = ["platform": "macos", "app_build": "1"]
    XCTAssertTrue(policy.shouldIdentify("a", properties: base))
    XCTAssertTrue(policy.shouldIdentify("a", properties: ["device_vendor": "omi"]))
    XCTAssertFalse(policy.shouldIdentify("a", properties: base))
    XCTAssertTrue(policy.shouldIdentify("a", properties: ["app_build": "2"]))
    XCTAssertTrue(policy.shouldIdentify("b", properties: base))
    XCTAssertTrue(policy.shouldIdentify("a", properties: base))
  }

  func testOnlyMatchingSilentMicTransitionsShareAnHour() {
    var policy = PostHogEmissionPolicy()
    let start = Date(timeIntervalSince1970: 0)
    let event = [
      "health_event": "fallback_triggered", "area": "silent_mic", "reason": "policy",
      "from": "lost_device", "to": "rebuilt_microphone", "outcome": "degraded",
    ]
    XCTAssertTrue(policy.shouldReportHealth("a", properties: event, now: start))
    XCTAssertFalse(policy.shouldReportHealth("a", properties: event, now: start.addingTimeInterval(3599)))
    XCTAssertTrue(policy.shouldReportHealth("a", properties: event, now: start.addingTimeInterval(3600)))
    XCTAssertTrue(policy.shouldReportHealth("b", properties: event, now: start.addingTimeInterval(3600)))
    for (key, value) in [
      ("outcome", "exhausted"), ("area", "realtime_hub"), ("health_event", "voice_turn_terminal"),
    ] {
      var other = event
      other[key] = value
      for _ in 0..<2 {
        XCTAssertTrue(policy.shouldReportHealth("b", properties: other, now: start))
      }
    }
  }
}
