import Foundation

/// Backend transport owned by the X connector import feature.
extension APIClient {
  /// Ask the Python backend for the X OAuth authorize URL. The desktop passes
  /// its own deep link so the backend can redirect back to this exact build.
  func xOAuthURL(successRedirectURL: String) async throws -> XOAuthURLResponse {
    let encoded = successRedirectURL.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
    return try await get("v1/x/oauth-url?success_redirect_url=\(encoded)")
  }

  func xConnectionStatus() async throws -> XConnectionStatus {
    try await get("v1/x/connection-status")
  }
}

struct XOAuthURLResponse: Decodable {
  let success: Bool
  let authUrl: String?
  let error: String?

  enum CodingKeys: String, CodingKey {
    case success
    case authUrl = "auth_url"
    case error
  }
}

struct XConnectionStatus: Decodable {
  let success: Bool
  let connected: Bool
  let handle: String?
  let postCount: Int?
  let memoryCount: Int?
  let syncing: Bool?
  let lastSyncedAt: String?
  let lastSyncSource: String?

  enum CodingKeys: String, CodingKey {
    case success
    case connected
    case handle
    case postCount = "post_count"
    case memoryCount = "memory_count"
    case syncing
    case lastSyncedAt = "last_synced_at"
    case lastSyncSource = "last_sync_source"
  }
}
