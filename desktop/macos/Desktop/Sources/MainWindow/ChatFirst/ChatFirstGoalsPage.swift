import Foundation
import OmiTheme
import SwiftUI

/// Universal canonical Goals destination. The page owns no copied goal or
/// task state: it renders the shared projection and delegates task mutation to
/// `TasksStore` after that store hydrates the canonical task ID.
@MainActor
struct ChatFirstGoalsPage: View {
  @ObservedObject var navigation: ChatFirstShellNavigation
  @ObservedObject var goalsStore: CanonicalGoalsStore
  @ObservedObject var tasksStore: TasksStore
  let chatProvider: ChatProvider
  let automationRuntime: ChatFirstAutomationRuntime?

  @State private var resolvingTaskIDs = Set<String>()

  private var pendingGoalID: String? {
    guard case .goal(let id) = navigation.pendingFocus else { return nil }
    return id
  }

  private var displayedDetail: OmiAPI.GoalDetailProjection? {
    guard let detail = goalsStore.selectedGoalDetail else { return nil }
    if let pendingGoalID { return detail.goal.goalId == pendingGoalID ? detail : nil }
    return detail.goal.goalId == goalsStore.primaryFocusedGoal?.goalId ? detail : nil
  }

  private var wantedGoalID: String? { pendingGoalID ?? goalsStore.primaryFocusedGoal?.goalId }

  /// Why the goal this page is meant to show is not on screen.
  private var missingDetailError: CanonicalGoalsStore.DetailError? {
    guard displayedDetail == nil, let wantedGoalID else { return nil }
    return goalsStore.detailErrors[wantedGoalID]
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      header

      Group {
        switch goalsStore.availability {
        case .unavailable:
          loadFailedState("Couldn't Load Goals", identifier: "chat-first-goals-unavailable-refresh") {
            await refreshProjectionAndDetail()
          }
        case .inactive, .loading:
          if goalsStore.activeGoals.isEmpty {
            GlassLoadingState(label: "Loading goals…")
          } else {
            goalContent
          }
        default:
          if missingDetailError == nil,
            !ChatFirstGoalPresentationPolicy.shouldShowGoalContent(
              activeGoalCount: goalsStore.activeGoals.count,
              displayedGoalID: displayedDetail?.goal.goalId
            )
          {
            emptyState
          } else {
            goalContent
          }
        }
      }
    }
    .onAppear {
      Task { await refreshProjectionAndDetail() }
      registerAutomationActions()
    }
    .onDisappear { automationRuntime?.unregisterGoalsPage() }
    .onChange(of: navigation.pendingFocus) { _, _ in
      Task { await loadDetailForCurrentFocus() }
    }
    .accessibilityIdentifier("chat-first-goals-page")
  }

  /// Goals has no top-bar pill, so it is a drill-in: Back to the page that opened it, then the
  /// shared page title (docs/ux-contract.md §11). Esc takes the same path (`closeGoals`).
  private var header: some View {
    HStack(alignment: .center, spacing: OmiSpacing.md) {
      BackChip((navigation.goalsOrigin ?? .chat).title, accessibilityIdentifier: "chat-first-goals-back") {
        navigation.closeGoals()
      }
      GlassPageHeader(title: "Goals") {
        refreshButton
      }
    }
    .padding(.horizontal, OmiSpacing.lg)
    .padding(.vertical, OmiSpacing.sm + 2)
  }

  private var refreshButton: some View {
    OmiIconButton("arrow.clockwise", help: "Refresh goals") {
      Task { await refreshProjectionAndDetail() }
    }
    .disabled(goalsStore.isLoading)
    .accessibilityIdentifier("chat-first-goals-refresh")
  }

  private var goalContent: some View {
    ScrollView {
      LazyVStack(alignment: .leading, spacing: OmiSpacing.xxl) {
        if let detail = displayedDetail {
          ChatFirstFocusedGoalSection(
            detail: detail,
            isResolvingTask: { resolvingTaskIDs.contains($0) },
            onToggleTask: toggleTask,
            onViewTasks: {
              navigation.open(focus: .goal(id: detail.goal.goalId), destination: .tasks)
            },
            onContinueInChat: { navigation.discuss(.goal(id: detail.goal.goalId), using: chatProvider) },
            onVisible: acknowledgeVisibleGoal
          )
          .id(detail.goal.goalId)
        } else if let missingDetailError {
          missingDetailState(missingDetailError)
        } else if wantedGoalID != nil {
          GlassLoadingState(label: "Loading goal…", placement: .scrolling)
        }

        if !goalsStore.otherActiveGoals.isEmpty {
          VStack(alignment: .leading, spacing: OmiSpacing.md) {
            Text("Other active goals")
              .scaledFont(size: OmiType.subheading, weight: .semibold)
              .foregroundStyle(Ink.primary)

            ForEach(goalsStore.otherActiveGoals, id: \.goalId) { goal in
              ChatFirstGoalRow(
                goal: goal,
                isSettingFocus: goalsStore.focusMutationGoalID == goal.goalId,
                onDiscuss: { navigation.discuss(.goal(id: goal.goalId), using: chatProvider) },
                onSetFocus: { setFocus(goalID: goal.goalId) }
              )
            }
          }
        }

        if let error = goalsStore.error, displayedDetail != nil {
          Text(error)
            .scaledFont(size: OmiType.caption)
            .foregroundStyle(Ink.secondary)
            .accessibilityIdentifier("chat-first-goals-inline-error")
        }
      }
      .padding(.horizontal, OmiSpacing.xxl)
      .padding(.bottom, OmiSpacing.xxl)
    }
  }

  private var emptyState: some View {
    GlassEmptyState(
      systemImage: "target",
      title: "No Active Goals",
      message: "Tell Omi what you're working toward and it'll help turn it into a goal."
    ) {
      Button("Talk to Omi About a Goal") {
        navigation.discuss(.goals, using: chatProvider)
      }
      .buttonStyle(OmiButtonStyle(.primary, size: .compact))
      .accessibilityIdentifier("chat-first-goals-empty-discuss")
    }
  }

  @ViewBuilder
  private func missingDetailState(_ error: CanonicalGoalsStore.DetailError) -> some View {
    switch error {
    case .gone:
      GlassEmptyState(systemImage: "target", title: "This Goal Was Deleted", placement: .scrolling)
    case .failed:
      loadFailedState(
        "Couldn't Load This Goal", placement: .scrolling, identifier: "chat-first-goal-detail-retry"
      ) {
        await loadDetailForCurrentFocus()
      }
    }
  }

  /// The page's own glyph, not a warning sign: a failed load is not an alarm.
  private func loadFailedState(
    _ title: String, placement: GlassPageStatePlacement = .page, identifier: String,
    retry: @escaping () async -> Void
  ) -> some View {
    GlassEmptyState(systemImage: "target", title: title, placement: placement) {
      Button(GlassPageState.retryTitle) { Task { await retry() } }
        .buttonStyle(GlassPageState.retryStyle)
        .accessibilityIdentifier(identifier)
    }
  }

  private func refreshProjectionAndDetail() async {
    await goalsStore.load()
    await loadDetailForCurrentFocus()
  }

  private func loadDetailForCurrentFocus() async {
    guard let wantedGoalID else { return }
    await goalsStore.loadDetail(goalID: wantedGoalID)
  }

  private func acknowledgeVisibleGoal(_ goalID: String) {
    guard
      let focus = ChatFirstGoalDetailPolicy.focusToAcknowledge(
        pendingFocus: navigation.pendingFocus,
        visibleGoalID: goalID
      )
    else { return }
    _ = navigation.acknowledgeFocus(focus)
  }

  private func setFocus(goalID: String) {
    Task { @MainActor in
      guard await goalsStore.setAsFocus(goalID: goalID) else { return }
      _ = await goalsStore.loadDetail(goalID: goalID)
    }
  }

  private func toggleTask(_ taskID: String) {
    guard !resolvingTaskIDs.contains(taskID) else { return }
    resolvingTaskIDs.insert(taskID)
    Task { @MainActor in
      defer { resolvingTaskIDs.remove(taskID) }
      guard let task = await tasksStore.resolveCanonicalTask(id: taskID) else { return }
      await tasksStore.toggleTask(task)
      if let goalID = displayedDetail?.goal.goalId {
        _ = await goalsStore.loadDetail(goalID: goalID)
      }
    }
  }

  private func registerAutomationActions() {
    automationRuntime?.registerGoalsPage(
      setFocus: { [goalsStore] in
        guard let goalID = goalsStore.otherActiveGoals.first?.goalId else { return false }
        guard await goalsStore.setAsFocus(goalID: goalID) else { return false }
        guard case .loaded = await goalsStore.loadDetail(goalID: goalID) else { return false }
        return true
      },
      openRelatedTasks: { [navigation, goalsStore] in
        guard let goalID = goalsStore.selectedGoalDetail?.goal.goalId else { return false }
        navigation.open(focus: .goal(id: goalID), destination: .tasks)
        return true
      }
    )
  }
}

private struct ChatFirstFocusedGoalSection: View {
  let detail: OmiAPI.GoalDetailProjection
  let isResolvingTask: (String) -> Bool
  let onToggleTask: (String) -> Void
  let onViewTasks: () -> Void
  let onContinueInChat: () -> Void
  let onVisible: (String) -> Void

  private var completedCount: Int { ChatFirstGoalDetailPolicy.completedTaskCount(in: detail) }
  private var nextTasks: [OmiAPI.ActionItemResponse] {
    detail.tasks.filter { !$0.completed }.prefix(3).map { $0 }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.lg) {
      HStack(alignment: .top, spacing: OmiSpacing.md) {
        Image(systemName: "target")
          .scaledFont(size: OmiType.subheading, weight: .semibold)
          .foregroundStyle(Ink.secondary)
          .frame(width: 28, height: 28)
          .glassCard(cornerRadius: OmiChrome.chipRadius)

        VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
          Text("Focused goal")
            .scaledFont(size: OmiType.caption, weight: .semibold)
            .foregroundStyle(Ink.secondary)
          Text(detail.goal.title)
            .scaledFont(size: OmiType.subheading, weight: .bold)
            .foregroundStyle(Ink.primary)
          Text(detail.goal.desiredOutcome)
            .scaledFont(size: OmiType.body)
            .foregroundStyle(Ink.secondary)
            .fixedSize(horizontal: false, vertical: true)
        }
      }

      if let whyItMatters = detail.goal.whyItMatters, !whyItMatters.isEmpty {
        Text(whyItMatters)
          .scaledFont(size: OmiType.caption)
          .foregroundStyle(Ink.secondary)
          .fixedSize(horizontal: false, vertical: true)
      }

      VStack(alignment: .leading, spacing: OmiSpacing.xs) {
        HStack {
          Text("Progress")
          Spacer()
          Text("\(completedCount) of \(detail.tasks.count) tasks")
        }
        .scaledFont(size: OmiType.caption, weight: .medium)
        .foregroundStyle(Ink.secondary)
        ProgressView(value: Double(completedCount), total: Double(max(1, detail.tasks.count)))
          .tint(Ink.listeningGreen)
      }

      if !nextTasks.isEmpty {
        VStack(alignment: .leading, spacing: OmiSpacing.sm) {
          Text("Next up")
            .scaledFont(size: OmiType.caption, weight: .semibold)
            .foregroundStyle(Ink.secondary)
          ForEach(nextTasks, id: \.id) { task in
            ChatFirstGoalTaskRow(
              task: task,
              isResolving: isResolvingTask(task.id),
              onToggle: { onToggleTask(task.id) }
            )
          }
        }
      }

      HStack(spacing: OmiSpacing.lg) {
        Button("View related tasks", action: onViewTasks)
          .buttonStyle(.plain)
          .foregroundStyle(Ink.secondary)
          .accessibilityIdentifier("chat-first-goal-\(detail.goal.goalId)-tasks")
        Button("Continue in Chat", action: onContinueInChat)
          .buttonStyle(.plain)
          .foregroundStyle(Ink.secondary)
          .accessibilityIdentifier("chat-first-goal-\(detail.goal.goalId)-discuss")
      }
      .scaledFont(size: OmiType.caption, weight: .semibold)
    }
    .padding(OmiSpacing.xl)
    .frame(maxWidth: .infinity, alignment: .leading)
    // The focused goal is the emphasised card on the page; no drop shadow, because
    // the panel already carries the one ambient shadow in this system.
    .glassCard(emphasized: true)
    .onAppear { onVisible(detail.goal.goalId) }
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("chat-first-goal-focused-\(detail.goal.goalId)")
  }
}

private struct ChatFirstGoalTaskRow: View {
  let task: OmiAPI.ActionItemResponse
  let isResolving: Bool
  let onToggle: () -> Void

  var body: some View {
    HStack(alignment: .top, spacing: OmiSpacing.sm) {
      Button(action: onToggle) {
        Image(systemName: task.completed ? "checkmark.circle.fill" : "circle")
          .scaledFont(size: OmiType.body, weight: .medium)
          .foregroundStyle(task.completed ? Ink.listeningGreen : Ink.secondary)
      }
      .buttonStyle(.plain)
      .disabled(isResolving)
      .accessibilityLabel(
        task.completed ? "Mark \(task.description_) incomplete" : "Mark \(task.description_) complete"
      )
      .accessibilityIdentifier("chat-first-goal-task-\(task.id)-toggle")

      Text(task.description_)
        .scaledFont(size: OmiType.body)
        .foregroundStyle(task.completed ? Ink.secondary : Ink.primary)
        .strikethrough(task.completed, color: Ink.secondary)
        .fixedSize(horizontal: false, vertical: true)
      Spacer(minLength: 0)
      if isResolving {
        ProgressView()
          .controlSize(.small)
      }
    }
    .accessibilityIdentifier("chat-first-goal-task-\(task.id)")
  }
}

private struct ChatFirstGoalRow: View {
  let goal: OmiAPI.GoalResponse
  let isSettingFocus: Bool
  let onDiscuss: () -> Void
  let onSetFocus: () -> Void

  var body: some View {
    HStack(alignment: .top, spacing: OmiSpacing.md) {
      Image(systemName: goal.status == .focused ? "target" : "circle")
        .scaledFont(size: OmiType.body, weight: .medium)
        .foregroundStyle(Ink.secondary)
        .frame(width: 22, height: 22)

      VStack(alignment: .leading, spacing: OmiSpacing.xxs) {
        Text(goal.title)
          .scaledFont(size: OmiType.body, weight: .semibold)
          .foregroundStyle(Ink.primary)
        // Goals created without an outcome carry the title in `desiredOutcome`;
        // echoing it under the title reads as a rendering bug.
        if goal.desiredOutcome.trimmingCharacters(in: .whitespacesAndNewlines)
          .compare(goal.title, options: .caseInsensitive) != .orderedSame
        {
          Text(goal.desiredOutcome)
            .scaledFont(size: OmiType.caption)
            .foregroundStyle(Ink.secondary)
            .lineLimit(2)
        }
        Text(ChatFirstGoalProgressPolicy.summary(for: goal))
          .scaledFont(size: OmiType.caption, weight: .medium)
          .foregroundStyle(Ink.secondary)
      }
      Spacer(minLength: OmiSpacing.md)
      VStack(alignment: .trailing, spacing: OmiSpacing.sm) {
        Button("Discuss", action: onDiscuss)
          .buttonStyle(.plain)
          .foregroundStyle(Ink.secondary)
          .accessibilityIdentifier("chat-first-goal-\(goal.goalId)-discuss")
        Button {
          onSetFocus()
        } label: {
          HStack(spacing: OmiSpacing.xxs) {
            if isSettingFocus { ProgressView().controlSize(.small) }
            Text("Set as focus")
          }
        }
        .buttonStyle(.plain)
        .foregroundStyle(Ink.secondary)
        .disabled(isSettingFocus)
        .accessibilityIdentifier("chat-first-goal-\(goal.goalId)-set-focus")
      }
      .scaledFont(size: OmiType.caption, weight: .medium)
    }
    .padding(OmiSpacing.md)
    .frame(maxWidth: .infinity, alignment: .leading)
    .glassCard(cornerRadius: PageGlass.rowRadius)
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("chat-first-goal-row-\(goal.goalId)")
  }
}

/// Canonical goals use a generic numeric projection. The list must therefore
/// show progress from that projection rather than inventing a task count or
/// consulting the legacy goal store.
enum ChatFirstGoalProgressPolicy {
  static func summary(for goal: OmiAPI.GoalResponse) -> String {
    let unit = goal.unit.map { " \($0)" } ?? ""
    // A goal created without an explicit target keeps the creation default
    // (1.0) while progress updates push `currentValue` past it — "20 of 1"
    // reads as impossible because the target was never meaningfully set. When
    // the current value has overshot that unconfigured default, the target
    // carries no information; report the value alone.
    if goal.unit == nil, goal.targetValue <= 1, goal.currentValue > goal.targetValue {
      return "Progress: \(formatted(goal.currentValue))"
    }
    return "Progress: \(formatted(goal.currentValue)) of \(formatted(goal.targetValue))\(unit)"
  }

  private static func formatted(_ value: Double) -> String {
    if value.rounded() == value { return String(Int(value)) }
    return String(format: "%.1f", value)
  }
}

enum ChatFirstGoalPresentationPolicy {
  static func shouldShowGoalContent(activeGoalCount: Int, displayedGoalID: String?) -> Bool {
    activeGoalCount > 0 || displayedGoalID != nil
  }
}
