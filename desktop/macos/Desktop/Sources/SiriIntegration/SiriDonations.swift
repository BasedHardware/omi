import AppIntents
import Foundation

/// Donations contain only stable entity IDs. The entity query resolves current
/// owner content when the system later invokes an action.
@available(macOS 27, *)
@MainActor
enum SiriDonations {
  static let wipeDueKey = "siriDonationWipeDue"
  private static var lastWipe: Task<Bool, Never>?
  private static var lastDonation: Task<Void, Never>?

  /// Nothing is donated until the system confirms that the earlier donations are
  /// gone, so a wipe that ends late removes none of the next account's.
  static func eligible(_ id: String) -> Bool {
    SiriIntegrationSettings.isEnabled && RuntimeOwnerIdentity.currentOwnerId() != nil && !id.hasPrefix("local_")
      && !isWipeDue
  }

  static func conversationOpened(_ id: String) {
    guard eligible(id) else { return }
    let intent = OmiOpenIntent()
    intent.target = ConversationEntity(donationID: id)
    donate(intent)
  }

  static func memoryCreated(_ id: String) {
    guard eligible(id) else { return }
    let intent = OmiOpenMemoryIntent()
    intent.target = MemoryEntity(donationID: id)
    donate(intent)
  }

  static func taskCompleted(_ id: String) {
    guard eligible(id) else { return }
    let intent = OmiOpenTaskIntent()
    intent.target = TaskEntity(donationID: id)
    donate(intent)
  }

  private static func donate(_ intent: some AppIntent) {
    donate { _ = try await IntentDonationManager.shared.donate(intent: intent) }
  }

  /// One after the other, so that a wipe can wait for the ones that were asked for before it.
  static func donate(_ send: @escaping () async throws -> Void) {
    let earlier = lastDonation
    lastDonation = Task {
      await earlier?.value
      guard !isWipeDue else { return }
      do { try await send() } catch {
        log("Siri action donation deferred: \(error.localizedDescription)")
      }
    }
  }

  private static var isWipeDue: Bool { UserDefaults.standard.bool(forKey: wipeDueKey) }

  /// A donation without an answer doesn't hold up the wipe for good, but the
  /// wipe then stays due, because that donation may still arrive.
  static func wipe(
    waitingForDonation limit: Duration = .seconds(30),
    using delete: @escaping (any AppIntent.Type) async throws -> Void = deleteFromSystem
  ) async {
    UserDefaults.standard.set(true, forKey: wipeDueKey)
    let earlier = lastWipe
    let donation = lastDonation
    let wipe = Task {
      _ = await earlier?.value
      var isConfirmed = await SiriIndexLifecycle.wait(atMost: limit) { await donation?.value }
      if !isConfirmed { log("Siri donation wipe stays due: an earlier donation has no answer yet") }
      for intent in [OmiOpenIntent.self, OmiOpenMemoryIntent.self, OmiOpenTaskIntent.self] as [any AppIntent.Type] {
        do { try await delete(intent) } catch {
          isConfirmed = false
          log("Siri donation wipe pending retry: \(error.localizedDescription)")
        }
      }
      return isConfirmed
    }
    lastWipe = wipe
    let isConfirmed = await wipe.value
    guard lastWipe == wipe else { return }
    lastWipe = nil
    if isConfirmed { UserDefaults.standard.removeObject(forKey: wipeDueKey) }
  }

  /// A wipe that the system refused, or that the app did not live to see confirmed.
  static func finishWipe(using delete: @escaping (any AppIntent.Type) async throws -> Void = deleteFromSystem) async {
    if isWipeDue, lastWipe == nil { await wipe(using: delete) }
  }

  private static func deleteFromSystem(_ intent: any AppIntent.Type) async throws {
    try await IntentDonationManager.shared.deleteDonations(matching: .intentType(intent))
  }
}
