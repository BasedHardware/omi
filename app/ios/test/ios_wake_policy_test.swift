import Foundation

@main
struct IosWakePolicyTest {
    static func main() {
        testDayWindowCachesUntilMidnight()
        testOutageMemorySkipsRepeatReads()
        testOutagePersistRetriesAfterOneSecond()
        testWidgetReloadSkipsUnchangedValues()
        testWatchContextAndUnpairedGate()
        testWatchContextKeepsQueuedCommand()
        testClearingDevicesForgetsBatteryKeys()
        testCaptureTickToleranceIsCoalescable()
        print("iOS wake policy: assertions passed")
    }

    static func testDayWindowCachesUntilMidnight() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let morning = Date(timeIntervalSince1970: 1_700_000_000)
        let window = OmiLocalDayWindow.covering(morning, cached: nil, calendar: calendar)
        precondition(window != nil)
        let later = OmiLocalDayWindow.covering(morning.addingTimeInterval(3_600), cached: window, calendar: calendar)
        precondition(later == window)
        let next = OmiLocalDayWindow.covering(window!.end, cached: window, calendar: calendar)
        precondition(next?.start == window?.end)
        precondition(next?.startMs != window?.startMs)
    }

    static func testOutageMemorySkipsRepeatReads() {
        var memory = OmiAudioOutageMemory()
        var reads = 0
        let first = memory.start(revision: 1) { reads += 1; return 40 }
        let second = memory.start(revision: 1) { reads += 1; return 99 }
        precondition(first == 40)
        precondition(second == 40)
        precondition(reads == 1)
        let bumped = memory.start(revision: 2) { reads += 1; return 50 }
        precondition(bumped == 50)
        precondition(reads == 2)
        memory.noteCleared(revision: 2)
        let cleared = memory.start(revision: 2) { reads += 1; return 77 }
        precondition(cleared == nil)
        precondition(reads == 2)
    }

    static func testOutagePersistRetriesAfterOneSecond() {
        var gate = OmiOutagePersistGate()
        precondition(gate.allow("device", nowMs: 1_000))
        gate.failed("device", nowMs: 1_000)
        precondition(!gate.allow("device", nowMs: 1_000 + OmiOutagePersistGate.retryIntervalMs - 1))
        precondition(gate.allow("device", nowMs: 1_000 + OmiOutagePersistGate.retryIntervalMs))
        gate.succeeded("device")
        precondition(gate.allow("device", nowMs: 1_001))
    }

    static func testWidgetReloadSkipsUnchangedValues() {
        let suite = "widget-reload-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let info = OmiWidgetReloadPolicy.batteryInfo(
            deviceName: "Omi", batteryLevel: 80, deviceType: "omi", isConnected: true
        )
        precondition(OmiWidgetReloadPolicy.storedBatteryInfo(defaults) == nil)
        precondition(OmiWidgetReloadPolicy.shouldWrite(nil, info))
        defaults.set(info.deviceName, forKey: "widget_device_name")
        defaults.set(info.batteryLevel, forKey: "widget_battery_level")
        defaults.set(info.deviceType, forKey: "widget_device_type")
        defaults.set(info.isConnected, forKey: "widget_is_connected")
        precondition(!OmiWidgetReloadPolicy.shouldWrite(OmiWidgetReloadPolicy.storedBatteryInfo(defaults), info))
        let disconnected = OmiWidgetReloadPolicy.batteryInfo(
            deviceName: "Omi", batteryLevel: 80, deviceType: "omi", isConnected: false
        )
        precondition(OmiWidgetReloadPolicy.shouldWrite(OmiWidgetReloadPolicy.storedBatteryInfo(defaults), disconnected))
        precondition(OmiWidgetReloadPolicy.storedFlag(defaults, key: "widget_is_muted") == nil)
        precondition(OmiWidgetReloadPolicy.shouldWriteFlag(stored: nil, next: false))
        defaults.set(false, forKey: "widget_is_muted")
        precondition(!OmiWidgetReloadPolicy.shouldWriteFlag(
            stored: OmiWidgetReloadPolicy.storedFlag(defaults, key: "widget_is_muted"), next: false
        ))
        precondition(OmiWidgetReloadPolicy.shouldWriteFlag(stored: false, next: true))
        precondition(!OmiWidgetReloadPolicy.shouldWriteDocument(stored: nil, next: nil))
        precondition(OmiWidgetReloadPolicy.shouldWriteDocument(stored: nil, next: "{}"))
        precondition(!OmiWidgetReloadPolicy.shouldWriteDocument(stored: "{}", next: "{}"))
        precondition(OmiWidgetReloadPolicy.batteryWidgetKind == "OmiBatteryWidget")
    }

    static func testWatchContextAndUnpairedGate() {
        let account = ["omiOwnerUID": "user"]
        precondition(WatchSessionWakePolicy.shouldPushContext(account, previous: nil))
        precondition(!WatchSessionWakePolicy.shouldPushContext(account, previous: account))
        let command = ["omiOwnerUID": "user", "method": "startRecording"]
        precondition(WatchSessionWakePolicy.shouldPushContext(command, previous: command))
        precondition(!WatchSessionWakePolicy.shouldContactWatch(activated: true, paired: false, watchAppInstalled: false))
        precondition(!WatchSessionWakePolicy.shouldContactWatch(activated: true, paired: true, watchAppInstalled: false))
        precondition(!WatchSessionWakePolicy.shouldContactWatch(activated: false, paired: true, watchAppInstalled: true))
        precondition(WatchSessionWakePolicy.shouldContactWatch(activated: true, paired: true, watchAppInstalled: true))
        let now = Date(timeIntervalSince1970: 1_700_000_000)
        precondition(WatchSessionWakePolicy.shouldRequestWatchInfo(lastRequest: nil, now: now))
        precondition(!WatchSessionWakePolicy.shouldRequestWatchInfo(
            lastRequest: now.addingTimeInterval(-5), now: now
        ))
        precondition(WatchSessionWakePolicy.shouldRequestWatchInfo(
            lastRequest: now.addingTimeInterval(-WatchSessionWakePolicy.watchInfoRequestMinimumInterval), now: now
        ))
    }

    static func testWatchContextKeepsQueuedCommand() {
        func context(_ owner: String, _ method: String?, _ previous: [String: Any]?) -> [String: String] {
            WatchSessionWakePolicy.accountContext(owner: owner, method: method, previous: previous) as! [String: String]
        }
        for command in ["startRecording", "stopRecording"] {
            let queued = ["omiOwnerUID": "user", "method": command]
            precondition(context("user", nil, queued) == queued)
            precondition(context("user", "requestMicrophonePermission", queued) == queued)
            precondition(context("user", nil, ["omiOwnerUID": "", "method": command]) == queued)
            precondition(context("other", nil, queued) == ["omiOwnerUID": "other"])
            precondition(context("", nil, queued) == ["omiOwnerUID": ""])
        }
        let start = ["omiOwnerUID": "user", "method": "startRecording"]
        precondition(context("user", "stopRecording", start) == ["omiOwnerUID": "user", "method": "stopRecording"])
        precondition(context("user", nil, ["omiOwnerUID": "user", "method": "requestMicrophonePermission"])
            == ["omiOwnerUID": "user"])
        precondition(context("user", "requestMicrophonePermission", [:])
            == ["omiOwnerUID": "user", "method": "requestMicrophonePermission"])
    }

    static func testClearingDevicesForgetsBatteryKeys() {
        let suite = "widget-clear-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        precondition(!OmiWidgetReloadPolicy.clearBatteryInfo(defaults))
        defaults.set("Old pendant", forKey: "widget_device_name")
        defaults.set(80, forKey: "widget_battery_level")
        defaults.set(true, forKey: "widget_is_connected")
        defaults.set(Date(), forKey: "widget_last_updated")
        precondition(OmiWidgetReloadPolicy.clearBatteryInfo(defaults))
        precondition(defaults.object(forKey: "widget_device_name") == nil)
        precondition(defaults.object(forKey: "widget_is_connected") == nil)
        precondition(defaults.object(forKey: "widget_last_updated") == nil)
        precondition(OmiWidgetReloadPolicy.storedBatteryInfo(defaults) == nil)
    }

    static func testCaptureTickToleranceIsCoalescable() {
        precondition(OmiBleEnergyPolicy.captureHealthTickInterval == 5)
        precondition(OmiBleEnergyPolicy.captureHealthTickTolerance == 1)
        precondition(OmiBleEnergyPolicy.captureHealthTickTolerance < OmiBleEnergyPolicy.captureHealthTickInterval)
    }
}
