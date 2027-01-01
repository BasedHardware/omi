import CoreHaptics
import Flutter
import UIKit

/// Native haptic engine backing `OmiHaptics` (`com.omi/haptics`).
///
/// Exposes Apple's native `UINotificationFeedbackGenerator` (double-tap success, warning, error),
/// `UIImpactFeedbackGenerator` (`.soft`, `.light`, `.rigid`, `.medium`, `.heavy`),
/// `UISelectionFeedbackGenerator`, and a `CoreHaptics` 3-beat rising crescendo (`celebration`).
///
/// Core Haptics runs with `playsHapticsOnly = true` and `isAutoShutdownEnabled = true` so it never
/// touches Omi's active `AVAudioSession` or drains idle battery.
final class OmiHapticsPlugin {
  private static let channelName = "com.omi/haptics"
  private static var shared: OmiHapticsPlugin?

  private let selectionGenerator = UISelectionFeedbackGenerator()
  private let softGenerator = UIImpactFeedbackGenerator(style: .soft)
  private let lightGenerator = UIImpactFeedbackGenerator(style: .light)
  private let rigidGenerator = UIImpactFeedbackGenerator(style: .rigid)
  private let mediumGenerator = UIImpactFeedbackGenerator(style: .medium)
  private let heavyGenerator = UIImpactFeedbackGenerator(style: .heavy)
  private let notificationGenerator = UINotificationFeedbackGenerator()

  private var hapticEngine: CHHapticEngine?
  private var engineNeedsStart = true

  static func register(messenger: FlutterBinaryMessenger) {
    let instance = OmiHapticsPlugin()
    shared = instance
    FlutterMethodChannel(name: channelName, binaryMessenger: messenger).setMethodCallHandler { [weak instance] call, result in
      guard let instance else {
        result(nil)
        return
      }
      if instance.handle(method: call.method) {
        result(nil)
      } else {
        result(FlutterMethodNotImplemented)
      }
    }
  }

  private func handle(method: String) -> Bool {
    let action: () -> Void
    switch method {
    case "selection":
      action = { [weak self] in
        self?.selectionGenerator.prepare()
        self?.selectionGenerator.selectionChanged()
      }
    case "soft":
      action = { [weak self] in
        self?.softGenerator.prepare()
        self?.softGenerator.impactOccurred()
      }
    case "light":
      action = { [weak self] in
        self?.lightGenerator.prepare()
        self?.lightGenerator.impactOccurred()
      }
    case "rigid":
      action = { [weak self] in
        self?.rigidGenerator.prepare()
        self?.rigidGenerator.impactOccurred()
      }
    case "medium":
      action = { [weak self] in
        self?.mediumGenerator.prepare()
        self?.mediumGenerator.impactOccurred()
      }
    case "heavy":
      action = { [weak self] in
        self?.heavyGenerator.prepare()
        self?.heavyGenerator.impactOccurred()
      }
    case "success":
      action = { [weak self] in
        self?.notificationGenerator.prepare()
        self?.notificationGenerator.notificationOccurred(.success)
      }
    case "warning":
      action = { [weak self] in
        self?.notificationGenerator.prepare()
        self?.notificationGenerator.notificationOccurred(.warning)
      }
    case "error":
      action = { [weak self] in
        self?.notificationGenerator.prepare()
        self?.notificationGenerator.notificationOccurred(.error)
      }
    case "celebration":
      action = { [weak self] in
        self?.playCelebration()
      }
    default:
      return false
    }

    if Thread.isMainThread {
      action()
    } else {
      DispatchQueue.main.async(execute: action)
    }
    return true
  }

  /// 3-beat rising tactile crescendo (~260 ms) for onboarding finish and major completions.
  private func playCelebration() {
    guard CHHapticEngine.capabilitiesForHardware().supportsHaptics else {
      notificationGenerator.prepare()
      notificationGenerator.notificationOccurred(.success)
      return
    }
    do {
      let engine = try ensureEngine()
      let events: [CHHapticEvent] = [
        CHHapticEvent(
          eventType: .hapticTransient,
          parameters: [
            CHHapticEventParameter(parameterID: .hapticIntensity, value: 0.45),
            CHHapticEventParameter(parameterID: .hapticSharpness, value: 0.35),
          ],
          relativeTime: 0.0
        ),
        CHHapticEvent(
          eventType: .hapticTransient,
          parameters: [
            CHHapticEventParameter(parameterID: .hapticIntensity, value: 0.75),
            CHHapticEventParameter(parameterID: .hapticSharpness, value: 0.58),
          ],
          relativeTime: 0.09
        ),
        CHHapticEvent(
          eventType: .hapticTransient,
          parameters: [
            CHHapticEventParameter(parameterID: .hapticIntensity, value: 1.0),
            CHHapticEventParameter(parameterID: .hapticSharpness, value: 0.85),
          ],
          relativeTime: 0.19
        ),
        CHHapticEvent(
          eventType: .hapticContinuous,
          parameters: [
            CHHapticEventParameter(parameterID: .hapticIntensity, value: 0.40),
            CHHapticEventParameter(parameterID: .hapticSharpness, value: 0.25),
          ],
          relativeTime: 0.19,
          duration: 0.07
        ),
      ]
      let pattern = try CHHapticPattern(events: events, parameters: [])
      let player = try engine.makePlayer(with: pattern)
      try player.start(atTime: CHHapticTimeImmediate)
    } catch {
      engineNeedsStart = true
      notificationGenerator.prepare()
      notificationGenerator.notificationOccurred(.success)
    }
  }

  private func ensureEngine() throws -> CHHapticEngine {
    if let existing = hapticEngine {
      if engineNeedsStart {
        try existing.start()
        engineNeedsStart = false
      }
      return existing
    }
    let engine = try CHHapticEngine()
    engine.playsHapticsOnly = true
    engine.isAutoShutdownEnabled = true
    engine.stoppedHandler = { [weak self] _ in
      self?.engineNeedsStart = true
    }
    engine.resetHandler = { [weak self] in
      self?.engineNeedsStart = true
    }
    try engine.start()
    hapticEngine = engine
    engineNeedsStart = false
    return engine
  }
}
