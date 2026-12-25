import SwiftUI

/// The one status every connection row shows. A row that stopped working names the single action
/// that fixes it.
enum ConnectionStatus: Equatable, Sendable {
  case connected
  case needsAttention(action: String)
  case notConnected

  var label: String {
    switch self {
    case .connected: return "Connected"
    case .needsAttention: return "Needs attention"
    case .notConnected: return "Not connected"
    }
  }

  var action: String? {
    if case .needsAttention(let action) = self { return action }
    return nil
  }

  var tint: Color {
    switch self {
    case .connected: return Ink.listeningGreen
    case .needsAttention: return SettingsInk.notice
    case .notConnected: return Ink.secondary
    }
  }
}

extension SettingsStatusChip {
  init(_ status: ConnectionStatus) {
    self.init(text: status.label, tint: status.tint)
  }
}
