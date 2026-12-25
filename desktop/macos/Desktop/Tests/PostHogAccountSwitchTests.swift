import PostHog
import XCTest

@testable import Omi_Computer

@MainActor
final class PostHogAccountSwitchTests: XCTestCase {
  func testTheNextAccountIsIdentifiedWithoutAnExplicitSignOut() {
    let config = PostHogConfig(projectToken: "account-switch-hermetic", host: "https://posthog.invalid")
    config.preloadFeatureFlags = false
    config.captureApplicationLifecycleEvents = false
    config.captureScreenViews = false
    config.urlSessionConfiguration = PostHogFlagRequestBlocker.sessionConfiguration()
    let sdk = PostHogSDK.with(config)
    sdk.reset()
    defer {
      sdk.reset()
      sdk.close()
    }

    let anonymous = sdk.getAnonymousId()
    PostHogManager.identify("first-account", properties: [:], sdk: sdk)
    XCTAssertEqual(sdk.getDistinctId(), "first-account")
    XCTAssertEqual(sdk.getAnonymousId(), anonymous, "a first sign-in keeps the history from before it")

    PostHogManager.identify("second-account", properties: [:], sdk: sdk)
    XCTAssertEqual(sdk.getDistinctId(), "second-account")
    XCTAssertNotEqual(sdk.getAnonymousId(), anonymous, "the two accounts are not linked")

    let secondAnonymous = sdk.getAnonymousId()
    PostHogManager.identify("second-account", properties: [:], sdk: sdk)
    XCTAssertEqual(sdk.getAnonymousId(), secondAnonymous, "a relaunch of the same account resets nothing")
  }
}
