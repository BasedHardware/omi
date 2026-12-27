import XCTest

@testable import Omi_Computer

/// Tests for ActionItemsListResponse decoder.
/// Ensures the shared response type decodes both /v1/action-items ("action_items")
/// and /v1/staged-tasks ("items") payloads correctly.
final class ActionItemsListResponseTests: XCTestCase {

  // MARK: - Helpers

  /// Builds a JSONDecoder matching APIClient.makeDecoder() date handling.
  private func makeDecoder() -> JSONDecoder {
    let decoder = JSONDecoder()
    decoder.dateDecodingStrategy = .custom { decoder in
      let container = try decoder.singleValueContainer()
      let dateString = try container.decode(String.self)
      let isoWithFractional = ISO8601DateFormatter()
      isoWithFractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
      if let date = isoWithFractional.date(from: dateString) { return date }
      let iso = ISO8601DateFormatter()
      if let date = iso.date(from: dateString) { return date }
      throw DecodingError.dataCorruptedError(in: container, debugDescription: "Invalid date: \(dateString)")
    }
    return decoder
  }

  /// Minimal task JSON for embedding in response payloads.
  private let taskJSON = """
        {"id":"t-1","description":"Test task","completed":false,"created_at":"2026-04-07T14:00:00Z"}
    """

  // MARK: - action_items key (/v1/action-items shape)

  func testDecodeWithActionItemsKey() throws {
    let json = """
      {"action_items":[\(taskJSON)],"has_more":false}
      """
    let resp = try makeDecoder().decode(ActionItemsListResponse.self, from: json.data(using: .utf8)!)
    XCTAssertEqual(resp.items.count, 1)
    XCTAssertEqual(resp.items[0].id, "t-1")
    XCTAssertFalse(resp.hasMore)
  }

  // MARK: - items key (/v1/staged-tasks shape)

  func testDecodeWithItemsKey() throws {
    let json = """
      {"items":[\(taskJSON)],"has_more":true}
      """
    let resp = try makeDecoder().decode(ActionItemsListResponse.self, from: json.data(using: .utf8)!)
    XCTAssertEqual(resp.items.count, 1)
    XCTAssertEqual(resp.items[0].id, "t-1")
    XCTAssertTrue(resp.hasMore)
  }

  // MARK: - Both keys present (action_items wins)

  func testDecodeWithBothKeysPreferActionItems() throws {
    let otherTask = """
      {"id":"t-2","description":"Other","completed":true,"created_at":"2026-04-07T15:00:00Z"}
      """
    let json = """
      {"action_items":[\(taskJSON)],"items":[\(otherTask)],"has_more":false}
      """
    let resp = try makeDecoder().decode(ActionItemsListResponse.self, from: json.data(using: .utf8)!)
    XCTAssertEqual(resp.items.count, 1)
    XCTAssertEqual(resp.items[0].id, "t-1", "action_items key should take precedence over items")
  }

  // MARK: - Neither key present (decode failure)

  func testDecodeFailsWithNeitherKey() {
    let json = """
      {"has_more":false}
      """
    XCTAssertThrowsError(
      try makeDecoder().decode(ActionItemsListResponse.self, from: json.data(using: .utf8)!)
    )
  }

  // MARK: - Missing has_more (decode failure)

  func testDecodeFailsWithoutHasMore() {
    let json = """
      {"action_items":[\(taskJSON)]}
      """
    XCTAssertThrowsError(
      try makeDecoder().decode(ActionItemsListResponse.self, from: json.data(using: .utf8)!)
    )
  }

  // MARK: - Page completeness

  @MainActor
  func testTaskPageCompleteness() async throws {
    var root = URL(fileURLWithPath: #filePath)
    for _ in 0..<5 { root.deleteLastPathComponent() }
    let data = try Data(contentsOf: root.appendingPathComponent("contracts/parity/wire_action_item.json"))
    let fixture = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    let cases = try XCTUnwrap(fixture["cases"] as? [[String: Any]])
    let row = try XCTUnwrap(cases.first?["payload"] as? [String: Any])
    func page(_ count: Int, more: Bool = false, truncated: Bool = false) throws -> ActionItemsListResponse {
      let body: [String: Any] = [
        "action_items": Array(repeating: row, count: count), "has_more": more, "truncated": truncated,
      ]
      return try makeDecoder().decode(ActionItemsListResponse.self, from: JSONSerialization.data(withJSONObject: body))
    }

    let empty = try page(0)
    let single = try page(1)
    let more = try page(1, more: true)
    for (name, first, dashboardOffsets, boundary) in [
      ("complete", single, [0], 1),
      ("empty", empty, [0], 0),
      ("more", more, [0, 1], 1),
      ("unavailable", nil, [0], nil),
      ("partial", try page(1, more: true, truncated: true), [0, 1], nil),
      ("empty truncated", try page(0, more: true, truncated: true), [0], nil),
      ("empty with more", try page(0, more: true), [0], nil),
      ("truncated without more", try page(1, truncated: true), [0], nil),
    ] as [(String, ActionItemsListResponse?, [Int], Int?)] {
      var offsets: [Int] = []
      do {
        let items = try await DashboardTaskRefreshService.fetchDashboardWindowPages { offset in
          offsets.append(offset)
          guard let first else { throw APIError.invalidResponse }
          return offset == 0 ? first : single
        }
        XCTAssertEqual(items.count, (first?.items.count ?? 0) + dashboardOffsets.count - 1, name)
      } catch {
        XCTAssertNil(first, name)
      }
      XCTAssertEqual(offsets, dashboardOffsets, name)
      var reads = 0
      do {
        let scan = try await APIClient.scanDatedPages(pageLimit: 500) { offset, _ in
          reads += 1
          guard let first else { throw APIError.invalidResponse }
          return offset == 0 ? first : empty
        }
        XCTAssertEqual(scan.boundaryOffset, boundary, name)
      } catch {
        XCTAssertNil(boundary, name)
      }
      XCTAssertEqual(reads, name == "more" ? 2 : 1, name)
    }

    var reads = 0
    do {
      _ = try await APIClient.scanDatedPages(pageLimit: 500) { _, _ in
        reads += 1
        return reads <= 20 ? more : empty
      }
      XCTFail("A scan that ran out of pages cannot position No Deadline")
    } catch APIError.invalidResponse {
      XCTAssertEqual(reads, 20)
    }
    let dashboard = try await DashboardTaskRefreshService.fetchDashboardWindowPages { _ in more }
    XCTAssertEqual(dashboard.count, 3)
  }

  func testDecodeEmptyItems() throws {
    let json = """
      {"items":[],"has_more":false}
      """
    let resp = try makeDecoder().decode(ActionItemsListResponse.self, from: json.data(using: .utf8)!)
    XCTAssertTrue(resp.items.isEmpty)
  }
}
