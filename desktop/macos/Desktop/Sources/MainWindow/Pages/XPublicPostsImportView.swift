import OmiTheme
import SwiftUI

/// Type an X name, see which account it is, confirm it, and import its public posts.
/// There is no X sign-in: the server reads what anyone can see, so private accounts bring in nothing.
struct XPublicPostsImportView: View {
  let isRunning: Bool
  let onImport: @MainActor (String) -> Void
  let onStopped: @MainActor () -> Void

  @State private var name = ""
  @State private var account: XAccount?
  /// The account whose public posts Omi already imports.
  @State private var savedHandle: String?
  @State private var isBusy = false
  @State private var problem: String?

  private var typedName: String {
    let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
    return trimmed.hasPrefix("@") ? String(trimmed.dropFirst()) : trimmed
  }

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.md) {
      if let savedHandle {
        Text("Omi imports public posts from @\(savedHandle).")
          .scaledFont(size: OmiType.body)
          .foregroundColor(Ink.primary)
        actions(
          primary: isRunning ? "Importing…" : "Sync now", { onImport(savedHandle) },
          secondary: "Stop importing", { Task { await stop() } })
      } else if let account {
        VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
          Text("\(account.name) · @\(account.handle)")
            .scaledFont(size: OmiType.body, weight: .semibold)
            .foregroundColor(Ink.primary)
          Text(account.bio)
            .scaledFont(size: OmiType.caption)
            .foregroundColor(Ink.secondary)
            .lineLimit(2)
        }
        actions(
          primary: isRunning ? "Importing…" : "Import public posts", { onImport(account.handle) },
          secondary: "Not me", { self.account = nil })
      } else {
        TextField("Your X name, like @name", text: $name)
          .textFieldStyle(.plain)
          .scaledFont(size: OmiType.body)
          .foregroundColor(Ink.primary)
          .padding(OmiSpacing.md)
          .background(Ink.rowFill)
          .cornerRadius(OmiChrome.elementRadius)
          .onSubmit { Task { await find() } }
          .accessibilityIdentifier("x-import-name")
        Button(isBusy ? "Finding…" : "Find account") { Task { await find() } }
          .buttonStyle(OmiButtonStyle(.primary, size: .compact))
          .disabled(typedName.isEmpty || isBusy)
      }

      if let problem {
        Text(problem)
          .scaledFont(size: OmiType.caption, weight: .medium)
          .foregroundColor(SettingsInk.notice)
          .fixedSize(horizontal: false, vertical: true)
      }
    }
    // Reads the saved account on open and again when a run ends.
    .task(id: isRunning) {
      guard !isRunning, let status = try? await APIClient.shared.xConnectionStatus() else { return }
      savedHandle = status.connected ? status.handle : nil
    }
  }

  private func actions(
    primary: String, _ onPrimary: @escaping () -> Void,
    secondary: String, _ onSecondary: @escaping () -> Void
  ) -> some View {
    HStack(spacing: OmiSpacing.sm) {
      Button(primary, action: onPrimary).buttonStyle(OmiButtonStyle(.primary, size: .compact))
      Button(secondary, action: onSecondary).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
    }
    .disabled(isRunning || isBusy)
  }

  private func find() async {
    let typed = typedName
    guard !typed.isEmpty, !isBusy else { return }
    isBusy = true
    problem = nil
    defer { isBusy = false }
    do {
      let found = try await APIClient.shared.xAccount(named: typed)
      if found.handle.isEmpty {
        problem = "There is no X account named @\(typed)."
      } else {
        account = found
      }
    } catch {
      problem = "Couldn't look up @\(typed). Check the spelling and try again."
    }
  }

  private func stop() async {
    isBusy = true
    problem = nil
    defer { isBusy = false }
    do {
      try await APIClient.shared.xDisconnect()
      savedHandle = nil
      account = nil
      onStopped()
    } catch {
      problem = "Couldn't stop importing. Check your connection and try again."
    }
  }
}
