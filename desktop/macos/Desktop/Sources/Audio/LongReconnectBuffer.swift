/// Kill switch for the long live-audio reconnect buffer, read from Omi's flag store only.
/// Unset or unknown keeps it on; true restores the 120 s buffer, the unpaced replay and
/// the reconnect budget reset on every open.
enum LongReconnectBuffer {
  static let killSwitchFlag = "desktop_long_reconnect_buffer_kill"

  static var isEnabled: Bool { isEnabled(flag: OmiFlagStore.shared.flag(killSwitchFlag)) }

  static func isEnabled(flag: OmiFlag?) -> Bool { flag?.enabled != true }
}
