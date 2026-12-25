import Combine
import Foundation

// MARK: - Dashboard View Model

@MainActor
class DashboardViewModel: ObservableObject {
  // Observe the shared TasksStore
  private let tasksStore = TasksStore.shared

  @Published var scoreResponse: ScoreResponse?
  @Published var goals: [Goal] = []
  @Published var isLoading = false
  @Published var error: String?

  private var cancellables = Set<AnyCancellable>()
  private var lastGoalRefreshTime: Date = .distantPast

  init() {
    // Forward TasksStore changes to trigger view updates
    tasksStore.objectWillChange
      .receive(on: DispatchQueue.main)
      .sink { [weak self] _ in
        self?.objectWillChange.send()
      }
      .store(in: &cancellables)

    // Load goals from local SQLite for instant display
    loadGoalsFromLocal()

    // Refresh goals when one is auto-created
    NotificationCenter.default.publisher(for: .goalAutoCreated)
      .receive(on: DispatchQueue.main)
      .sink { [weak self] _ in
        Task { [weak self] in
          await self?.loadGoals()
        }
      }
      .store(in: &cancellables)
  }

  func loadDashboardData() async {
    isLoading = true
    error = nil

    // Load all data in parallel
    async let scoreTask: Void = loadScores()
    async let tasksTask: Void = tasksStore.refreshDashboardTasksFromServer()
    async let goalsTask: Void = loadGoals()

    let _ = await (scoreTask, tasksTask, goalsTask)

    isLoading = false
  }

  func loadCachedDashboardData() async {
    await loadGoalsFromLocalSnapshot()
  }

  func resetSessionState() {
    scoreResponse = nil
    goals = []
    isLoading = false
    error = nil
    lastGoalRefreshTime = .distantPast
  }

  private func loadScores() async {
    do {
      scoreResponse = try await APIClient.shared.getScores()
    } catch {
      logError("Failed to load scores", error: error)
    }
  }

  private func loadGoals() async {
    // 1. Show local data first (already loaded in init)
    // 2. Fetch from API
    do {
      let apiGoals = try await APIClient.shared.getGoals()
      // 3. Sync to SQLite
      try await GoalStorage.shared.syncServerGoals(apiGoals)
      // 4. Reload from SQLite (source of truth)
      goals = try await GoalStorage.shared.getLocalGoals()
      lastGoalRefreshTime = Date()
    } catch {
      logError("Failed to load goals", error: error)
    }
  }

  // MARK: - Local Goals Storage

  private func loadGoalsFromLocal() {
    Task {
      await loadGoalsFromLocalSnapshot()
    }
  }

  private func loadGoalsFromLocalSnapshot() async {
    do {
      goals = try await GoalStorage.shared.getLocalGoals()
    } catch {
      logError("Failed to load goals from local storage", error: error)
    }
  }
}
