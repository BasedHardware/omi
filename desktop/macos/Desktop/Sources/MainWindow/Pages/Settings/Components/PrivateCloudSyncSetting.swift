// Owns the confirmed server value and pending state for the cloud audio control.
// Keeps hydration and explicit edits from racing against each other.
import Observation

@MainActor
@Observable
final class PrivateCloudSyncSetting {
  enum Phase: Equatable {
    case idle
    case loading
    case loadFailed
    case ready(Bool)
    case saving(Bool)
    case saveFailed(Bool)
  }

  private(set) var phase: Phase = .idle

  func load(read: () async throws -> Bool) async {
    switch phase {
    case .loading, .saving:
      return
    default:
      break
    }

    phase = .loading
    do {
      phase = .ready(try await read())
    } catch {
      logError("Settings: failed to load private cloud sync", error: error)
      phase = .loadFailed
    }
  }

  func save(_ value: Bool, write: (Bool) async throws -> Void) async {
    let confirmed: Bool
    switch phase {
    case .ready(let value), .saveFailed(let value):
      confirmed = value
    default:
      return
    }
    guard value != confirmed else { return }

    phase = .saving(value)
    do {
      try await write(value)
      phase = .ready(value)
    } catch {
      logError("Settings: failed to save private cloud sync", error: error)
      phase = .saveFailed(confirmed)
    }
  }
}
