// Shows the recording that is still open, with its early title and one-line gist, in the conversation list.
// It polls a read-only route once a minute. Any error leaves the ordinary list unchanged.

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
  @Published private var openID: String?
  private var awaitingList = false
  /// The ordinary list has shown `openID`, so a late answer must not bring its preview back.
  private var listed = false

  func observe(_ rows: [ServerConversation]) {
    guard openID != nil, !listed, rows.contains(where: { $0.id == openID && $0.status != .inProgress }) else { return }
    listed = true
    awaitingList = false
    card = nil
  }

  func reset() {
    owner = nil
    card = nil
    openID = nil
    awaitingList = false
    listed = false
  }

  func refresh(
    for session: RuntimeOwnerAuthorizationSnapshot,
    load: () async throws -> LiveRecordingResponse,
    refreshList: () async -> Bool
  ) async {
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
    if owner != session {
      reset()
      owner = session
    }
    do {
      let response = try await load()
      guard !Task.isCancelled, RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
      // The server cannot say right now. That is not the end of the recording.
      guard response.v3 else {
        card = nil
        return
      }
      let next = response.conversation.flatMap {
        $0.row.tileState == "live" && $0.row.openRecordingTitle != nil ? $0 : nil
      }
      // Keep the old slot until a list read has answered, including on a device switch.
      // A failed read is tried again with the next poll.
      if awaitingList, openID != next?.row.id {
        let answered = await refreshList()
        guard answered, !Task.isCancelled, RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
        awaitingList = false
      }
      guard let next else {
        card = nil
        return
      }
      // A list publish can win the race with this read. A retired window cannot reopen.
      guard openID != next.row.id || !listed else { return }
      awaitingList = true
      listed = false
      openID = next.row.id
      card = next
    } catch {
      guard !Task.isCancelled, RuntimeOwnerIdentity.isAuthorizationCurrent(session) else { return }
      card = nil
    }
  }

  func rows(
    over ordinary: [ServerConversation], capturing: Bool, localIDs: [String], finalizing: Bool
  ) -> [ServerConversation] {
    guard let owner, RuntimeOwnerIdentity.isAuthorizationCurrent(owner), let openID else { return ordinary }
    guard let card, !finalizing, !ordinary.contains(where: { $0.id == openID }) else { return ordinary }
    // Until the listen handshake supplies an ID we cannot rule out a duplicate.
    if capturing
      && (localIDs.isEmpty || localIDs.contains(openID) || !Set(localIDs).isDisjoint(with: card.recordingIDs))
    {
      return ordinary
    }
    // Its ordinary place by start time, where the finished row will be too.
    let start = card.row.startedAt ?? card.row.createdAt
    var rows = ordinary
    rows.insert(card.row, at: rows.firstIndex { ($0.startedAt ?? $0.createdAt) < start } ?? rows.endIndex)
    return rows
  }
}
