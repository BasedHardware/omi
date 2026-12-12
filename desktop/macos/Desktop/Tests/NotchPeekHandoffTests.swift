import XCTest

@testable import Omi_Computer

final class NotchPeekHandoffTests: XCTestCase {
  private let peekHeight: CGFloat = 6
  private let openHeight: CGFloat = 107

  func testPointerPeekAnimatesInAndOut() {
    XCTAssertEqual(NotchPeekHandoff.peekChanged(peeking: true, menuOpen: false), .animate(to: 1))
    XCTAssertEqual(NotchPeekHandoff.peekChanged(peeking: false, menuOpen: false), .animate(to: 0))
  }

  func testPeekEndingBecauseTheNotchOpenedIsKept() {
    XCTAssertEqual(NotchPeekHandoff.peekChanged(peeking: false, menuOpen: true), .keep)
    XCTAssertEqual(NotchPeekHandoff.menuChanged(open: true), .keep)
  }

  func testCloseDropsThePeekWithoutAnimation() {
    XCTAssertEqual(NotchPeekHandoff.menuChanged(open: false), .snap(to: 0))
  }

  func testOpenFinishedDropsThePeekWithoutAnimation() {
    XCTAssertEqual(NotchPeekHandoff.openFinished, .snap(to: 0))
  }

  func testLatestOpenCompletingDropsThePeek() {
    XCTAssertEqual(
      NotchPeekHandoff.openCompleted(generation: 2, currentGeneration: 2, menuVisible: true),
      NotchPeekHandoff.openFinished)
  }

  /// Open, close, then open again from a new peek: the first open finishing late must not snap
  /// the second open's peek to zero.
  func testEarlierOpenCompletingAfterAReopenKeepsThePeek() {
    XCTAssertEqual(
      NotchPeekHandoff.openCompleted(generation: 1, currentGeneration: 2, menuVisible: true), .keep)
  }

  func testOpenCompletingAfterTheNotchClosedKeepsThePeek() {
    XCTAssertEqual(
      NotchPeekHandoff.openCompleted(generation: 1, currentGeneration: 1, menuVisible: false), .keep)
  }

  func testOpeningFromAPeekOnlyGrows() {
    let progressSteps = (0...20).map { CGFloat($0) / 20 }
    let sizes = progressSteps.map {
      NotchPeekHandoff.extent(expansion: openHeight * $0, peek: peekHeight)
    }
    XCTAssertEqual(sizes.first, peekHeight, "the open starts from the peeked size")
    XCTAssertEqual(sizes.last, openHeight)
    for (earlier, later) in zip(sizes, sizes.dropFirst()) {
      XCTAssertLessThanOrEqual(earlier, later)
    }
  }

  func testDroppingThePeekAfterTheOpenPassedItChangesNothing() {
    for expansion in [peekHeight, 20, openHeight] {
      XCTAssertEqual(
        NotchPeekHandoff.extent(expansion: expansion, peek: peekHeight),
        NotchPeekHandoff.extent(expansion: expansion, peek: 0))
    }
  }

  func testClosingOnlyShrinks() {
    // The close removes the peek first, so only the shrinking expansion is left.
    let progressSteps = (0...20).reversed().map { CGFloat($0) / 20 }
    let sizes = progressSteps.map { NotchPeekHandoff.extent(expansion: openHeight * $0, peek: 0) }
    XCTAssertEqual(sizes.first, openHeight)
    XCTAssertEqual(sizes.last, 0)
    for (earlier, later) in zip(sizes, sizes.dropFirst()) {
      XCTAssertGreaterThanOrEqual(earlier, later)
    }
  }

  func testPeekAloneStillShows() {
    XCTAssertEqual(NotchPeekHandoff.extent(expansion: 0, peek: peekHeight), peekHeight)
    XCTAssertEqual(NotchPeekHandoff.extent(expansion: 0, peek: 0), 0)
  }
}
