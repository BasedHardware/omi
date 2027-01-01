import XCTest

@testable import Omi_Computer

final class OnboardingNodeSlugTests: XCTestCase {
  func testNamesInOtherAlphabetsKeepDistinctIDs() {
    let slug = OnboardingPagedIntroCoordinator.nodeSlug
    XCTAssertEqual(slug("My Project-2"), "my_project_2")
    XCTAssertEqual(slug("Проект Альфа"), "проект_альфа")
    XCTAssertEqual(Set(["計画", "設計", "Планы", "Заметки"].map(slug)).count, 4)
    XCTAssertEqual(slug("Cafe\u{301} Notes"), slug("Café Notes"))
  }
}
