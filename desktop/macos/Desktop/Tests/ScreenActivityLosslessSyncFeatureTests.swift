import XCTest

@testable import Omi_Computer

final class ScreenActivityLosslessSyncFeatureTests: XCTestCase {
  func testProductionIsOnUnlessKilled() {
    XCTAssertTrue(
      ScreenActivityLosslessSyncFeature.isEnabled(
        isNonProduction: false, localOverrideValue: "0", isKilled: false))
    XCTAssertFalse(
      ScreenActivityLosslessSyncFeature.isEnabled(
        isNonProduction: false, localOverrideValue: nil, isKilled: true))
  }

  func testDevelopmentIsOnUnlessOverriddenLocally() {
    XCTAssertTrue(
      ScreenActivityLosslessSyncFeature.isEnabled(
        isNonProduction: true, localOverrideValue: nil, isKilled: true))
    XCTAssertFalse(
      ScreenActivityLosslessSyncFeature.isEnabled(
        isNonProduction: true, localOverrideValue: "0", isKilled: false))
  }

  func testTheBetaBundleIsTheIdentityPinnedToTheDevBackend() {
    XCTAssertTrue(
      DesktopBackendEnvironment.shouldForceDevelopmentServingEndpoints(
        bundleIdentifier: AppBuild.betaProductionBundleIdentifier))
    XCTAssertFalse(
      DesktopBackendEnvironment.shouldForceDevelopmentServingEndpoints(
        bundleIdentifier: AppBuild.productionBundleIdentifier))
    XCTAssertFalse(
      AppBuild.configuration(
        bundleIdentifier: AppBuild.betaProductionBundleIdentifier, infoDictionary: [:]
      ).isNonProduction)
  }
}
