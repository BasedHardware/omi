import Foundation

extension APIClient {
  /// Flags the Omi flag store owns for this account. Missing keys use caller defaults.
  func clientFlags() async throws -> [OmiFlag] {
    let response: OmiAPI.ClientFlagsResponse = try await get(
      "v1/flags", queryItems: [URLQueryItem(name: "surface", value: "macos")])
    return try Self.availableFlags(response)
  }

  static func availableFlags(_ response: OmiAPI.ClientFlagsResponse) throws -> [OmiFlag] {
    guard response.version != nil else { throw URLError(.resourceUnavailable) }
    return response.flags.map {
      OmiFlag(key: $0.key, enabled: $0.enabled, variant: $0.variant, payloadJson: $0.payloadJson)
    }
  }
}
