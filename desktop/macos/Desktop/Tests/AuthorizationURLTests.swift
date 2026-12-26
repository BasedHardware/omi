import XCTest

@testable import Omi_Computer

@MainActor
final class AuthorizationURLTests: XCTestCase {
  /// The browser keeps its Google session through a sign-out, so only Google is asked for the chooser.
  func testOnlyGoogleIsAskedForTheAccountChooser() throws {
    for (provider, expected) in [("google", "true"), ("apple", nil)] {
      let url = AuthService().buildAuthorizationURL(
        provider: provider, state: "flow|bundle", codeChallenge: "challenge",
        redirectURI: "http://127.0.0.1:1/callback")
      let items = try XCTUnwrap(URLComponents(string: url)?.queryItems)
      XCTAssertEqual(items.first { $0.name == "provider" }?.value, provider)
      XCTAssertEqual(items.first { $0.name == "select_account" }?.value, expected, provider)
    }
  }
}
