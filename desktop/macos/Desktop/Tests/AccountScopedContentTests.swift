import SwiftUI
import XCTest

@testable import Omi_Computer

/// The account changes while the Privacy switches are on screen.
@MainActor
final class AccountScopedContentTests: XCTestCase {
  /// The server as the switches see it, and what each switch shows.
  @MainActor
  private final class Server {
    /// The answer to a read. `nil` fails it.
    var stored: Bool? = true
    var ownerID = "first"
    /// Set to hold the next read until `release()`.
    var holdsNextRead = false
    var held: CheckedContinuation<Void, Never>? { didSet { onUpdate?() } }
    var reads: [String: Int] = [:]
    var finishedLoads = 0 { didSet { onUpdate?() } }
    var shown: [String: AccountSwitchPhase] = [:] { didSet { onUpdate?() } }
    var values: [String: Bool] = [:] { didSet { onUpdate?() } }
    var onUpdate: (() -> Void)?

    func read(_ name: String) async throws -> Bool {
      reads[name, default: 0] += 1
      let answer = stored
      if holdsNextRead {
        holdsNextRead = false
        await withCheckedContinuation { held = $0 }
      }
      guard let answer else { throw URLError(.notConnectedToInternet) }
      return answer
    }

    func release() {
      held?.resume()
      held = nil
    }
  }

  /// Loads and draws like the Store Recordings and Daily Summary rows.
  private struct Row: View {
    let name: String
    let server: Server
    let sync: AccountSwitchSync
    @State private var saved: Bool?
    @State private var isOn = false
    @State private var error: String?

    init(name: String, server: Server, sync: AccountSwitchSync) {
      self.name = name
      self.server = server
      self.sync = sync
    }

    var body: some View {
      let phase = AccountSwitchPhase(confirmed: saved, error: error)
      server.shown[name] = phase
      server.values[name] = isOn
      return AccountSwitch(
        title: name, phase: phase, isSaving: false, isOn: isOn, identifier: name, onTap: { _ in }, retry: {}
      )
      .task {
        defer { server.finishedLoads += 1 }
        do {
          try await sync.load {
            try await server.read(name)
          } apply: {
            saved = $0
            isOn = $0
            error = nil
          }
        } catch {
          guard !Task.isCancelled, saved == nil else { return }
          self.error = "Couldn't load this setting."
        }
      }
    }
  }

  private static let rows = ["Store Recordings", "Daily Summary"]

  private func open(_ server: Server) -> NSWindow {
    let syncs = Self.rows.map { _ in AccountSwitchSync(currentOwnerID: { server.ownerID }) }
    let host = NSHostingView(
      rootView: AccountScopedContent {
        VStack {
          ForEach(Array(Self.rows.enumerated()), id: \.offset) { index, name in
            Row(name: name, server: server, sync: syncs[index])
          }
        }
      })
    host.frame = NSRect(x: 0, y: 0, width: 400, height: 200)
    let window = NSWindow(contentRect: host.frame, styleMask: [.borderless], backing: .buffered, defer: false)
    window.isReleasedWhenClosed = false
    window.contentView = host
    NonintrusiveTestWindow.orderIn(window)
    return window
  }

  private func close(_ window: NSWindow) {
    window.orderOut(nil)
    window.contentView = nil
  }

  private func wait(_ what: String, on server: Server, until condition: @escaping () -> Bool) async {
    guard !condition() else { return }
    let reached = expectation(description: what)
    server.onUpdate = {
      guard condition() else { return }
      server.onUpdate = nil
      reached.fulfill()
    }
    await fulfillment(of: [reached], timeout: 5)
  }

  private func changeAccount(_ server: Server) {
    server.ownerID = "second"
    NotificationCenter.default.post(name: .runtimeOwnerDidChange, object: nil)
  }

  func testEverySwitchIsReadAgainForTheNextAccount() async {
    let server = Server()
    let window = open(server)
    defer { close(window) }
    await wait("first account", on: server) { Self.rows.allSatisfy { server.values[$0] == true } }

    server.stored = false
    changeAccount(server)
    await wait("second account", on: server) {
      Self.rows.allSatisfy { server.shown[$0] == .ready && server.values[$0] == false }
    }
    for name in Self.rows { XCTAssertEqual(server.reads[name], 2, name) }
  }

  func testAFailedReadForTheNextAccountShowsNoValue() async {
    let server = Server()
    let window = open(server)
    defer { close(window) }
    await wait("first account", on: server) { Self.rows.allSatisfy { server.shown[$0] == .ready } }

    server.stored = nil
    changeAccount(server)
    await wait("second account", on: server) { Self.rows.allSatisfy { server.shown[$0] == .loadFailed } }
  }

  func testAnAnswerThatComesAfterTheChangeIsNotShown() async {
    let server = Server()
    server.holdsNextRead = true
    let window = open(server)
    defer { close(window) }
    await wait("a read is held", on: server) { server.held != nil }

    server.stored = nil
    changeAccount(server)
    await wait("second account", on: server) { Self.rows.allSatisfy { server.shown[$0] == .loadFailed } }
    server.release()
    await wait("every read has ended", on: server) { server.finishedLoads == 4 }
    for name in Self.rows { XCTAssertEqual(server.shown[name], .loadFailed, name) }
  }
}
