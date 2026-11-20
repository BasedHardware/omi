import AppKit
import OmiTheme
import SwiftUI

// Owns the private coach window: session, review, tasks, chat, share and settings tabs.
// Views only call CoachWorkspace; none reads the store or talks to a model directly.

struct CoachRootView: View {
  @ObservedObject var workspace: CoachWorkspace

  var body: some View {
    VStack(spacing: 0) {
      if let notice = workspace.notice {
        CoachBanner(text: notice, action: ("OK", { workspace.notice = nil }))
      }
      if workspace.undoTask != nil {
        CoachBanner(text: "Task deleted.", action: ("Undo", workspace.undoDelete))
      }
      TabView {
        CoachSessionTab(workspace: workspace).tabItem { Text("Session") }
        CoachReviewTab(workspace: workspace, observer: workspace.chatObserver).tabItem {
          Text(workspace.pending.isEmpty ? "Review" : "Review (\(workspace.pending.count))")
        }
        CoachTasksTab(workspace: workspace).tabItem { Text("Tasks") }
        CoachChatTab(workspace: workspace).tabItem { Text("Chat") }
        CoachShareTab(workspace: workspace).tabItem { Text("Share") }
        CoachSettingsTab(workspace: workspace).tabItem { Text("Settings") }
      }
      .padding(OmiSpacing.md)
    }
  }
}

private struct CoachBanner: View {
  let text: String
  let action: (String, () -> Void)

  var body: some View {
    HStack {
      Text(text).scaledFont(size: OmiType.body).foregroundStyle(Ink.primary)
      Spacer()
      Button(action.0, action: action.1).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
    }
    .padding(OmiSpacing.sm)
    .background(Ink.surface)
  }
}

private struct CoachSection<Content: View>: View {
  let title: String
  @ViewBuilder let content: Content

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.sm) {
      Text(title).scaledFont(size: OmiType.subheading, weight: .semibold).foregroundStyle(Ink.primary)
      content
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }
}

private func coachTime(_ seconds: Double) -> String {
  let total = Int(seconds.rounded(.down))
  return String(format: "%d:%02d", total / 60, total % 60)
}

private struct CoachTurnRow: View {
  let segment: CoachSegment

  var body: some View {
    switch segment.kind {
    case .speech:
      VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
        Text("\(segment.channel.title) · \(coachTime(segment.startOffset))").scaledFont(size: OmiType.caption)
          .foregroundStyle(Ink.secondary)
        Text(segment.text).scaledFont(size: OmiType.body).foregroundStyle(Ink.primary).textSelection(.enabled)
      }
    case .gap:
      Text(
        "Missing \(segment.channel.title.lowercased()) audio \(coachTime(segment.startOffset))–\(coachTime(segment.endOffset))"
      ).scaledFont(size: OmiType.caption).foregroundStyle(Ink.errorRed)
    }
  }
}

// MARK: - Session

private struct CoachSessionTab: View {
  @ObservedObject var workspace: CoachWorkspace
  @State private var style = CoachSessionStyle.meeting
  @State private var goal = ""
  @State private var examples = ""
  @State private var microphone = true
  @State private var systemAudio = true
  @State private var expanded: String?
  @State private var deleting: CoachMeeting?

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: OmiSpacing.xl) {
        switch workspace.session {
        case .idle, .starting:
          setup
        case .live(let phase):
          live(phase)
        case .finishing:
          Text("Saving the last turns…").foregroundStyle(Ink.secondary)
        }
        history
      }
      .padding(OmiSpacing.lg)
    }
    .confirmationDialog(
      "Delete this session?", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })
    ) {
      Button("Delete Session", role: .destructive) {
        if let deleting { workspace.deleteMeeting(deleting) }
      }
    } message: {
      Text("Its transcript and pending proposals are removed. Tasks you accepted stay, marked Source Removed.")
    }
  }

  private var setup: some View {
    CoachSection(title: "New session") {
      if workspace.interruptedCount > 0 {
        Text("\(workspace.interruptedCount) session(s) ended unexpectedly. Their saved turns are kept below.")
          .scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      }
      Picker("Type", selection: $style) {
        ForEach(CoachSessionStyle.allCases, id: \.self) { Text($0.title).tag($0) }
      }
      .pickerStyle(.segmented)
      .frame(maxWidth: 260)
      TextField("Goal, for example: agree on the launch date", text: $goal)
      Text("Examples of how you like to sound (optional)").scaledFont(size: OmiType.caption)
        .foregroundStyle(Ink.secondary)
      TextEditor(text: $examples).frame(height: 70).border(Ink.hairline)
      Toggle("Microphone", isOn: $microphone)
      Toggle("System audio (the other side of a call)", isOn: $systemAudio)
      speechModel
      Text(
        "Audio is transcribed on this Mac and never saved. If Omi or Omi Beta is also running, it may record this meeting separately under its own settings."
      ).scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      Button(workspace.session == .starting ? "Starting…" : "Start") {
        workspace.startSession(
          style: style, goal: goal, examples: examples, microphone: microphone, systemAudio: systemAudio)
      }
      .buttonStyle(OmiButtonStyle(.primary))
      .disabled(workspace.session != .idle || workspace.speech != .ready || !(microphone || systemAudio))
    }
  }

  @ViewBuilder private var speechModel: some View {
    switch workspace.speech {
    case .ready:
      Text("On-device speech model ready.").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
    case .preparing:
      Text("Downloading the speech model…").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
    case .missing, .failed:
      HStack {
        if case .failed(let message) = workspace.speech {
          Text(message).scaledFont(size: OmiType.caption).foregroundStyle(Ink.errorRed)
        }
        Button("Prepare Speech Model", action: workspace.prepareSpeechModel)
          .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        Text("One-time download of the Parakeet model from Hugging Face, several hundred MB.").scaledFont(
          size: OmiType.caption
        ).foregroundStyle(Ink.secondary)
      }
    }
  }

  private func live(_ phase: CoachCapturePhase) -> some View {
    CoachSection(title: "Live session") {
      HStack {
        switch phase {
        case .recording:
          Text("Listening").foregroundStyle(Ink.primary)
          Button("Pause", action: workspace.pauseSession).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        case .paused(let reason):
          Text(reason.message).foregroundStyle(Ink.secondary)
          Button("Resume", action: workspace.resumeSession).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        case .stopped:
          EmptyView()
        }
        Spacer()
        Button("Stop", action: workspace.stopSession).buttonStyle(OmiButtonStyle(.destructive, size: .compact))
      }
      ForEach(workspace.liveTurns) { CoachTurnRow(segment: $0) }
    }
  }

  private var history: some View {
    CoachSection(title: "Sessions") {
      if workspace.meetings.isEmpty {
        Text("No sessions yet.").foregroundStyle(Ink.secondary)
      }
      ForEach(workspace.meetings.filter { $0.id != workspace.activeMeetingId }) { meeting in
        VStack(alignment: .leading, spacing: OmiSpacing.xs) {
          HStack {
            Button(meeting.title) { expanded = expanded == meeting.id ? nil : meeting.id }
              .buttonStyle(.plain).scaledFont(size: OmiType.body, weight: .medium)
            if meeting.state == .interrupted {
              Text("Interrupted").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
            }
            Spacer()
            extraction(meeting)
            Button("Delete") { deleting = meeting }.buttonStyle(OmiButtonStyle(.secondary, size: .compact))
          }
          if expanded == meeting.id {
            ForEach(workspace.segments(for: meeting.id)) { CoachTurnRow(segment: $0) }
          }
        }
        Divider()
      }
    }
  }

  @ViewBuilder private func extraction(_ meeting: CoachMeeting) -> some View {
    if workspace.extracting.contains(meeting.id) {
      Text("Finding tasks…").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
    } else {
      switch meeting.extraction {
      case .processed:
        Text("Tasks found").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      case .notProcessed, .failed:
        Button(meeting.extraction == .failed ? "Retry Finding Tasks" : "Find Tasks") {
          workspace.extract(meetingId: meeting.id)
        }
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      }
    }
  }
}

// MARK: - Review

private struct CoachReviewTab: View {
  @ObservedObject var workspace: CoachWorkspace
  @ObservedObject var observer: CoachChatWindowObserver
  @State private var windows: [CoachWindowSource] = []
  @State private var windowError: String?

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: OmiSpacing.xl) {
        CoachSection(title: "Proposed tasks") {
          if workspace.pending.isEmpty {
            Text("Nothing to review. Tasks are proposed after a session ends or from a watched chat window.")
              .foregroundStyle(Ink.secondary)
          }
          ForEach(workspace.pending) { CoachCandidateRow(workspace: workspace, candidate: $0) }
        }
        chatWindow
      }
      .padding(OmiSpacing.lg)
    }
  }

  private var chatWindow: some View {
    CoachSection(title: "Chat window") {
      Text(
        "Reads only the one window you choose, every few seconds, while watching is on. Screenshots are not kept."
      ).scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      if let source = observer.source, observer.status == .watching {
        HStack {
          Text("Watching \(source.label)")
          Spacer()
          Button("Stop Watching", action: observer.stop).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        }
      } else if !CoachChatWindowObserver.screenAccessGranted {
        Button("Allow Screen Access") {
          _ = CGRequestScreenCaptureAccess()
          windowError = "After allowing Omi Coach in System Settings, quit and reopen it."
        }
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      } else {
        HStack {
          Menu("Choose Window") {
            ForEach(windows) { window in Button(window.label) { observer.watch(window) } }
          }
          .frame(maxWidth: 220)
          Button("Refresh") { Task { await loadWindows() } }.buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        }
        .task { await loadWindows() }
      }
      if let message = observer.status.message ?? windowError {
        Text(message).scaledFont(size: OmiType.caption).foregroundStyle(Ink.errorRed)
      }
    }
  }

  private func loadWindows() async {
    do {
      windows = try await CoachChatWindowObserver.availableWindows()
      windowError = nil
    } catch {
      windowError = "Could not list windows."
    }
  }
}

private struct CoachCandidateRow: View {
  @ObservedObject var workspace: CoachWorkspace
  let candidate: CoachCandidate
  @State private var title: String
  @State private var owner: String
  @State private var hasDue: Bool
  @State private var due: Date

  init(workspace: CoachWorkspace, candidate: CoachCandidate) {
    self.workspace = workspace
    self.candidate = candidate
    _title = State(initialValue: candidate.title)
    _owner = State(initialValue: candidate.owner)
    _hasDue = State(initialValue: candidate.dueDate != nil)
    _due = State(initialValue: candidate.dueDate.flatMap { CoachDay.date(from: $0) } ?? Date())
  }

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.xs) {
      Text("“\(candidate.quote)”").scaledFont(size: OmiType.body).italic().foregroundStyle(Ink.secondary)
      Text(candidate.sourceLabel).scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      TextField("Task", text: $title)
      HStack {
        TextField("Owner", text: $owner).frame(maxWidth: 160)
        Toggle("Due", isOn: $hasDue)
        if hasDue { DatePicker("", selection: $due, displayedComponents: .date).labelsHidden() }
      }
      HStack {
        Button("Accept") {
          workspace.accept(candidate, title: title, owner: owner, dueDate: hasDue ? CoachDay.string(from: due) : nil)
        }
        .buttonStyle(OmiButtonStyle(.primary, size: .compact))
        .disabled(title.trimmingCharacters(in: .whitespaces).isEmpty)
        let similar = workspace.similarTasks(to: candidate)
        if !similar.isEmpty {
          Menu("Link to Existing Task") {
            ForEach(similar) { task in Button(task.title) { workspace.link(candidate, to: task) } }
          }
          .frame(maxWidth: 200)
        }
        Button("Dismiss") { workspace.dismiss(candidate) }.buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      }
      Divider()
    }
  }
}

// MARK: - Tasks

private struct CoachTasksTab: View {
  @ObservedObject var workspace: CoachWorkspace
  @State private var newTitle = ""

  var body: some View {
    let today = CoachDay.string(from: Date())
    ScrollView {
      VStack(alignment: .leading, spacing: OmiSpacing.xl) {
        HStack {
          TextField("New task", text: $newTitle).onSubmit(add)
          Button("Add", action: add).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        }
        ForEach(CoachTaskList.allCases, id: \.self) { list in
          let tasks = workspace.tasks.filter { list.contains($0, today: today) }
          if !tasks.isEmpty {
            CoachSection(title: list.title) {
              ForEach(tasks) { CoachTaskRow(workspace: workspace, task: $0) }
            }
          }
        }
      }
      .padding(OmiSpacing.lg)
    }
  }

  private func add() {
    let title = newTitle.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !title.isEmpty else { return }
    workspace.createTask(title: title, dueDate: nil)
    newTitle = ""
  }
}

private struct CoachTaskRow: View {
  @ObservedObject var workspace: CoachWorkspace
  let task: CoachTask

  var body: some View {
    HStack(alignment: .top) {
      Toggle("", isOn: Binding(get: { task.completedAt != nil }, set: { workspace.setCompleted(task, $0) }))
        .labelsHidden()
      VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
        Text(task.title).foregroundStyle(Ink.primary)
        HStack(spacing: OmiSpacing.sm) {
          if let due = task.dueDate { Text("Due \(due)") }
          if task.owner != "me" { Text(task.owner) }
          if task.sourceRemoved {
            Text("Source Removed")
          } else if let label = task.sourceLabel {
            Text(label).help(task.sourceQuote ?? "")
          }
        }.scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      }
      Spacer()
      Button("Delete") { workspace.delete(task) }.buttonStyle(OmiButtonStyle(.secondary, size: .compact))
    }
  }
}

// MARK: - Chat

private struct CoachChatTab: View {
  @ObservedObject var workspace: CoachWorkspace
  @State private var question = ""

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.md) {
      Text("Answers come from Apple Intelligence on this Mac, using only your sessions, chat proposals, and tasks.")
        .scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      ScrollView {
        VStack(alignment: .leading, spacing: OmiSpacing.md) {
          ForEach(workspace.chat) { message in
            VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
              Text(message.role == .user ? "You" : "Coach").scaledFont(size: OmiType.caption, weight: .semibold)
                .foregroundStyle(Ink.secondary)
              Text(message.text).textSelection(.enabled)
              ForEach(message.citationIDs, id: \.self) { id in
                Text(workspace.citationLabel(id)).scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
                  .lineLimit(2)
              }
            }
          }
          if workspace.agentBusy { Text("Thinking…").foregroundStyle(Ink.secondary) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
      }
      if let proposal = workspace.proposal { proposalCard(proposal) }
      HStack {
        TextField("Ask about your meetings and tasks", text: $question).onSubmit(send)
        Button("Send", action: send).buttonStyle(OmiButtonStyle(.primary, size: .compact))
          .disabled(workspace.agentBusy)
        Button("Clear", action: workspace.clearChat).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      }
    }
    .padding(OmiSpacing.lg)
  }

  private func proposalCard(_ proposal: CoachTaskChangeProposal) -> some View {
    var after = proposal.before
    proposal.apply(to: &after, now: Date())
    return VStack(alignment: .leading, spacing: OmiSpacing.xs) {
      Text("Suggested change").scaledFont(size: OmiType.body, weight: .semibold)
      Text("Before: \(CoachLocalAgent.describe(proposal.before))").scaledFont(size: OmiType.caption)
      Text("After: \(CoachLocalAgent.describe(after))").scaledFont(size: OmiType.caption)
      HStack {
        Button("Apply", action: workspace.confirmProposal).buttonStyle(OmiButtonStyle(.primary, size: .compact))
        Button("Discard") { workspace.proposal = nil }.buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      }
    }
    .padding(OmiSpacing.md)
    .background(Ink.surface)
  }

  private func send() {
    workspace.ask(question)
    question = ""
  }
}

// MARK: - Share

private struct CoachShareTab: View {
  @ObservedObject var workspace: CoachWorkspace
  @State private var text = ""

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: OmiSpacing.lg) {
        Text(
          "Nothing leaves this Mac unless you send it here. Exactly the text below is shared, and you can edit it first."
        ).scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
        HStack {
          Menu("Fill From Session") {
            ForEach(workspace.meetings) { meeting in Button(meeting.title) { text = transcript(meeting) } }
          }
          .frame(maxWidth: 200)
          Button("Fill From Open Tasks") { text = openTasks() }.buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        }
        TextEditor(text: $text).frame(minHeight: 160).border(Ink.hairline)
        chatGPT
        CoachSection(title: "Claude") {
          Text("Copies the text and opens Claude. Paste it there yourself.").scaledFont(size: OmiType.caption)
            .foregroundStyle(Ink.secondary)
          Button("Copy and Open Claude") { CoachClaudeHandoff.handoff(text) }
            .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
            .disabled(text.isEmpty)
        }
      }
      .padding(OmiSpacing.lg)
    }
  }

  private var chatGPT: some View {
    CoachSection(title: "ChatGPT") {
      Text("Uses your ChatGPT account through Codex, sandboxed with no access to your files.").scaledFont(
        size: OmiType.caption
      ).foregroundStyle(Ink.secondary)
      switch workspace.share {
      case .idle:
        Button("Connect", action: workspace.connectChatGPT).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      case .connecting:
        Text("Starting Codex…").foregroundStyle(Ink.secondary)
      case .signedOut:
        Button("Sign In With ChatGPT", action: workspace.signInChatGPT)
          .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      case .signingIn:
        HStack {
          Text("Finish signing in in your browser.").foregroundStyle(Ink.secondary)
          Button("Cancel", action: workspace.cancelSignIn).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        }
      case .signedIn(let email):
        HStack {
          Text("Signed in\(email.map { " as \($0)" } ?? "")").foregroundStyle(Ink.secondary)
          Button("Send to ChatGPT") { workspace.askChatGPT(text) }
            .buttonStyle(OmiButtonStyle(.primary, size: .compact))
            .disabled(text.isEmpty)
          Button("Sign Out", action: workspace.signOutChatGPT).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        }
      case .asking(let partial):
        Text(partial.isEmpty ? "Waiting for ChatGPT…" : partial).textSelection(.enabled)
        Button("Stop", action: workspace.stopChatGPT).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      case .answered(let answer):
        Text(answer).textSelection(.enabled)
        Button("Done", action: workspace.resetShare).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      case .failed(let message):
        Text(message).foregroundStyle(Ink.errorRed)
        Button("Try Again", action: workspace.connectChatGPT).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      }
    }
  }

  private func transcript(_ meeting: CoachMeeting) -> String {
    let turns = workspace.segments(for: meeting.id).filter { $0.kind == .speech }
    return ([meeting.title] + turns.map { "[\($0.channel.title)] \($0.text)" }).joined(separator: "\n")
  }

  private func openTasks() -> String {
    workspace.tasks.filter { $0.completedAt == nil }.map { "- \(CoachLocalAgent.describe($0))" }.joined(separator: "\n")
  }
}

// MARK: - Settings

private struct CoachSettingsTab: View {
  @ObservedObject var workspace: CoachWorkspace
  @State private var confirmErase = false

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.lg) {
      CoachSection(title: "Privacy") {
        Text(
          "Everything is stored only in this app's private folder on this Mac, excluded from backups and Spotlight. Omi Coach has no Omi account and sends nothing to Omi."
        )
        .foregroundStyle(Ink.secondary)
      }
      CoachSection(title: "Erase") {
        Button("Erase Everything…") { confirmErase = true }.buttonStyle(OmiButtonStyle(.destructive))
      }
      Spacer()
    }
    .padding(OmiSpacing.lg)
    .confirmationDialog("Erase everything in Omi Coach?", isPresented: $confirmErase) {
      Button("Erase and Quit", role: .destructive) { Task { await workspace.eraseEverything() } }
    } message: {
      Text(
        "Sessions, transcripts, tasks, chat, the speech model, and the ChatGPT sign-in are deleted. This cannot be undone."
      )
    }
  }
}
