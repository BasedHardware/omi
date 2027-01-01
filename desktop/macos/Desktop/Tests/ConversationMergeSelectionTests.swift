import XCTest

@testable import Omi_Computer

/// Selection can span scopes, but the merge action belongs to the displayed rows.
final class ConversationMergeSelectionTests: XCTestCase {

  func testNarrowingSearchToOneOrNoSelectedRowsDisablesMerge() {
    let current: Set<String> = ["a", "b"]
    let list = ConversationMergeSelection(displayedIds: ["a", "b", "c"], current: current)
    XCTAssertTrue(list.canMerge)
    XCTAssertTrue(list.canConfirm(["a", "b"]))

    let search = ConversationMergeSelection(displayedIds: ["b", "c"], current: current)
    XCTAssertEqual(search.mergeableSelectedIds, ["b"])
    XCTAssertTrue(search.showsActionBar)
    XCTAssertFalse(search.canMerge)
    XCTAssertFalse(search.canConfirm(list.mergeableSelectedIds))

    let filtered = ConversationMergeSelection(displayedIds: ["c"], current: current)
    XCTAssertTrue(filtered.mergeableSelectedIds.isEmpty)
    XCTAssertFalse(filtered.showsActionBar)
    XCTAssertFalse(filtered.canMerge)
  }

  func testChangingFiltersRequiresConfirmationOfTheNewVisiblePair() {
    let current: Set<String> = ["a", "b", "c"]
    let first = ConversationMergeSelection(displayedIds: ["a", "b"], current: current)
    let second = ConversationMergeSelection(displayedIds: ["c", "b"], current: current)
    XCTAssertEqual(second.mergeableSelectedIds, ["c", "b"])
    XCTAssertTrue(second.canMerge)
    XCTAssertFalse(second.canConfirm(first.mergeableSelectedIds))
    XCTAssertTrue(second.canConfirm(["c", "b"]))
  }

  func testCollapsedMemberAndDuplicateRowsCannotSupplyASecondId() {
    let current: Set<String> = ["primary", "member"]
    let collapsed = ConversationMergeSelection(displayedIds: ["primary", "primary"], current: current)
    XCTAssertEqual(collapsed.mergeableSelectedIds, ["primary"])
    XCTAssertFalse(collapsed.canMerge)
  }

  func testInFlightMergeKeepsCountButCannotBeConfirmedAgain() {
    let busy = ConversationMergeSelection(displayedIds: ["a", "b"], current: ["a", "b"], isMerging: true)
    XCTAssertEqual(busy.mergeableSelectedIds, ["a", "b"])
    XCTAssertTrue(busy.showsActionBar)
    XCTAssertFalse(busy.canMerge)
    XCTAssertFalse(busy.canConfirm(["a", "b"]))
  }

  func testSelectAllOverDisplayedListAddsAllDisplayed() {
    let displayed = ["a", "b", "c"]
    let result = ConversationMergeSelection.toggledSelectAll(displayedIds: displayed, current: [])
    XCTAssertEqual(result, ["a", "b", "c"])
  }

  func testSelectAllIsScopedToDisplayedListInSearchMode() {
    // Full list is a,b,c,d but only search results a,b are displayed. Select
    // All must select only the displayed results, not the whole list.
    let displayed = ["a", "b"]
    let result = ConversationMergeSelection.toggledSelectAll(displayedIds: displayed, current: [])
    XCTAssertEqual(result, ["a", "b"])
    XCTAssertFalse(result.contains("c"))
    XCTAssertFalse(result.contains("d"))
  }

  func testDeselectAllRemovesOnlyDisplayedAndKeepsOthers() {
    // Selection includes an id from another view (x). Deselecting the
    // displayed set must leave that untouched.
    let displayed = ["a", "b"]
    let current: Set<String> = ["a", "b", "x"]
    let result = ConversationMergeSelection.toggledSelectAll(displayedIds: displayed, current: current)
    XCTAssertEqual(result, ["x"])
  }

  func testAllDisplayedSelectedReflectsDisplayedSubset() {
    XCTAssertTrue(
      ConversationMergeSelection.allDisplayedSelected(
        displayedIds: ["a", "b"], current: ["a", "b", "x"]))
    XCTAssertFalse(
      ConversationMergeSelection.allDisplayedSelected(
        displayedIds: ["a", "b", "c"], current: ["a", "b"]))
  }

  func testEmptyDisplayedListIsNeverAllSelectedAndIsANoOp() {
    XCTAssertFalse(
      ConversationMergeSelection.allDisplayedSelected(displayedIds: [], current: ["a"]))
    XCTAssertEqual(
      ConversationMergeSelection.toggledSelectAll(displayedIds: [], current: ["a"]), ["a"])
  }
}
