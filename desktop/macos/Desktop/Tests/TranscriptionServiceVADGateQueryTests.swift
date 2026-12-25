import Foundation
import XCTest

@testable import Omi_Computer

/// #29578: Settings > Transcription > Local VAD Gate did nothing. The setting never reached the
/// `/v4/listen` request, so the backend forwarded silence to the paid speech-to-text provider.
/// With the setting on, the conversation stream must ask the backend to gate silence; with it off,
/// the request must not carry the parameter, so the server default applies.
final class TranscriptionServiceVADGateQueryTests: XCTestCase {
  private func vadGateItems(_ items: [URLQueryItem]) -> [URLQueryItem] {
    items.filter { $0.name == "vad_gate" }
  }

  func testLocalVADGateOnAsksListenToGateSilence() throws {
    let service = try TranscriptionService(language: "en", mode: .conversation, vadGateEnabled: true)

    let items = service.conversationQueryItems(screenshotsEnabled: false)

    XCTAssertEqual(vadGateItems(items), [URLQueryItem(name: "vad_gate", value: "enabled")])
  }

  func testLocalVADGateOffLeavesTheServerDefault() throws {
    let service = try TranscriptionService(language: "en", mode: .conversation, vadGateEnabled: false)

    let items = service.conversationQueryItems(screenshotsEnabled: false)

    XCTAssertEqual(vadGateItems(items), [])
  }

  func testLocalVADGateDefaultsOff() throws {
    let service = try TranscriptionService(language: "en", mode: .conversation)

    XCTAssertEqual(vadGateItems(service.conversationQueryItems(screenshotsEnabled: false)), [])
  }

  func testGateDoesNotDisturbTheRestOfTheListenRequest() throws {
    let gated = try TranscriptionService(
      language: "en", mode: .conversation, clientConversationId: "conv-1", conversationRole: .meeting,
      vadGateEnabled: true)
    let ungated = try TranscriptionService(
      language: "en", mode: .conversation, clientConversationId: "conv-1", conversationRole: .meeting,
      vadGateEnabled: false)

    let gatedItems = gated.conversationQueryItems(screenshotsEnabled: true)
    let ungatedItems = ungated.conversationQueryItems(screenshotsEnabled: true)

    XCTAssertEqual(gatedItems.filter { $0.name != "vad_gate" }, ungatedItems)
    XCTAssertTrue(ungatedItems.contains(URLQueryItem(name: "client_conversation_id", value: "conv-1")))
    XCTAssertTrue(ungatedItems.contains(URLQueryItem(name: "screen_evidence", value: "enabled")))
  }
}
