import Foundation

extension AuthService {
  /// The provider's error code from a failed auth response, for a log line that never carries the body.
  /// Only known provider codes are diagnostic. Even a single word may be a name.
  nonisolated static func authErrorCodeForLog(_ data: Data) -> String {
    guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return "not_json" }
    let message = (json["error"] as? [String: Any])?["message"] as? String ?? json["error"] as? String
    // Firebase appends free text after the code: "INVALID_IDP_RESPONSE : <detail>".
    guard let code = message?.split(separator: " ").first else { return "unrecognized" }
    switch code {
    case "TOKEN_EXPIRED", "INVALID_REFRESH_TOKEN", "USER_DISABLED", "USER_NOT_FOUND",
      "INVALID_IDP_RESPONSE", "INVALID_CUSTOM_TOKEN", "CREDENTIAL_MISMATCH",
      "INVALID_LOGIN_CREDENTIALS", "TOO_MANY_ATTEMPTS_TRY_LATER", "invalid_grant":
      return String(code)
    default:
      return "unrecognized"
    }
  }

  nonisolated static func authFailureForLog(status: Int, data: Data) -> String {
    let code = authErrorCodeForLog(data)
    let statusText = "HTTP \(status)"
    return code == "not_json" || code == "unrecognized" ? statusText : "\(statusText): \(code)"
  }
}
