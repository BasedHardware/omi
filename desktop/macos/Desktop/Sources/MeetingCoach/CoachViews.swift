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
      TabView(selection: $workspace.selectedTab) {
        CoachSessionTab(workspace: workspace).tabItem { Text("Session") }.tag(CoachTab.session)
        CoachReviewTab(workspace: workspace, observer: workspace.chatObserver).tabItem {
          Text(workspace.pending.isEmpty ? "Review" : "Review (\(workspace.pending.count))")
        }
        .tag(CoachTab.review)
        CoachTasksTab(workspace: workspace).tabItem { Text("Tasks") }.tag(CoachTab.tasks)
        CoachChatTab(workspace: workspace).tabItem { Text("Chat") }.tag(CoachTab.chat)
        CoachShareTab(workspace: workspace).tabItem { Text("Share") }.tag(CoachTab.share)
        CoachSettingsTab(workspace: workspace).tabItem { Text("Settings") }.tag(CoachTab.settings)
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
  var isHighlighted = false

  var body: some View {
    Group {
      switch segment.kind {
      case .speech:
        VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
          Text(
            "\(segment.channel.title) · \(coachTime(segment.startOffset))\(isHighlighted ? " · Cited turn" : "")"
          )
          .scaledFont(size: OmiType.caption)
          .foregroundStyle(isHighlighted ? Ink.primary : Ink.secondary)
          Text(segment.text).scaledFont(size: OmiType.body).foregroundStyle(Ink.primary).textSelection(.enabled)
        }
      case .gap:
        Text(
          "Missing \(segment.channel.title.lowercased()) audio \(coachTime(segment.startOffset))–\(coachTime(segment.endOffset))"
        ).scaledFont(size: OmiType.caption).foregroundStyle(Ink.errorRed)
      }
    }
    .padding(isHighlighted ? OmiSpacing.xs : 0)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(isHighlighted ? Ink.surface : Color.clear)
    .border(isHighlighted ? Ink.hairline : Color.clear)
  }
}

private struct CoachCitationRow: View {
  @ObservedObject var workspace: CoachWorkspace
  let reference: CoachCitationReference

  var body: some View {
    let resolved = workspace.resolveCitation(reference)
    if resolved.navigationTarget != nil {
      Button {
        workspace.navigateToCitation(reference)
      } label: {
        Text(resolved.label)
          .scaledFont(size: OmiType.caption)
          .foregroundStyle(Ink.secondary)
          .lineLimit(2)
          .frame(maxWidth: .infinity, alignment: .leading)
      }
      .buttonStyle(.plain)
    } else {
      Text(resolved.label)
        .scaledFont(size: OmiType.caption)
        .foregroundStyle(Ink.secondary)
        .lineLimit(2)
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
  @State private var deleting: CoachMeeting?

  var body: some View {
    ScrollViewReader { proxy in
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
      .onAppear { scrollToHighlightedTurn(proxy) }
      .onChange(of: workspace.citationNavigationGeneration) { _, _ in
        scrollToHighlightedTurn(proxy)
      }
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
      ForEach(workspace.liveTurns) { segment in
        CoachTurnRow(
          segment: segment,
          isHighlighted: workspace.isTurnHighlighted(meetingId: segment.meetingId, turnId: segment.id)
        )
        .id(CoachCitationTarget(meetingId: segment.meetingId, turnId: segment.id))
      }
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
            Button(meeting.title) {
              workspace.expandedMeetingId = workspace.expandedMeetingId == meeting.id ? nil : meeting.id
            }
            .buttonStyle(.plain).scaledFont(size: OmiType.body, weight: .medium)
            if meeting.state == .interrupted {
              Text("Interrupted").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
            }
            Spacer()
            extraction(meeting)
            recapControl(meeting)
            Button("Delete") { deleting = meeting }.buttonStyle(OmiButtonStyle(.secondary, size: .compact))
          }
          if workspace.expandedMeetingId == meeting.id {
            if let recap = workspace.recap(for: meeting.id) {
              CoachRecapView(workspace: workspace, recap: recap)
            }
            ForEach(workspace.segments(for: meeting.id)) { segment in
              CoachTurnRow(
                segment: segment,
                isHighlighted: workspace.isTurnHighlighted(meetingId: meeting.id, turnId: segment.id)
              )
              .id(CoachCitationTarget(meetingId: meeting.id, turnId: segment.id))
            }
          }
        }
        Divider()
      }
    }
  }

  private func scrollToHighlightedTurn(_ proxy: ScrollViewProxy) {
    guard let target = workspace.highlightedCitation else { return }
    proxy.scrollTo(target, anchor: .center)
    DispatchQueue.main.async {
      guard workspace.highlightedCitation == target else { return }
      proxy.scrollTo(target, anchor: .center)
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

  @ViewBuilder private func recapControl(_ meeting: CoachMeeting) -> some View {
    if workspace.recapping.contains(meeting.id) {
      Text("Generating recap…").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
    } else {
      Button("Regenerate") {
        workspace.expandedMeetingId = meeting.id
        workspace.generateRecap(meetingId: meeting.id)
      }
      .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
    }
  }
}

private struct CoachRecapView: View {
  @ObservedObject var workspace: CoachWorkspace
  let recap: CoachRecap

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.xs) {
      Text("Recap").scaledFont(size: OmiType.caption, weight: .semibold).foregroundStyle(Ink.secondary)
      Text("Summary").scaledFont(size: OmiType.caption, weight: .semibold).foregroundStyle(Ink.secondary)
      Text(recap.summary).scaledFont(size: OmiType.body).foregroundStyle(Ink.primary).textSelection(.enabled)
      ForEach(recap.summaryCitationReferences) { reference in
        CoachCitationRow(workspace: workspace, reference: reference)
      }
      Text("Decisions").scaledFont(size: OmiType.caption, weight: .semibold).foregroundStyle(Ink.secondary)
      if recap.decisionItems.isEmpty {
        Text("None").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      } else {
        ForEach(Array(recap.decisionItems.enumerated()), id: \.offset) { _, item in
          VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
            Text(item.text).scaledFont(size: OmiType.body).foregroundStyle(Ink.primary).textSelection(.enabled)
            ForEach(recap.citationReferences(for: item)) { reference in
              CoachCitationRow(workspace: workspace, reference: reference)
            }
          }
        }
      }
      Text("Open questions").scaledFont(size: OmiType.caption, weight: .semibold).foregroundStyle(Ink.secondary)
      if recap.openQuestionItems.isEmpty {
        Text("None").scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      } else {
        ForEach(Array(recap.openQuestionItems.enumerated()), id: \.offset) { _, item in
          VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
            Text(item.text).scaledFont(size: OmiType.body).foregroundStyle(Ink.primary).textSelection(.enabled)
            ForEach(recap.citationReferences(for: item)) { reference in
              CoachCitationRow(workspace: workspace, reference: reference)
            }
          }
        }
      }
    }
    .padding(OmiSpacing.sm)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(Ink.surface)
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
          } else {
            bulkBar
            ForEach(workspace.reviewGroups) { group in
              CoachReviewGroupView(workspace: workspace, group: group)
            }
          }
        }
        chatWindow
      }
      .padding(OmiSpacing.lg)
    }
  }

  private var bulkBar: some View {
    let selectedCount = workspace.selectedPendingIds.count
    let canAcceptSelected =
      selectedCount > 0
      && workspace.pending
        .filter { workspace.selectedPendingIds.contains($0.id) }
        .allSatisfy { !workspace.draft(for: $0).title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    return HStack(spacing: OmiSpacing.sm) {
      Toggle(
        "Select all (\(workspace.pending.count))",
        isOn: Binding(
          get: { workspace.allPendingSelected },
          set: { _ in workspace.toggleSelectAllPending() })
      )
      Spacer()
      Button(selectedCount > 0 ? "Accept Selected (\(selectedCount))" : "Accept Selected") {
        workspace.acceptSelected()
      }
      .buttonStyle(OmiButtonStyle(.primary, size: .compact))
      .disabled(!canAcceptSelected)
      Button(selectedCount > 0 ? "Dismiss Selected (\(selectedCount))" : "Dismiss Selected") {
        workspace.dismissSelected()
      }
      .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      .disabled(selectedCount == 0)
    }
    .padding(.bottom, OmiSpacing.xs)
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
      if let message = observer.lastErrorMessage ?? observer.status.message ?? windowError {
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

private struct CoachReviewGroupView: View {
  @ObservedObject var workspace: CoachWorkspace
  let group: CoachWorkspace.ReviewGroup
  @State private var showDuplicates = false

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.xs) {
      CoachCandidateRow(
        workspace: workspace, candidate: group.primary, priorMatch: group.priorMatch, isNestedDuplicate: false)
      if !group.duplicates.isEmpty {
        Button(
          showDuplicates
            ? "Hide \(group.duplicates.count) duplicate proposal(s)"
            : "Show \(group.duplicates.count) duplicate proposal(s)"
        ) {
          showDuplicates.toggle()
        }
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        if showDuplicates {
          VStack(alignment: .leading, spacing: OmiSpacing.sm) {
            ForEach(group.duplicates) { duplicate in
              CoachCandidateRow(
                workspace: workspace, candidate: duplicate, priorMatch: group.primary, isNestedDuplicate: true)
            }
          }
          .padding(.leading, OmiSpacing.md)
        }
      }
      Divider()
    }
  }
}

private struct CoachCandidateRow: View {
  @ObservedObject var workspace: CoachWorkspace
  let candidate: CoachCandidate
  let priorMatch: CoachCandidate?
  let isNestedDuplicate: Bool

  private var draft: CoachCandidateDraft { workspace.draft(for: candidate) }

  private var titleBinding: Binding<String> {
    Binding(
      get: { draft.title },
      set: {
        var updated = draft
        updated.title = $0
        workspace.setDraft(updated)
      })
  }

  private var ownerBinding: Binding<String> {
    Binding(
      get: { draft.owner },
      set: {
        var updated = draft
        updated.owner = $0
        workspace.setDraft(updated)
      })
  }

  private var hasDueBinding: Binding<Bool> {
    Binding(
      get: { draft.dueDate != nil },
      set: { enabled in
        var updated = draft
        updated.dueDate = enabled ? (draft.dueDate ?? CoachDay.string(from: Date())) : nil
        workspace.setDraft(updated)
      })
  }

  private var dueBinding: Binding<Date> {
    Binding(
      get: { draft.dueDate.flatMap { CoachDay.date(from: $0) } ?? Date() },
      set: { newDate in
        var updated = draft
        updated.dueDate = CoachDay.string(from: newDate)
        workspace.setDraft(updated)
      })
  }

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.xs) {
      HStack(alignment: .top, spacing: OmiSpacing.xs) {
        Toggle(
          "",
          isOn: Binding(
            get: { workspace.selectedPendingIds.contains(candidate.id) },
            set: { workspace.setSelected(candidate.id, $0) })
        )
        .labelsHidden()
        VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
          Text("“\(candidate.quote)”").scaledFont(size: OmiType.body).italic().foregroundStyle(Ink.secondary)
          Text("\(candidate.sourceLabel) · \(CoachDay.timestampString(from: candidate.capturedAt))")
            .scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
          if let priorMatch {
            Text(duplicateDescription(priorMatch))
              .scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
          }
        }
      }
      TextField("Task", text: titleBinding)
      HStack {
        TextField("Owner", text: ownerBinding).frame(maxWidth: 160)
        Toggle("Due", isOn: hasDueBinding)
        if draft.dueDate != nil {
          DatePicker("", selection: dueBinding, displayedComponents: .date).labelsHidden()
        }
      }
      HStack {
        Button("Accept") {
          let current = draft
          workspace.accept(candidate, title: current.title, owner: current.owner, dueDate: current.dueDate)
        }
        .buttonStyle(OmiButtonStyle(.primary, size: .compact))
        .disabled(draft.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        let similar = workspace.similarTasks(to: candidate)
        if !similar.isEmpty {
          Menu("Link to Existing Task") {
            ForEach(similar) { task in Button(task.title) { workspace.link(candidate, to: task) } }
          }
          .frame(maxWidth: 200)
        }
        if isNestedDuplicate || candidate.canonicalCandidateId != nil {
          Button("Review Separately") { workspace.detachDuplicate(candidate) }
            .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        }
        Button("Dismiss") { workspace.dismiss(candidate) }.buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      }
    }
  }

  private func duplicateDescription(_ match: CoachCandidate) -> String {
    switch match.state {
    case .pending:
      return "Possible duplicate of “\(match.title)”"
    case .accepted:
      return "Matches accepted task from \(match.sourceLabel)"
    case .dismissed:
      return "Similar to a previously dismissed proposal in \(match.sourceLabel)"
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
    let sources = workspace.sources(for: task)
    HStack(alignment: .top) {
      Toggle("", isOn: Binding(get: { task.completedAt != nil }, set: { workspace.setCompleted(task, $0) }))
        .labelsHidden()
      VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
        Text(task.title).foregroundStyle(Ink.primary)
        HStack(spacing: OmiSpacing.sm) {
          if let due = task.dueDate { Text("Due \(due)") }
          if task.owner != "me" { Text(task.owner) }
          if task.sourceRemoved && sources.allSatisfy(\.sourceRemoved) {
            Text("Source Removed")
          }
        }.scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
        ForEach(sources) { source in
          if source.sourceRemoved {
            Text("\(source.sourceLabel) · Source Removed")
              .scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
          } else {
            VStack(alignment: .leading, spacing: 2) {
              Text("\(source.sourceLabel) · \(CoachDay.timestampString(from: source.sourceCapturedAt))")
                .scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
              if let quote = source.sourceQuote, !quote.isEmpty {
                Text("“\(quote)”")
                  .scaledFont(size: OmiType.caption).italic().foregroundStyle(Ink.secondary)
              }
            }
          }
        }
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
      Text(
        workspace.modelSettings.provider == .appleFoundationModels
          ? "Answers come from Apple Intelligence on this Mac, using only your sessions, chat proposals, and tasks."
          : "Answers come from your configured loopback model server on this Mac, using only your sessions, chat proposals, and tasks."
      )
      .scaledFont(size: OmiType.caption).foregroundStyle(Ink.secondary)
      ScrollView {
        VStack(alignment: .leading, spacing: OmiSpacing.md) {
          ForEach(workspace.chat) { message in
            VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
              Text(message.role == .user ? "You" : "Coach").scaledFont(size: OmiType.caption, weight: .semibold)
                .foregroundStyle(Ink.secondary)
              Text(message.text).textSelection(.enabled)
              ForEach(message.citationReferences) { reference in
                CoachCitationRow(workspace: workspace, reference: reference)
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
    ScrollView {
      VStack(alignment: .leading, spacing: OmiSpacing.lg) {
        CoachSection(title: "Profile") {
          TextField("Role (for example Senior DevOps Engineer)", text: $workspace.personaDraft.role)
          TextField("Stack (for example Kubernetes, Terraform, AWS, Go)", text: $workspace.personaDraft.stack)
          TextField(
            "Responsibilities (for example CI/CD reliability, incident response)",
            text: $workspace.personaDraft.responsibilities
          )
          TextField(
            "Goals (for example reduce deploy lead time, zero-downtime migrations)",
            text: $workspace.personaDraft.goals
          )
          Text("Optional local profile context (up to \(CoachPersona.maxFieldCharacters) characters per field).")
            .scaledFont(size: OmiType.caption)
            .foregroundStyle(Ink.secondary)
          if let personaError = workspace.personaValidationError {
            Text(personaError)
              .scaledFont(size: OmiType.caption)
              .foregroundStyle(Ink.errorRed)
          }
          Button("Save Profile") {
            _ = workspace.savePersona()
          }
          .buttonStyle(OmiButtonStyle(.primary, size: .compact))
          let reviewableProposals = workspace.personaProposals.filter {
            $0.state == .pending || $0.state == .sourceRemoved
          }
          if !reviewableProposals.isEmpty {
            VStack(alignment: .leading, spacing: OmiSpacing.sm) {
              Text("Pending Profile Updates")
                .scaledFont(size: OmiType.body, weight: .semibold)
              ForEach(reviewableProposals) { proposal in
                VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
                  Text("Suggested \(proposal.field.title) Update")
                    .scaledFont(size: OmiType.body, weight: .semibold)
                  if proposal.state == .sourceRemoved {
                    Text("Source removed")
                      .scaledFont(size: OmiType.caption)
                      .foregroundStyle(Ink.secondary)
                    HStack(spacing: OmiSpacing.xs) {
                      Button("Approve") {
                        _ = workspace.approvePersonaProposal(proposal.id)
                      }
                      .buttonStyle(OmiButtonStyle(.primary, size: .compact))
                      .disabled(true)
                      Button("Dismiss") {
                        _ = workspace.dismissPersonaProposal(proposal.id)
                      }
                      .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
                      .disabled(true)
                    }
                  } else {
                    Text("Before: \(proposal.baseValue.isEmpty ? "Empty" : proposal.baseValue)")
                      .scaledFont(size: OmiType.caption)
                      .foregroundStyle(Ink.secondary)
                    Text("After: \(proposal.proposedText)")
                      .scaledFont(size: OmiType.body)
                    Text("Quote: \"\(proposal.quote)\"")
                      .scaledFont(size: OmiType.caption)
                      .foregroundStyle(Ink.secondary)
                    CoachCitationRow(workspace: workspace, reference: proposal.citationReference)
                    if let conflict = workspace.personaConflictsByProposalId[proposal.id] {
                      Text(conflict)
                        .scaledFont(size: OmiType.caption)
                        .foregroundStyle(Ink.errorRed)
                    }
                    HStack(spacing: OmiSpacing.xs) {
                      Button("Approve") {
                        _ = workspace.approvePersonaProposal(proposal.id)
                      }
                      .buttonStyle(OmiButtonStyle(.primary, size: .compact))
                      Button("Dismiss") {
                        _ = workspace.dismissPersonaProposal(proposal.id)
                      }
                      .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
                    }
                  }
                }
                .padding(OmiSpacing.sm)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Ink.surface)
                .border(Ink.hairline)
              }
            }
          }
        }
        CoachSection(title: "Model") {
          Picker(
            "Provider",
            selection: Binding(
              get: { workspace.modelSettings.provider },
              set: { workspace.setModelProvider($0) }
            )
          ) {
            ForEach(CoachModelProvider.allCases, id: \.self) { provider in
              Text(provider.title).tag(provider)
            }
          }
          .pickerStyle(.segmented)
          .frame(maxWidth: 420)

          if workspace.modelSettings.provider == .localServer {
            TextField(
              "Loopback base URL (for example http://127.0.0.1:11434/v1)",
              text: Binding(
                get: { workspace.modelSettings.baseURL },
                set: { workspace.setLoopbackBaseURL($0) }
              )
            )
            TextField(
              "Model name (for example qwen2.5:7b or local)",
              text: Binding(
                get: { workspace.modelSettings.modelName },
                set: { workspace.setLoopbackModelName($0) }
              )
            )
            Text(
              "Only loopback addresses on this Mac (127.0.0.1, localhost, [::1]) are allowed, and HTTP redirects are refused. Prompts include captured meeting and chat text; a loopback server you run may log or forward them under its own configuration."
            )
            .scaledFont(size: OmiType.caption)
            .foregroundStyle(Ink.secondary)

            if let validationError = workspace.modelSettings.validationError {
              Text(validationError)
                .scaledFont(size: OmiType.caption)
                .foregroundStyle(Ink.errorRed)
            }
          } else {
            Text("Uses Apple Foundation Models on this Mac. No prompts leave the device.")
              .scaledFont(size: OmiType.caption)
              .foregroundStyle(Ink.secondary)
          }
        }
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
    }
    .confirmationDialog("Erase everything in Omi Coach?", isPresented: $confirmErase) {
      Button("Erase and Quit", role: .destructive) { Task { await workspace.eraseEverything() } }
    } message: {
      Text(
        "Sessions, transcripts, tasks, chat, model settings, the speech model, and the ChatGPT sign-in are deleted. This cannot be undone."
      )
    }
  }
}
