import AppKit
import XCTest

@testable import Omi_Computer

@MainActor
final class SafariAccessibilityHintTests: XCTestCase {
  /// The hint needs all three: capture on, no working Accessibility, and Safari in front.
  func testIsDueOnlyForSafariWithCaptureOnAndNoAccessibility() {
    func isDue(_ app: String?, capture: Bool = true, accessibility: Bool = false) -> Bool {
      SafariAccessibilityHint.isDue(app: app, captureOn: capture, accessibilityWorks: accessibility)
    }
    for name in SafariWindowPrivacy.appNames { XCTAssertTrue(isDue(name), name) }
    XCTAssertFalse(isDue("Safari", capture: false))
    XCTAssertFalse(isDue("Safari", accessibility: true))
    XCTAssertFalse(isDue("Google Chrome"))
    XCTAssertFalse(isDue(nil))
  }

  func testMenuItemFollowsTheStateEachTimeTheMenuOpens() throws {
    let hint = SafariAccessibilityMenuBarItem()
    var due = false
    var opened = 0
    hint.isDue = { due }
    hint.open = { opened += 1 }
    let menu = NSMenu()
    menu.addItem(NSMenuItem(title: "Other", action: nil, keyEquivalent: ""))
    menu.addItem(hint.make())
    let item = try XCTUnwrap(menu.items.last)

    XCTAssertTrue(item.isHidden, "Hidden until the menu opens and the state is known")
    due = true
    hint.refresh(menu)
    XCTAssertFalse(item.isHidden)
    XCTAssertFalse(menu.items[0].isHidden)
    due = false
    hint.refresh(menu)
    XCTAssertTrue(item.isHidden)

    _ = hint.perform(item.action)
    XCTAssertEqual(opened, 1)
  }
}
