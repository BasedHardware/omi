import Combine
import OmiTheme
import Sparkle
import SwiftUI
import UniformTypeIdentifiers
import WebKit

extension SettingsContentView {
  var notificationsSection: some View {
    VStack(spacing: OmiSpacing.xl) {
      storefrontFeatureEntry(.proactiveAgent)
      // Notifications
      settingsCard(settingId: "notifications.settings") {
        VStack(alignment: .leading, spacing: OmiSpacing.lg) {
          HStack {
            settingsCardHeader(icon: "bell.badge.fill", title: "Notifications")

            Spacer()

            Toggle("", isOn: $notificationsEnabled)
              .toggleStyle(OmiToggleStyle())
              .labelsHidden()
              .onChange(of: notificationsEnabled) { _, newValue in
                updateNotificationSettings(enabled: newValue)
              }
          }

          Text("Control how often you receive notifications")
            .scaledFont(size: OmiType.body)
            .foregroundColor(Ink.secondary)

          if notificationsEnabled {
            GlassSeparator()

            notificationFrequencySlider(settingId: "notifications.frequency")

            GlassSeparator()

            // Sits with the frequency slider because it answers the same question — how
            // often may Omi interrupt — but for a bounded window rather than forever. The
            // floating bar's "Hide for 2 hours" is deliberately not this: that hides the
            // bar and still lets notifications through.
            settingRow(
              title: "Silence Notifications",
              subtitle: notificationSnoozeSubtitle,
              settingId: "notifications.snooze"
            ) {
              Menu {
                // Knowingly duplicated from `NotificationService.snoozeDurations`, and not
                // guarded by a test: `testOfferedDurationsAreSaneAndAscending` checks that
                // constant alone, so these three can drift from it silently. Change both
                // places together.
                //
                // A ForEach over the constant was tried and reverted after the release-mode
                // whole-module compile hit its 60 min job cap. The revert then ran 56m55s
                // with a compile-identical tree, against 51m on the head before it — so the
                // ForEach was not the cause; that lane is simply running at ~95% of its cap
                // and drifting up. Restoring it is safe on the merits and still a bad bet
                // until the lane has margin.
                Button("For 1 hour") { applyNotificationSnooze(60 * 60) }
                Button("For 4 hours") { applyNotificationSnooze(4 * 60 * 60) }
                Button("For 8 hours") { applyNotificationSnooze(8 * 60 * 60) }
                Button("Until tomorrow") {
                  NotificationService.snoozeNotificationsUntilTomorrow()
                  notificationsSnoozedUntil = NotificationService.currentSnoozeExpiry()
                }
                if notificationsSnoozedUntil != nil {
                  Divider()
                  Button("Resume now") {
                    NotificationService.endNotificationSnooze()
                    notificationsSnoozedUntil = nil
                  }
                }
              } label: {
                Text(notificationsSnoozedUntil == nil ? "Off" : "Silenced")
              }
              .frame(width: 110)
            }

            GlassSeparator()

            // Sits under the master toggle and the frequency slider because both gate it:
            // frequency caps how often any proactive card is delivered, and this decides
            // whether focus nudges are generated at all.
            settingRow(
              title: "Focus Notifications",
              subtitle: "Short suggestions in the notch based on what you're working on",
              settingId: "notifications.livesuggestions"
            ) {
              Toggle("", isOn: $liveSuggestionsEnabled)
                .toggleStyle(OmiToggleStyle())
                .labelsHidden()
                .onChange(of: liveSuggestionsEnabled) { _, newValue in
                  SuggestionAssistantSettings.shared.applyUserEnabledChange(newValue)
                }
            }

            GlassSeparator()

            settingRow(
              title: "Task Notifications",
              subtitle: "Allow interruptions when a task needs attention",
              settingId: "notifications.task"
            ) {
              Toggle("", isOn: $taskNotificationsEnabled)
                .toggleStyle(OmiToggleStyle())
                .labelsHidden()
                .onChange(of: taskNotificationsEnabled) { _, newValue in
                  TaskAssistantSettings.shared.notificationsEnabled = newValue
                  SettingsSyncManager.shared.pushPartialUpdate(
                    AssistantSettingsResponse(
                      task: TaskSettingsResponse(notificationsEnabled: newValue)))
                }
            }

            GlassSeparator()

            settingRow(
              title: "Goal and Reminder Notifications",
              subtitle: "Allow goals and resurfaced items to notify you",
              settingId: "notifications.goalReminder"
            ) {
              Toggle("", isOn: $goalReminderNotificationsEnabled)
                .toggleStyle(OmiToggleStyle())
                .labelsHidden()
                .onChange(of: goalReminderNotificationsEnabled) { _, newValue in
                  NotificationService.goalReminderNotificationsEnabled = newValue

                }
            }

            GlassSeparator()

            settingRow(
              title: "Meeting Summary Notifications",
              subtitle: "After a call, offer to copy the share link or email the summary to participants",
              settingId: "notifications.meetingsummary"
            ) {
              Toggle("", isOn: $meetingSummaryNotificationsEnabled)
                .toggleStyle(OmiToggleStyle())
                .labelsHidden()
                .onChange(of: meetingSummaryNotificationsEnabled) { _, newValue in
                  MeetingSummaryNotificationSettings.isEnabled = newValue
                }
            }

            GlassSeparator()

            settingRow(
              title: "Memory Notifications",
              subtitle: "Show notification when a memory is extracted",
              settingId: "notifications.memory"
            ) {
              Toggle("", isOn: $memoryNotificationsEnabled)
                .toggleStyle(OmiToggleStyle())
                .labelsHidden()
                .onChange(of: memoryNotificationsEnabled) { _, newValue in
                  MemoryAssistantSettings.shared.applyUserSettingChange(.notificationsEnabled, value: newValue)
                  SettingsSyncManager.shared.pushPartialUpdate(
                    AssistantSettingsResponse(
                      memory: MemorySettingsResponse(notificationsEnabled: newValue)))
                }
            }

            GlassSeparator()

            // The fifth notification type. It lives inside the master gate for the
            // same reason as the other four: `IntegrationNudgeCoordinator.isEnabledNow`
            // requires notifications to be on, so showing this switched ON beside a
            // disabled master toggle would promise a feature that cannot run.
            // `@AppStorage` already persists to the key the coordinator reads;
            // a second writer on one key only invites drift.
            settingRow(
              title: "Integration Notifications",
              subtitle: "Occasionally offer to connect an app Omi can use — Gmail, Notion, ChatGPT",
              settingId: "notifications.integrationsuggestions"
            ) {
              Toggle("", isOn: $integrationNudgesEnabled)
                .toggleStyle(OmiToggleStyle())
                .labelsHidden()
            }
          }
        }
      }

      // Daily Summary
      settingsCard(settingId: "notifications.dailysummary") {
        VStack(alignment: .leading, spacing: OmiSpacing.lg) {
          HStack {
            settingsCardHeader(icon: "text.badge.checkmark", title: "Daily Summary")

            Spacer()

            let phase = AccountSwitchPhase(confirmed: savedDailySummaryEnabled, error: dailySummaryEnabledError)
            if phase == .ready {
              Toggle("", isOn: $dailySummaryEnabled)
                .toggleStyle(OmiToggleStyle())
                .labelsHidden()
                .onChange(of: dailySummaryEnabled) { _, newValue in
                  updateDailySummarySettings(enabled: newValue)
                }
            } else {
              UnconfirmedAccountSwitch(
                title: "Daily Summary", phase: phase, identifier: "notifications.dailysummary"
              ) {
                Task { await loadDailySummaryEnabled() }
              }
            }
          }

          Text("Receive a daily summary of your conversations and activities")
            .scaledFont(size: OmiType.body)
            .foregroundColor(Ink.secondary)

          if let dailySummaryEnabledError {
            Text(dailySummaryEnabledError)
              .scaledFont(size: OmiType.caption)
              .foregroundColor(Ink.errorRed)
              .accessibilityIdentifier("notifications-dailysummary-save-error")
          }

          if savedDailySummaryEnabled != nil && dailySummaryEnabled {
            GlassSeparator()

            settingRow(
              title: "Summary Time", subtitle: "When to send your daily summary (hour only)",
              settingId: "notifications.summarytime"
            ) {
              DatePicker(
                "",
                selection: $dailySummaryTime,
                displayedComponents: .hourAndMinute
              )
              .datePickerStyle(.stepperField)
              .labelsHidden()
              .fixedSize()
              .onChange(of: dailySummaryTime) { _, selectedTime in
                // Storage is hour-only; snap minutes to :00 in the control so 20:45 never
                // appears as a saved value that reopens as 20:00.
                let canonical = SettingsControlMetrics.canonicalizeDailySummaryTime(selectedTime)
                if canonical != selectedTime {
                  dailySummaryTime = canonical
                }
                let hour = SettingsControlMetrics.dailySummaryHour(from: canonical)
                guard hour != dailySummaryHour else { return }
                dailySummaryHour = hour
                updateDailySummarySettings(hour: hour)
              }
            }

            GlassSeparator()

            settingRow(
              title: "Recap Depth",
              subtitle: "Choose how much detail future daily summaries include",
              settingId: "notifications.recapdepth"
            ) {
              HStack(spacing: OmiSpacing.sm) {
                if dailySummaryDepthSaving {
                  ProgressView()
                    .controlSize(.small)
                    .accessibilityLabel("Saving recap depth")
                }
                SettingsMenuPicker(selection: $dailySummaryDepth) {
                  Text("Brief").tag(DailySummaryDepth.brief)
                  Text("Normal").tag(DailySummaryDepth.normal)
                  Text("Deep Reflection").tag(DailySummaryDepth.deep)
                }
                .frame(minWidth: 155)
                .disabled(dailySummaryDepthSaving)
                .onChange(of: dailySummaryDepth) { _, depth in
                  updateDailySummaryDepth(depth)
                }
              }
            }

            if let dailySummaryDepthError {
              Text(dailySummaryDepthError)
                .scaledFont(size: OmiType.caption)
                .foregroundColor(Ink.errorRed)
                .accessibilityIdentifier("recap-depth-save-error")
            }
          }
        }
      }

    }
    // These three toggles are seeded from their local singletons when the pane is constructed,
    // but `loadBackendSettings()` then runs `SettingsSyncManager.syncFromServer()`, which is
    // server-authoritative and rewrites those same singletons underneath us. Without this the
    // switches kept painting the pre-sync values — a per-device answer to a per-account
    // question — until the next relaunch. The sync manager already announces itself; this is
    // the pane agreeing to listen.
    .onReceive(NotificationCenter.default.publisher(for: .assistantSettingsDidSyncFromServer)) { _ in
      syncNotificationTogglesFromAssistantSettings()
    }
    .onReceive(NotificationCenter.default.publisher(for: .proactiveNotificationSnoozeDidChange)) { _ in
      refreshNotificationSnoozeState()
    }
    .onReceive(Timer.publish(every: 30, on: .main, in: .common).autoconnect()) { _ in
      refreshNotificationSnoozeState()
    }
  }

  /// Re-reads the assistant notification toggles from their stores. A sync that agrees with the
  /// pane assigns nothing, so the common case does not re-enter the `onChange` handlers above; a
  /// sync that corrects the pane does, and the resulting partial update restates the value the
  /// server just supplied, which is idempotent.
  func syncNotificationTogglesFromAssistantSettings() {
    taskNotificationsEnabled = TaskAssistantSettings.shared.notificationsEnabled
    goalReminderNotificationsEnabled = NotificationService.goalReminderNotificationsEnabled
    memoryNotificationsEnabled = MemoryAssistantSettings.shared.notificationsEnabled
  }

  // MARK: - Privacy Section

  var privacySection: some View {
    VStack(spacing: OmiSpacing.xl) {
      settingsCard(settingId: "privacy.siri") {
        HStack(spacing: OmiSpacing.lg) {
          SettingsIconTile(symbol: "sparkles")
          VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
            Text("Use Omi with Siri & Apple Intelligence")
              .scaledFont(size: OmiType.subheading, weight: .semibold)
              .foregroundColor(Ink.primary)
            Text("Make conversation summaries, memories and tasks available to Siri on this Mac")
              .scaledFont(size: OmiType.body)
              .foregroundColor(Ink.secondary)
          }
          Spacer()
          Toggle(
            "",
            isOn: Binding(
              get: { SiriIntegrationSettings.isEnabled },
              set: { enabled in
                SiriIntegrationSettings.isEnabled = enabled
                if #available(macOS 15.4, *) {
                  SiriIndexHooks.ownerChanged()
                }
              }
            )
          )
          .toggleStyle(OmiToggleStyle())
          .labelsHidden()
        }
      }

      // Data Controls
      settingsCard(settingId: "privacy.storerecordings") {
        VStack(alignment: .leading, spacing: OmiSpacing.lg) {
          settingsCardHeader(icon: "shield", title: "Data Controls")

          let phase = AccountSwitchPhase(
            confirmed: savedRecordingPermissionEnabled, error: recordingPermissionError)
          if phase == .ready {
            privacyToggleRow(
              icon: "mic.fill",
              title: "Store Recordings",
              subtitle: "Allow Omi to store audio recordings of your conversations",
              isOn: $recordingPermissionEnabled,
              errorText: recordingPermissionError
            ) { newValue in
              updateRecordingPermission(newValue)
            }
          } else {
            privacySettingRow(
              icon: "mic.fill",
              title: "Store Recordings",
              subtitle: "Allow Omi to store audio recordings of your conversations",
              errorText: recordingPermissionError
            ) {
              UnconfirmedAccountSwitch(
                title: "Store Recordings", phase: phase, identifier: "privacy.storerecordings"
              ) {
                Task { await loadRecordingPermission() }
              }
            }
          }

          GlassSeparator()

          privateCloudSyncRow

          GlassSeparator()

          settingRow(
            title: "Export All Data",
            subtitle: "Download a JSON copy of your account data",
            settingId: "privacy.exportdata"
          ) {
            Button("Export All Data…") {
              dataExportModel.startExport()
            }
            .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
            .disabled(dataExportModel.isExporting)
            .accessibilityIdentifier("privacy.exportdata")
          }

          AccountDataExportView(model: dataExportModel)
        }
      }

      // Encryption
      settingsCard(settingId: "privacy.encryption") {
        VStack(alignment: .leading, spacing: OmiSpacing.md) {
          settingsCardHeader(icon: "shield.lefthalf.filled", title: "Encryption")

          HStack(spacing: OmiSpacing.sm) {
            Image(systemName: "checkmark.circle.fill")
              .scaledFont(size: OmiType.caption)
              .foregroundColor(Ink.listeningGreen)
              .frame(width: 20, alignment: .leading)

            Text("Server-side encryption")
              .scaledFont(size: OmiType.body)
              .foregroundColor(Ink.secondary)

            Text("Active")
              .scaledFont(size: OmiType.micro, weight: .semibold)
              .foregroundColor(Ink.listeningGreen)
              .padding(.horizontal, OmiSpacing.xxs)
              .padding(.vertical, OmiSpacing.hairline)
              .background(Ink.listeningGreen.opacity(0.15))
              .cornerRadius(OmiChrome.stripRadius)
          }

          Text("Your data is encrypted and stored securely with Google Cloud infrastructure.")
            .scaledFont(size: OmiType.caption)
            .foregroundColor(Ink.secondary)
        }
      }

      // What We Track
      settingsCard(settingId: "privacy.tracking") {
        VStack(alignment: .leading, spacing: OmiSpacing.md) {
          Button(action: {
            OmiMotion.withGated(.easeInOut(duration: 0.2)) {
              isTrackingExpanded.toggle()
            }
          }) {
            HStack(spacing: OmiSpacing.sm) {
              Image(systemName: "list.bullet")
                .scaledFont(size: OmiType.body)
                .foregroundColor(Ink.secondary)
                .frame(width: 20)

              Text("What We Track")
                .scaledFont(size: OmiType.body, weight: .medium)
                .foregroundColor(Ink.primary)

              Spacer()

              Image(systemName: "chevron.right")
                .scaledFont(size: OmiType.caption, weight: .semibold)
                .foregroundColor(Ink.secondary)
                .rotationEffect(.degrees(isTrackingExpanded ? 90 : 0))
            }
          }
          .buttonStyle(.plain)

          if isTrackingExpanded {
            VStack(alignment: .leading, spacing: OmiSpacing.xs) {
              trackingItem("Onboarding steps completed")
              trackingItem("Settings changes")
              trackingItem("App installations and usage")
              trackingItem("Transcript processing events")
              trackingItem("Conversation creation and updates")
              trackingItem("Memory extraction events")
              trackingItem("Chat interactions")
              trackingItem("Speech profile creation")
              trackingItem("Focus session events")
              trackingItem("App open/close events")
            }
            .transition(.opacity)
          }
        }
      }

      // Privacy Guarantees
      settingsCard(settingId: "privacy.privacy") {
        VStack(alignment: .leading, spacing: OmiSpacing.sm) {
          HStack(spacing: OmiSpacing.sm) {
            Image(systemName: "hand.raised.fill")
              .scaledFont(size: OmiType.body)
              .foregroundColor(Ink.secondary)
              .frame(width: 20)

            Text("Privacy Guarantees")
              .scaledFont(size: OmiType.body, weight: .medium)
              .foregroundColor(Ink.primary)
          }

          VStack(alignment: .leading, spacing: OmiSpacing.xs) {
            privacyBullet("Anonymous tracking with randomly generated IDs")
            privacyBullet("No personal info stored in analytics")
            privacyBullet("Data is never sold or shared with third parties")
            privacyBullet("Opt out of tracking at any time")
          }
        }
      }
    }
  }

  private var privateCloudSyncRow: some View {
    privacySettingRow(
      icon: "cloud.fill",
      title: "Private Cloud Sync",
      subtitle: "Upload your recordings to your own cloud storage",
      errorText: privateCloudSyncError
    ) {
      switch privateCloudSyncPhase {
      case .idle, .loading:
        ProgressView()
          .controlSize(.small)
          .accessibilityLabel("Loading Private Cloud Sync")
      case .loadFailed:
        Button("Try Again", action: loadPrivateCloudSync)
          .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
          .accessibilityIdentifier("privacy.privatecloudsync.retry")
      case .ready(let value), .saveFailed(let value):
        privateCloudSyncToggle(value: value)
      case .saving(let value):
        HStack(spacing: OmiSpacing.sm) {
          ProgressView()
            .controlSize(.small)
            .accessibilityLabel("Saving Private Cloud Sync")
          privateCloudSyncToggle(value: value)
            .disabled(true)
        }
      }
    }
    .onAppear(perform: loadPrivateCloudSync)
    .onReceive(NotificationCenter.default.publisher(for: .runtimeOwnerDidChange)) { _ in
      resetPrivateCloudSync()
      loadPrivateCloudSync()
    }
  }

  private var privateCloudSyncPhase: PrivateCloudSyncSetting.Phase {
    if let authorization = privateCloudSyncAuthorization,
      !RuntimeOwnerIdentity.isAuthorizationCurrent(authorization)
    {
      return .idle
    }
    return privateCloudSyncSetting.phase
  }

  private var privateCloudSyncError: String? {
    switch privateCloudSyncPhase {
    case .loadFailed: return "Couldn't load this setting."
    case .saveFailed: return "Couldn't confirm the change. Try again."
    default: return nil
    }
  }

  private func privateCloudSyncToggle(value: Bool) -> some View {
    Toggle(
      "",
      isOn: Binding(
        get: { value },
        set: { enabled in
          guard let authorization = privateCloudSyncAuthorization else { return }
          let setting = privateCloudSyncSetting
          Task {
            await setting.save(enabled) {
              try await APIClient.shared.setPrivateCloudSync(enabled: $0, authorizationSnapshot: authorization)
            }
          }
        }
      )
    )
    .toggleStyle(OmiToggleStyle())
    .labelsHidden()
    .controlSize(.small)
    .accessibilityLabel("Private Cloud Sync")
    .accessibilityIdentifier("privacy.privatecloudsync.toggle")
  }

  private func loadPrivateCloudSync() {
    if let authorization = privateCloudSyncAuthorization,
      !RuntimeOwnerIdentity.isAuthorizationCurrent(authorization)
    {
      resetPrivateCloudSync()
    }
    let setting = privateCloudSyncSetting
    Task {
      await setting.loadAfterOwnerTransition(capture: {
        guard let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot() else {
          throw AuthError.userChangedDuringRequest
        }
        return authorization
      }) { authorization in
        guard setting === privateCloudSyncSetting else { throw AuthError.userChangedDuringRequest }
        let response = try await APIClient.shared.getPrivateCloudSync(authorizationSnapshot: authorization)
        guard RuntimeOwnerIdentity.isAuthorizationCurrent(authorization), setting === privateCloudSyncSetting else {
          throw AuthError.userChangedDuringRequest
        }
        privateCloudSyncAuthorization = authorization
        return response.enabled
      }
    }
  }

  private func resetPrivateCloudSync() {
    privateCloudSyncAuthorization = nil
    privateCloudSyncSetting = PrivateCloudSyncSetting()
  }

  // MARK: - Account Section

}

extension SettingsContentView {
  /// Reads the live expiry rather than the cached state so a snooze that lapsed while
  /// Settings sat open is reported as off.
  var notificationSnoozeSubtitle: String {
    guard let until = NotificationService.currentSnoozeExpiry(), until > Date() else {
      return "Pause suggestions and nudges for a while"
    }
    let formatter = DateFormatter()
    formatter.timeStyle = .short
    formatter.dateStyle = .none
    let time = formatter.string(from: until)
    // "Until tomorrow" lands on another calendar day, where a bare time is ambiguous —
    // 9:00 AM tomorrow and 9:00 AM today read identically.
    guard Calendar.current.isDateInToday(until) else {
      return "Silenced until \(time) tomorrow"
    }
    return "Silenced until \(time)"
  }

  func applyNotificationSnooze(_ duration: TimeInterval) {
    NotificationService.snoozeNotifications(for: duration)
    refreshNotificationSnoozeState()
  }

  func refreshNotificationSnoozeState(now: Date = Date()) {
    guard let expiry = NotificationService.currentSnoozeExpiry(), expiry > now else {
      notificationsSnoozedUntil = nil
      return
    }
    notificationsSnoozedUntil = expiry
  }
}
