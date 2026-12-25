import OmiTheme
import SwiftUI

/// Explains the data imported before opening the Google consent flow.
/// Shared by the Calendar sheet in Apps, onboarding and Settings.
struct GoogleCalendarConsentView: View {
  let connect: () -> Void
  let dismiss: () -> Void

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.xl) {
      Text("Let Omi read your calendar?")
        .scaledFont(size: OmiType.heading, weight: .semibold)
        .foregroundStyle(Ink.primary)
      detail(
        "calendar", "Read-only access",
        "Omi can see your calendar list and events. This permission doesn’t let Omi create, edit or delete events.")
      detail(
        "clock", "What Omi imports",
        "Omi reads up to 500 events from the past year and next 30 days, using your primary calendar or your saved selection."
      )
      detail(
        "checklist", "How Omi uses events",
        "Omi saves event details such as attendees, locations and notes as memories and suggests tasks.")
      detail(
        "hand.raised", "You’re in control",
        "Disconnect in Settings → Advanced → Google Calendar. Memories you’ve already imported will stay in Omi.")
      HStack(spacing: OmiSpacing.md) {
        Button("Continue with Google", action: connect)
          .buttonStyle(OmiButtonStyle(.primary))
          .accessibilityIdentifier("google-calendar-connect")
        Button("Not now", action: dismiss)
          .buttonStyle(OmiButtonStyle(.secondary))
      }
    }
    .fixedSize(horizontal: false, vertical: true)
  }

  private func detail(_ icon: String, _ title: String, _ text: String) -> some View {
    HStack(alignment: .top, spacing: OmiSpacing.md) {
      Image(systemName: icon)
        .scaledFont(size: OmiType.subheading)
        .foregroundStyle(Ink.secondary)
        .frame(width: 20)
        .accessibilityHidden(true)
      VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
        Text(title).scaledFont(size: OmiType.body, weight: .semibold).foregroundStyle(Ink.primary)
        Text(text).scaledFont(size: OmiType.body).foregroundStyle(Ink.secondary)
      }
    }
  }
}

struct GoogleCalendarActions: View {
  let status: CalendarConnectionStatus?
  let running: Bool
  let disconnecting: Bool
  let canDisconnect: Bool
  let start: () -> Void
  let dismiss: () -> Void
  let disconnect: () -> Void
  let retry: () -> Void

  var body: some View {
    switch status {
    case .connected:
      Button(action: start) {
        ConnectionModalActionButton(title: running ? "Importing…" : "Sync now", isConnected: true)
      }
      .buttonStyle(.plain)
      .disabled(running || disconnecting)
      GoogleCalendarSelectionEditor()
        .disabled(running || disconnecting)
    case .needsSignIn:
      if !running {
        GoogleCalendarConsentView(connect: start, dismiss: dismiss).disabled(disconnecting)
      }
    case .error(let message):
      Text(message).scaledFont(size: OmiType.body).foregroundStyle(Ink.secondary)
      Button("Try again", action: retry)
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
    case nil:
      ProgressView("Checking Calendar access…")
    }
    if canDisconnect {
      Button("Disconnect…", action: disconnect)
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        .disabled(running || disconnecting)
        .accessibilityIdentifier("calendar-import-disconnect")
    }
  }
}
