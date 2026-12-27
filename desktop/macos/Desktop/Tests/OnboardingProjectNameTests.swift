import XCTest

@testable import Omi_Computer

/// Setup sends project names to the server, so only the name of a folder may become one.
final class OnboardingProjectNameTests: XCTestCase {
  func testAFileThatLiesInDocumentsOrProjectsIsNoProject() {
    XCTAssertNil(OnboardingProjectName.ofFile(at: "~/Documents/Example.pdf", in: "Documents"))
    XCTAssertNil(OnboardingProjectName.ofFile(at: "~/Documents/notes", in: "Documents"))
    XCTAssertNil(OnboardingProjectName.ofFile(at: "~/Projects/Example.xcodeproj", in: "Projects"))
  }

  func testADocumentThatIsAFolderIsNoProject() {
    XCTAssertNil(OnboardingProjectName.ofFile(at: "~/Documents/Letter.rtfd/TXT.rtf", in: "Documents"))
    XCTAssertNil(OnboardingProjectName.ofBuildFile("~/Developer/Example.xcodeproj/package.json"))
  }

  func testTheFolderOfAFileIsItsProjectAtAnyDepth() {
    XCTAssertEqual(OnboardingProjectName.ofFile(at: "~/Documents/Garden/plan.pdf", in: "Documents"), "Garden")
    XCTAssertEqual(
      OnboardingProjectName.ofFile(at: "~/Projects/garden.io/src/main.swift", in: "Projects"), "garden.io")
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    XCTAssertEqual(OnboardingProjectName.ofFile(at: home + "/Documents/Garden/plan.pdf", in: "Documents"), "Garden")
    XCTAssertEqual(OnboardingProjectName.ofBuildFile("~/Developer/garden/package.json"), "garden")
  }

  func testAPlaceForFilesIsNoProject() {
    XCTAssertNil(OnboardingProjectName.ofFile(at: "~/Documents/projects/garden/plan.pdf", in: "Documents"))
    XCTAssertNil(OnboardingProjectName.ofBuildFile("~/Documents/package.json"))
    XCTAssertNil(OnboardingProjectName.ofBuildFile("~/package.json"))
    XCTAssertNil(OnboardingProjectName.ofBuildFile("/package.json"))
    XCTAssertNil(OnboardingProjectName.ofBuildFile("package.json"))
  }

  func testTheUserNameIsNoProject() {
    let home = FileManager.default.homeDirectoryForCurrentUser
    for name in [NSUserName(), NSFullUserName(), home.lastPathComponent, NSUserName().uppercased()] {
      XCTAssertNil(OnboardingProjectName.ofFile(at: "~/Documents/\(name)/plan.pdf", in: "Documents"))
      XCTAssertNil(OnboardingProjectName.ofBuildFile("/Users/\(name)/package.json"))
    }
  }
}
