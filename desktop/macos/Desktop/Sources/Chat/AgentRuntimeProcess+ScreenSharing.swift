import Foundation

/// "Screen Sharing in Chat" for the kernel, which keeps screen text with earlier voice turns and
/// puts it into the context of later ones.
extension AgentRuntimeProcess {
  /// Tells the kernel about the switch when it last heard something else. A new process assumes on,
  /// so nothing extra is sent while the switch is on. Every message goes through here first, so the
  /// kernel can never build a prompt with an outdated answer.
  func syncScreenSharing() {
    let previous = kernelScreenSharing
    guard let message = Self.screenSharingWireMessage(kernelHeard: previous) else { return }
    kernelScreenSharing = !previous
    if !sendJson(message) { kernelScreenSharing = previous }
  }

  /// The message that brings the kernel up to date, or nil when it already is.
  nonisolated static func screenSharingWireMessage(
    kernelHeard: Bool,
    sharingEnabled: Bool = ChatToolExecutor.isChatScreenshotSharingEnabled
  ) -> [String: Any]? {
    guard kernelHeard != sharingEnabled else { return nil }
    return ["type": "screen_sharing_state", "enabled": sharingEnabled]
  }
}
