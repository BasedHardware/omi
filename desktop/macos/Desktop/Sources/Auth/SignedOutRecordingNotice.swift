import Foundation
@preconcurrency import UserNotifications

/// Says that Omi is signed out while recording is switched on.
///
/// An expired or revoked session leaves a running recording on this Mac on purpose, and after a
/// restart nothing records at all. Only the main window asks for a new sign-in, and it is usually
/// closed. A sign-out the person chose never notifies.
@MainActor
final class SignedOutRecordingNotice {
  static let shared = SignedOutRecordingNotice()

  static let assistantID = "signed_out_recording"
  /// One fixed ID, so a repeated notice replaces the one still in Notification Center.
  nonisolated static let notificationID = UUID(
    uuid: (0x5D, 0x1C, 0x7A, 0x54, 0x1B, 0x0E, 0x4B, 0x52, 0x9A, 0x35, 0x6C, 0x1E, 0x0B, 0x7F, 0x2A, 0x10))
  /// Short enough for the floating bar's card, which cuts off longer lines.
  static let title = "Signed out"
  static let message = "Sign in so Omi can save your recordings."
  static let repeatInterval: TimeInterval = 24 * 60 * 60

  private let defaults: UserDefaults
  private let deliver: @MainActor (_ shown: @escaping () -> Void) -> Void
  private let withdraw: @MainActor () -> Void
  /// A card can still wait in the floating bar's queue when the person signs in again.
  private var wasSent = false

  init(
    defaults: UserDefaults = .standard,
    deliver: @escaping @MainActor (_ shown: @escaping () -> Void) -> Void =
      SignedOutRecordingNotice.deliverNotification,
    withdraw: @escaping @MainActor () -> Void = SignedOutRecordingNotice.withdrawNotification
  ) {
    self.defaults = defaults
    self.deliver = deliver
    self.withdraw = withdraw
  }

  /// Called on every pass of the upload retry timer, which keeps running while signed out. A
  /// notice that could not be shown is tried again on the next pass.
  func check(
    phase: AuthSessionPhase = AuthState.shared.sessionPhase,
    recordingIsOn: Bool = SignedOutRecordingNotice.recordingIsOn,
    now: Date = Date()
  ) {
    let lastShown = defaults.object(forKey: .signedOutRecordingNoticeShownAt) as? Date
    if phase == .authenticated {
      guard lastShown != nil || wasSent else { return }
      wasSent = false
      defaults.removeObject(forKey: .signedOutRecordingNoticeShownAt)
      withdraw()
      return
    }
    guard phase == .needsReauth, recordingIsOn else { return }
    if let lastShown, abs(now.timeIntervalSince(lastShown)) < Self.repeatInterval { return }
    wasSent = true
    deliver { [defaults] in defaults.set(now, forKey: .signedOutRecordingNoticeShownAt) }
  }

  private static var recordingIsOn: Bool {
    recordingIsOn(
      setupFinished: UserDefaults.standard.bool(forKey: .hasCompletedOnboarding),
      mode: AssistantSettings.shared.audioRecordingMode,
      isRecording: AppState.current?.isTranscribing == true)
  }

  /// The recording setting has a value before setup is finished, but nothing records yet.
  static func recordingIsOn(setupFinished: Bool, mode: AssistantSettings.AudioRecordingMode, isRecording: Bool)
    -> Bool
  {
    setupFinished && (mode != .off || isRecording)
  }

  /// The main window shows the sign-in screen for as long as the session is over.
  static func openSignIn() {
    AppDelegate.summonWindowTarget()?.openMainAppWindow()
  }

  /// A banner stays in Notification Center until it is seen. Without macOS permission the
  /// floating bar's own card is the only surface left.
  private static func deliverNotification(shown: @escaping () -> Void) {
    guard let ownerID = RuntimeOwnerIdentity.currentOwnerId() else { return }
    UserNotificationCallbackBridge.authorizationStatus { status in
      let isAllowed = NotificationPermissionPolicy.isGranted(status)
      // Neither macOS nor the bar may show it: don't report a dropped notification every minute.
      guard
        isAllowed
          || FloatingBarNotificationPreviewPolicy.shouldShowInBarPreview(
            previewsEnabled: ShortcutSettings.shared.floatingBarNotificationPreviewsEnabled,
            floatingBarEnabled: FloatingControlBarManager.shared.isEnabled, deliverSystemBanner: false)
      else { return }
      NotificationService.shared.sendNotification(
        ownerID: ownerID,
        title: title,
        message: message,
        assistantId: assistantID,
        sound: .none,
        action: .openSignIn,
        deliveryMode: isAllowed ? .systemBannerOnly : .standard,
        respectFrequency: false,
        onPresented: shown,
        notificationID: notificationID)
    }
  }

  private static func withdrawNotification() {
    UNUserNotificationCenter.current().removeDeliveredNotifications(
      withIdentifiers: [notificationID.uuidString])
    FloatingControlBarManager.shared.withdrawNotification(notificationID)
  }
}
