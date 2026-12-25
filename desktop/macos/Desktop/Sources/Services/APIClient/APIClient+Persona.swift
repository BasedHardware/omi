import Foundation
import OmiWAL

// MARK: - Persona API

extension APIClient {

  /// Fetches user's persona (if exists)
  func getPersona() async throws -> Persona? {
    return try await get("v1/personas")
  }
}
// MARK: - Persona Models

/// AI Persona model
struct Persona: Codable, Identifiable {
  let id: String
  let uid: String
  let name: String
  let username: String?
  let description: String
  let image: String
  let category: String
  let capabilities: [String]
  let personaPrompt: String?
  let approved: Bool
  let status: String
  let isPrivate: Bool
  let author: String
  let email: String?
  let createdAt: Date
  let updatedAt: Date
  let publicMemoriesCount: Int?

  enum CodingKeys: String, CodingKey {
    case id, uid, name, username, description, image, category, capabilities
    case personaPrompt = "persona_prompt"
    case approved, status
    case isPrivate = "private"
    case author, email
    case createdAt = "created_at"
    case updatedAt = "updated_at"
    case publicMemoriesCount = "public_memories_count"
  }

  init(from decoder: Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    id = try container.decode(String.self, forKey: .id)
    uid = try container.decode(String.self, forKey: .uid)
    name = try container.decode(String.self, forKey: .name)
    username = try container.decodeIfPresent(String.self, forKey: .username)
    description = try container.decodeIfPresent(String.self, forKey: .description) ?? ""
    image = try container.decodeIfPresent(String.self, forKey: .image) ?? ""
    category = try container.decodeIfPresent(String.self, forKey: .category) ?? ""
    capabilities = try container.decodeIfPresent([String].self, forKey: .capabilities) ?? []
    personaPrompt = try container.decodeIfPresent(String.self, forKey: .personaPrompt)
    approved = try container.decodeIfPresent(Bool.self, forKey: .approved) ?? false
    status = try container.decodeIfPresent(String.self, forKey: .status) ?? "under-review"
    isPrivate = try container.decodeIfPresent(Bool.self, forKey: .isPrivate) ?? false
    author = try container.decodeIfPresent(String.self, forKey: .author) ?? ""
    email = try container.decodeIfPresent(String.self, forKey: .email)
    createdAt = try container.decode(Date.self, forKey: .createdAt)
    updatedAt = try container.decode(Date.self, forKey: .updatedAt)
    publicMemoriesCount = try container.decodeIfPresent(Int.self, forKey: .publicMemoriesCount)
  }
}
