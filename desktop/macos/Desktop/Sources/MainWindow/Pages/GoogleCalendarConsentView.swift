import OmiTheme
import SwiftUI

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
