import AppKit
import OmiTheme
import SwiftUI

/// The `com.omi.omi-coach` application. It owns no Omi account: no auth restore, no
/// backend, no updater, no automation bridge, no Rewind. Capture is off at launch.
struct PrivateCoachApp: App {
  @NSApplicationDelegateAdaptor(PrivateCoachAppDelegate.self) private var delegate
  @StateObject private var launch = PrivateCoachLaunch()

  init() {
    // Owner-only files for everything this process creates, database journals included.
    umask(0o077)
  }

  var body: some Scene {
    Window("Omi Coach", id: "coach") {
      Group {
        switch launch.result {
        case .success(let workspace):
          CoachRootView(workspace: workspace)
            .onAppear { delegate.workspace = workspace }
        case .failure:
          Text("The private workspace could not be opened.")
            .padding(OmiSpacing.page)
        }
      }
      .frame(minWidth: 760, minHeight: 540)
    }
  }
}

@MainActor
final class PrivateCoachLaunch: ObservableObject {
  let result: Result<CoachWorkspace, Error>

  init() {
    result = Result { CoachWorkspace(store: try CoachStore(directory: CoachStore.defaultDirectory())) }
  }
}

@MainActor
final class PrivateCoachAppDelegate: NSObject, NSApplicationDelegate {
  weak var workspace: CoachWorkspace?

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

  /// Quitting mid-session closes input and saves the tail before the process exits.
  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    guard let workspace, workspace.session != .idle else { return .terminateNow }
    workspace.stopSession()
    Task { @MainActor in
      while workspace.session != .idle { await Task.yield() }
      sender.reply(toApplicationShouldTerminate: true)
    }
    return .terminateLater
  }
}
