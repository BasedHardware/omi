import CoreBluetooth
import Foundation

/// Pure resource-use policy shared by the native BLE manager and its tests.
enum OmiBleEnergyPolicy {
    static let batteryHistoryBucketMs: Int64 = 6 * 60 * 1_000
    static let batteryHistoryHeartbeatMs: Int64 = 60 * 60 * 1_000

    static func audioBackgroundWindowEnabled(in defaults: UserDefaults = .standard) -> Bool {
        defaults.object(forKey: "bleAudioBackgroundWindowEnabled") as? Bool ?? true
    }

    /// UserDefaults accepts property-list values only. Unknown charging state
    /// is omitted until the device reports it.
    static func batteryHistoryEntry(timestampMs: Int64, level: Int, charging: Bool?) -> [String: Any] {
        var entry: [String: Any] = ["ts": timestampMs, "level": level]
        if let charging { entry["charging"] = charging }
        return entry
    }

    /// Backfill the newest battery point's charging flag, but only when that
    /// point is recent: stamping the state observed now onto a hours-old
    /// sample would mislabel historical battery data.
    static let batteryBackfillMaxAgeMs: Int64 = 15 * 60 * 1_000

    static func backfillLatestBatteryCharging(
        _ history: [[String: Any]], charging: Bool, nowMs: Int64
    ) -> [[String: Any]]? {
        guard let latest = history.last, latest["charging"] == nil else { return nil }
        guard let ts = latest["ts"] as? Int64, nowMs - ts <= batteryBackfillMaxAgeMs else { return nil }
        var updated = history
        updated[updated.count - 1]["charging"] = charging
        return updated
    }

    static func shouldPersistBatteryReading(
        previousLevel: Int?,
        previousTimestampMs: Int64?,
        level: Int,
        nowMs: Int64,
        chargingChanged: Bool = false
    ) -> Bool {
        guard let previousLevel, let previousTimestampMs else { return true }
        if chargingChanged || nowMs < previousTimestampMs { return true }
        // Keep at most one level change per bucket (1,680/week), without throttling live BLE.
        if level != previousLevel { return nowMs / batteryHistoryBucketMs != previousTimestampMs / batteryHistoryBucketMs }
        return nowMs - previousTimestampMs >= batteryHistoryHeartbeatMs
    }
}

/// Pure decoder for the append-only Omi Diagnostics GATT value.
enum OmiBleFirmwareDiagnostics {
    static func parse(_ data: Data, timestampMs: Int64) -> [String: Any]? {
        guard data.count >= 25, data[0] != 0 else { return nil }
        func u32(_ offset: Int) -> UInt32 {
            UInt32(data[offset]) | (UInt32(data[offset + 1]) << 8) |
                (UInt32(data[offset + 2]) << 16) | (UInt32(data[offset + 3]) << 24)
        }
        let reset = u32(1)
        let flags: [String] = [
            "RESET_PIN", "RESET_SOFTWARE", "RESET_BROWNOUT", "RESET_POR",
            "RESET_WATCHDOG", "RESET_DEBUG", "RESET_SECURITY", "RESET_LOW_POWER_WAKE",
            "RESET_CPU_LOCKUP", "RESET_PARITY", "RESET_PLL", "RESET_CLOCK", "RESET_HARDWARE",
            "RESET_USER", "RESET_TEMPERATURE", "RESET_BOOTLOADER", "RESET_FLASH",
        ]
        let names = reset == UInt32.max ? [] : flags.enumerated().compactMap { bit, name in
            reset & (UInt32(1) << bit) != 0 ? name : nil
        }
        let battery = Int(data[9]) | (Int(data[10]) << 8)
        var result: [String: Any] = [
            "ts": timestampMs, "version": Int(data[0]),
            "reset_cause_names": names,
            "uptime_s": u32(5),
        ]
        if reset != UInt32.max { result["reset_cause_raw"] = NSNumber(value: reset) }
        if battery != 0xffff { result["battery_mv"] = NSNumber(value: battery) }
        if data[11] != 0xff { result["charging"] = NSNumber(value: data[11] == 1) }
        for (key, offset) in [("mic_overrun_count", 13), ("ble_tx_drop_count", 17), ("storage_error_count", 21)] {
            let value = u32(offset)
            if value != UInt32.max { result[key] = NSNumber(value: value) }
        }
        if data.count >= 30 {
            for (key, offset) in [("last_off_charger_mv", 25), ("charge_pin_edges", 27)] {
                let value = Int(data[offset]) | (Int(data[offset + 1]) << 8)
                if value != 0xffff { result[key] = NSNumber(value: value) }
            }
            if data[29] == 0 || data[29] == 1 { result["soc_frozen"] = NSNumber(value: data[29] == 1) }
        }
        if data.count >= 38 {
            for (key, offset) in [("conn_interval", 30), ("conn_latency", 32), ("conn_timeout", 34)] {
                let value = Int(data[offset]) | (Int(data[offset + 1]) << 8)
                if value != 0xffff { result[key] = NSNumber(value: value) }
            }
            for (key, offset) in [("tx_phy", 36), ("rx_phy", 37)] {
                if data[offset] != 0xff { result[key] = NSNumber(value: data[offset]) }
            }
        }
        return result
    }
}

enum OmiBleRssiDiagnostics {
    static func trend(samples: [(ts: Int64, rssi: Int64)], nowMs: Int64) -> String {
        let recent = samples.filter { $0.ts >= nowMs - 15_000 }
        if recent.isEmpty { return "gap" }
        if recent.count < 2 { return "unknown" }
        let third = max(1, recent.count / 3)
        let oldest = recent.prefix(third).map { $0.rssi }.reduce(0, +) / Int64(third)
        let newest = recent.suffix(third).map { $0.rssi }.reduce(0, +) / Int64(third)
        return oldest - newest >= 10 ? "fading" : "sudden"
    }

    static func ageMs(samples: [(ts: Int64, rssi: Int64)], nowMs: Int64) -> Int64 {
        samples.last.map { max(0, nowMs - $0.ts) } ?? -1
    }
}

/// Attributes one recovery interval to the event that started it.
struct OmiBleReconnectDiagnostics {
    private var pendingTimestampMs: Int64?

    mutating func recordEvent(timestampMs: Int64, eventType: String, isManual: Bool) {
        if isManual {
            pendingTimestampMs = nil
            return
        }
        // Failed retry attempts belong to the outstanding loss. A newly lost
        // physical link starts its own interval instead of inheriting an old one.
        if eventType == "disconnect" || pendingTimestampMs == nil {
            pendingTimestampMs = timestampMs
        }
    }

    mutating func recovered(atMs: Int64, hadConnection: Bool) -> (eventTimestampMs: Int64, durationMs: Int64)? {
        guard let timestamp = pendingTimestampMs else { return nil }
        pendingTimestampMs = nil
        guard hadConnection else { return nil }
        return (timestamp, max(0, atMs - timestamp))
    }

    /// Legacy audio-recovery stamps are not BLE disconnects.
    static func eventType(_ entry: [String: Any]) -> String {
        if let type = entry["eventType"] as? String { return type }
        // Older iOS audio-recovery stamps have no BLE event metadata.
        return entry["lostAudioResolvedAt"] != nil && entry["reasonCode"] == nil ? "audio_recovered" : "disconnect"
    }

    /// The event row timestamp is the reconnect-matching key.
    static func eventTimestamp(_ entry: [String: Any]) -> Int64 {
        entry["timestamp"] as? Int64 ?? 0
    }

    /// Age of one disconnect-history row. A resolved lost-audio row stays until
    /// the later of its start and `lostAudioResolvedAt` leaves the window, so
    /// Dart can import a recovery whose outage began earlier. Unresolved rows
    /// keep the start timestamp, which is also the reconnect-matching key.
    static func retentionTimestamp(_ entry: [String: Any]) -> Int64 {
        let start = entry["timestamp"] as? Int64 ?? 0
        guard let resolvedAt = entry["lostAudioResolvedAt"] as? Int64 else { return start }
        return max(start, resolvedAt)
    }

    func retainedHistory<T>(
        _ history: [T], nowMs: Int64, retentionMs: Int64, limit: Int, timestampOf: (T) -> Int64
    ) -> [T] {
        let recent = history.filter { timestampOf($0) >= nowMs - retentionMs }
        // Keep one unresolved outage through count truncation, while respecting
        // both age retention and the ring's total entry limit.
        if limit > 0, let pending = recent.lastIndex(where: { timestampOf($0) == pendingTimestampMs }),
           pending < recent.count - limit {
            return [recent[pending]] + recent.suffix(limit - 1)
        }
        return Array(recent.suffix(limit))
    }

    mutating func backfilledHistory<T>(
        _ history: [T], nowMs: Int64, hadConnection: Bool,
        timestampOf: (T) -> Int64, resolvedAtOf: (T) -> Int64?,
        onLookupMiss: (Int64) -> Void, withDuration: (T, Int64) -> T
    ) -> [T]? {
        guard let recovery = recovered(atMs: nowMs, hadConnection: hadConnection) else { return nil }
        guard let index = history.lastIndex(where: { timestampOf($0) == recovery.eventTimestampMs }) else {
            onLookupMiss(recovery.eventTimestampMs)
            return nil
        }
        var result = history
        let duration = resolvedAtOf(history[index]).map { max(0, $0 - recovery.eventTimestampMs) } ?? recovery.durationMs
        result[index] = withDuration(history[index], duration)
        return result
    }
}

/// Metadata only: firmware READ_BEGIN (0x05) through DONE (0x04, including STOP).
/// Uses monotonic time, never retains notification bodies, and never grants custody.
/// An unobserved/restored link stays unknown until a protocol boundary is seen.
final class OmiRingReadDiagnostics {
    static let characteristic = "30295781-4301-eabd-2904-2849adfeae43"
    private static let secondsPerTick: Double = {
        var timebase = mach_timebase_info_data_t()
        mach_timebase_info(&timebase)
        return Double(timebase.numer) / Double(timebase.denom) / 1_000_000_000
    }()

    /// Like Android elapsedRealtime, this clock advances during system sleep.
    static func now() -> TimeInterval { Double(mach_continuous_time()) * secondsPerTick }
    private var known = Set<String>()
    private var pending: [String: Data] = [:]
    private var beganAt: [String: TimeInterval] = [:]

    func connected(_ uuid: String) {
        known.insert(uuid)
        pending.removeValue(forKey: uuid)
        beganAt.removeValue(forKey: uuid)
    }

    /// Legacy file data shares this characteristic and can start with 0x05.
    /// Only ring READ writes (0x11 + u64 seq, optionally u32 count) arm BEGIN.
    func requested(_ uuid: String, characteristic: String, data: Data) {
        guard characteristic.lowercased() == Self.characteristic, data.first == 0x11 else { return }
        if data.count == 9 || data.count == 13 { pending[uuid] = Data(data.dropFirst().prefix(8)) }
        else { pending.removeValue(forKey: uuid) }
    }

    func rejected(_ uuid: String, characteristic: String, data: Data) {
        guard characteristic.lowercased() == Self.characteristic,
              data.first == 0x11, data.count == 9 || data.count == 13,
              pending[uuid] == Data(data.dropFirst().prefix(8)) else { return }
        pending.removeValue(forKey: uuid)
    }

    func received(_ uuid: String, characteristic: String, data: Data, now: TimeInterval) {
        guard characteristic.lowercased() == Self.characteristic else { return }
        if data.count >= 13, data.first == 0x05,
           pending[uuid] == Data(data.dropFirst().prefix(8)) {
            pending.removeValue(forKey: uuid)
            known.insert(uuid)
            beganAt[uuid] = now
        } else if data.count >= 10, data.first == 0x04,
                  pending[uuid] != nil || beganAt[uuid] != nil {
            connected(uuid)
        }
    }

    /// Consume before link teardown; a later reconnect starts a new observation.
    func disconnected(_ uuid: String, now: TimeInterval) -> [String: Any] {
        let began = beganAt.removeValue(forKey: uuid)
        pending.removeValue(forKey: uuid)
        guard known.remove(uuid) != nil else { return [:] }
        var fields: [String: Any] = ["ring_read_active": began != nil]
        if let began {
            fields["ring_read_age_ms"] = Int64(max(0, (now - began) * 1000).rounded(.down))
        }
        return fields
    }
}

/// The central, Pigeon handlers and timer callbacks all run on the main queue.
final class OmiBleAudioBatches<Link: AnyObject> {
    struct Stream: Hashable {
        let service: String
        let characteristic: String
    }

    private struct Batch {
        let token: UUID
        let cancel: () -> Void
        var values: [Data]
    }

    private struct Connection {
        let link: Link
        var batches: [Stream: Batch] = [:]
    }

    private var connections: [String: Connection] = [:]
    private var isBackground = false
    private let schedule: (TimeInterval, @escaping () -> Void) -> () -> Void
    private let send: (String, Stream, [Data]) -> Void

    init(schedule: @escaping (TimeInterval, @escaping () -> Void) -> () -> Void,
         send: @escaping (String, Stream, [Data]) -> Void) {
        self.schedule = schedule
        self.send = send
    }

    func setBackground(_ enabled: Bool) {
        isBackground = enabled
        flushAll()
    }

    func begin(_ uuid: String, link: Link) {
        end(uuid)
        connections[uuid] = Connection(link: link)
    }

    func append(_ uuid: String, link: Link, stream: Stream, value: Data) {
        guard connections[uuid]?.link === link else { return }
        if connections[uuid]?.batches[stream] == nil {
            let token = UUID()
            let cancel = schedule(isBackground ? 1.0 : 0.2) { [weak self] in
                guard let self, self.connections[uuid]?.batches[stream]?.token == token else { return }
                self.flush(uuid, stream: stream)
            }
            connections[uuid]?.batches[stream] = Batch(token: token, cancel: cancel, values: [])
        }
        connections[uuid]?.batches[stream]?.values.append(value)
        if connections[uuid]?.batches[stream]?.values.count == (isBackground ? 64 : 12) {
            flush(uuid, stream: stream)
        }
    }

    func flush(_ uuid: String, stream: Stream) {
        guard let batch = connections[uuid]?.batches.removeValue(forKey: stream) else { return }
        deliver(uuid, stream, batch)
    }

    func flush(_ uuid: String) {
        guard let streams = connections[uuid]?.batches.keys else { return }
        for stream in streams { flush(uuid, stream: stream) }
    }

    func flushAll() {
        for uuid in Array(connections.keys) { flush(uuid) }
    }

    func end(_ uuid: String) {
        guard let connection = connections.removeValue(forKey: uuid) else { return }
        for (stream, batch) in connection.batches { deliver(uuid, stream, batch) }
    }

    private func deliver(_ uuid: String, _ stream: Stream, _ batch: Batch) {
        batch.cancel()
        send(uuid, stream, batch.values)
    }
}

/// Normalize CoreBluetooth's short UUIDs to the full strings used by Dart.
func fullUuidString(_ uuid: CBUUID) -> String {
    switch uuid.data.count {
    case 2: return "0000\(uuid.uuidString)-0000-1000-8000-00805F9B34FB".lowercased()
    case 4: return "\(uuid.uuidString)-0000-1000-8000-00805F9B34FB".lowercased()
    default: return uuid.uuidString.lowercased()
    }
}

func findBleCharacteristic(in services: [CBService]?, service: CBUUID, characteristic: CBUUID) -> CBCharacteristic? {
    services?.first(where: { $0.uuid == service })?.characteristics?.first(where: { $0.uuid == characteristic })
}

/// Main-queue cache. Retaining the characteristic keeps its identity unique
/// until rediscovery or cleanup invalidates the route.
final class OmiBleNotificationRoutes {
    struct Route {
        fileprivate let link: CBPeripheral
        fileprivate let characteristic: CBCharacteristic
        let uuid: String
        let stream: OmiBleAudioBatches<CBPeripheral>.Stream
        let key: String
        let isAudio: Bool
        let isCurrentOmiAudio: Bool
    }

    private var routes: [ObjectIdentifier: Route] = [:]

    func route(
        for characteristic: CBCharacteristic, link: CBPeripheral, liveAudio: Set<CBUUID>, omiAudio: CBUUID,
        peripherals: [String: CBPeripheral], discoveredServices: [String: [CBService]]
    ) -> Route? {
        let id = ObjectIdentifier(characteristic)
        if let route = routes[id], route.link === link {
            return peripherals[route.uuid] === link ? route : nil
        }
        let uuid = link.identifier.uuidString
        guard peripherals[uuid] === link, let service = characteristic.service else { return nil }
        let serviceUuid = fullUuidString(service.uuid)
        let charUuid = fullUuidString(characteristic.uuid)
        let route = Route(
            link: link, characteristic: characteristic, uuid: uuid,
            stream: .init(service: serviceUuid, characteristic: charUuid),
            key: "\(uuid):\(serviceUuid):\(charUuid)".lowercased(),
            isAudio: liveAudio.contains(characteristic.uuid),
            isCurrentOmiAudio: characteristic.uuid == omiAudio &&
                findBleCharacteristic(in: discoveredServices[uuid], service: service.uuid, characteristic: characteristic.uuid) === characteristic
        )
        routes[id] = route
        return route
    }

    func invalidate(_ uuid: String) {
        routes = routes.filter { $0.value.uuid != uuid }
    }
}

extension OmiBleEnergyPolicy {
    static func recordPacketDay(
        _ days: inout [[String: Any]], day: Int64, expected: Int64, now: Int64,
        metadata: () -> [String: Any]
    ) {
        if days.last?["ts"] as? Int64 != day {
            var point = metadata()
            point["ts"] = day
            point["received"] = Int64(0)
            point["expected"] = Int64(0)
            days.append(point)
            if days.count > 8 { days.removeFirst(days.count - 8) }
        }
        let i = days.count - 1
        days[i]["received"] = (days[i]["received"] as? Int64 ?? 0) + 1
        days[i]["expected"] = (days[i]["expected"] as? Int64 ?? 0) + expected
        days[i]["last_at"] = now
    }

    /// Capture health is a watchdog, not a sample clock. A one-second leeway
    /// lets the kernel coalesce this tick with other main-run-loop timers.
    /// Repair and reconnect deadlines are 10s and 45s, so the delay cannot
    /// skip a decision window.
    static let captureHealthTickInterval: TimeInterval = 5
    static let captureHealthTickTolerance: TimeInterval = 1
}

/// Local midnight cached across audio notifications. `Calendar.current` on
/// every pendant frame keeps a core awake for the whole recording.
struct OmiLocalDayWindow: Equatable {
    var start: Date
    var end: Date
    var startMs: Int64

    static func covering(_ now: Date, cached: OmiLocalDayWindow?, calendar: Calendar = .current) -> OmiLocalDayWindow? {
        if let cached, now >= cached.start, now < cached.end { return cached }
        let start = calendar.startOfDay(for: now)
        let value = start.timeIntervalSince1970 * 1000
        guard value.isFinite, value >= -9_223_372_036_854_775_808.0,
              value < 9_223_372_036_854_775_808.0 else { return nil }
        let end = calendar.date(byAdding: .day, value: 1, to: start) ?? start.addingTimeInterval(86_400)
        return OmiLocalDayWindow(start: start, end: end, startMs: Int64(value))
    }
}

/// Remembers one `openSince` result until the health store's outage revision
/// changes. The steady-state recording path then does not touch UserDefaults
/// on every audio notification. Clearing the key in-process is recorded here
/// so the next frame does not rewrite disconnect history.
struct OmiAudioOutageMemory {
    private var revision = Int.min
    private var start: Int64?

    mutating func start(revision: Int, read: () -> Int64?) -> Int64? {
        if self.revision == revision { return start }
        let value = read()
        self.revision = revision
        self.start = value
        return value
    }

    mutating func noteCleared(revision: Int) {
        self.revision = revision
        self.start = nil
    }
}

/// A failed outage-history rewrite must not run again on the next audio frame.
/// The first attempt is immediate; retries wait one second. Success clears the gate.
struct OmiOutagePersistGate {
    static let retryIntervalMs: Int64 = 1_000
    private var notBeforeMs: [String: Int64] = [:]

    mutating func allow(_ uuid: String, nowMs: Int64) -> Bool {
        guard let gate = notBeforeMs[uuid] else { return true }
        return nowMs >= gate
    }

    mutating func failed(_ uuid: String, nowMs: Int64) {
        notBeforeMs[uuid] = nowMs + Self.retryIntervalMs
    }

    mutating func succeeded(_ uuid: String) {
        notBeforeMs[uuid] = nil
    }
}

enum OmiWidgetReloadPolicy {
    static let batteryWidgetKind = "OmiBatteryWidget"

    struct BatteryInfo: Equatable {
        var deviceName: String
        var batteryLevel: Int
        var deviceType: String
        var isConnected: Bool
    }

    static func batteryInfo(deviceName: String?, batteryLevel: Int?, deviceType: String?, isConnected: Bool?) -> BatteryInfo {
        BatteryInfo(
            deviceName: deviceName ?? "Omi",
            batteryLevel: batteryLevel ?? -1,
            deviceType: deviceType ?? "omi",
            isConnected: isConnected ?? false
        )
    }

    /// Missing stored battery means the widget has never been published.
    static func storedBatteryInfo(_ defaults: UserDefaults) -> BatteryInfo? {
        guard defaults.object(forKey: "widget_battery_level") != nil else { return nil }
        return BatteryInfo(
            deviceName: defaults.string(forKey: "widget_device_name") ?? "Omi",
            batteryLevel: defaults.integer(forKey: "widget_battery_level"),
            deviceType: defaults.string(forKey: "widget_device_type") ?? "omi",
            isConnected: defaults.bool(forKey: "widget_is_connected")
        )
    }

    /// Clearing the device list also forgets the single-device battery keys, so the
    /// widget cannot fall back to the signed-out account's device.
    static func clearBatteryInfo(_ defaults: UserDefaults) -> Bool {
        let stored = defaults.object(forKey: "widget_battery_level") != nil
        for key in [
            "widget_device_name", "widget_battery_level", "widget_device_type",
            "widget_is_connected", "widget_last_updated", "widget_is_charging",
        ] {
            defaults.removeObject(forKey: key)
        }
        return stored
    }

    static func shouldWrite(_ previous: BatteryInfo?, _ next: BatteryInfo) -> Bool {
        previous != next
    }

    static func storedFlag(_ defaults: UserDefaults, key: String) -> Bool? {
        guard defaults.object(forKey: key) != nil else { return nil }
        return defaults.bool(forKey: key)
    }

    static func shouldWriteFlag(stored: Bool?, next: Bool) -> Bool { stored != next }

    static func shouldWriteDocument(stored: String?, next: String?) -> Bool { stored != next }
}

enum WatchSessionWakePolicy {
    /// Account-only context is what battery and device-info polls repeat.
    /// A context that carries a command (`method`) is delivery, so it is sent
    /// again. Identical account context is not: `updateApplicationContext`
    /// still wakes the watch when the dictionary has not changed.
    static func shouldPushContext(_ context: [String: Any], previous: [String: Any]?) -> Bool {
        if context["method"] != nil { return true }
        guard let previous else { return true }
        return !NSDictionary(dictionary: context).isEqual(previous)
    }

    /// Application context replaces the whole dictionary, so a later context
    /// carries a queued recording command forward. A command queued for
    /// another account is dropped.
    static func accountContext(owner: String, method: String?, previous: [String: Any]?) -> [String: Any] {
        var context: [String: Any] = ["omiOwnerUID": owner]
        if let method { context["method"] = method }
        let previousOwner = previous?["omiOwnerUID"] as? String ?? ""
        if method != "startRecording", method != "stopRecording",
           previousOwner.isEmpty || previousOwner == owner,
           let queued = previous?["method"] as? String, queued == "startRecording" || queued == "stopRecording" {
            context["method"] = queued
        }
        return context
    }

    /// An activated session with no paired watch app must not queue
    /// `transferUserInfo` or application context. Those transfers sit until
    /// a watch appears and wake the phone to retry them.
    static func shouldContactWatch(activated: Bool, paired: Bool, watchAppInstalled: Bool) -> Bool {
        activated && paired && watchAppInstalled
    }

    static let watchInfoRequestMinimumInterval: TimeInterval = 30

    static func shouldRequestWatchInfo(lastRequest: Date?, now: Date) -> Bool {
        guard let lastRequest else { return true }
        return now.timeIntervalSince(lastRequest) >= watchInfoRequestMinimumInterval
    }
}
