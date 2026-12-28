import AppKit
import OmiTheme
import SwiftUI
import XCTest

@testable import Omi_Computer

@MainActor
final class EarlyTitleTests: XCTestCase {
  private let authority = RuntimeOwnerAuthorityTestFixture()
  private let preview = LiveRecordingPreview()
  private let anHourAgo = Date().addingTimeInterval(-3600)

  override func tearDown() async throws {
    await authority.restore()
  }

  private let title = "Emma's birthday party"
  private let gist = "Saturday at 3 in the park, Ben brings the cake"

  private func recording(
    _ id: String, _ title: String, _ emoji: String, minutes: Int, earlier: Int = 0, listedLater: Int = 0,
    status: ConversationStatus = .completed, overview: String = "", seconds: Int = 0
  ) -> ServerConversation {
    let start = Calendar.current.startOfDay(for: Date()).addingTimeInterval(Double(16 * 60 + 12 - earlier) * 60)
    let duration = Double(minutes * 60 + seconds)
    return ServerConversation(
      // Never in the future, whatever the hour: a row created in the last minute says "New".
      id: id, createdAt: anHourAgo.addingTimeInterval(Double(listedLater - earlier) * 60), startedAt: start,
      finishedAt: start.addingTimeInterval(duration),
      arrivalAt: status == .processing ? Date() : nil,
      structured: Structured(
        title: title, overview: overview, emoji: emoji, category: "personal",
        actionItems: [], events: []),
      transcriptSegments: [], transcriptSegmentsIncluded: false,
      geolocation: nil, photos: [], appsResults: [], source: .omi, language: "en",
      status: status, tileState: status == .inProgress ? "live" : nil, discarded: false, deleted: false,
      isLocked: false, starred: false,
      folderId: nil, inputDeviceName: nil)
  }

  private var neighbours: [ServerConversation] {
    [
      recording("garden", "Picking out herbs for the balcony", "🌿", minutes: 8, earlier: 74),
      recording("alex", "Lunch with Alex", "🥪", minutes: 32, earlier: 218),
      recording("bike", "Bike repair estimate", "🚲", minutes: 6, earlier: 365),
    ]
  }

  private var ended: ServerConversation {
    recording("party", title, "", minutes: 12, status: .inProgress, overview: gist)
  }
  private var talking: ServerConversation {
    recording("party", title, "", minutes: 13, status: .inProgress, seconds: 6)
  }
  private var writing: ServerConversation {
    recording("party", title, "", minutes: 13, status: .processing, overview: gist, seconds: 6)
  }
  private var finished: ServerConversation {
    recording("party", title, "🎂", minutes: 13, seconds: 6)
  }
  private var short: ServerConversation {
    recording("party", "", "", minutes: 0, status: .inProgress, seconds: 20)
  }

  func testEnded() {
    XCTAssertEqual(ended.openRecordingTitle, title)
    XCTAssertEqual(ended.openRecordingPreview, gist)
    XCTAssertEqual(ended.durationInSeconds, 720)
  }

  func testTalking() {
    XCTAssertEqual(talking.openRecordingTitle, ended.openRecordingTitle)
    XCTAssertEqual(talking.openRecordingPreview, "Listening · 13m 6s")
    XCTAssertEqual(talking.durationInSeconds, 786)
  }

  func testWriting() {
    XCTAssertEqual(writing.displayTitle, title)
    XCTAssertEqual(writing.displayState, .processing)
    XCTAssertNil(writing.openRecordingPreview)
  }

  func testFinished() {
    XCTAssertEqual(finished.displayState, .titled(title))
    XCTAssertNil(finished.openRecordingPreview)
  }

  func testTooShort() {
    XCTAssertNil(short.openRecordingTitle)
    XCTAssertNil(short.openRecordingPreview)
  }

  private func receive(_ row: ServerConversation?, recordings: [String] = []) async throws {
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    await preview.refresh(for: session) {
      LiveRecordingResponse(v3: true, conversation: row.map { .init(row: $0, recordingIDs: recordings) })
    } refreshList: {
      true
    }
  }

  private func rows(_ ordinary: [ServerConversation] = []) -> [ServerConversation] {
    preview.rows(over: ordinary, capturing: false, localIDs: [], finalizing: false)
  }

  func testCompactResponseAndLocalCard() async throws {
    await authority.establish(authOwnerID: "preview-a")
    let data = Data(
      """
      {"v3":true,"conversation":{"id":"window","status":"in_progress","tile_state":"live",
      "created_at":"2026-12-26T18:00:00Z","started_at":"2026-12-26T18:00:00Z",
      "finished_at":"2026-12-26T18:13:06Z","v3_recording_ids":["mac"],
      "structured":{"title":"Party"}}}
      """.utf8)
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    await preview.refresh(for: session) {
      try JSONDecoder().decode(LiveRecordingResponse.self, from: data)
    } refreshList: {
      true
    }
    XCTAssertEqual(rows().first?.openRecordingPreview, "Listening · 13m 6s")
    for ids in [[], ["window"], ["mac"]] {
      XCTAssertTrue(preview.rows(over: [], capturing: true, localIDs: ids, finalizing: false).isEmpty)
    }
    XCTAssertEqual(preview.rows(over: [], capturing: true, localIDs: ["other"], finalizing: false).count, 1)
    XCTAssertTrue(preview.rows(over: [], capturing: false, localIDs: [], finalizing: true).isEmpty)
  }

  func testRenameFinishAndDeletion() async throws {
    await authority.establish(authOwnerID: "preview-a")
    try await receive(ended)
    try await receive(talking)
    try await receive(recording("party", "My title", "", minutes: 14, status: .inProgress))
    XCTAssertEqual(rows(neighbours).first?.displayTitle, "My title")
    let ids = rows(neighbours).map(\.id)
    var refreshed = false
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    await preview.refresh(for: session) {
      LiveRecordingResponse(v3: true, conversation: nil)
    } refreshList: {
      XCTAssertEqual(self.rows(self.neighbours).map(\.id), ids)
      refreshed = true
      return true
    }
    XCTAssertTrue(refreshed)
    for row in [writing, finished] {
      XCTAssertEqual(rows([row] + neighbours).map(\.id), ids)
      XCTAssertEqual(rows([row] + neighbours).first, row)
    }
    XCTAssertEqual(rows(neighbours), neighbours)
  }

  func testAnEndedRecordingStaysUntilAListReadAnswers() async throws {
    await authority.establish(authOwnerID: "preview-a")
    try await receive(ended)
    let next = recording("next", "Call with Ben", "", minutes: 1, earlier: -30, status: .inProgress)
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    for answered in [false, true] {
      await preview.refresh(for: session) {
        LiveRecordingResponse(v3: true, conversation: .init(row: next))
      } refreshList: {
        answered
      }
      XCTAssertEqual(rows(neighbours).first?.id, answered ? "next" : "party")
    }
  }

  func testAnAnswerThatMissedAnOpenRecordingDoesNotHideItForGood() async throws {
    await authority.establish(authOwnerID: "preview-a")
    try await receive(ended)
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    var reads = 0
    for missed in [
      LiveRecordingResponse(v3: false, conversation: nil),
      LiveRecordingResponse(v3: true, conversation: nil),
      LiveRecordingResponse(
        v3: true, conversation: .init(row: recording("party", "", "", minutes: 12, status: .inProgress))),
    ] {
      await preview.refresh(for: session) {
        missed
      } refreshList: {
        reads += 1
        return true
      }
      XCTAssertEqual(rows(neighbours), neighbours)
      try await receive(ended)
      XCTAssertEqual(rows(neighbours).first?.id, "party")
    }
    XCTAssertEqual(reads, 2)
  }

  func testNewerRowsStayAboveTheOpenAndTheFinishedRecording() async throws {
    await authority.establish(authOwnerID: "preview-a")
    let newer = recording("newer", "Call with Ben", "", minutes: 5, earlier: -30)
    try await receive(ended)
    XCTAssertEqual(rows([newer] + neighbours).map(\.id), ["newer", "party"] + neighbours.map(\.id))
    XCTAssertEqual(rows([newer, finished] + neighbours), [newer, finished] + neighbours)
  }

  func testTheOpenRecordingTakesThePlaceItsFinishedRowWillHave() async throws {
    await authority.establish(authOwnerID: "preview-a")
    // Started before the open recording, but listed after it.
    let late = recording("late", "Call with Ben", "", minutes: 5, earlier: 5, listedLater: 15)
    let listed = ([late, finished] + neighbours).sorted { $0.createdAt > $1.createdAt }
    try await receive(ended)
    XCTAssertEqual(rows([late] + neighbours).map(\.id), listed.map(\.id))
    XCTAssertEqual(listed.prefix(2).map(\.id), ["late", "party"])
  }

  func testListWinsEvenAfterDeletionAndALatePreview() async throws {
    await authority.establish(authOwnerID: "preview-a")
    try await receive(ended)
    preview.observe([finished])
    XCTAssertEqual(rows([finished]), [finished])
    try await receive(talking)
    XCTAssertEqual(rows(neighbours), neighbours)
    XCTAssertEqual(
      ConversationSearchResultFilter.apply([ended, finished], starredOnly: false, date: nil, folderId: nil),
      [finished])
  }

  func testOwnerSwitchAndError() async throws {
    await authority.establish(authOwnerID: "preview-a")
    try await receive(ended)
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    await preview.refresh(for: session) {
      throw URLError(.notConnectedToInternet)
    } refreshList: {
      XCTFail("Do not reload on error")
      return false
    }
    XCTAssertEqual(rows(neighbours), neighbours)
    try await receive(ended)
    await preview.refresh(for: session) {
      await self.authority.establish(authOwnerID: "preview-b")
      return LiveRecordingResponse(v3: true, conversation: .init(row: self.talking))
    } refreshList: {
      true
    }
    XCTAssertEqual(rows(neighbours), neighbours)
    await authority.establish(authOwnerID: nil)
    XCTAssertEqual(rows(neighbours), neighbours)
  }

  func testSnapshots() async throws {
    guard let output = ProcessInfo.processInfo.environment["EARLY_TITLE_OUTPUT"] else {
      throw XCTSkip("Set EARLY_TITLE_OUTPUT to render locally")
    }
    await authority.establish(authOwnerID: "preview-snapshot")
    _ = NSApplication.shared
    let original = NSApp.appearance
    defer { NSApp.appearance = original }
    let app = AppState()
    for scheme in [ColorScheme.light, .dark] {
      NSApp.appearance = NSAppearance(named: scheme == .light ? .aqua : .darkAqua)
      let states = [
        ("1-ended", ended), ("2-talking", talking), ("3a-writing", writing),
        ("3b-finished", finished), ("4-short", short),
      ]
      var height: CGFloat?
      var tileTop: Int?
      for (name, row) in states {
        try await receive(row.status == .inProgress ? row : nil)
        app.conversations = row.status == .inProgress ? neighbours : [row] + neighbours
        let image = try capture(app, scheme, output, name)
        if name == "4-short" {
          preview.reset()
          XCTAssertEqual(image, try capture(app, scheme, nil, "absent"))
          continue
        }
        let view = ConversationRowView(
          conversation: row, onTap: {}, folders: [], onMoveToFolder: { _, _ in }, appState: app
        ).environmentObject(ConversationRowPrompts()).frame(width: 640)
        let size = NSHostingView(rootView: view).fittingSize
        XCTAssertGreaterThan(size.height, 0)
        XCTAssertEqual(size.height, height ?? size.height)
        height = size.height
        // Check placement in the rendered page as well as intrinsic row height.
        // Sample the empty left edge of the tile, outside the icon.
        let bitmap = try XCTUnwrap(NSBitmapImageRep(data: image))
        let top = try XCTUnwrap(
          (320..<500).first { y in
            guard let panel = bitmap.colorAt(x: 40, y: y)?.usingColorSpace(.deviceRGB),
              let tile = bitmap.colorAt(x: 68, y: y)?.usingColorSpace(.deviceRGB)
            else { return false }
            return panel.redComponent - tile.redComponent > 0.02
          })
        XCTAssertEqual(top, tileTop ?? top)
        tileTop = top
        print("\(name) row height \(size.height) pt, tile starts at \(top) px")
      }
    }
  }

  private func capture(_ app: AppState, _ scheme: ColorScheme, _ output: String?, _ state: String) throws -> Data {
    let size = CGSize(width: 1000, height: 680)
    let page = ConversationsPage(
      appState: app, selectedConversation: .constant(nil), liveRecording: self.preview,
      brainDestination: .conversations, onSelectBrainDestination: { _ in }
    )
    .frame(width: size.width, height: size.height)
    .background(Color(nsColor: .windowBackgroundColor))
    .environment(\.colorScheme, scheme)
    .environment(\.displayScale, 2)
    let host = NSHostingView(rootView: page)
    let window = NSWindow(
      contentRect: NSRect(x: -10000, y: -10000, width: size.width, height: size.height),
      styleMask: .borderless, backing: .buffered, defer: false)
    window.isReleasedWhenClosed = false
    window.appearance = NSApp.appearance
    window.contentView = host
    defer { window.close() }
    host.frame = NSRect(origin: .zero, size: size)
    host.layoutSubtreeIfNeeded()
    let bitmap = try XCTUnwrap(
      NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: Int(size.width) * 2, pixelsHigh: Int(size.height) * 2,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
        colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
    bitmap.size = size
    host.cacheDisplay(in: host.bounds, to: bitmap)
    let name = "\(state)-\(scheme == .light ? "light" : "dark").png"
    let data = try XCTUnwrap(bitmap.representation(using: .png, properties: [:]))
    if let output { try data.write(to: URL(fileURLWithPath: output).appendingPathComponent(name)) }
    return data
  }
}
