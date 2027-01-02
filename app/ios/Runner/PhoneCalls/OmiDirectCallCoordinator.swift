import Foundation
import AVFoundation

/// Call coordinator for regions where CallKit is restricted (e.g., China).
/// Manages AVAudioSession directly without CallKit — no system call UI,
/// no Phone.app recents, no green status bar.
final class OmiDirectCallCoordinator: OmiCallCoordinatorProtocol {

    var onAudioSessionActivated: (() -> Void)?
    var onAudioSessionDeactivated: (() -> Void)?
    var onSystemEndCall: (() -> Void)?
    var onSystemToggleMute: ((Bool) -> Void)?
    var onProviderReset: (() -> Void)?

    // Without CallKit nothing else reports Siri, alarm or system-call interruptions.
    private var interruptionObserver: NSObjectProtocol?
    private var activeCallUUID: UUID?
    // Bumped whenever the observer changes: removeObserver does not cancel a
    // callback already queued on the main queue.
    private var observerGeneration: UInt64 = 0

    deinit {
        removeInterruptionObserver()
    }

    func startCall(uuid: UUID, phoneNumber: String, contactName: String?,
                   completion: @escaping (Result<Void, Error>) -> Void) {
        print("OmiDirectCallCoordinator: starting call to \(phoneNumber) (no CallKit)")

        // Configure audio session directly
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(
                .playAndRecord,
                mode: .voiceChat,
                options: [.allowBluetooth, .allowBluetoothA2DP]
            )
            try session.setPreferredSampleRate(48000)
            try session.setPreferredIOBufferDuration(0.020)
            try session.setActive(true)
        } catch {
            print("OmiDirectCallCoordinator: audio session setup failed: \(error)")
            completion(.failure(error))
            return
        }

        print("OmiDirectCallCoordinator: audio session activated")
        observeInterruptions(for: uuid)
        completion(.success(()))

        DispatchQueue.main.async { [weak self] in
            self?.onAudioSessionActivated?()
        }
    }

    func endCall(uuid: UUID, completion: @escaping (Result<Void, Error>) -> Void) {
        print("OmiDirectCallCoordinator: ending call (no CallKit)")
        // A stale end request must not tear down a newer call.
        if activeCallUUID == nil || activeCallUUID == uuid {
            stopObservingCall()
            deactivateSession()
        }

        completion(.success(()))
    }

    func reportCallConnected(uuid: UUID) {
        // No-op: no system to report to without CallKit
    }

    func reportCallEnded(uuid: UUID, failed: Bool) {
        // No system to report to without CallKit. A remote hang-up never reaches
        // endCall, so stop observing here too.
        guard activeCallUUID == uuid else { return }
        stopObservingCall()
        if failed { deactivateSession() }
    }

    private func deactivateSession() {
        do {
            try AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        } catch {
            print("OmiDirectCallCoordinator: audio session deactivation error: \(error)")
        }

        DispatchQueue.main.async { [weak self] in
            self?.onAudioSessionDeactivated?()
        }
    }

    // MARK: - Interruptions

    private func observeInterruptions(for callUUID: UUID) {
        stopObservingCall()
        activeCallUUID = callUUID
        let generation = observerGeneration
        interruptionObserver = NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification,
            object: AVAudioSession.sharedInstance(),
            queue: .main
        ) { [weak self] notification in
            guard let self, self.observerGeneration == generation, self.activeCallUUID == callUUID else { return }
            self.handleInterruption(notification)
        }
    }

    private func stopObservingCall() {
        activeCallUUID = nil
        observerGeneration &+= 1
        removeInterruptionObserver()
    }

    private func removeInterruptionObserver() {
        guard let observer = interruptionObserver else { return }
        NotificationCenter.default.removeObserver(observer)
        interruptionObserver = nil
    }

    private func handleInterruption(_ notification: Notification) {
        guard let rawType = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
              let type = AVAudioSession.InterruptionType(rawValue: rawType) else { return }

        switch type {
        case .began:
            // Same as CallKit's didDeactivate: stops the audio unit, keeps the call.
            onAudioSessionDeactivated?()
        case .ended:
            let rawOptions = notification.userInfo?[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0
            guard AVAudioSession.InterruptionOptions(rawValue: rawOptions).contains(.shouldResume) else { return }
            do {
                try AVAudioSession.sharedInstance().setActive(true)
            } catch {
                print("OmiDirectCallCoordinator: reactivation after interruption failed: \(error)")
                return
            }
            onAudioSessionActivated?()
        @unknown default:
            break
        }
    }
}
