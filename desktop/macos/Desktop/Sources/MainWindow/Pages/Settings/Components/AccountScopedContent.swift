import SwiftUI

/// Builds `content` anew for every sign-in, so nothing read for one account is still on screen for
/// the next. The change is announced while neither account may read, so the new content appears, and
/// starts reading, only once the change is complete.
struct AccountScopedContent<Content: View>: View {
  private let content: () -> Content
  @State private var changes = 0
  /// The value of `changes` that `content` may be shown for.
  @State private var settledChanges = RuntimeOwnerIdentity.effectiveOwnerTransitionInProgress ? -1 : 0

  init(@ViewBuilder content: @escaping () -> Content) { self.content = content }

  var body: some View {
    Group {
      if settledChanges == changes {
        // Both values can change between two renders, and then only the identity tells them apart.
        content().id(changes)
      } else {
        ProgressView()
          .controlSize(.small)
          .frame(maxWidth: .infinity)
          .accessibilityLabel("Loading settings")
      }
    }
    .onReceive(NotificationCenter.default.publisher(for: .runtimeOwnerDidChange)) { _ in changes += 1 }
    .task(id: changes) {
      guard settledChanges != changes else { return }
      let settling = changes
      // A lease is granted only when no account change is running.
      guard (try? await LocalMutationAuthorization.unrestricted.withCommitLease {}) != nil else { return }
      settledChanges = settling
    }
  }
}
