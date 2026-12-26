import Foundation

/// The notification settings change the server has not confirmed yet, together
/// with the account that made it. It is sent only while that account is signed in.
@MainActor
extension NotificationService {
  /// The account a pending change belongs to. Absent when nobody was signed in,
  /// until the first account that signs in adopts it.
  private static let settingsPendingSyncOwnerDefaultsKey = "notification_settings_pending_sync_owner"

  @discardableResult
  static func beginNotificationSettingsSync(defaults: UserDefaults = .standard) -> Int {
    let revision = defaults.integer(forKey: settingsSyncRevisionDefaultsKey) &+ 1
    defaults.set(revision, forKey: settingsSyncRevisionDefaultsKey)
    defaults.set(true, forKey: settingsPendingSyncDefaultsKey)
    defaults.set(RuntimeOwnerIdentity.currentOwnerId(), forKey: settingsPendingSyncOwnerDefaultsKey)
    return revision
  }

  /// A change without a recorded account belongs to the one this launch opens
  /// with, or else to the first one that signs in.
  static func adoptPendingNotificationSettingsSync(defaults: UserDefaults = .standard) {
    guard defaults.string(forKey: settingsPendingSyncOwnerDefaultsKey) == nil else { return }
    defaults.set(RuntimeOwnerIdentity.currentOwnerId(), forKey: settingsPendingSyncOwnerDefaultsKey)
  }

  /// The local pair now mirrors the signed-in account, so nothing older is left to send.
  static func discardPendingNotificationSettingsSync(defaults: UserDefaults = .standard) {
    defaults.set(false, forKey: settingsPendingSyncDefaultsKey)
  }

  static func completeNotificationSettingsSync(
    revision: Int,
    defaults: UserDefaults = .standard
  ) {
    guard defaults.integer(forKey: settingsSyncRevisionDefaultsKey) == revision else { return }
    defaults.set(false, forKey: settingsPendingSyncDefaultsKey)
  }

  /// Whether the signed-in account has a change the server has not confirmed.
  static func hasPendingNotificationSettingsSync(defaults: UserDefaults = .standard) -> Bool {
    guard defaults.bool(forKey: settingsPendingSyncDefaultsKey) else { return false }
    let owner = defaults.string(forKey: settingsPendingSyncOwnerDefaultsKey)
    return owner == nil || owner == RuntimeOwnerIdentity.currentOwnerId()
  }
}
