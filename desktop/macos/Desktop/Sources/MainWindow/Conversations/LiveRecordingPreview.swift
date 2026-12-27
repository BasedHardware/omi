import Combine
import Foundation

/// The preview shares the list's row decoder, but never enters the repository or its cache.
struct LiveRecordingResponse: Decodable {
  struct Card: Decodable {
    let row: ServerConversation
    let recordingIDs: [String]

    private enum Keys: String, CodingKey {
      case recordingIDs = "v3_recording_ids"
      case hidden = "home_hidden"
      case deleted
    }

    init(from decoder: Decoder) throws {
      let fields = try decoder.container(keyedBy: Keys.self)
      row = try ServerConversation(from: decoder)
      recordingIDs = try fields.decodeIfPresent([String].self, forKey: .recordingIDs) ?? []
      if try fields.decodeIfPresent(Bool.self, forKey: .hidden) == true
        || fields.decodeIfPresent(Bool.self, forKey: .deleted) == true
      {
        throw APIError.invalidResponse
      }
    }

    init(row: ServerConversation, recordingIDs: [String] = []) {
      self.row = row
      self.recordingIDs = recordingIDs
    }
  }

  let v3: Bool
  let conversation: Card?
}

@MainActor
final class LiveRecordingPreview: ObservableObject {
  private var owner: RuntimeOwnerAuthorizationSnapshot?
  @Published private var card: LiveRecordingResponse.Card?
  @Published private var pinnedID: String?
  private var awaitingList = false

  func observe(_ rows: [ServerConversation]) {
    guard awaitingList, rows.contains(where: { $0.id == pinnedID && $0.status != .inProgress }) else { return }
    awaitingList = false
    card = nil
  }

  func reset() {
    owner = nil
    card = nil
    pinnedID = nil
    awaitingList = false
  }

  func refresh(
    for session: RuntimeOwnerAuthorizationSnapshot,
    load: () async throws -> LiveRecordingResponse,
    refreshList: () async -> Void
  ) async {
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
    if owner != session {
      reset()
      owner = session
    }
    do {
      let response = try await load()
      guard !Task.isCancelled, RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
      let next = response.v3 ? response.conversation : nil
      // Keep the old slot until the ordinary list can replace it, including on a device switch.
      if awaitingList, pinnedID != next?.row.id {
        await refreshList()
        guard !Task.isCancelled, RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
        awaitingList = false
      }
      guard let next, next.row.tileState == "live", next.row.openRecordingTitle != nil else {
        card = nil
        return
      }
      // A list publish can win the race with this read. A retired window cannot reopen.
      guard pinnedID != next.row.id || awaitingList else { return }
      awaitingList = true
      pinnedID = next.row.id
      card = next
    } catch {
      guard !Task.isCancelled, RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
      card = nil
    }
  }

  var pin: String? {
    guard let owner, RuntimeOwnerIdentity.isAuthorizationCurrent(owner) else { return nil }
    return pinnedID
  }

  func rows(
    over ordinary: [ServerConversation], capturing: Bool, localIDs: [String], finalizing: Bool
  ) -> [ServerConversation] {
    guard let owner, RuntimeOwnerIdentity.isAuthorizationCurrent(owner), let pinnedID else { return ordinary }
    if let index = ordinary.firstIndex(where: { $0.id == pinnedID }) {
      var rows = ordinary
      rows.insert(rows.remove(at: index), at: 0)
      return rows
    }
    guard let card, !finalizing else { return ordinary }
    // Until the listen handshake supplies an ID we cannot rule out a duplicate.
    if capturing
      && (localIDs.isEmpty || localIDs.contains(pinnedID) || !Set(localIDs).isDisjoint(with: card.recordingIDs))
    {
      return ordinary
    }
    return [card.row] + ordinary
  }
}
