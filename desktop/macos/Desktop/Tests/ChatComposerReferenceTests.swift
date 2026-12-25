import XCTest

@testable import Omi_Computer

final class ChatComposerReferenceTests: XCTestCase {
  func testConversationReferenceCarriesDisplayMetadataWithoutExposingSourceID() {
    let reference = ChatComposerReference(
      kind: .conversation,
      sourceID: "capture-42",
      title: "Planning session",
      preview: "Discussed the launch plan.",
      momentTimestampMs: 74_000
    )

    XCTAssertEqual(reference.id, "conversation:capture-42")
    XCTAssertEqual(reference.displayTitle, "Planning session")
    XCTAssertEqual(reference.displaySubtitle, "Conversation · 01:14")
    XCTAssertFalse(reference.displayTitle.contains(reference.sourceID))
    XCTAssertEqual(reference.promptCitationSource.kind, .conversation)
    XCTAssertEqual(reference.promptCitationSource.sourceID, "capture-42")
  }
}
