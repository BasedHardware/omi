import Foundation

/// Backend transport owned by the X public posts import.
extension APIClient {
  /// The X account behind a typed name. `handle` is empty when there is none.
  func xAccount(named name: String) async throws -> XAccount {
    try await get("v1/personas/twitter/profile", queryItems: [URLQueryItem(name: "handle", value: name)])
  }

  func xConnectionStatus() async throws -> XConnectionStatus {
    try await get("v1/x/connection-status")
  }

  /// Import public posts from the account the person confirmed. The backend answers once
  /// the posts are saved and read for memories, which can outlast the shared timeout.
  func xSync(handle: String) async throws -> XSyncResult {
    struct EmptyBody: Encodable {}
    let value = handle.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? handle
    return try await post("v1/x/sync?handle=\(value)", body: EmptyBody(), requestTimeout: 180)
  }

  func xDisconnect() async throws {
    let _: XDisconnectResponse = try await post("v1/x/disconnect")
  }
}

struct XAccount: Decodable {
  let handle: String
  let name: String
  let bio: String

  enum CodingKeys: String, CodingKey {
    case handle = "profile"
    case name
    case bio = "desc"
  }
}

struct XConnectionStatus: Decodable {
  let success: Bool
  let connected: Bool
  let handle: String?
  let postCount: Int?
  let memoryCount: Int?

  enum CodingKeys: String, CodingKey {
    case success
    case connected
    case handle
    case postCount = "post_count"
    case memoryCount = "memory_count"
  }
}

struct XSyncResult: Decodable {
  let success: Bool
  let newPosts: Int?
  let memoriesCreated: Int?
  let error: String?

  enum CodingKeys: String, CodingKey {
    case success
    case newPosts = "new_posts"
    case memoriesCreated = "memories_created"
    case error
  }
}

private struct XDisconnectResponse: Decodable {
  let success: Bool
}
