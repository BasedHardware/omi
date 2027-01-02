import Combine
import Foundation

extension ChatProvider {
  func enqueueAuthSessionNotification(_ handler: @escaping @MainActor () async -> Void) async {
    let predecessor = authSessionNotificationChain
    let task = Task { @MainActor in
      await predecessor?.value
      await handler()
    }
    authSessionNotificationChain = task
    await task.value
  }

  func makeAuthSessionNotificationObserver() -> AnyCancellable {
    let invalidate = NotificationCenter.default.publisher(for: .sessionDidInvalidate)
    let authenticate = NotificationCenter.default.publisher(for: .sessionDidAuthenticate)
    return Publishers.Merge(invalidate, authenticate)
      .sink { [weak self] notification in
        Task { @MainActor in
          guard let self else { return }
          await self.enqueueAuthSessionNotification {
            if notification.name == .sessionDidInvalidate {
              await self.stopAgentBridgeAfterSessionInvalidation()
              return
            }
            await self.reloadChatSessionsAfterAuthentication()
          }
        }
      }
  }

  func reloadChatSessionsAfterAuthentication() async {
    guard AuthState.shared.isSignedIn else { return }
    log("ChatProvider: sessionDidAuthenticate — reloading main chat")
    await loadDefaultChatMessages()
    await refreshJournalProjection()
  }

  /// Runs `load` and drops its result when the session it was started in has ended.
  func loadForCurrentSession<Value>(_ load: () async throws -> Value) async throws -> Value {
    let session = RuntimeOwnerIdentity.captureAuthorizationSnapshot()
    let value = try await load()
    guard session == RuntimeOwnerIdentity.captureAuthorizationSnapshot() else { throw CancellationError() }
    return value
  }
}
