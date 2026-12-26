import OmiTheme
import Sparkle
import SwiftUI
import UniformTypeIdentifiers
import WebKit

extension SettingsContentView {
  var gmailReaderSubsection: some View {
    VStack(spacing: OmiSpacing.xl) {
      // Email account selection
      settingsCard(settingId: "advanced.gmail.account") {
        HStack(spacing: OmiSpacing.lg) {
          Image(systemName: "person.crop.circle.badge.checkmark")
            .scaledFont(size: OmiType.subheading)
            .foregroundColor(Ink.secondary)
            .frame(width: 24, height: 24)

          VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
            Text("Email account")
              .scaledFont(size: OmiType.subheading, weight: .semibold)
              .foregroundColor(Ink.primary)

            Text(gmailAccountSummary)
              .scaledFont(size: OmiType.body)
              .foregroundColor(Ink.secondary)
          }

          Spacer()

          Button(action: {
            Task { await probeGmailAccounts() }
          }) {
            if isProbingGmailAccounts {
              ProgressView()
                .scaleEffect(0.7)
                .frame(width: 70, height: 22)
            } else {
              Text("Choose…")
                .scaledFont(size: OmiType.body, weight: .medium)
            }
          }
          .buttonStyle(OmiButtonStyle(.primary, size: .compact))
          .disabled(isProbingGmailAccounts)
        }
      }

      // Read Gmail button
      settingsCard(settingId: "advanced.gmail.read") {
        HStack(spacing: OmiSpacing.lg) {
          Image(systemName: "envelope.badge")
            .scaledFont(size: OmiType.subheading)
            .foregroundColor(Ink.secondary)
            .frame(width: 24, height: 24)

          VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
            Text("Read Gmail")
              .scaledFont(size: OmiType.subheading, weight: .semibold)
              .foregroundColor(Ink.primary)

            if let lastFetched = gmailLastFetched {
              Text("Last read \(lastFetched, formatter: relativeDateFormatter)")
                .scaledFont(size: OmiType.body)
                .foregroundColor(Ink.secondary)
            } else {
              Text("Reads your recent email through your signed-in browser. No separate Google sign-in needed.")
                .scaledFont(size: OmiType.body)
                .foregroundColor(Ink.secondary)
            }
          }

          Spacer()

          Button(action: {
            Task { await readGmail() }
          }) {
            if isReadingGmail {
              ProgressView()
                .scaleEffect(0.7)
                .frame(width: 60, height: 22)
            } else {
              Text("Read Gmail")
                .scaledFont(size: OmiType.body, weight: .medium)
            }
          }
          .buttonStyle(OmiButtonStyle(.primary, size: .compact))
          .disabled(isReadingGmail)
        }
      }

      // Error card
      if let error = gmailReadError {
        settingsCard(settingId: "advanced.gmail.error") {
          HStack(spacing: OmiSpacing.md) {
            Image(systemName: "exclamationmark.triangle.fill")
              .foregroundColor(SettingsInk.notice)
            Text(error)
              .scaledFont(size: OmiType.body)
              .foregroundColor(Ink.secondary)
              .lineLimit(3)
            Spacer()
          }
        }
      }

      // Memory save status
      if gmailMemoriesSaved > 0 {
        settingsCard(settingId: "advanced.gmail.saved") {
          HStack(spacing: OmiSpacing.md) {
            Image(systemName: "checkmark.circle.fill")
              .foregroundColor(Ink.listeningGreen)
            Text("\(gmailMemoriesSaved) emails saved as memories")
              .scaledFont(size: OmiType.body)
              .foregroundColor(Ink.secondary)
            Spacer()
          }
        }
      }

      // Email list
      if !gmailEmails.isEmpty {
        VStack(spacing: OmiSpacing.sm) {
          ForEach(gmailEmails.prefix(20)) { email in
            settingsCard(settingId: "advanced.gmail.email.\(email.id)") {
              VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
                Text(email.subject)
                  .scaledFont(size: OmiType.body, weight: .medium)
                  .foregroundColor(Ink.primary)
                  .lineLimit(1)
                  .help(email.subject)

                Text(email.from)
                  .scaledFont(size: OmiType.caption)
                  .foregroundColor(Ink.secondary)
                  .lineLimit(1)
                  .help(email.from)

                if !email.snippet.isEmpty {
                  Text(email.snippet)
                    .scaledFont(size: OmiType.caption)
                    .foregroundColor(Ink.secondary)
                    .lineLimit(2)
                    .help(email.snippet)
                }
              }
            }
          }
        }
      }
    }
    .sheet(isPresented: $showingGmailAccountPicker) {
      GmailAccountPickerView(
        accounts: gmailAccounts,
        selectedCookiePath: GmailSelectionStore.selectedCookiePath,
        hasMadeChoice: GmailSelectionStore.hasMadeChoice,
        onSelect: { cookiePath, label in
          selectGmailAccount(cookiePath, label: label)
        },
        onCancel: { showingGmailAccountPicker = false }
      )
    }
  }

  var gmailAccountSummary: String {
    let label = GmailSelectionStore.selectedAccountLabel
    return label.isEmpty ? "Automatic — first readable browser account" : label
  }

  func probeGmailAccounts() async {
    guard !isProbingGmailAccounts else { return }
    isProbingGmailAccounts = true
    defer { isProbingGmailAccounts = false }
    do {
      let accounts = try await GmailAccountProbe.availableAccounts()
      guard !accounts.isEmpty else {
        gmailReadError = "No readable Gmail accounts found."
        return
      }
      gmailAccounts = accounts
      showingGmailAccountPicker = true
    } catch {
      // Surface the failure instead of silently treating every probe error as
      // an empty success: this is the sole Settings entry point for changing
      // the account.
      gmailReadError = UserFacingErrorPresentation.message(
        for: error, while: .integration("Gmail"))
    }
  }

  func selectGmailAccount(_ cookiePath: String?, label: String) {
    GmailSelectionStore.persist(cookiePath: cookiePath, label: label)
    showingGmailAccountPicker = false
    gmailReadGeneration += 1
    // The previous account's read results no longer describe the newly
    // selected profile; reset them so the page cannot label one account while
    // showing another's emails.
    gmailEmails = []
    gmailLastFetched = nil
    gmailMemoriesSaved = 0
  }

  func readGmail() async { await RecordingOwnerScope.forCurrentSession { await importGmail() } }

  private func importGmail() async {
    let readGeneration = gmailReadGeneration
    isReadingGmail = true
    gmailReadError = nil
    gmailMemoriesSaved = 0

    do {
      let emails = try await GmailReaderService.shared.readRecentEmails(
        maxResults: 50,
        userInitiated: true
      )
      guard readGeneration == gmailReadGeneration else {
        isReadingGmail = false
        return
      }
      gmailEmails = emails
      gmailLastFetched = Date()
      viewModel.markIntegrationSynced()

      if !emails.isEmpty {
        isSavingGmailMemories = true
        let result = await GmailReaderService.shared.saveAsMemories(emails: emails)
        guard readGeneration == gmailReadGeneration else {
          isSavingGmailMemories = false
          isReadingGmail = false
          return
        }
        gmailMemoriesSaved = result.saved
        isSavingGmailMemories = false
      }
    } catch {
      gmailReadError = UserFacingErrorPresentation.message(for: error, while: .integration("Gmail"))
    }

    isReadingGmail = false
  }

  // MARK: - Calendar Sync Subsection

  var calendarSyncSubsection: some View {
    VStack(spacing: OmiSpacing.xl) {
      settingsCard(settingId: "advanced.calendar.sync") {
        HStack(spacing: OmiSpacing.lg) {
          Image(systemName: "calendar.badge.clock")
            .scaledFont(size: OmiType.subheading)
            .foregroundColor(Ink.secondary)
            .frame(width: 24, height: 24)
          VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
            Text("Sync Calendar")
              .scaledFont(size: OmiType.subheading, weight: .semibold)
              .foregroundColor(Ink.primary)
            if let lastSynced = calendarLastSynced {
              Text("Last synced \(lastSynced, formatter: relativeDateFormatter)")
                .scaledFont(size: OmiType.body)
                .foregroundColor(Ink.secondary)
            } else {
              Text("Reads your Google Calendar through your signed-in browser. No separate Google sign-in needed.")
                .scaledFont(size: OmiType.body)
                .foregroundColor(Ink.secondary)
            }
          }
          Spacer()
          Button(action: { Task { await syncCalendar() } }) {
            if isReadingCalendar {
              ProgressView().scaleEffect(0.7).frame(width: 80, height: 22)
            } else {
              Text("Sync Calendar")
                .scaledFont(size: OmiType.body, weight: .medium)
            }
          }
          .buttonStyle(OmiButtonStyle(.primary, size: .compact))
          .disabled(isReadingCalendar)
          .accessibilityIdentifier("syncCalendarButton")
        }
      }
      if let error = calendarSyncError {
        settingsCard(settingId: "advanced.calendar.error") {
          HStack(spacing: OmiSpacing.md) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundColor(SettingsInk.notice)
            Text(error).scaledFont(size: OmiType.body).foregroundColor(Ink.secondary).lineLimit(3)
            Spacer()
          }
        }
      }
      if calendarMemoriesCreated > 0 || calendarTasksCreated > 0 {
        settingsCard(settingId: "advanced.calendar.saved") {
          HStack(spacing: OmiSpacing.md) {
            Image(systemName: "checkmark.circle.fill").foregroundColor(Ink.listeningGreen)
            Text(
              "\(calendarMemoriesCreated) memories and \(calendarTasksCreated) tasks created from \(calendarEvents.count) events"
            )
            .scaledFont(size: OmiType.body).foregroundColor(Ink.secondary)
            Spacer()
          }
        }
      }
      if !calendarEvents.isEmpty {
        VStack(spacing: OmiSpacing.sm) {
          ForEach(calendarEvents.prefix(15)) { event in
            settingsCard(settingId: "advanced.calendar.event.\(event.id)") {
              VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
                Text(event.summary).scaledFont(size: OmiType.body, weight: .medium).foregroundColor(
                  Ink.primary
                ).lineLimit(1).help(event.summary)
                Text(event.startLabel()).scaledFont(size: OmiType.caption).foregroundColor(Ink.secondary)
                  .lineLimit(1)
                  .help(event.startLabel())
                if !event.attendees.isEmpty {
                  Text("With: \(event.attendees.prefix(3).joined(separator: ", "))").scaledFont(
                    size: 12
                  ).foregroundColor(Ink.secondary).lineLimit(1).help(
                    "With: \(event.attendees.joined(separator: ", "))"
                  )
                }
              }
            }
          }
        }
      }
    }
  }

  func syncCalendar() async { await RecordingOwnerScope.forCurrentSession { await importCalendar() } }

  private func importCalendar() async {
    isReadingCalendar = true
    calendarSyncError = nil
    calendarMemoriesCreated = 0
    calendarTasksCreated = 0
    do {
      let events = try await CalendarReaderService.shared.readEvents(
        daysBack: 30,
        daysForward: 14,
        userInitiated: true
      )
      calendarEvents = events
      calendarLastSynced = Date()
      viewModel.markIntegrationSynced()
      if !events.isEmpty {
        let result = await CalendarReaderService.shared.synthesizeFromEvents(events: events)
        calendarMemoriesCreated = result.memories
        calendarTasksCreated = result.tasks
      }
    } catch {
      calendarSyncError = UserFacingErrorPresentation.message(for: error, while: .integration("Google Calendar"))
    }
    isReadingCalendar = false
  }

  var relativeDateFormatter: DateFormatter {
    let formatter = DateFormatter()
    formatter.doesRelativeDateFormatting = true
    formatter.dateStyle = .short
    formatter.timeStyle = .short
    return formatter
  }

  // MARK: - Connect an Agent

  /// The desktop door to the web developer home. Model-provider keys (BYOK) live under Advanced;
  /// Omi's own MCP and Developer API keys, and the prompts that hand them to an agent, live on the web.
  var connectAgentSubsection: some View {
    settingsCard(settingId: "advanced.connectagent") {
      VStack(alignment: .leading, spacing: OmiSpacing.md) {
        HStack(spacing: OmiSpacing.md) {
          Image(systemName: "point.3.connected.trianglepath.dotted")
            .scaledFont(size: OmiType.heading)
            .foregroundColor(Ink.secondary)
          VStack(alignment: .leading, spacing: OmiSpacing.hairline) {
            Text("Connect Claude, ChatGPT, Codex, Cursor, or any agent")
              .scaledFont(size: OmiType.subheading, weight: .semibold)
              .foregroundColor(Ink.primary)
            Text(
              "Copy a setup prompt your agent follows on its own, or create MCP and Developer API keys. Opens Omi on the web."
            )
            .scaledFont(size: OmiType.caption)
            .foregroundColor(Ink.secondary)
          }
          Spacer()
        }

        storefrontFeatureEntry(.mcpDailyCap)
        Button(action: { NSWorkspace.shared.open(DeveloperHomeLink.url) }) {
          Text("Open Developer Home")
            .scaledFont(size: OmiType.body, weight: .semibold)
        }
        .buttonStyle(OmiButtonStyle(.primary, size: .compact))
      }
    }
  }
}
