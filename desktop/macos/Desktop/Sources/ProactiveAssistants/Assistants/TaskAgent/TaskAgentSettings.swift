import Foundation
import OmiTheme
import SwiftUI

/// Settings for the task chat thread.
///
/// The terminal task agent (tmux + CLI) and every "execute this task" affordance
/// were removed: tasks are a list the user keeps, not an agent surface. What
/// remains is the workstream-backed chat thread and the prompt that opens it.
class TaskAgentSettings: ObservableObject, @unchecked Sendable {
  static let shared = TaskAgentSettings()

  /// Whether "Work on this with Omi" (the task chat thread) is available.
  @Published var isChatEnabled: Bool {
    didSet { save(isChatEnabled, forKey: .taskChatAgentEnabled) }
  }

  /// Working directory handed to the task chat thread.
  @Published var workingDirectory: String {
    didSet { save(workingDirectory, forKey: .taskAgentWorkingDirectory) }
  }

  /// Optional user prefix prepended to the canonical task prompt.
  @Published var customPromptPrefix: String {
    didSet { save(customPromptPrefix, forKey: .taskAgentPromptPrefix) }
  }

  /// Instructions appended to the canonical task prompt.
  @Published var defaultPrompt: String {
    didSet { save(defaultPrompt, forKey: .taskAgentDefaultPrompt) }
  }

  static let defaultPromptTemplate = """
    Analyze this task and create an implementation plan. Consider:
    1. What files need to be modified
    2. What is the approach
    3. Any potential issues or considerations
    4. Estimated complexity

    After creating the plan, wait for user approval before implementing.
    """

  private struct Saved {
    var isChatEnabled = UserDefaults.standard.bool(forKey: .taskChatAgentEnabled)
    var workingDirectory = UserDefaults.standard.string(forKey: .taskAgentWorkingDirectory) ?? ""
    var customPromptPrefix = UserDefaults.standard.string(forKey: .taskAgentPromptPrefix) ?? ""
    var defaultPrompt =
      UserDefaults.standard.string(forKey: .taskAgentDefaultPrompt) ?? TaskAgentSettings.defaultPromptTemplate
  }

  private init() {
    let saved = Saved()
    self.isChatEnabled = saved.isChatEnabled
    self.workingDirectory = saved.workingDirectory
    self.customPromptPrefix = saved.customPromptPrefix
    self.defaultPrompt = saved.defaultPrompt
    // These settings belong to the signed-in account.
    NotificationCenter.default.addObserver(
      forName: .accountSettingsDidChange, object: nil, queue: nil
    ) { [weak self] _ in self?.reload() }
  }

  /// Values that were just read are not stored again.
  private var isReloading = false

  private func save(_ value: Any, forKey key: DefaultsKey) {
    if !isReloading { UserDefaults.standard.set(value, forKey: key) }
  }

  private func reload() {
    isReloading = true
    defer { isReloading = false }
    let saved = Saved()
    if saved.isChatEnabled != isChatEnabled { isChatEnabled = saved.isChatEnabled }
    if saved.workingDirectory != workingDirectory { workingDirectory = saved.workingDirectory }
    if saved.customPromptPrefix != customPromptPrefix { customPromptPrefix = saved.customPromptPrefix }
    if saved.defaultPrompt != defaultPrompt { defaultPrompt = saved.defaultPrompt }
  }

  /// Build the bounded canonical prompt for the workstream-backed thread.
  /// Runtime history and prior output come from the kernel/context packet,
  /// never from the legacy tmux projection.
  func buildCanonicalTaskPrompt(for task: TaskActionItem) -> String {
    var prompt = "# Task\n\n\(task.chatContext)"

    let customPrefix = customPromptPrefix
    if !customPrefix.isEmpty {
      prompt += "\n\nAdditional context:\n\(customPrefix)"
    }

    let instructions = defaultPrompt
    prompt += "\n\n## Instructions\n\n\(instructions)"

    return prompt
  }
}
