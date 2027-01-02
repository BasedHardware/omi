import Foundation
import WatchConnectivity
import AVFoundation
import Flutter

class RecorderHostApiImpl: WatchRecorderHostAPI {
    let session: WCSession
    weak var flutterWatchAPI: WatchRecorderFlutterAPI?
    private var lastApplicationContext: [String: Any]?
    private var lastWatchInfoRequest: Date?

    init(session: WCSession = .default, flutterWatchAPI: WatchRecorderFlutterAPI? = nil) {
        self.session = session
        self.flutterWatchAPI = flutterWatchAPI
    }

    /// Activated with no paired watch app. Queued transfers would wake the
    /// phone later to deliver them. A session that is not activated yet is
    /// left alone so a command issued during activation is not dropped.
    private func suppressWatchTraffic() -> Bool {
        guard session.activationState == .activated else { return false }
        return !WatchSessionWakePolicy.shouldContactWatch(
            activated: true,
            paired: session.isPaired,
            watchAppInstalled: session.isWatchAppInstalled
        )
    }

    /// `supersedingCommand` drops a queued recording command that a newer one replaces.
    func refreshWatchAccountContext(method: String? = nil, supersedingCommand: Bool = false) {
        guard !suppressWatchTraffic() else { return }
        let previous = lastApplicationContext ?? session.applicationContext
        let context = accountContext(method: method, previous: supersedingCommand ? nil : previous)
        // A carried command was already handed to the system. Only a changed context is worth a wake.
        if method == nil, context["method"] != nil, NSDictionary(dictionary: context).isEqual(to: previous) { return }
        pushContext(context)
    }

    private func accountContext(method: String?, previous: [String: Any]?) -> [String: Any] {
        WatchSessionWakePolicy.accountContext(
            owner: UserDefaults.standard.string(forKey: "flutter.uid") ?? "",
            method: method,
            previous: previous
        )
    }

    /// Sends context only when the policy says it would wake the watch for a
    /// new payload. A failed send leaves the remembered context unchanged.
    private func pushContext(_ context: [String: Any]) {
        guard WatchSessionWakePolicy.shouldPushContext(context, previous: lastApplicationContext) else { return }
        do {
            try session.updateApplicationContext(context)
            lastApplicationContext = context
        } catch {
            // Leave the previous context so the next call retries.
        }
    }

    func startRecording() {
        guard !suppressWatchTraffic() else { return }
        refreshWatchAccountContext(supersedingCommand: true)

        if session.isReachable {
            session.sendMessage(["method": "startRecording", "omiOwnerUID": UserDefaults.standard.string(forKey: "flutter.uid") ?? ""], replyHandler: nil, errorHandler: { error in
                self.refreshWatchAccountContext(method: "startRecording")
            })
        } else {
            refreshWatchAccountContext(method: "startRecording")
        }
    }

    func stopRecording() {
        guard !suppressWatchTraffic() else { return }

        if session.isReachable {
            refreshWatchAccountContext(supersedingCommand: true)
            session.sendMessage(["method": "stopRecording"], replyHandler: nil, errorHandler: { error in
                self.refreshWatchAccountContext(method: "stopRecording")
            })
        } else {
            refreshWatchAccountContext(method: "stopRecording")
        }
    }

    func sendAudioData(audioData: FlutterStandardTypedData) {
        guard !suppressWatchTraffic() else { return }
        let data = audioData.data as Data
        session.sendMessage(["method": "sendAudioData", "audioData": data], replyHandler: nil, errorHandler: nil)
    }

    func sendAudioChunk(audioChunk: FlutterStandardTypedData, chunkIndex: Int64, isLast: Bool, sampleRate: Double) {
        guard !suppressWatchTraffic() else { return }
        let data = audioChunk.data as Data
        session.sendMessage([
            "method": "sendAudioChunk",
            "audioChunk": data,
            "chunkIndex": chunkIndex,
            "isLast": isLast,
            "sampleRate": sampleRate
        ], replyHandler: nil, errorHandler: nil)
    }

    func isWatchPaired() -> Bool { session.isPaired }
    func isWatchReachable() -> Bool { session.isReachable }
    func isWatchSessionSupported() -> Bool { WCSession.isSupported() }
    func isWatchAppInstalled() -> Bool { session.isWatchAppInstalled }

    func requestWatchMicrophonePermission() {
        guard !suppressWatchTraffic() else { return }
        // The watch handles this method from a message, not from application
        // context. The context fallback never replaces a queued recording
        // command, and the next account refresh replaces it because the
        // dictionaries differ.
        let fallback = {
            let context = self.accountContext(
                method: "requestMicrophonePermission",
                previous: self.lastApplicationContext ?? self.session.applicationContext
            )
            if context["method"] as? String == "requestMicrophonePermission" { self.pushContext(context) }
        }
        if session.isReachable {
            session.sendMessage(["method": "requestMicrophonePermission"], replyHandler: nil, errorHandler: { error in
                fallback()
            })
        } else {
            fallback()
        }
    }

    func requestMainAppMicrophonePermission() {
        let audioSession = AVAudioSession.sharedInstance()
        let permissionStatus = audioSession.recordPermission

        switch permissionStatus {
        case .granted:
            DispatchQueue.main.async {
                self.flutterWatchAPI?.onMainAppMicrophonePermissionResult(granted: true) { _ in
                }
            }
        case .denied:
            DispatchQueue.main.async {
                self.flutterWatchAPI?.onMainAppMicrophonePermissionResult(granted: false) { _ in
                }
            }
        case .undetermined:
            audioSession.requestRecordPermission { [weak self] granted in
                DispatchQueue.main.async {
                    self?.flutterWatchAPI?.onMainAppMicrophonePermissionResult(granted: granted) { _ in
                    }
                }
            }
        @unknown default:
            DispatchQueue.main.async {
                self.flutterWatchAPI?.onMainAppMicrophonePermissionResult(granted: false) { _ in
                }
            }
        }
    }

    func checkMainAppMicrophonePermission() -> Bool {
        let audioSession = AVAudioSession.sharedInstance()
        let hasPermission = audioSession.recordPermission == .granted
        return hasPermission
    }
    
    func getWatchBatteryLevel() -> Double {
        let batteryLevel = UserDefaults.standard.double(forKey: "watch_battery_level")
        return batteryLevel
    }
    
    func getWatchBatteryState() -> Int64 {
        let batteryState = UserDefaults.standard.integer(forKey: "watch_battery_state")
        return Int64(batteryState)
    }
    
    func requestWatchBatteryUpdate() {
        guard !suppressWatchTraffic() else { return }
        // Account context is unchanged on a battery poll. Pushing it anyway
        // wakes the watch on top of the battery request below.
        refreshWatchAccountContext()

        if session.isReachable {
            session.sendMessage(["method": "requestBattery"], replyHandler: nil, errorHandler: { error in
                // Fallback for background/unreachable scenarios
                self.session.transferUserInfo(["method": "requestBattery"])
            })
        } else {
            session.transferUserInfo(["method": "requestBattery"])
        }
    }
    
    func getWatchInfo() -> [String: String] {
        // Get cached watch info from UserDefaults (updated by watch messages)
        let name = UserDefaults.standard.string(forKey: "watch_device_name") ?? "Apple Watch"
        let model = UserDefaults.standard.string(forKey: "watch_device_model") ?? "Unknown"
        let systemVersion = UserDefaults.standard.string(forKey: "watch_system_version") ?? "Unknown"
        let localizedModel = UserDefaults.standard.string(forKey: "watch_localized_model") ?? "Unknown"
        
        let deviceInfo: [String: String] = [
            "name": name,
            "model": model,
            "systemVersion": systemVersion,
            "localizedModel": localizedModel
        ]

        guard !suppressWatchTraffic() else { return deviceInfo }
        refreshWatchAccountContext()
        guard WatchSessionWakePolicy.shouldRequestWatchInfo(lastRequest: lastWatchInfoRequest, now: Date()) else {
            return deviceInfo
        }
        lastWatchInfoRequest = Date()

        // Also request fresh info from watch
        if session.isReachable {
            session.sendMessage(["method": "requestWatchInfo"], replyHandler: nil, errorHandler: { error in
                // Fallback for background/unreachable scenarios
                self.session.transferUserInfo(["method": "requestWatchInfo"])
            })
        } else {
            session.transferUserInfo(["method": "requestWatchInfo"])
        }
        
        return deviceInfo
    }
}


