import CoreBluetooth
import CoreFoundation
import AVFoundation
import Flutter
import UIKit

/// Native CoreBluetooth manager that handles BLE lifecycle, state restoration,
/// reconnection, service discovery, and audio batching.
///
/// Replaces flutter_blue_plus on iOS for better battery efficiency and background reliability.
final class OmiBleManager: NSObject {
    static let shared = OmiBleManager()
    private let healthStore = OmiDeviceHealthStore()
    /// Diagnostic histories: hundreds of KB, rewritten whole. In their own file, an append does not
    /// make iOS encode every app preference again. Small markers and counters stay in `.standard`.
    private lazy var historyDefaults = OmiBleManager.openHistoryDefaults()
    private static let historyKeyPrefixes = [
        batteryHistoryKeyPrefix, diagnosticsKeyPrefix, "ble_diagnostics_firmware_", "ble_diagnostics_log_",
        lifecycleKey, "ble_capture_health_", "ble_packet_days_",
    ]

    private static func openHistoryDefaults() -> UserDefaults {
        let standard = UserDefaults.standard
        guard let histories = UserDefaults(suiteName: "com.omi.ble.history") else { return standard }
        let migrated = "omi_ble_histories_moved"
        guard !standard.bool(forKey: migrated) else { return histories }
        for (key, value) in standard.dictionaryRepresentation()
        where historyKeyPrefixes.contains(where: { key.hasPrefix($0) }) {
            guard let typed = plistValue(value) else { continue }
            // omi-perf-allow: swift-userdefaults-write-on-main -- once per install, before the first history read
            guard (try? SafeDefaults.store(typed, forKey: key, in: histories)) != nil else { continue }
            standard.removeObject(forKey: key)
        }
        // omi-perf-allow: swift-userdefaults-write-on-main -- once per install
        try? SafeDefaults.store(.bool(true), forKey: migrated, in: standard)
        return histories
    }

    private static func plistValue(_ object: Any) -> PlistValue? {
        if let string = object as? String { return .string(string) }
        if let date = object as? Date { return .date(date) }
        if let data = object as? Data { return .data(data) }
        if let number = object as? NSNumber {
            if CFGetTypeID(number) == CFBooleanGetTypeID() { return .bool(number.boolValue) }
            let type = String(cString: number.objCType)
            if type == "f" || type == "d" { return .double(number.doubleValue) }
            if ["q", "Q"].contains(type) { return .int64(number.int64Value) }
            return .int(number.intValue)
        }
        if let array = object as? [Any] {
            let values = array.compactMap(plistValue)
            return values.count == array.count ? .array(values) : nil
        }
        if let dictionary = object as? [String: Any] {
            var values: [String: PlistValue] = [:]
            for (key, element) in dictionary {
                guard let converted = plistValue(element) else { return nil }
                values[key] = converted
            }
            return .dictionary(values)
        }
        return nil
    }

    /// Histories belong to the retired identity.
    private func eraseHistories() {
        for key in historyDefaults.dictionaryRepresentation().keys
        where Self.historyKeyPrefixes.contains(where: { key.hasPrefix($0) }) {
            historyDefaults.removeObject(forKey: key)
        }
    }

    private let ringReadDiagnostics = OmiRingReadDiagnostics()
    // Main owns callback admission. The store applies the same transitions in FIFO
    // order, so queued work never reads a later callback's policy.
    private var diagnosticsEnabled = false
    private var diagnosticsEpoch: Int64 = 0
    private var pendingErasures = 0

    func setDeviceHealthPolicy(enabled: Bool, epoch: Int64, retire: Bool, completion: @escaping () -> Void) {
        let changed = diagnosticsEpoch != epoch
        diagnosticsEnabled = enabled
        diagnosticsEpoch = epoch
        if retire || changed { pendingErasures += 1 }
        batteryHistoryQueue.async { [self] in
            healthStore.setPolicy(enabled: enabled, epoch: epoch, retire: retire)
            if retire || changed { eraseHistories() }
            if retire || changed || !enabled {
                pendingAudioRecovery.removeAll()
                packetDays.removeAll()
                packetDayWindow = nil
                audioOutageMemory.removeAll()
                outagePersistGate = OmiOutagePersistGate()
                reconnectDiagnostics.removeAll()
                // Battery throttling must not reuse the previous account's baseline.
                batteryBaselineRehydrated.removeAll()
                lastPersistedBatteryLevel.removeAll()
                lastPersistedBatteryTimestampMs.removeAll()
                lastPersistedBatteryCharging.removeAll()
            }
            DispatchQueue.main.async { [self] in
                if retire || changed { pendingErasures -= 1 }
                completion()
            }
        }
        if retire || changed || !enabled {
            // A completed report may still be waiting for its main-queue reply.
            diagnosticsGeneration &+= 1
            lastPacketIndex.removeAll()
            audioReceived.removeAll()
            audioExpected.removeAll()
            for uuid in connectionStartTimes.keys { connectionStartTimes[uuid] = CheckedIntegerConversion.epochMs() }
            everConnected.removeAll()
            chargingState.removeAll()
        }
        if retire || changed { observedFirmware.removeAll() }
        if enabled {
            for (uuid, peripheral) in peripherals where peripheral.state == .connected {
                startHealthSession(uuid)
            }
        }
    }

    private func startHealthSession(_ uuid: String) {
        let now = CheckedIntegerConversion.epochMs()
        batteryHistoryQueue.async { [healthStore] in healthStore.start(uuid, at: now) }
    }

    static let restoreIdentifier = "com.omi.ble.restore"

    // MARK: - Properties

    private var centralManager: CBCentralManager?
    private(set) var flutterApi: BleFlutterApi?
    // A registered messenger or persisted pairing does not own a live uplink.
    private var dartConnectionTargets: Set<String> = []
    private var headlessRetiringLinks: Set<String> = []
    private var adoptionHold = OmiHeadlessAdoptionHold()
    private var adoptionHoldTask: UIBackgroundTaskIdentifier = .invalid
    private var adoptionHoldTimeout: DispatchWorkItem?

    /// Connected/connecting peripherals keyed by UUID string.
    private var peripherals: [String: CBPeripheral] = [:]

    /// Discovered services per peripheral, keyed by peripheral UUID.
    private var discoveredServices: [String: [CBService]] = [:]
    private let notificationRoutes = OmiBleNotificationRoutes()

    /// Pending GATT read/write requests, FIFO per "peripheralUuid:serviceUuid:charUuid".
    /// CoreBluetooth allows one outstanding read or write per characteristic, so only the
    /// head is issued; the next is issued when the head completes, fails or times out
    /// (`gattOperationTimeout`). A second request no longer overwrites the first.
    private struct PendingGattOperation<T> {
        let id: UInt64
        let issue: () -> Void
        let completion: (Result<T, Error>) -> Void
    }
    private var readCompletions: [String: [PendingGattOperation<FlutterStandardTypedData>]] = [:]
    private var writeCompletions: [String: [PendingGattOperation<Void>]] = [:]
    private var nextGattOperationId: UInt64 = 0
    static let gattOperationTimeout: TimeInterval = 10
    /// After a timeout CoreBluetooth still owes that op's reply. Until it arrives (or this
    /// grace passes) the next op is not issued, and the late reply is not handed to it.
    static let gattLateReplyGrace: TimeInterval = 5
    private var lateReadReply: Set<String> = []
    private var lateWriteReply: Set<String> = []

    private struct NotificationRequest {
        let characteristic: CBCharacteristic
        let enabled: Bool
        let token: UUID
        var completions: [(Result<Void, Error>) -> Void]
    }
    private var notificationRequests: [String: NotificationRequest] = [:]
    private var timedOutNotifications: Set<String> = []
    private var captureSessions: [String: OmiBleCaptureSession] = [:]
    private var captureSnapshots: [String: [String: Any]] = [:]
    private var freshConnections: Set<String> = []
    private var captureReconnects: [String: OmiCaptureReconnect] = [:]
    private let captureStorageProgress = OmiCaptureStorageProgress()

    /// Whether the user explicitly disconnected (suppress auto-reconnect).
    private var manuallyDisconnected: Set<String> = []

    /// Peripherals with a stale iOS bond (CB error 14). Suppresses native auto-reconnect
    /// until Dart explicitly calls manageDevice again after the user forgets the device.
    private var pairingLostBlocked: Set<String> = []

    private let backgroundRssiGatingEnabled = UserDefaults.standard.object(forKey: "backgroundRssiGatingEnabled") as? Bool ?? true
    private let bleAudioBatchingEnabled = UserDefaults.standard.object(forKey: "bleAudioBatchingEnabled") as? Bool ?? true
    private let bleAudioBackgroundWindowEnabled = OmiBleEnergyPolicy.audioBackgroundWindowEnabled()
    /// Active link objects. A repeated CoreBluetooth UUID may represent a new connection.
    private var sampledLinks: [String: ObjectIdentifier] = [:]
    private var rssiTimers: [String: Timer] = [:]

    /// Peripheral whose live RSSI graph is currently subscribed by Flutter.
    private var diagnosticsRssiPeripheralUuid: String?
    /// Whether the diagnostics UI currently has an RSSI subscription.
    /// The UUID above remains the authoritative per-peripheral gate.
    var isRssiStreamingEnabled = false

    /// Connection start time per peripheral UUID.
    private var connectionStartTimes: [String: Int64] = [:]

    /// Tracks peripherals that have connected at least once (for reconnection counting).
    private func hasEverConnected(_ uuid: String) -> Bool {
        everConnected.contains(uuid) || (diagnosticsEnabled && pendingErasures == 0 && healthStore.hasConnectionEvidence(uuid))
    }
    private var everConnected: Set<String> = []
    // Authorized by Dart's persisted pairing, never by scan discovery.
    private var reconnectIntent = OmiSavedReconnectIntent()
    private var savedReconnect: Set<String> { reconnectIntent.saved }
    private var connectPendingSince: [String: Int64] = [:]
    private var savedScanTargets: Set<String> = []
    private var scanObservations: [String: Int] = [:]
    private var diagnosticScanTargets: Set<String> = []
    private var diagnosticScanTasks: [String: DispatchWorkItem] = [:]
    private var diagnosticScanStarted: Set<String> = []
    private var savedScanTasks: [String: DispatchWorkItem] = [:]
    private var pausedSavedScanTargets: Set<String> = []
    private var knownPendantScanIsUnfiltered = false
    // Cache misses scan for five seconds per minute; known targets keep an OS connect.
    private static let reconnectServices = ["19B10000-E8F2-537E-4F6C-D104768A1214", "632DE001-604C-446B-A80F-7963E950F3FB", "00001910-0000-1000-8000-00805F9B34FB", "03D5D5C4-A86C-11EE-9D89-8F2089A49E7E", "D5C4", "4FAFC201-1FB5-459E-8FCC-C5C9C331914B", "1A3FD0E7-B1F3-AC9E-2E49-B647B2C4F8DA"]
    private var savedRetryAttempts: [String: Int] = [:]
    /// Peripherals that advertised or exposed the Bee service (never inferred from a name). Kept across
    /// launches so a saved Bee takes the Bee connect path on its first reconnect after a relaunch.
    private static let beeLinksKey = "omi_ble_bee_links"
    private lazy var beeLinks: Set<String> = Set(UserDefaults.standard.stringArray(forKey: Self.beeLinksKey) ?? [])

    private func isBeeLink(_ uuid: String) -> Bool { beeLinks.contains(uuid) }

    private func markBeeLink(_ uuid: String, services: [CBUUID]) {
        guard OmiBeeLinkPolicy.isBee(services: services), beeLinks.insert(uuid).inserted else { return }
        // omi-perf-allow: swift-userdefaults-write-on-main -- tiny set, written only when a new Bee is first discovered
        try? SafeDefaults.store(.array(beeLinks.sorted().map { PlistValue.string($0) }), forKey: Self.beeLinksKey)
        logBle(uuid: uuid, event: "bee_link_detected", detail: "")
    }
    /// Bee links whose current service discovery asks only for the 128-bit Bee service.
    private var beeNarrowDiscovery: Set<String> = []
    /// Bee links whose narrow look found no Bee service; their discovery asks for every service until
    /// the next connect.
    private var beeWideDiscovery: Set<String> = []
    private var savedRetryTasks: [String: DispatchWorkItem] = [:]
    // Terminal setup failures must cool down across transport release, scans and foreground re-entry.
    private var savedSetupRetryAfter: [String: TimeInterval] = [:]
    private var savedConnectRetryAfter: [String: TimeInterval] = [:]
    private var connectPacing = OmiConnectPacing()
    private var savedOutageStarted: [String: Date] = [:]
    private var savedRetryTelemetry: [String: OmiSavedReconnectTelemetry] = [:]

    func configureSavedReconnect(uuid: String, enabled: Bool) {
        reconnectIntent.configure(uuid, enabled: enabled)
        if enabled {
            logBle(uuid: uuid, event: "reconnect_intent", detail: "enabled")
            // Intent owns the radio even when Dart's connected mirror is stale.
            reconcileSavedReconnect(uuid, source: "intent_authorized")
        } else {
            logBle(uuid: uuid, event: "reconnect_intent", detail: "disabled_by_policy_or_target_change")
            endSavedScan(uuid, reason: "intent_disabled")
            savedRetryTasks.removeValue(forKey: uuid)?.cancel()
            savedRetryTelemetry.removeValue(forKey: uuid)
            savedRetryAttempts.removeValue(forKey: uuid)
            savedSetupRetryAfter.removeValue(forKey: uuid)
            savedConnectRetryAfter.removeValue(forKey: uuid)
            savedOutageStarted.removeValue(forKey: uuid)
            connectPacing.forget(uuid)
        }
    }

    /// Account deletion: disarms every native saved-reconnect target, cancels any lingering
    /// CoreBluetooth link for those targets, and forgets the manual blocks, so the next account on
    /// this phone starts with no pairing memory. Returns how many targets were saved.
    func clearAllSavedReconnects() -> Int {
        let targets = reconnectIntent.saved
        for uuid in targets {
            configureSavedReconnect(uuid: uuid, enabled: false)
            disconnectPeripheral(uuid: uuid)
        }
        reconnectIntent.clearAll()
        return targets.count
    }

    private func reportSavedReconnect(_ uuid: String, result: String) {
        guard savedReconnect.contains(uuid), savedOutageStarted[uuid] != nil else { return }
        guard savedRetryTelemetry[uuid, default: OmiSavedReconnectTelemetry()].admit(result) else { return }
        let elapsed = Int64(max(0, Date().timeIntervalSince(savedOutageStarted[uuid] ?? Date()) * 1000))
        logBle(uuid: uuid, event: "saved_pendant_reconnect", detail: result)
        flutterApi?.onSavedReconnect(peripheralUuid: uuid, attempt: Int64((savedRetryAttempts[uuid] ?? 0) + 1),
                                    result: result, disconnectedMs: elapsed) { _ in }
    }

    private func scheduleSavedRetry(_ peripheral: CBPeripheral, uuid: String) {
        guard savedReconnect.contains(uuid), shouldAutoReconnect(uuid: uuid, pairingLost: false),
              savedRetryTasks[uuid] == nil else { return }
        savedOutageStarted[uuid] = savedOutageStarted[uuid] ?? Date()
        // A Bee waits a flat 2 s instead of backing off, but never less than a failed setup's cooldown.
        let delay = max(isBeeLink(uuid) ? OmiBeeLinkPolicy.reconnectDelay
                            : connectPacing.retryDelay(uuid, attempt: savedRetryAttempts[uuid] ?? 0),
                        setupRetryRemaining(uuid))
        connectAfterAppWait(peripheral, uuid: uuid, delay: delay)
        // Submit now, before suspension. CoreBluetooth owns any setup cooldown.
        if centralManager?.state == .poweredOn,
           peripherals[uuid] === peripheral, peripheral.state != .connected {
            issueConnect(peripheral, uuid: uuid, source: "saved_retry_pending")
        }
    }

    /// Connects once the app itself has waited. A wait already running for this peripheral stands.
    private func connectAfterAppWait(_ peripheral: CBPeripheral, uuid: String, delay: TimeInterval) {
        guard savedRetryTasks[uuid] == nil else { return }
        let task = DispatchWorkItem { [weak self, weak peripheral] in
            guard let self, let peripheral else { return }
            self.savedRetryTasks.removeValue(forKey: uuid)
            guard self.shouldAutoReconnect(uuid: uuid, pairingLost: false),
                  self.centralManager?.state == .poweredOn, self.peripherals[uuid] === peripheral,
                  peripheral.state != .connected else { return }
            self.endSavedScan(uuid, reason: "retry_connect")
            self.issueConnect(peripheral, uuid: uuid, source: "saved_retry")
        }
        savedRetryTasks[uuid] = task
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: task)
    }

    /// Every reconnect deadline uses this clock. It advances while the phone sleeps, like the OS wait it is
    /// compared with; system uptime does not, so a long OS wait would seem to end before it was due.
    private func reconnectClock() -> TimeInterval { OmiRingReadDiagnostics.now() }

    private func submitConnect(_ peripheral: CBPeripheral, uuid: String, startDelay: TimeInterval) {
        let seconds = OmiConnectPacing.wholeSeconds(startDelay)
        connectPacing.submitted(uuid, startDelay: TimeInterval(seconds), now: reconnectClock())
        centralManager?.connect(peripheral, options: seconds > 0
            ? [CBConnectPeripheralOptionStartDelayKey: NSNumber(value: seconds)] : nil)
    }

    private func setupRetryRemaining(_ uuid: String) -> TimeInterval {
        max(0, (savedSetupRetryAfter[uuid] ?? 0) - reconnectClock())
    }

    private func canConnect(_ uuid: String) -> Bool {
        dartConnectionTargets.contains(uuid) ||
            (savedReconnect.contains(uuid) && LimitlessFlashDrainEngine.shared.canDrainAfterRelaunch(uuid))
    }

    private func issueConnect(_ peripheral: CBPeripheral, uuid: String, source: String) {
        guard canConnect(uuid), !headlessRetiringLinks.contains(uuid) else {
            armHeadlessWake(uuid)
            return
        }
        // Discovery is fresh evidence to retry a radio failure immediately.
        // A failed GATT setup still retains its separate cooldown.
        let now = reconnectClock()
        let radioDelay = source == "scan_result" ? 0 : max(0, (savedConnectRetryAfter[uuid] ?? 0) - now)
        var startDelay = max(setupRetryRemaining(uuid), connectPacing.floorRemaining(uuid, now: now),
                             isBeeLink(uuid) ? OmiBeeLinkPolicy.startDelay(source: source) : radioDelay)
        if startDelay > 0, connectPacing.refusesDelay.contains(uuid) || !savedReconnect.contains(uuid) {
            guard source == "saved_retry" else {
                connectAfterAppWait(peripheral, uuid: uuid, delay: startDelay)
                return
            }
            startDelay = 0 // This retry has already waited in the app.
        }
        if savedReconnect.contains(uuid), connectPendingSince[uuid] == nil {
            // Native scan/restoration/retry paths need the same bounded GATT
            // readiness recovery as an explicit Flutter manageDevice request.
            failedReadyRequests.remove(uuid)
            readyRequests.insert(uuid)
            discoveryRetries[uuid] = 0
            savedOutageStarted[uuid] = savedOutageStarted[uuid] ?? Date()
            reportSavedReconnect(uuid, result: "attempted")
        }
        let since = connectPendingSince[uuid] ?? CheckedIntegerConversion.epochMs()
        connectPendingSince[uuid] = since
        logBle(uuid: uuid, event: "connect_requested", detail: "source=\(source),state=\(peripheral.state.rawValue),pending_since_ms=\(since),start_delay_s=\(startDelay)")
        // The OS owns this delay too: a suspended app timer cannot strand GATT
        // recovery, and repeated foreground/scan requests cannot skip its deadline.
        submitConnect(peripheral, uuid: uuid, startDelay: startDelay)
        // One five-second observation window per outage, never a connect timeout.
        if savedReconnect.contains(uuid), diagnosticScanStarted.insert(uuid).inserted {
            diagnosticScanTargets.insert(uuid)
            scanObservations[uuid] = 0
            logBle(uuid: uuid, event: "reconnect_scan_started", detail: "diagnostic:5s:service_filtered")
            updateReconnectScan()
            let task = DispatchWorkItem { [weak self] in
                guard let self else { return }
                self.diagnosticScanTasks.removeValue(forKey: uuid)
                self.diagnosticScanTargets.remove(uuid)
                self.logBle(uuid: uuid, event: "reconnect_scan_ended", detail: "diagnostic_window:seen=\(self.scanObservations[uuid] ?? 0),pending_since_ms=\(self.connectPendingSince[uuid] ?? 0)")
                self.updateReconnectScan()
            }
            diagnosticScanTasks[uuid] = task
            DispatchQueue.main.asyncAfter(deadline: .now() + 5, execute: task)
        }
    }

    private func reconcileSavedReconnect(_ uuid: String, source: String) {
        guard centralManager?.state == .poweredOn else { return }
        guard canConnect(uuid) else {
            logBle(uuid: uuid, event: "reconnect_deferred", detail: "headless_audio_custody")
            armHeadlessWake(uuid)
            return
        }
        let found = peripherals[uuid] ?? UUID(uuidString: uuid).flatMap {
            centralManager?.retrievePeripherals(withIdentifiers: [$0]).first
        }
        switch reconnectIntent.action(uuid, poweredOn: centralManager?.state == .poweredOn, state: found?.state) {
        case .suppressed, .waitForAdapter: return
        case .connected:
            endSavedScan(uuid, reason: "connected")
        case .scan:
            if savedScanTargets.insert(uuid).inserted { runSavedScanWindow(uuid) }
        case .connect, .keepPending:
            guard let found else { return }
            found.delegate = self
            peripherals[uuid] = found
            if savedScanTargets.contains(uuid) { endSavedScan(uuid, reason: "peripheral_retrieved") }
            // Reissue on restore/adapter-on; never cancel an OS-owned pending connect.
            issueConnect(found, uuid: uuid, source: source)
        }
    }

    private func runSavedScanWindow(_ uuid: String) {
        guard savedScanTargets.contains(uuid) else { return }
        pausedSavedScanTargets.remove(uuid)
        scanObservations[uuid] = 0
        logBle(uuid: uuid, event: "reconnect_scan_started", detail: "cache_miss:\(needsUnfilteredScan(uuid) ? "unfiltered" : "service_filtered"):5s_per_minute")
        updateReconnectScan()
        let task = DispatchWorkItem { [weak self] in
            guard let self, self.savedScanTargets.contains(uuid) else { return }
            self.pausedSavedScanTargets.insert(uuid)
            self.logBle(uuid: uuid, event: "reconnect_scan_ended", detail: "duty_cycle_pause:seen=\(self.scanObservations[uuid] ?? 0)")
            self.updateReconnectScan()
            let resume = DispatchWorkItem { [weak self] in self?.runSavedScanWindow(uuid) }
            self.savedScanTasks[uuid] = resume
            DispatchQueue.main.asyncAfter(deadline: .now() + OmiBleConnectionPolicy.savedScanRest, execute: resume)
        }
        savedScanTasks[uuid] = task
        DispatchQueue.main.asyncAfter(deadline: .now() + OmiBleConnectionPolicy.savedScanWindow, execute: task)
    }

    private func endSavedScan(_ uuid: String, reason: String) {
        savedScanTasks.removeValue(forKey: uuid)?.cancel()
        pausedSavedScanTargets.remove(uuid)
        let scanning = savedScanTargets.remove(uuid) != nil
        let observing = diagnosticScanTargets.remove(uuid) != nil
        diagnosticScanTasks.removeValue(forKey: uuid)?.cancel()
        if scanning || observing {
            logBle(uuid: uuid, event: "reconnect_scan_ended", detail: "\(reason):seen=\(scanObservations[uuid] ?? 0)")
            updateReconnectScan()
        }
    }

    private func updateReconnectScan() {
        guard centralManager?.state == .poweredOn, !isScanning else { return }
        if presenceProbe != nil {
            // A presence probe owns the scan until it ends. Saved reconnects see their targets in it
            // too, so it restarts only when they need the other filter.
            if knownPendantsNeedUnfilteredScan != knownPendantScanIsUnfiltered { scanForKnownPendants() }
        } else if savedScanTargets.subtracting(pausedSavedScanTargets).isEmpty && diagnosticScanTargets.isEmpty {
            centralManager?.stopScan()
        } else {
            scanForKnownPendants()
        }
    }

    /// Starts the scan that looks for pendants this phone already knows. Some Limitless Pendants
    /// advertise their name and no service, so a service filter never returns them: a window that looks
    /// for one asks for everything, and `isStranger` drops every device this phone does not know.
    private func scanForKnownPendants() {
        knownPendantScanIsUnfiltered = knownPendantsNeedUnfilteredScan
        centralManager?.scanForPeripherals(
            withServices: knownPendantScanIsUnfiltered ? nil : Self.reconnectServices.map { CBUUID(string: $0) },
            options: [CBCentralManagerScanOptionAllowDuplicatesKey: false])
    }

    private var knownPendantsNeedUnfilteredScan: Bool {
        savedScanTargets.subtracting(pausedSavedScanTargets).union(presenceProbe?.ids ?? [])
            .contains(where: needsUnfilteredScan)
    }

    /// iOS returns nothing for an unfiltered scan in the background, so that keeps the filter.
    private func needsUnfilteredScan(_ uuid: String) -> Bool {
        OmiAccessoryMigrationStore.classification(for: uuid)?.deviceType == "limitless"
            && UIApplication.shared.applicationState != .background
    }

    /// True for a device an unfiltered known-pendant scan brings in that is neither saved nor one of
    /// the set-up accessories the presence probe asked about, whatever service it advertises.
    private func isStranger(_ uuid: String) -> Bool {
        knownPendantScanIsUnfiltered && !isScanning && !savedReconnect.contains(uuid)
            && presenceProbe?.ids.contains(uuid) != true
    }

    /// Characteristic discovery callbacks arrive once per service and may overlap.
    /// Deduplicate native setup for each physical connection; an explicit Dart
    /// manageDevice call may still replay readiness to the current Flutter engine.
    private var readyNotified: Set<String> = []
    /// Monotonic start time of the latest GATT discovery. Retain it on errors so
    /// a late callback cannot clear the retry bound for a newer attempt.
    private var discoveryStartedAt: [String: TimeInterval] = [:]
    /// One retry is allowed per readiness request, including native saved reconnects.
    private var readyRequests: Set<String> = []
    private var failedReadyRequests: Set<String> = []
    private var discoveryRetries: [String: Int] = [:]
    private var discoveryRetryTasks: [String: DispatchWorkItem] = [:]

    /// Suppresses duplicate recovery callbacks while CoreBluetooth tears down a
    /// link whose protected characteristic rejected the current bond.
    private var pairingRecoveryInFlight: Set<String> = []

    /// Most recent RSSI sample per peripheral, captured in didReadRSSI. Used to
    /// annotate disconnect events so we can tell range/interference-driven drops
    /// apart from disconnects with healthy signal.
    private var lastRssi: [String: Int64] = [:]

    /// Sliding window of recent (timestamp_ms, rssi) samples per peripheral, used
    /// to classify the trajectory before a disconnect (fading vs. sudden vs. gap).
    /// Capped at rssiHistoryLimit — beyond that we drop the oldest.
    private var rssiHistory: [String: [(ts: Int64, rssi: Int64)]] = [:]
    private var lastPacketIndex: [String: Int] = [:]
    private var audioReceived: [String: Int64] = [:]
    private var audioExpected: [String: Int64] = [:]
    private var packetDays: [String: [[String: Any]]] = [:]
    /// One local-day lookup for every device. Recomputed only when the clock leaves that day.
    private var packetDayWindow: OmiLocalDayWindow?
    private var audioOutageMemory: [String: OmiAudioOutageMemory] = [:]
    private var outagePersistGate = OmiOutagePersistGate()
    private var pendingAudioRecovery: [String: Int64] = [:]
    private var chargingState: [String: Bool] = [:]
    private var lastDiagnosticsReadUptime: [String: TimeInterval] = [:]
    private static let diagnosticsServiceUuid = CBUUID(string: "19B10040-E8F2-537E-4F6C-D104768A1214")
    private static let diagnosticsCharUuid = CBUUID(string: "19B10041-E8F2-537E-4F6C-D104768A1214")
    private static let audioCharUuid = CBUUID(string: "19B10001-E8F2-537E-4F6C-D104768A1214")
    private static let buttonCharUuid = CBUUID(string: "23BA7925-0000-1000-7450-346EAC492E92")
    private static let speakerServiceUuid = "cab1ab95-2ea5-4f4d-bb56-874b72cfc984"
    private static let speakerCharUuid = "cab1ab96-2ea5-4f4d-bb56-874b72cfc984"
    /// A voice question native records because no Flutter engine runs (see OmiPendingVoiceQuestion).
    private var pendingVoiceQuestion: OmiPendingVoiceQuestion?
    private var pendingVoiceQuestionRevision = 0
    private static let plaudNotify = "00002bb0-0000-1000-8000-00805f9b34fb"
    private static let liveAudioCharacteristics: Set<CBUUID> = [
        audioCharUuid,
        CBUUID(string: "01000000-1111-1111-1111-111111111111"), // Friend Pendant
        CBUUID(string: "B189A505-A86C-11EE-A5FB-8F2089A49E7E"), // Bee
        CBUUID(string: "82A48422-3CA9-4156-AE67-4170F58666E0"), // Fieldy
    ]
    private lazy var audioBatches = OmiBleAudioBatches<CBPeripheral>(
        schedule: { delay, flush in
            let task = DispatchWorkItem(block: flush)
            DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: task)
            return { task.cancel() }
        },
        send: { [weak self] uuid, stream, values in
            self?.flutterApi?.onCharacteristicValuesBatched(
                peripheralUuid: uuid, serviceUuid: stream.service, characteristicUuid: stream.characteristic,
                values: values.map { FlutterStandardTypedData(bytes: $0) }
            ) { _ in }
        }
    )

    /// Retains the event that started recovery while connection attempts retry.
    private var reconnectDiagnostics: [String: OmiBleReconnectDiagnostics] = [:]

    /// Scanning state.
    private var isScanning = false
    private var scanTimer: Timer?
    /// Bee service UUIDs a system-connected (bonded, non-advertising) Bee reports under; used to
    /// surface such a Bee into discovery, since it never advertises while the system holds its link.
    private static let beeReconnectServices = ["03D5D5C4-A86C-11EE-9D89-8F2089A49E7E", "D5C4"]
    /// Queued scan request if Bluetooth wasn't ready when startScan was called.
    private var pendingScan: (timeout: Int, serviceUuids: [String])?

    /// A running [probePresence]: the identifiers asked about and the RSSI each was seen at.
    private var presenceProbe: (ids: Set<String>, seen: [String: Int])?
    private var presenceProbeWaiters: [([String: Int]) -> Void] = []

    // Keep the existing battery/report queue as the single diagnostics boundary.
    private var batteryHistoryQueue: DispatchQueue { healthStore.diagnosticsQueue }
    /// Firmware read this process, on main. A battery sample snapshots it before queueing, so a
    /// firmware read that lands later does not stamp an earlier sample.
    private var observedFirmware: [String: String] = [:]
    private var diagnosticsGeneration = 0

    /// Diagnostics queue only. Last battery point written during this process, used to avoid rewriting
    /// the complete UserDefaults history for every notification.
    private var lastPersistedBatteryLevel: [String: Int] = [:]
    private var lastPersistedBatteryTimestampMs: [String: Int64] = [:]
    private var lastPersistedBatteryCharging: [String: Bool] = [:]
    /// UUIDs whose persisted battery history has already been consulted in
    /// this process. This keeps relaunch rehydration to one read per device
    /// without putting UserDefaults on the hot notification path.
    private var batteryBaselineRehydrated: Set<String> = []

    /// Native batch/flash-drain traffic during the current background window.
    /// These packets do not cross Pigeon, so Dart counters cannot observe them.
    private var nativeBackgroundBytesConsumed: [String: Int64] = [:]
    private var nativeBackgroundPacketsConsumed: [String: Int64] = [:]
    private var isBackgroundTelemetryWindowActive = false
    private static let batteryLevelCharacteristic = "00002a19-0000-1000-8000-00805f9b34fb"
    /// Last battery level Dart received on this connection.
    private var forwardedBatteryLevel: [String: UInt8] = [:]
    /// Newest live mark of the current link held back during a native park.
    private var parkedLiveMark: (uuid: String, stream: OmiBleAudioBatches<CBPeripheral>.Stream, value: Data)?

    // MARK: - Initialization

    private override init() {
        super.init()
        diagnosticsEnabled = healthStore.enabled
        diagnosticsEpoch = healthStore.epoch
        manuallyDisconnected = reconnectIntent.blocked
        batteryHistoryQueue.async { [self] in
            let defaults = UserDefaults.standard
            if defaults.bool(forKey: "ble_diagnostics_run_open") {
                writeLifecycleEvent("previous_run_unclean")
            }
            try? SafeDefaults.store(.bool(true), forKey: "ble_diagnostics_run_open", in: defaults)
            writeLifecycleEvent("app_launch")
        }
        NotificationCenter.default.addObserver(self, selector: #selector(markCleanExit), name: UIApplication.willTerminateNotification, object: nil)
        NotificationCenter.default.addObserver(self, selector: #selector(powerModeChanged), name: .NSProcessInfoPowerStateDidChange, object: nil)
        NotificationCenter.default.addObserver(self, selector: #selector(permissionStateChanged), name: UIApplication.didBecomeActiveNotification, object: nil)
        NotificationCenter.default.addObserver(self, selector: #selector(flushAudioBeforePause), name: UIApplication.willResignActiveNotification, object: nil)
        NotificationCenter.default.addObserver(self, selector: #selector(watchForDartInBackground), name: UIApplication.didEnterBackgroundNotification, object: nil)
        permissionStateChanged()
        NSLog("[OmiBle] Initializing OmiBleManager with restore ID: \(OmiBleManager.restoreIdentifier)")
        // iOS 18+ AccessorySetupKit: the accessory session activates, and saved devices migrate,
        // before any CBCentralManager exists. Everywhere else this runs synchronously, as before.
        OmiAccessorySession.shared.whenCentralAllowed { [weak self] in
            self?.createCentralManager()
        }
    }

    private func createCentralManager() {
        guard centralManager == nil else { return }
        centralManager = CBCentralManager(
            delegate: self,
            queue: nil,
            options: [
                CBCentralManagerOptionRestoreIdentifierKey: OmiBleManager.restoreIdentifier,
                CBCentralManagerOptionShowPowerAlertKey: true,
            ]
        )
        NSLog("[OmiBle] CBCentralManager created")
    }

    /// Dart connect requests made while the central waits for AccessorySetupKit migration; replayed
    /// on the first powered-on state.
    private var deferredConnects: [String] = []

    // MARK: - Accessory picker

    private var centralReleasedForPicker = false
    private var pickerRestoreWaiters: [() -> Void] = []

    /// Steps the central aside so Apple's accessory picker can open (`OmiAccessoryPickerPolicy`). A
    /// connected pendant, a user scan or presence probe keeps it. A saved pendant that is only waiting to
    /// reconnect does not: its scan and pending connect pause, and the new central's first powered-on
    /// state reconciles it again (`adapter_on`), so a cancelled sheet resumes the reconnect.
    func releaseCentralForPicker() -> OmiAccessoryPickerPolicy.Central {
        let decision = OmiAccessoryPickerPolicy.central(
            exists: centralManager != nil, alreadyReleased: centralReleasedForPicker,
            authorization: CBManager.authorization,
            connected: peripherals.values.filter { $0.state == .connected }.count + headlessRetiringLinks.count,
            inUse: isScanning || pendingScan != nil || presenceProbe != nil || !deferredConnects.isEmpty
        )
        if decision == .released, let central = centralManager {
            // Pause saved reconnects while the old central can still stop its scan.
            for uuid in savedScanTargets.union(diagnosticScanTargets) { endSavedScan(uuid, reason: "picker_release") }
            savedRetryTasks.values.forEach { $0.cancel() }
            savedRetryTasks.removeAll()
            central.stopScan()
            // Peripheral objects belong to the central that made them. None is connected here; drop
            // them so the new central retrieves its own. A Dart connect in flight replays on it.
            for (uuid, peripheral) in peripherals.sorted(by: { $0.key < $1.key }) {
                if peripheral.state != .disconnected, dartConnectionTargets.contains(uuid),
                   !deferredConnects.contains(uuid) {
                    deferredConnects.append(uuid)
                }
                peripheral.delegate = nil
            }
            let dropped = peripherals.count
            peripherals.removeAll()
            central.delegate = nil
            centralManager = nil
            centralReleasedForPicker = true
            appendLifecycleEvent("central_released_for_picker")
            NSLog("[OmiBle] CBCentralManager released for the accessory picker (saved=\(savedReconnect.count), dropped=\(dropped))")
        }
        return decision
    }

    /// Recreates the central released for the picker. [done] runs once it has reported its state (2 s
    /// at most), so a connect asked right after the pick meets a ready central; at once otherwise.
    func restoreCentralAfterPicker(_ done: @escaping () -> Void) {
        guard centralReleasedForPicker else {
            done()
            return
        }
        centralReleasedForPicker = false
        pickerRestoreWaiters.append(done)
        createCentralManager()
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.finishPickerRestore() }
    }

    private func finishPickerRestore() {
        let waiters = pickerRestoreWaiters
        pickerRestoreWaiters.removeAll()
        waiters.forEach { $0() }
    }

    func markBackgroundTelemetryStart() {
        audioBatches.setBackground(bleAudioBackgroundWindowEnabled)
        guard !isBackgroundTelemetryWindowActive else { return }
        nativeBackgroundBytesConsumed.removeAll()
        nativeBackgroundPacketsConsumed.removeAll()
        isBackgroundTelemetryWindowActive = true
    }

    @objc private func flushAudioBeforePause() {
        audioBatches.flushAll()
    }

    func markBackgroundTelemetryEnd() {
        audioBatches.setBackground(false)
        isBackgroundTelemetryWindowActive = false
    }

    private func recordNativeBackgroundPacket(uuid: String, bytes: Int) {
        guard isBackgroundTelemetryWindowActive else { return }
        nativeBackgroundBytesConsumed[uuid, default: 0] += Int64(bytes)
        nativeBackgroundPacketsConsumed[uuid, default: 0] += 1
    }

    func enterLockedPark(_ config: [String: Any]) -> Bool {
        audioBatches.flushAll()
        return OmiBatchAudioWriter.shared.enterLockedPark(config)
    }

    func exitLockedPark() -> [URL] {
        let files = OmiBatchAudioWriter.shared.exitLockedPark()
        // Dart last heard from the pendant when the park began: bring it up to date.
        if let mark = parkedLiveMark {
            parkedLiveMark = nil
            flutterApi?.onCharacteristicValueUpdated(
                peripheralUuid: mark.uuid, serviceUuid: mark.stream.service, characteristicUuid: mark.stream.characteristic,
                value: FlutterStandardTypedData(bytes: mark.value)
            ) { _ in }
        }
        for session in captureSessions.values where session.isAuthorized { session.emit() }
        return files
    }

    /// Notifications Dart does not need: a battery level it already has, and, while native owns the
    /// audio, live marks. The marks go into the cut's sidecar, and the newest reaches Dart on exit.
    /// INFO still passes, because the pendant sends it only in reply to a Dart command.
    private func absorbedBeforeDart(_ uuid: String, stream: OmiBleAudioBatches<CBPeripheral>.Stream, value: Data) -> Bool {
        if stream.characteristic == Self.batteryLevelCharacteristic, let level = value.first {
            guard flutterApi != nil else { return false }
            return forwardedBatteryLevel.updateValue(level, forKey: uuid) == level
        }
        guard OmiBatchAudioWriter.shared.lockedParkActive, value.first == 0x06,
              stream.characteristic == OmiCaptureStorageProgress.characteristic else { return false }
        OmiBatchAudioWriter.shared.observeLiveMark(peripheralUuid: uuid, value: value)
        parkedLiveMark = (uuid, stream, value)
        return true
    }

    func setFlutterApi(_ api: BleFlutterApi) {
        // Dart takes the next tap: save what native heard so far so Dart can send it.
        finishVoiceQuestionBeforeFlutter()
        if OmiBatchAudioWriter.shared.lockedParkActive { _ = OmiBatchAudioWriter.shared.exitLockedPark() }
        audioBatches.flushAll()
        // The new engine has heard no battery level and shares no epoch with a held mark.
        forwardedBatteryLevel.removeAll()
        parkedLiveMark = nil
        flutterApi = api
    }

    // Flutter may destroy its context during the disconnect or termination
    // notification. Drain on the delegate callback, while the channel is live.
    func detachFlutterApi() {
        audioBatches.flushAll()
        flutterApi = nil
    }

    // MARK: - Scanning

    func startScan(timeout: Int, serviceUuids: [String]) {
        NSLog("[OmiBle] startScan called, state=\(getBluetoothState()), timeout=\(timeout), serviceUuids=\(serviceUuids)")

        // Queue the scan if Bluetooth isn't ready yet — it will fire once poweredOn
        guard centralManager?.state == .poweredOn else {
            NSLog("[OmiBle] BT not ready, queuing scan")
            pendingScan = (timeout: timeout, serviceUuids: serviceUuids)
            return
        }

        pendingScan = nil
        let cbuuids: [CBUUID]? = serviceUuids.isEmpty ? nil : serviceUuids.map { CBUUID(string: $0) }
        isScanning = true
        NSLog("[OmiBle] Starting BLE scan with services=\(String(describing: cbuuids))")
        centralManager?.scanForPeripherals(withServices: cbuuids, options: [
            CBCentralManagerScanOptionAllowDuplicatesKey: false,
        ])

        scanTimer?.invalidate()
        if timeout > 0 {
            scanTimer = Timer.scheduledTimer(withTimeInterval: TimeInterval(timeout), repeats: false) { [weak self] _ in
                self?.stopScan()
            }
        }

        // A bonded Bee does not advertise while the system holds its link, so an unfiltered
        // discovery scan never hears it; surface any system-connected Bee into the list directly.
        if serviceUuids.isEmpty {
            reportSystemConnectedBees()
        }
    }

    /// A Bee the system already holds a link to does not advertise, so a normal discovery scan
    /// never hears it. Surface any system-connected Bee into the discovery list the same way
    /// didDiscover reports an advertising one, so a reset/bonded Bee can still be picked.
    private func reportSystemConnectedBees() {
        guard let central = centralManager, central.state == .poweredOn else { return }
        var matched: [String: (peripheral: CBPeripheral, services: [CBUUID])] = [:]
        for service in Self.beeReconnectServices {
            let cbuuid = CBUUID(string: service)
            for peripheral in central.retrieveConnectedPeripherals(withServices: [cbuuid]) {
                let uuid = peripheralUuidString(peripheral)
                var entry = matched[uuid] ?? (peripheral, [])
                entry.services.append(cbuuid)
                matched[uuid] = entry
            }
        }
        for (uuid, entry) in matched {
            entry.peripheral.delegate = self
            peripherals[uuid] = entry.peripheral
            markBeeLink(uuid, services: entry.services)
            let blePeripheral = BlePeripheral(
                uuid: uuid,
                name: OmiBleDiscoveryNaming.discoveredName(
                    advertisedLocalName: nil,
                    cachedName: entry.peripheral.name,
                    advertisementData: [:]
                ),
                rssi: 0,
                serviceUuids: entry.services.map { $0.uuidString }
            )
            flutterApi?.onPeripheralDiscovered(peripheral: blePeripheral) { _ in }
        }
    }

    /// Which of [ids] are near the phone now, with their RSSI: a peripheral the system already holds a
    /// link to counts at once (it does not advertise while connected), the rest must advertise during a
    /// scan of [duration] seconds. On iOS 18+ the scan only returns accessories this app was authorized
    /// for, which is exactly what the pairing chooser lists. Calls [completion] on the main queue with
    /// an empty map when Bluetooth is not on. Concurrent probes share one scan.
    func probePresence(ids: Set<String>, duration: TimeInterval, completion: @escaping ([String: Int]) -> Void) {
        let wanted = Set(ids.map { $0.uppercased() })
        guard let central = centralManager, central.state == .poweredOn, !wanted.isEmpty else {
            NSLog("[OmiBle] presence probe skipped: state=\(getBluetoothState()) ids=\(wanted.count)")
            completion([:])
            return
        }
        var seen: [String: Int] = [:]
        let services = Self.reconnectServices.map { CBUUID(string: $0) }
        for peripheral in central.retrieveConnectedPeripherals(withServices: services) {
            let uuid = peripheralUuidString(peripheral)
            if wanted.contains(uuid) { seen[uuid] = 0 }
        }
        if var probe = presenceProbe {
            probe.ids.formUnion(wanted)
            probe.seen.merge(seen) { max($0, $1) }
            presenceProbe = probe
            updateReconnectScan()
            presenceProbeWaiters.append { all in completion(all.filter { wanted.contains($0.key) }) }
            return
        }
        presenceProbe = (wanted, seen)
        presenceProbeWaiters = [{ all in completion(all.filter { wanted.contains($0.key) }) }]
        NSLog("[OmiBle] presence probe start: ids=\(wanted.count) connected=\(seen.count) duration=\(duration)")
        if !isScanning { scanForKnownPendants() }
        DispatchQueue.main.asyncAfter(deadline: .now() + duration) { [weak self] in
            guard let self, let probe = self.presenceProbe else { return }
            self.presenceProbe = nil
            let waiters = self.presenceProbeWaiters
            self.presenceProbeWaiters = []
            NSLog("[OmiBle] presence probe end: seen=\(probe.seen.count)/\(probe.ids.count)")
            if !self.isScanning {
                self.centralManager?.stopScan()
                self.updateReconnectScan()
            }
            waiters.forEach { $0(probe.seen) }
        }
    }

    func stopScan() {
        pendingScan = nil
        guard isScanning else { return }
        isScanning = false
        scanTimer?.invalidate()
        scanTimer = nil
        if presenceProbe != nil {
            // A presence probe is still listening; keep its scan running.
            scanForKnownPendants()
            return
        }
        centralManager?.stopScan()
        updateReconnectScan() // UI timeout cannot revoke a saved cache-miss scan.
    }

    // MARK: - Connection

    func connectPeripheral(uuid: String) {
        dartConnectionTargets.insert(uuid)
        endAdoptionHold(adopted: uuid)
        // A reset owns this peripheral until a native disconnect and fresh discovery.
        manuallyDisconnected.remove(uuid)
        reconnectIntent.resume(uuid)
        pairingLostBlocked.remove(uuid)

        // A restored link already being cancelled must settle before Dart adopts it.
        guard !headlessRetiringLinks.contains(uuid) else { return }
        guard centralManager != nil else {
            logBle(uuid: uuid, event: "connect_deferred", detail: "accessory_setup_migration")
            if !deferredConnects.contains(uuid) { deferredConnects.append(uuid) }
            return
        }
        if savedReconnect.contains(uuid), centralManager?.state != .poweredOn {
            logBle(uuid: uuid, event: "saved_connect_queued", detail: getBluetoothState())
            return // savedReconnect is drained when the adapter powers on.
        }

        let peripheral: CBPeripheral?
        if let knownPeripheral = peripherals[uuid] {
            peripheral = knownPeripheral
        } else if let cbUuid = UUID(uuidString: uuid) {
            peripheral = centralManager?.retrievePeripherals(withIdentifiers: [cbUuid]).first
        } else {
            peripheral = nil
        }

        if let peripheral {
            if peripheral.state == .connected { startHealthSession(uuid) }
            peripheral.delegate = self
            peripherals[uuid] = peripheral
            failedReadyRequests.remove(uuid)
            readyRequests.insert(uuid)
            discoveryRetries[uuid] = 0
            let completedServices = completedBleServices(for: peripheral)
            if savedReconnect.contains(uuid), let recovery = captureReconnects[uuid],
               recovery.stage == .finished, recovery.disconnected {
                // Capture's budget is spent; link recovery still belongs to the saved pairing.
                captureReconnects.removeValue(forKey: uuid)
            }
            switch OmiBleConnectionPolicy.readyRecoveryAction(
                peripheralState: peripheral.state,
                nativeReady: readyNotified.contains(uuid),
                hasCompleteServices: completedServices != nil,
                discoveryInFlight: OmiBleConnectionPolicy.discoveryIsActive(
                    startedAt: discoveryStartedAt[uuid],
                    now: ProcessInfo.processInfo.systemUptime
                ),
                captureResetInProgress: captureReconnects[uuid] != nil
            ) {
            case .awaitCaptureReset:
                if let recovery = captureReconnects[uuid], recovery.stage == .finished {
                    recovery.requestResume(settled: peripheral.state == .disconnected,
                        schedule: { delay, task in
                            self.logBle(uuid: uuid, event: "connect_cancelled", detail: "capture_resume_settlement")
                            self.centralManager?.cancelPeripheralConnection(peripheral)
                            DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: task)
                        }
                    ) { [weak self, weak recovery] settled in
                        guard let self, let recovery, self.captureReconnects[uuid] === recovery else { return }
                        if settled {
                            self.captureReconnects.removeValue(forKey: uuid)
                            self.connectPeripheral(uuid: uuid)
                        } else {
                            self.finishReadyRequest(uuid: uuid)
                            self.logBle(uuid: uuid, event: "capture_resume_failed", detail: "reset_settlement_timeout")
                            self.emitPeripheralDisconnected(uuid, error: "capture_recovery") { _ in }
                            self.captureSessions[uuid]?.emit()
                        }
                    }
                }
                return
            case .replayReady:
                // A prior ready callback may have raced Dart startup or belonged
                // to a retired Flutter engine. Reconcile on explicit manageDevice.
                if let completedServices {
                    notifyFlutterDeviceReady(uuid: uuid, services: completedServices, source: "replay")
                }
                finishReadyRequest(uuid: uuid)
            case .hydrateReady:
                if let completedServices {
                    completeDeviceReady(peripheral, uuid: uuid, bleServices: completedServices, source: "restored_cache")
                }
            case .discoverServices:
                // Restored links may have no usable GATT snapshot yet. This is
                // one request-bound discovery, with no polling or reconnect.
                readyNotified.remove(uuid)
                discoverServices(for: peripheral, uuid: uuid)
            case .awaitDiscovery:
                // Restoration or didConnect already started the GATT work.
                scheduleDiscoveryRetry(for: peripheral, uuid: uuid)
            case .connect:
                issueConnect(peripheral, uuid: uuid, source: "manage_device")
            }
            return
        }
        logBle(uuid: uuid, event: "connect_peripheral_missing", detail: "retrieve_empty")
        emitPeripheralDisconnected(uuid, error: "peripheral_not_found") { _ in }
        // A restored identifier can be absent from CoreBluetooth's cache.
        // Retain a filtered native scan until this saved UUID is found.
        if savedReconnect.contains(uuid) { reconcileSavedReconnect(uuid, source: "cache_miss") }
    }

    private func discoverServices(for peripheral: CBPeripheral, uuid: String) {
        notificationRoutes.invalidate(uuid)
        discoveryStartedAt[uuid] = ProcessInfo.processInfo.systemUptime
        // A Bee first looks for its 128-bit service alone. If its table doesn't show that service, the
        // next look on this link asks for every service (see didDiscoverServices).
        let narrowBeeLook = isBeeLink(uuid) && !beeWideDiscovery.contains(uuid)
        if narrowBeeLook { beeNarrowDiscovery.insert(uuid) } else { beeNarrowDiscovery.remove(uuid) }
        peripheral.discoverServices(narrowBeeLook ? [OmiBeeLinkPolicy.serviceUuid] : nil)
        scheduleDiscoveryRetry(for: peripheral, uuid: uuid)
    }

    private func scheduleDiscoveryRetry(for peripheral: CBPeripheral, uuid: String) {
        guard OmiBleConnectionPolicy.discoveryFailureAction(
            peripheralState: peripheral.state,
            nativeReady: readyNotified.contains(uuid),
            requestPending: readyRequests.contains(uuid),
            retries: discoveryRetries[uuid] ?? 0
        ) != .ignore, let startedAt = discoveryStartedAt[uuid] else { return }
        discoveryRetryTasks.removeValue(forKey: uuid)?.cancel()
        let elapsed = ProcessInfo.processInfo.systemUptime - startedAt
        let delay = max(0, OmiBleConnectionPolicy.discoveryRetryAfter - elapsed)
        let task = DispatchWorkItem { [weak self, weak peripheral] in
            guard let self, let peripheral else { return }
            guard self.discoveryStartedAt[uuid] == startedAt else { return }
            self.discoveryRetryTasks.removeValue(forKey: uuid)
            self.retryDiscoveryIfNeeded(for: peripheral, uuid: uuid, reason: "timeout")
        }
        discoveryRetryTasks[uuid] = task
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: task)
    }

    private func retryDiscoveryIfNeeded(for peripheral: CBPeripheral, uuid: String, reason: String) {
        let action = OmiBleConnectionPolicy.discoveryFailureAction(
            peripheralState: peripheral.state,
            nativeReady: readyNotified.contains(uuid),
            requestPending: readyRequests.contains(uuid),
            retries: discoveryRetries[uuid] ?? 0
        )
        guard action != .ignore else { return }
        if let bleServices = completedBleServices(for: peripheral) {
            completeDeviceReady(peripheral, uuid: uuid, bleServices: bleServices, source: "restored_cache")
            return
        }
        guard action == .retry else {
            // Characteristic callbacks from the first batch can still arrive
            // after the retry starts. CoreBluetooth provides no attempt ID, so
            // only the retry's deadline can declare terminal failure.
            guard reason == "timeout" else { return }
            reportDiscoveryFailure(peripheral: peripheral, uuid: uuid, reason: reason)
            return
        }
        discoveryRetries[uuid] = 1
        discoveryRetryTasks.removeValue(forKey: uuid)?.cancel()
        logBle(uuid: uuid, event: "discovery_retry", detail: reason)
        discoverServices(for: peripheral, uuid: uuid)
    }

    private func reportDiscoveryFailure(peripheral: CBPeripheral, uuid: String, reason: String) {
        guard failedReadyRequests.insert(uuid).inserted else { return }
        if savedReconnect.contains(uuid) {
            savedRetryAttempts[uuid, default: 0] += 1
            let delay = OmiBleConnectionPolicy.savedRetryDelay(attempt: savedRetryAttempts[uuid] ?? 0)
            savedSetupRetryAfter[uuid] = reconnectClock() + delay
            logBle(uuid: uuid, event: "reconnect_setup_backoff", detail: "delay_s=\(delay)")

            // A connected CoreBluetooth link with failed GATT discovery does not
            // produce didDisconnect on its own. Retire that unusable link so the
            // saved target's disconnect callback can submit a delayed OS reconnect
            // while the app is still allowed to run in the background.
            if peripheral.state == .connected, shouldAutoReconnect(uuid: uuid, pairingLost: false) {
                logBle(uuid: uuid, event: "reconnect_discovery_reset", detail: reason)
                centralManager?.cancelPeripheralConnection(peripheral)
            }
        }
        finishReadyRequest(uuid: uuid)
        discoveryStartedAt.removeValue(forKey: uuid)
        logBle(uuid: uuid, event: "discovery_failed", detail: reason)
        emitPeripheralDisconnected(uuid, error: "gatt_discovery_failed") { [weak self] result in
            if case .failure(let error) = result {
                self?.logBle(uuid: uuid, event: "ready_delivery_failed", detail: "terminal:\(error.code)")
            }
        }
    }

    private func finishReadyRequest(uuid: String) {
        readyRequests.remove(uuid)
        discoveryRetries.removeValue(forKey: uuid)
        discoveryRetryTasks.removeValue(forKey: uuid)?.cancel()
    }

    private func completedBleServices(for peripheral: CBPeripheral) -> [BleService]? {
        guard let services = peripheral.services, !services.isEmpty,
              services.allSatisfy({ $0.characteristics != nil }) else { return nil }
        return services.map { service in
            BleService(
                uuid: fullUuidString(service.uuid),
                characteristicUuids: service.characteristics?.map { fullUuidString($0.uuid) } ?? []
            )
        }
    }

    private func completeDeviceReady(_ peripheral: CBPeripheral, uuid: String, bleServices: [BleService], source: String) {
        guard peripheral.state == .connected, !failedReadyRequests.contains(uuid), let services = peripheral.services,
              readyNotified.insert(uuid).inserted else { return }
        beginPowerPolicies(for: peripheral, uuid: uuid)
        notificationRoutes.invalidate(uuid)
        discoveredServices[uuid] = services
        discoveryStartedAt.removeValue(forKey: uuid)
        finishReadyRequest(uuid: uuid)
        notifyFlutterDeviceReady(uuid: uuid, services: bleServices, source: source)
        if let recovery = captureReconnects[uuid] {
            recovery.ready(fresh: source == "discovery" && freshConnections.contains(uuid)) { done in
                self.setNotification(uuid, "19B10000-E8F2-537E-4F6C-D104768A1214", Self.audioCharUuid.uuidString, enabled: true) { [weak self] result in
                    guard let self, self.captureReconnects[uuid] === recovery,
                          recovery.stage == .subscribing else { return }
                    done((try? result.get()) != nil)
                    self.captureReconnects.removeValue(forKey: uuid)
                }
            }
        }
        LimitlessFlashDrainEngine.shared.onDeviceReady(uuid)
        readFirmwareDiagnosticsIfDue(peripheral, uuid: uuid)
        if source == "restored_cache" { logBle(uuid: uuid, event: "ready_from_restored_cache", detail: "") }
    }

    private func notifyFlutterDeviceReady(uuid: String, services: [BleService], source: String) {
        reportSavedReconnect(uuid, result: "connected")
        savedRetryTasks.removeValue(forKey: uuid)?.cancel()
        savedRetryAttempts[uuid] = 0
        savedSetupRetryAfter.removeValue(forKey: uuid)
        savedConnectRetryAfter.removeValue(forKey: uuid)
        savedOutageStarted.removeValue(forKey: uuid)
        savedRetryTelemetry.removeValue(forKey: uuid)
        let fresh = source == "discovery" && freshConnections.contains(uuid)
        if captureSession(uuid).ready(fresh: fresh, recovery: captureReconnects[uuid]) {
            captureReconnects.removeValue(forKey: uuid)
        }
        guard let flutterApi else {
            logBle(uuid: uuid, event: "ready_delivery_unavailable", detail: source)
            return
        }
        flutterApi.onDeviceReady(peripheralUuid: uuid, services: services) { [weak self] result in
            if case .failure(let error) = result {
                self?.logBle(uuid: uuid, event: "ready_delivery_failed", detail: "\(source):\(error.code)")
            }
        }
        if captureReconnects[uuid]?.stage == .finished { captureSessions[uuid]?.emit() }
        if source == "replay" { logBle(uuid: uuid, event: "ready_replayed", detail: "") }
    }

    func disconnectPeripheral(uuid: String) {
        let keepReconnect = reconnectIntent.releaseTransport(uuid)
        savedRetryTasks.removeValue(forKey: uuid)?.cancel()
        if keepReconnect {
            logBle(uuid: uuid, event: "transport_released", detail: "saved_reconnect_retained")
        } else {
            dartConnectionTargets.remove(uuid)
            endSavedScan(uuid, reason: "manual_disconnect_or_retirement")
            connectPendingSince.removeValue(forKey: uuid)
            diagnosticScanStarted.remove(uuid)
            persistDisconnectEvent(uuid: uuid, reason: "manual", reasonCode: 0, isManual: true, eventType: "disconnect")
            manuallyDisconnected.insert(uuid)
            finishReadyRequest(uuid: uuid)
        }
        setCaptureAuthorized(uuid: uuid, authorized: false)
        captureReconnects.removeValue(forKey: uuid)?.finish(false)
        pairingLostBlocked.remove(uuid)
        guard let peripheral = peripherals[uuid] else {
            if keepReconnect { reconcileSavedReconnect(uuid, source: "transport_release") }
            return
        }
        if keepReconnect, peripheral.state != .connected {
            // A released Dart transport must not cancel the OS's pending connect
            // or cache-miss scan. A future transport adopts readiness normally.
            reconcileSavedReconnect(uuid, source: "transport_release")
            return
        }
        logBle(uuid: uuid, event: "connect_cancelled", detail: keepReconnect ? "transport_recovery" : "manual_disconnect_or_retirement")
        centralManager?.cancelPeripheralConnection(peripheral)
    }

    /// Called only by applicationWillTerminate. Saved requests remain owned by
    /// CoreBluetooth; durable user suppression belongs to disconnectPeripheral.
    func disconnectAllPeripherals() {
        for uuid in reconnectIntent.terminationTargets(Set(peripherals.keys)) {
            guard let peripheral = peripherals[uuid] else { continue }
            manuallyDisconnected.insert(uuid) // Process-local callback fence only.
            finishReadyRequest(uuid: uuid)
            logBle(uuid: uuid, event: "connect_cancelled", detail: "process_termination_unsaved")
            centralManager?.cancelPeripheralConnection(peripheral)
        }
    }

    func isPeripheralConnected(uuid: String) -> Bool {
        return peripherals[uuid]?.state == .connected
    }

    /// Re-issue `connect()` on any previously-connected peripheral that isn't
    /// currently connected and wasn't manually disconnected. Scan-discovered
    /// peripherals that never completed a connection are excluded via the
    /// `everConnected` guard so we don't try to connect to unrelated devices
    /// picked up during a scan. Safe to call whenever the app returns to the
    /// foreground — `centralManager.connect` is idempotent and pending connects
    /// cost nothing while iOS waits at the chipset level.
    func reconnectStalePeripherals() {
        guard centralManager?.state == .poweredOn else { return }
        for (uuid, peripheral) in peripherals {
            guard OmiBleConnectionPolicy.savedRetryAllowed(
                saved: savedReconnect.contains(uuid), everConnected: hasEverConnected(uuid),
                manual: manuallyDisconnected.contains(uuid), pairingLost: pairingLostBlocked.contains(uuid)
            ) else { continue }
            // Only skip if already connected. For peripherals in .connecting state,
            // re-issue connect() to kick CoreBluetooth — the pending attempt may be
            // silently waiting in congested RF. connect() is idempotent on iOS.
            if peripheral.state == .connected { continue }
            NSLog("[OmiBle] Re-issuing connect on foreground for \(uuid), state=\(peripheral.state.rawValue)")
            peripheral.delegate = self
            issueConnect(peripheral, uuid: uuid, source: "foreground")
        }
        for uuid in savedReconnect where peripherals[uuid] == nil {
            reconcileSavedReconnect(uuid, source: "foreground_missing")
        }
    }

    // MARK: - Characteristic Operations

    func readCharacteristic(
        peripheralUuid: String,
        serviceUuid: String,
        characteristicUuid: String,
        completion: @escaping (Result<FlutterStandardTypedData, Error>) -> Void
    ) {
        guard let characteristic = findCharacteristic(peripheralUuid: peripheralUuid, serviceUuid: serviceUuid, characteristicUuid: characteristicUuid) else {
            completion(.failure(PigeonError(code: "NOT_FOUND", message: "Characteristic not found", details: nil)))
            return
        }

        let key = "\(peripheralUuid):\(serviceUuid):\(characteristicUuid)".lowercased()
        nextGattOperationId &+= 1
        let wasIdle = readCompletions[key, default: []].isEmpty && !lateReadReply.contains(key)
        readCompletions[key, default: []].append(PendingGattOperation(
            id: nextGattOperationId,
            issue: { [weak self] in self?.peripherals[peripheralUuid]?.readValue(for: characteristic) },
            completion: completion
        ))
        if wasIdle { issueNextRead(key) }
    }

    /// Issues the queue head and arms its timeout; a timed-out head is failed and the next issued.
    private func issueNextRead(_ key: String) {
        guard let head = readCompletions[key]?.first else { return }
        let operationId = head.id
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.gattOperationTimeout) { [weak self] in
            guard let self, var queue = self.readCompletions[key], queue.first?.id == operationId else { return }
            let pending = queue.removeFirst()
            self.readCompletions[key] = queue.isEmpty ? nil : queue
            NSLog("[OmiBle] ble_op_timeout read \(key)")
            pending.completion(.failure(PigeonError(code: "TIMEOUT", message: "Characteristic read timed out", details: nil)))
            self.lateReadReply.insert(key)
            DispatchQueue.main.asyncAfter(deadline: .now() + Self.gattLateReplyGrace) { [weak self] in
                guard let self, self.lateReadReply.remove(key) != nil else { return }
                self.issueNextRead(key)
            }
        }
        head.issue()
    }

    private func issueNextWrite(_ key: String) {
        guard let head = writeCompletions[key]?.first else { return }
        let operationId = head.id
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.gattOperationTimeout) { [weak self] in
            guard let self, var queue = self.writeCompletions[key], queue.first?.id == operationId else { return }
            let pending = queue.removeFirst()
            self.writeCompletions[key] = queue.isEmpty ? nil : queue
            NSLog("[OmiBle] ble_op_timeout write \(key)")
            pending.completion(.failure(PigeonError(code: "TIMEOUT", message: "Characteristic write timed out", details: nil)))
            self.lateWriteReply.insert(key)
            DispatchQueue.main.asyncAfter(deadline: .now() + Self.gattLateReplyGrace) { [weak self] in
                guard let self, self.lateWriteReply.remove(key) != nil else { return }
                self.issueNextWrite(key)
            }
        }
        head.issue()
    }

    func writeCharacteristic(
        peripheralUuid: String,
        serviceUuid: String,
        characteristicUuid: String,
        data: FlutterStandardTypedData,
        completion: @escaping (Result<Void, Error>) -> Void
    ) {
        guard let characteristic = findCharacteristic(peripheralUuid: peripheralUuid, serviceUuid: serviceUuid, characteristicUuid: characteristicUuid) else {
            completion(.failure(PigeonError(code: "NOT_FOUND", message: "Characteristic not found", details: nil)))
            return
        }

        let key = "\(peripheralUuid):\(serviceUuid):\(characteristicUuid)".lowercased()
        let writeType: CBCharacteristicWriteType = characteristic.properties.contains(.write) ? .withResponse : .withoutResponse

        if writeType == .withResponse {
            nextGattOperationId &+= 1
            let wasIdle = writeCompletions[key, default: []].isEmpty && !lateWriteReply.contains(key)
            let payload = data.data
            writeCompletions[key, default: []].append(PendingGattOperation(
                id: nextGattOperationId,
                issue: { [weak self] in
                    self?.ringReadDiagnostics.requested(peripheralUuid, characteristic: characteristicUuid, data: payload)
                    self?.peripherals[peripheralUuid]?.writeValue(payload, for: characteristic, type: .withResponse)
                },
                completion: { [weak self] result in
                    if case .failure = result {
                        self?.ringReadDiagnostics.rejected(peripheralUuid, characteristic: characteristicUuid, data: payload)
                    }
                    completion(result)
                }
            ))
            if wasIdle { issueNextWrite(key) }
            return
        }

        ringReadDiagnostics.requested(peripheralUuid, characteristic: characteristicUuid, data: data.data)
        peripherals[peripheralUuid]?.writeValue(data.data, for: characteristic, type: writeType)
        completion(.success(()))
    }

    func subscribeCharacteristic(peripheralUuid: String, serviceUuid: String, characteristicUuid: String,
                                 completion: @escaping (Result<Void, Error>) -> Void) {
        setNotification(peripheralUuid, serviceUuid, characteristicUuid, enabled: true, completion: completion)
    }

    private func setNotification(_ uuid: String, _ service: String, _ characteristicUuid: String,
                                 enabled: Bool, completion: @escaping (Result<Void, Error>) -> Void) {
        guard let peripheral = peripherals[uuid], peripheral.state == .connected,
              let characteristic = findCharacteristic(peripheralUuid: uuid, serviceUuid: service, characteristicUuid: characteristicUuid),
              characteristic.properties.contains(.notify) || characteristic.properties.contains(.indicate) else {
            if CBUUID(string: characteristicUuid) == Self.audioCharUuid { captureSession(uuid).subscribed(false) }
            logBle(uuid: uuid, event: "subscription_failed", detail: "missing_or_disconnected:\(characteristicUuid)")
            completion(.failure(PigeonError(code: "NOT_FOUND", message: "Connected notification characteristic not found", details: nil)))
            return
        }
        let key = "\(uuid):\(service):\(characteristicUuid)".lowercased()
        guard !timedOutNotifications.contains(key) else {
            completion(.failure(PigeonError(code: "SUBSCRIPTION_TIMEOUT", message: "Fresh connection required after subscription timeout", details: nil)))
            return
        }
        if var pending = notificationRequests[key] {
            guard pending.enabled == enabled, pending.characteristic === characteristic else {
                completion(.failure(PigeonError(code: "BUSY", message: "Notification change already pending", details: nil)))
                return
            }
            pending.completions.append(completion)
            notificationRequests[key] = pending
            return
        }
        let token = UUID()
        notificationRequests[key] = NotificationRequest(characteristic: characteristic, enabled: enabled, token: token, completions: [completion])
        logBle(uuid: uuid, event: "subscription_requested", detail: "\(characteristicUuid):\(enabled)")
        if !enabled { flushAudio(uuid, characteristic: characteristic) }
        // A new Dart listener starts with the next level, changed or not.
        if characteristic.uuid == Self.batteryLevelCharUuid { forwardedBatteryLevel.removeValue(forKey: uuid) }
        peripheral.setNotifyValue(enabled, for: characteristic)
        DispatchQueue.main.asyncAfter(deadline: .now() + OmiCaptureHealth.Policy.operationTimeout) { [weak self] in
            guard let self, self.notificationRequests[key]?.token == token else { return }
            self.timedOutNotifications.insert(key)
            self.finishNotification(key, uuid: uuid, error: PigeonError(code: "SUBSCRIPTION_TIMEOUT", message: "Notification state was not confirmed", details: nil))
        }
    }

    private func finishNotification(_ key: String, uuid: String, error: Error?) {
        guard let request = notificationRequests.removeValue(forKey: key) else { return }
        if !request.enabled { flushAudio(uuid, characteristic: request.characteristic) }
        let confirmed = error == nil && request.characteristic.isNotifying == request.enabled
        let resultError = error ?? (confirmed ? nil : PigeonError(code: "SUBSCRIPTION_FAILED", message: "Unexpected notification state", details: nil))
        logBle(uuid: uuid, event: confirmed ? "subscription_confirmed" : "subscription_failed",
               detail: "\(request.characteristic.uuid):\(request.enabled):\(resultError?.localizedDescription ?? "")")
        if request.characteristic.uuid == Self.audioCharUuid {
            captureSession(uuid).subscribed(confirmed && request.enabled)
        }
        for completion in request.completions {
            if let resultError { completion(.failure(resultError)) } else { completion(.success(())) }
        }
    }

    func setCaptureAuthorized(uuid: String, authorized: Bool) {
        if !authorized { audioBatches.flush(uuid) }
        captureSession(uuid).authorize(authorized)
        if !authorized {
            // End capture work without cancelling the independent link request.
            captureReconnects.removeValue(forKey: uuid)?.finish(false)
            logBle(uuid: uuid, event: "capture_authorization_revoked", detail: "saved_reconnect_retained=\(savedReconnect.contains(uuid)),pending_since_ms=\(connectPendingSince[uuid] ?? 0)")
        }
    }

    private let ingressPolicy = DefaultsSnapshot(defaults: .standard) { CaptureAdmissionPolicy.durablePolicy(from: $0) }

    private func captureSession(_ uuid: String) -> OmiBleCaptureSession {
        if let session = captureSessions[uuid] { return session }
        let health = OmiCaptureHealth(record: OmiCaptureHealthStore.load(uuid)) {
            OmiCaptureHealthStore.save($0, uuid: uuid)
        }
        let session = OmiBleCaptureSession(
            health: health,
            permitted: { [weak self] in
                guard let self else { return false }
                return !self.ingressPolicy.value.latched().muted
            },
            linkAvailable: { [weak self] in
                self?.captureStorageProgress.isActive(uuid, now: ProcessInfo.processInfo.systemUptime) != true
            },
            parked: { OmiBatchAudioWriter.shared.lockedParkActive },
            repair: { [weak self] done in
                guard let self else { done(false); return }
                let service = "19B10000-E8F2-537E-4F6C-D104768A1214"
                let audio = Self.audioCharUuid.uuidString
                self.setNotification(uuid, service, audio, enabled: false) { result in
                    guard case .success = result, self.captureSessions[uuid]?.isAuthorized == true else { done(false); return }
                    self.setNotification(uuid, service, audio, enabled: true) { done((try? $0.get()) != nil) }
                }
            },
            reconnect: { [weak self] done in self?.recoverCaptureConnection(uuid: uuid, completion: done) },
            publish: { [weak self] snapshot in
                guard let self else { return }
                let previous = self.captureSnapshots[uuid]
                self.captureSnapshots[uuid] = snapshot
                if previous?["reason"] as? String != snapshot["reason"] as? String ||
                    previous?["generation"] as? String != snapshot["generation"] as? String ||
                    previous?["subscription_confirmed"] as? Bool != snapshot["subscription_confirmed"] as? Bool ||
                    previous?["recovery_outcome"] as? String != snapshot["recovery_outcome"] as? String {
                    self.logBle(uuid: uuid, event: "capture_health", detail: "\(snapshot["phase"] ?? ""):\(snapshot["reason"] ?? "")")
                    self.batteryHistoryQueue.async { [self] in
                        var history = self.historyDefaults.array(forKey: "ble_capture_health_\(uuid)") as? [[String: Any]] ?? []
                        history.append(snapshot)
                        self.persistPropertyListRecords(Array(history.suffix(80)), forKey: "ble_capture_health_\(uuid)")
                    }
                }
                if let data = try? SafeJSON.data(withJSONObject: snapshot), let json = String(data: data, encoding: .utf8) {
                    self.flutterApi?.onCaptureHealth(peripheralUuid: uuid, snapshot: json) { _ in }
                }
            }
        )
        captureSessions[uuid] = session
        return session
    }

    private func recoverCaptureConnection(uuid: String, completion: @escaping (Bool) -> Void) {
        guard captureReconnects[uuid] == nil, let peripheral = peripherals[uuid],
              peripheral.state == .connected, !manuallyDisconnected.contains(uuid),
              !captureStorageProgress.isActive(uuid, now: ProcessInfo.processInfo.systemUptime),
              !CaptureAdmissionPolicy.load(from: .standard).muted else { completion(false); return }
        let recovery = captureSession(uuid).reconnectTransaction(
            connected: { [weak peripheral] in peripheral?.state == .connected },
            connect: { [weak self, weak peripheral] in
                guard let self, let peripheral else { return }
                // Never adopt cached readiness here: disconnect has been observed.
                self.issueConnect(peripheral, uuid: uuid, source: "native_recovery")
            },
            reportLink: { [weak self] connected in
                guard let self, !connected else { return }
                self.emitPeripheralDisconnected(uuid,
                    error: self.manuallyDisconnected.contains(uuid) ? nil : "capture_recovery") { _ in }
            },
            completion: completion
        )
        captureReconnects[uuid] = recovery
        logBle(uuid: uuid, event: "capture_reconnect_requested", detail: "")
        logBle(uuid: uuid, event: "connect_cancelled", detail: "capture_recovery_reset")
        centralManager?.cancelPeripheralConnection(peripheral)
        DispatchQueue.main.asyncAfter(deadline: .now() + OmiCaptureHealth.Policy.reconnectTimeout) { [weak self, weak recovery] in
            guard let self, let recovery, self.captureReconnects[uuid] === recovery,
                  recovery.stage != .finished else { return }
            self.logBle(uuid: uuid, event: "capture_reconnect_failed", detail: "timeout")
            // Keep the cancellation fence only until the physical down callback.
            // A spent capture budget cannot revoke a saved link's pending connect.
            recovery.finish(false)
            if self.savedReconnect.contains(uuid), recovery.disconnected {
                if self.captureReconnects[uuid] === recovery { self.captureReconnects.removeValue(forKey: uuid) }
                if let peripheral = self.peripherals[uuid], peripheral.state == .disconnected {
                    self.scheduleSavedRetry(peripheral, uuid: uuid)
                }
            }
        }
    }

    func unsubscribeCharacteristic(peripheralUuid: String, serviceUuid: String, characteristicUuid: String) {
        guard let characteristic = findCharacteristic(peripheralUuid: peripheralUuid, serviceUuid: serviceUuid, characteristicUuid: characteristicUuid) else { return }
        flushAudio(peripheralUuid, characteristic: characteristic)
        peripherals[peripheralUuid]?.setNotifyValue(false, for: characteristic)
    }

    // MARK: - Bluetooth State

    func getBluetoothState() -> String {
        switch centralManager?.state ?? .unknown {
        case .poweredOn: return "on"
        case .poweredOff: return "off"
        case .unauthorized: return "unauthorized"
        case .unsupported: return "unsupported"
        case .resetting: return "resetting"
        case .unknown: return "unknown"
        @unknown default: return "unknown"
        }
    }

    // MARK: - RSSI Diagnostics

    func setRssiStreamingEnabled(_ enabled: Bool, uuid: String) {
        if enabled {
            if backgroundRssiGatingEnabled, let previous = diagnosticsRssiPeripheralUuid, previous != uuid {
                stopRssiDiagnosticsPolling(uuid: previous)
            }
            diagnosticsRssiPeripheralUuid = uuid
            isRssiStreamingEnabled = true
            if let peripheral = peripherals[uuid], peripheral.state == .connected {
                if sampledLinks[uuid] == ObjectIdentifier(peripheral) {
                    peripheral.readRSSI()
                    startRssiDiagnosticsPolling(for: peripheral)
                } else {
                    beginPowerPolicies(for: peripheral, uuid: uuid)
                }
            }
        } else if diagnosticsRssiPeripheralUuid == uuid {
            diagnosticsRssiPeripheralUuid = nil
            isRssiStreamingEnabled = false
            if backgroundRssiGatingEnabled { stopRssiDiagnosticsPolling(uuid: uuid) }
        }
    }

    private func beginPowerPolicies(for peripheral: CBPeripheral, uuid: String) {
        let link = ObjectIdentifier(peripheral)
        guard sampledLinks[uuid] != link else { return }
        stopRssiDiagnosticsPolling(uuid: uuid)
        sampledLinks[uuid] = link
        audioBatches.begin(uuid, link: peripheral)
        lastRssi.removeValue(forKey: uuid)
        rssiHistory.removeValue(forKey: uuid)
        peripheral.readRSSI()
        startRssiDiagnosticsPolling(for: peripheral)
    }

    private func startRssiDiagnosticsPolling(for peripheral: CBPeripheral) {
        let uuid = peripheralUuidString(peripheral)
        guard rssiTimers[uuid] == nil,
              !backgroundRssiGatingEnabled || (isRssiStreamingEnabled && diagnosticsRssiPeripheralUuid == uuid) else { return }
        let interval = 10.0
        let timer = Timer(timeInterval: interval, repeats: true) { [weak self, weak peripheral] timer in
            guard let self, let peripheral, peripheral.state == .connected,
                  self.rssiTimers[uuid] === timer, self.peripherals[uuid] === peripheral else {
                timer.invalidate()
                return
            }
            peripheral.readRSSI()
        }
        timer.tolerance = interval * 0.2
        rssiTimers[uuid] = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    private func stopRssiDiagnosticsPolling(uuid: String) {
        rssiTimers.removeValue(forKey: uuid)?.invalidate()
    }

    // MARK: - Private Helpers

    private func findCharacteristic(peripheralUuid: String, serviceUuid: String, characteristicUuid: String) -> CBCharacteristic? {
        guard let services = discoveredServices[peripheralUuid] else { return nil }
        return findBleCharacteristic(
            in: services, service: CBUUID(string: serviceUuid), characteristic: CBUUID(string: characteristicUuid)
        )
    }

    private func peripheralUuidString(_ peripheral: CBPeripheral) -> String {
        return peripheral.identifier.uuidString
    }

    // MARK: - Diagnostics Persistence

    private static let batteryHistoryKeyPrefix = "battery_history_"
    private static let maxBatteryHistoryEntries = 2000
    private static let batteryHistoryRetentionMs: Int64 = 7 * 24 * 3600 * 1000

    private static let batteryLevelCharUuid = CBUUID(string: "2A19")
    // 15-minute reads over the worst-case catch-up window: 4/hour * 24 * 8.
    // maybeEmit can roll up yesterday - 6, whose start is nearly eight days old
    // when the app runs late in the current day, so the ring must cover the
    // seven prior days plus the current partial day.
    private static let maxFirmwareDiagnosticsEntries = 768

    private static let lifecycleKey = "ble_diagnostics_lifecycle"
    private static let diagnosticsKeyPrefix = "ble_diagnostics_disconnect_history_"
    private static let reconnectCountKeyPrefix = "ble_diagnostics_reconnect_count_"
    private static let failToConnectCountKeyPrefix = "ble_diagnostics_fail_to_connect_count_"
    // One week at about p90 fleet drop rates (~140/day) while keeping each synchronous
    // per-disconnect rewrite well under the 4096-row cost measured in the PR evidence.
    private static let maxDisconnectHistory = 1024
    private static let disconnectRetentionMs: Int64 = 7 * 24 * 3600 * 1000
    private static let rssiHistoryLimit = 120

    private static func historyKey(_ uuid: String) -> String { "\(diagnosticsKeyPrefix)\(uuid)" }
    private static func reconnectKey(_ uuid: String) -> String { "\(reconnectCountKeyPrefix)\(uuid)" }
    private static func failToConnectKey(_ uuid: String) -> String { "\(failToConnectCountKeyPrefix)\(uuid)" }

    @discardableResult
    private func persistPropertyListRecords(_ records: [[String: Any]], forKey key: String) -> Bool {
        guard healthStore.enabled else { return false }
        let typed = records.compactMap { record -> [String: PlistValue]? in
            var result: [String: PlistValue] = [:]
            for (key, element) in record {
                guard let converted = Self.plistValue(element) else { return nil }
                result[key] = converted
            }
            return result
        }
        guard typed.count == records.count else { return false }
        do {
            try SafeDefaults.setPlistRecords(typed, forKey: key, in: historyDefaults)
            return true
        } catch {
            return false
        }
    }

    @objc private func markCleanExit() {
        batteryHistoryQueue.async {
            try? SafeDefaults.store(.bool(false), forKey: "ble_diagnostics_run_open")
        }
    }

    @objc private func powerModeChanged() {
        appendLifecycleEvent(ProcessInfo.processInfo.isLowPowerModeEnabled ? "low_power_on" : "low_power_off")
    }

    @objc private func permissionStateChanged() {
        let defaults = UserDefaults.standard
        let mic = String(AVAudioSession.sharedInstance().recordPermission.rawValue)
        let bluetooth = String(CBManager.authorization.rawValue)
        batteryHistoryQueue.async { [self] in
            for (name, value) in [("mic", mic), ("bluetooth", bluetooth)] {
                let key = "ble_diagnostics_permission_\(name)"
                if defaults.string(forKey: key) != value {
                    try? SafeDefaults.store(.string(value), forKey: key, in: defaults)
                    writeLifecycleEvent("\(name)_permission_\(value)")
                }
            }
        }
    }

    private func appendLifecycleEvent(_ name: String) {
        batteryHistoryQueue.async { [self] in writeLifecycleEvent(name) }
    }

    private func writeLifecycleEvent(_ name: String) {
        guard healthStore.enabled else { return }
        var events = historyDefaults.array(forKey: Self.lifecycleKey) as? [[String: Any]] ?? []
        let now = CheckedIntegerConversion.epochMs()
        events.append(["ts": now, "event": name])
        events.removeAll { ($0["ts"] as? Int64 ?? 0) < now - Self.disconnectRetentionMs }
        persistPropertyListRecords(Array(events.suffix(500)), forKey: Self.lifecycleKey)
    }

    private func logBle(uuid: String, event: String, detail: String) {
        let now = CheckedIntegerConversion.epochMs()
        batteryHistoryQueue.async { [self] in writeBleLog(uuid: uuid, event: event, detail: detail, now: now) }
    }

    private func writeBleLog(uuid: String, event: String, detail: String, now: Int64) {
        guard healthStore.enabled else { return }
        let key = "ble_diagnostics_log_\(uuid)"
        var entries = historyDefaults.array(forKey: key) as? [[String: Any]] ?? []
        entries.append(["ts": now, "event": event, "detail": detail])
        entries.removeAll { ($0["ts"] as? Int64 ?? 0) < now - 24 * 3600 * 1000 }
        persistPropertyListRecords(Array(entries.suffix(500)), forKey: key)
    }

    private func recordAudioPacket(uuid: String, value: Data) {
        guard diagnosticsEnabled else { return }
        guard value.count >= 3 else { return }
        let index = Int(value[0]) | (Int(value[1]) << 8)
        let previous = lastPacketIndex[uuid]
        let delta = previous.map { (index - $0 + 65_536) % 65_536 } ?? 1
        if delta == 0 { return } // Duplicate packet.
        let counted = Int64(delta > 4096 ? 1 : delta) // Stream restart becomes a new baseline.
        audioReceived[uuid, default: 0] += 1
        audioExpected[uuid, default: 0] += counted
        lastPacketIndex[uuid] = index
        let now = CheckedIntegerConversion.epochMs()
        let firmware = observedFirmware[uuid]
        batteryHistoryQueue.async { [self] in
            updatePacketHistory(uuid: uuid, counted: counted, now: now, firmware: firmware)
        }
    }

    private func updatePacketHistory(uuid: String, counted: Int64, now: Int64, firmware: String?) {
        let defaults = UserDefaults.standard
        let nowDate = Date(timeIntervalSince1970: Double(now) / 1000)
        guard let window = OmiLocalDayWindow.covering(nowDate, cached: packetDayWindow) else { return }
        packetDayWindow = window
        OmiBleEnergyPolicy.recordPacketDay(
            &packetDays[uuid, default: historyDefaults.array(forKey: "ble_packet_days_\(uuid)") as? [[String: Any]] ?? []],
            day: window.startMs, expected: counted, now: now
        ) {
            var metadata: [String: Any] = ["identity_epoch": healthStore.epoch, "app_build": OmiDeviceHealthStore.build]
            metadata["firmware"] = firmware ?? defaults.string(forKey: "ble_observed_firmware_\(uuid)")
            return metadata
        }
        // Counters above stay in memory for every frame. The disk rewrite of
        // disconnect history runs only while an outage marker is open, and at
        // most once a second when that write fails. Audio delivery does not
        // read this function.
        var memory = audioOutageMemory[uuid] ?? OmiAudioOutageMemory()
        let marker = memory.start(revision: healthStore.outageRevision) { self.healthStore.openSince(uuid) }
        audioOutageMemory[uuid] = memory
        guard let marker else { return }
        guard outagePersistGate.allow(uuid, nowMs: now) else { return }
        let key = Self.historyKey(uuid)
        var history = historyDefaults.array(forKey: key) as? [[String: Any]] ?? []
        if let row = history.lastIndex(where: { ($0["timestamp"] as? Int64) == marker }) {
            history[row]["lostAudioSeconds"] = Double(max(0, now - marker)) / 1000
            history[row]["lostAudioResolvedAt"] = now
        } else {
            history = Array((history + [["timestamp": marker, "lostAudioResolvedAt": now, "identity_epoch": healthStore.epoch]]).suffix(Self.maxDisconnectHistory))
        }
        let persisted = persistPropertyListRecords(history, forKey: key)
        // Audio resumed. Drop the start marker only after some durable
        // recovery exists. A failed history write keeps the marker unless a
        // separate small stamp lands, so the outage cannot vanish. A later
        // success must not delete that stamp until its start is a resolved
        // history entry; otherwise the earlier outage is recorded nowhere.
        if persisted {
            retireRecoveryStampIfDurable(uuid: uuid, history: history, in: defaults)
            defaults.removeObject(forKey: "ble_audio_outage_\(uuid)")
            persistPropertyListRecords(packetDays[uuid] ?? [], forKey: "ble_packet_days_\(uuid)")
            memory.noteCleared(revision: healthStore.outageRevision)
            audioOutageMemory[uuid] = memory
            outagePersistGate.succeeded(uuid)
        } else if persistAudioRecoveryStamp(uuid: uuid, start: marker, resolvedAt: now, in: defaults) {
            defaults.removeObject(forKey: "ble_audio_outage_\(uuid)")
            memory.noteCleared(revision: healthStore.outageRevision)
            audioOutageMemory[uuid] = memory
            outagePersistGate.succeeded(uuid)
        } else {
            outagePersistGate.failed(uuid, nowMs: now)
        }
    }

    private func persistAudioRecoveryStamp(uuid: String, start: Int64, resolvedAt: Int64, in defaults: UserDefaults) -> Bool {
        do {
            try SafeDefaults.store(.dictionary([
                "start": .int64(start),
                "resolved_at": .int64(resolvedAt),
                "identity_epoch": .int64(healthStore.epoch),
            ]), forKey: "ble_audio_recovery_\(uuid)", in: defaults)
            return true
        } catch {
            return false
        }
    }

    /// A disconnect row can share the stamp's timestamp without
    /// `lostAudioResolvedAt`. That is not proof the recovery was stored.
    private static func historyContainsResolvedStart(_ start: Int64, in history: [[String: Any]]) -> Bool {
        history.contains { ($0["timestamp"] as? Int64) == start && $0["lostAudioResolvedAt"] != nil }
    }

    /// Delete the fallback stamp only after its resolution is in history.
    /// Fold a missing start into the ring when that does not evict another
    /// record; otherwise leave the stamp for Dart's `audio_outage_resolved_start`
    /// import. A later failed history write may still replace the stamp.
    private func retireRecoveryStampIfDurable(uuid: String, history: [[String: Any]], in defaults: UserDefaults) {
        let stampKey = "ble_audio_recovery_\(uuid)"
        guard let recovery = defaults.dictionary(forKey: stampKey) else { return }
        guard let start = recovery["start"] as? Int64,
              let resolvedAt = recovery["resolved_at"] as? Int64 else {
            defaults.removeObject(forKey: stampKey)
            return
        }
        if Self.historyContainsResolvedStart(start, in: history) {
            defaults.removeObject(forKey: stampKey)
            return
        }
        var folded = history
        if let index = folded.lastIndex(where: { ($0["timestamp"] as? Int64) == start }) {
            folded[index]["lostAudioSeconds"] = Double(max(0, resolvedAt - start)) / 1000
            folded[index]["lostAudioResolvedAt"] = resolvedAt
        } else if folded.count < Self.maxDisconnectHistory {
            folded.append([
                "timestamp": start,
                "lostAudioResolvedAt": resolvedAt,
                "identity_epoch": recovery["identity_epoch"] as? Int64 ?? healthStore.epoch,
            ])
        } else {
            return
        }
        guard persistPropertyListRecords(folded, forKey: Self.historyKey(uuid)),
              Self.historyContainsResolvedStart(start, in: folded) else { return }
        defaults.removeObject(forKey: stampKey)
    }

    private func readFirmwareDiagnosticsIfDue(_ peripheral: CBPeripheral, uuid: String) {
        let now = ProcessInfo.processInfo.systemUptime
        if let last = lastDiagnosticsReadUptime[uuid], now - last < 15 * 60 { return }
        guard let diagnostic = peripheral.services?.first(where: { $0.uuid == Self.diagnosticsServiceUuid })?
            .characteristics?.first(where: { $0.uuid == Self.diagnosticsCharUuid }) else { return }
        // Throttle attempts too: unsupported/failed reads must not create a retry storm.
        lastDiagnosticsReadUptime[uuid] = now
        peripheral.readValue(for: diagnostic)
    }

    private func recordFirmwareDiagnostics(uuid: String, data: Data) {
        guard diagnosticsEnabled else { return }
        guard let value = OmiBleFirmwareDiagnostics.parse(data, timestampMs: CheckedIntegerConversion.epochMs()) else { return }
        chargingState[uuid] = value["charging"] as? Bool
        if let charging = chargingState[uuid] {
            let now = CheckedIntegerConversion.epochMs()
            batteryHistoryQueue.async { [self] in
                rehydrateBatteryBaselineIfNeeded(uuid: uuid)
                if lastPersistedBatteryCharging[uuid] == nil, let ts = lastPersistedBatteryTimestampMs[uuid],
                   now - ts <= OmiBleEnergyPolicy.batteryBackfillMaxAgeMs {
                    lastPersistedBatteryCharging[uuid] = charging
                    let key = Self.batteryHistoryKey(uuid)
                    let history = historyDefaults.array(forKey: key) as? [[String: Any]] ?? []
                    if let updated = OmiBleEnergyPolicy.backfillLatestBatteryCharging(history, charging: charging, nowMs: now) {
                        persistPropertyListRecords(updated, forKey: key)
                    }
                }
            }
        }
        var stamped = value
        stamped["identity_epoch"] = diagnosticsEpoch
        stamped["app_build"] = OmiDeviceHealthStore.build
        stamped["firmware"] = firmwareObserved(uuid)
        batteryHistoryQueue.async { [self, stamped] in
            let key = "ble_diagnostics_firmware_\(uuid)"
            var reads = historyDefaults.array(forKey: key) as? [[String: Any]] ?? []
            reads.append(stamped)
            // 15-minute reads over the worst-case catch-up window: 4/hour * 24 * 8.
            // maybeEmit can roll up yesterday - 6, whose start is nearly eight days old
            // when the app runs late in the current day, so the ring must cover the
            // seven prior days plus the current partial day.
            persistPropertyListRecords(Array(reads.suffix(Self.maxFirmwareDiagnosticsEntries)), forKey: key)
        }
        logBle(uuid: uuid, event: "firmware_diagnostics_read", detail: "v\(data[0])")
    }

    func getExtendedDeviceDiagnostics(uuid: String, completion: @escaping (Result<String, Error>) -> Void) {
        guard diagnosticsEnabled else { return completion(.success("{}")) }
        let epoch = diagnosticsEpoch
        let generation = diagnosticsGeneration
        let samples = rssiHistory[uuid] ?? []
        let snapshot: [String: Any] = [
            "observed_at": CheckedIntegerConversion.epochMs(),
            "audio_packets_received": audioReceived[uuid] ?? 0,
            "audio_packets_expected": audioExpected[uuid] ?? 0,
            "connected_at": connectionStartTimes[uuid] ?? 0,
            "connect_pending_since_ms": connectPendingSince[uuid] ?? 0,
            "saved_reconnect_enabled": savedReconnect.contains(uuid),
            "reconnect_suppressed": manuallyDisconnected.contains(uuid) || pairingLostBlocked.contains(uuid),
            "reconnect_scan_active": savedScanTargets.contains(uuid) || diagnosticScanTargets.contains(uuid),
            "reconnect_scan_results_seen": scanObservations[uuid] ?? 0,
            "capture_health": captureSnapshots[uuid] ?? [:],
            "identity_epoch": epoch,
        ]

        batteryHistoryQueue.async { [snapshot] in
            let defaults = UserDefaults.standard
            var data = snapshot
            data["audio_outage_started_at"] = self.healthStore.openSince(uuid)
            data["audio_packet_days"] = self.packetDays[uuid] ?? (self.historyDefaults.array(forKey: "ble_packet_days_\(uuid)") ?? [])
            data["disconnect_history_v2"] = self.historyDefaults.array(forKey: Self.historyKey(uuid)) ?? []
            data["battery_history_v2"] = self.historyDefaults.array(forKey: Self.batteryHistoryKey(uuid)) ?? []
            data["rssi_samples"] = samples.map { ["ts": $0.ts, "rssi": $0.rssi] }
            data["firmware_diagnostics"] = self.historyDefaults.array(forKey: "ble_diagnostics_firmware_\(uuid)") ?? []
            data["lifecycle_events"] = self.historyDefaults.array(forKey: Self.lifecycleKey) ?? []
            data["ble_log"] = self.historyDefaults.array(forKey: "ble_diagnostics_log_\(uuid)") ?? []
            data["capture_health_history"] = self.historyDefaults.array(forKey: "ble_capture_health_\(uuid)") ?? []
            if let countersSince = defaults.object(forKey: "ble_diagnostics_counters_since_\(uuid)") {
                data["counters_since"] = countersSince
            }
            if let recovery = defaults.dictionary(forKey: "ble_audio_recovery_\(uuid)"),
               recovery["identity_epoch"] as? Int64 == epoch,
               let resolvedStart = recovery["start"] as? Int64,
               let resolvedAt = recovery["resolved_at"] as? Int64 {
                data["audio_outage_resolved_start"] = resolvedStart
                data["audio_outage_resolved_at"] = resolvedAt
            }
            let encoded = try? SafeJSON.data(withJSONObject: data)
            let result = encoded.flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
            DispatchQueue.main.async {
                let current = self.diagnosticsGeneration == generation && self.diagnosticsEnabled && self.diagnosticsEpoch == epoch
                completion(.success(current ? result : "{}"))
            }
        }
    }

    /// Sample the UIApplication state from whatever thread we're on. The BLE
    /// callbacks run on the main queue already (centralManager was created with
    /// queue: nil) so this is safe, but we guard anyway for restoration paths.
    private func currentAppState() -> String {
        let state: UIApplication.State
        if Thread.isMainThread {
            state = UIApplication.shared.applicationState
        } else {
            state = DispatchQueue.main.sync { UIApplication.shared.applicationState }
        }
        switch state {
        case .active: return "foreground"
        case .inactive: return "inactive"
        case .background: return "background"
        @unknown default: return ""
        }
    }

    private static func bleReasonString(from error: Error?) -> String {
        if OmiBlePairingPolicy.isPairingLost(error) {
            return "pairing_lost"
        }
        guard let cbError = error as? CBError else { return "clean_disconnect" }
        switch cbError.code {
        case .connectionTimeout: return "connection_timeout"
        case .peripheralDisconnected: return "remote_device_terminated"
        case .connectionFailed: return "connection_failed_instant_passed"
        case .peerRemovedPairingInformation: return "pairing_lost"
        default: return "gatt_error_\(cbError.code.rawValue)"
        }
    }

    private func markPairingLost(uuid: String) {
        pairingLostBlocked.insert(uuid)
        manuallyDisconnected.insert(uuid)
        reconnectIntent.suppress(uuid)
        endSavedScan(uuid, reason: "pairing_lost")
        logBle(uuid: uuid, event: "connect_cancelled", detail: "pairing_lost_requires_user_recovery")
    }

    private func shouldAutoReconnect(uuid: String, pairingLost: Bool) -> Bool {
        !manuallyDisconnected.contains(uuid) && !pairingLost && !pairingLostBlocked.contains(uuid)
    }

    /// Append a disconnect/fail event to the per-device history ring buffer.
    /// `eventType` is "disconnect" for an established link lost, or "fail_to_connect"
    /// for a connect attempt that never reached didConnect.
    private func persistDisconnectEvent(
        uuid: String,
        reason: String?,
        reasonCode: Int,
        isManual: Bool,
        eventType: String
    ) {
        let ringRead = eventType == "disconnect"
            ? ringReadDiagnostics.disconnected(uuid, now: OmiRingReadDiagnostics.now()) : [:]
        guard diagnosticsEnabled else { return }
        let now = CheckedIntegerConversion.epochMs()
        let startedAt = connectionStartTimes[uuid] ?? 0
        let durationMs: Int64 = (eventType == "disconnect" && startedAt > 0) ? (now - startedAt) : 0

        let trend = OmiBleRssiDiagnostics.trend(samples: rssiHistory[uuid] ?? [], nowMs: now)
        var event: [String: Any] = [
            "timestamp": now,
            "reason": isManual ? "manual" : (reason ?? "unknown"),
            "reasonCode": reasonCode,
            "isManual": isManual,
            "eventType": eventType,
            "lastRssi": lastRssi[uuid] ?? 0,
            "lastRssiAgeMs": OmiBleRssiDiagnostics.ageMs(samples: rssiHistory[uuid] ?? [], nowMs: now),
            "audioPacketsReceived": audioReceived[uuid] ?? 0,
            "audioPacketsExpected": audioExpected[uuid] ?? 0,
            "connectionDurationMs": durationMs,
            "appState": currentAppState(),
            "timeToReconnectMs": 0,
            "rssiTrend": trend,
        ]
        event.merge(ringRead) { _, observed in observed }
        event["identity_epoch"] = diagnosticsEpoch
        event["app_build"] = OmiDeviceHealthStore.build
        event["firmware"] = firmwareObserved(uuid)
        batteryHistoryQueue.async { [self, event] in
            writeDisconnectEvent(uuid: uuid, event: event, eventType: eventType, isManual: isManual, now: now)
        }
    }

    private func writeDisconnectEvent(uuid: String, event: [String: Any], eventType: String, isManual: Bool, now: Int64) {
        if eventType == "disconnect" {
            healthStore.end(uuid, at: now)
            // A manual disconnect never seeds a reconnect-latency marker.
            if !isManual { healthStore.recordDisconnect(uuid, at: now) }
        }
        let defaults = UserDefaults.standard
        let key = OmiBleManager.historyKey(uuid)
        var history = historyDefaults.array(forKey: key) as? [[String: Any]] ?? []

        history.append(event)
        var recovery = reconnectDiagnostics[uuid, default: OmiBleReconnectDiagnostics()]
        recovery.recordEvent(timestampMs: now, eventType: eventType, isManual: isManual)
        reconnectDiagnostics[uuid] = recovery
        history = recovery.retainedHistory(
            history, nowMs: now, retentionMs: Self.disconnectRetentionMs, limit: Self.maxDisconnectHistory,
            timestampOf: OmiBleReconnectDiagnostics.retentionTimestamp
        )

        persistPropertyListRecords(history, forKey: key)
        persistPropertyListRecords(packetDays[uuid] ?? [], forKey: "ble_packet_days_\(uuid)")
        writeBleLog(uuid: uuid, event: eventType, detail: event["reason"] as? String ?? "unknown", now: now)
        if eventType == "fail_to_connect" { incrementFailToConnectCount(uuid: uuid) }

        if eventType == "disconnect" {
            if healthStore.enabled {
                let start = defaults.object(forKey: "ble_audio_outage_\(uuid)") as? Int64 ?? now
                pendingAudioRecovery[uuid] = start
                try? SafeDefaults.store(.int64(start), forKey: "ble_audio_outage_\(uuid)", in: defaults)
            }
        }
    }

    /// On successful didConnect, attribute the recovery interval to the event
    /// that started it, even when later connection attempts failed.
    private func backfillTimeToReconnect(uuid: String, marker: Int64?, hadConnection: Bool, now: Int64) {
        let defaults = UserDefaults.standard
        var pending = reconnectDiagnostics.removeValue(forKey: uuid) ?? OmiBleReconnectDiagnostics()
        if let start = marker ?? (defaults.object(forKey: "ble_audio_outage_\(uuid)") as? Int64) {
            pending.recordEvent(timestampMs: start, eventType: "disconnect", isManual: false)
        }
        let key = OmiBleManager.historyKey(uuid)
        let history = historyDefaults.array(forKey: key) as? [[String: Any]] ?? []
        if let updated = pending.backfilledHistory(
            history, nowMs: now, hadConnection: hadConnection || defaults.object(forKey: "ble_audio_outage_\(uuid)") != nil,
            timestampOf: OmiBleReconnectDiagnostics.eventTimestamp,
            resolvedAtOf: { $0["lostAudioResolvedAt"] as? Int64 },
            onLookupMiss: { start in
                self.writeBleLog(uuid: uuid, event: "reconnect_history_lookup_miss", detail: "start=\(start)", now: now)
            },
            withDuration: { event, duration in
                var updated = event
                updated["timeToReconnectMs"] = duration
                return updated
            }
        ) { persistPropertyListRecords(updated, forKey: key) }
    }

    private func incrementReconnectionCount(uuid: String) {
        let defaults = UserDefaults.standard
        let key = OmiBleManager.reconnectKey(uuid)
        let count = defaults.integer(forKey: key)
        try? SafeDefaults.store(.int(count + 1), forKey: key, in: defaults)
    }

    private func incrementFailToConnectCount(uuid: String) {
        let defaults = UserDefaults.standard
        let key = OmiBleManager.failToConnectKey(uuid)
        let count = defaults.integer(forKey: key)
        try? SafeDefaults.store(.int(count + 1), forKey: key, in: defaults)
    }

    func getDeviceDiagnostics(uuid: String, completion: @escaping (Result<BleDeviceDiagnostics, Error>) -> Void) {
        let generation = diagnosticsGeneration
        let connectedAt = connectionStartTimes[uuid] ?? 0
        let bytes = nativeBackgroundBytesConsumed[uuid] ?? 0
        let packets = nativeBackgroundPacketsConsumed[uuid] ?? 0
        batteryHistoryQueue.async { [self] in
            let defaults = UserDefaults.standard
            let history = historyDefaults.array(forKey: OmiBleManager.historyKey(uuid)) as? [[String: Any]] ?? []
            let reconnectCount = defaults.integer(forKey: OmiBleManager.reconnectKey(uuid))
            let failToConnectCount = defaults.integer(forKey: OmiBleManager.failToConnectKey(uuid))

            let events = history.map { obj -> BleDisconnectEvent in
                BleDisconnectEvent(
                    timestamp: obj["timestamp"] as? Int64 ?? 0,
                    reason: obj["reason"] as? String ?? "unknown",
                    reasonCode: Int64(obj["reasonCode"] as? Int ?? -1),
                    isManual: obj["isManual"] as? Bool ?? false,
                    eventType: OmiBleReconnectDiagnostics.eventType(obj),
                    lastRssi: obj["lastRssi"] as? Int64 ?? 0,
                    connectionDurationMs: obj["connectionDurationMs"] as? Int64 ?? 0,
                    appState: obj["appState"] as? String ?? "",
                    timeToReconnectMs: obj["timeToReconnectMs"] as? Int64 ?? 0,
                    rssiTrend: obj["rssiTrend"] as? String ?? ""
                )
            }

            let result = BleDeviceDiagnostics(
                disconnectHistory: events,
                reconnectionCount: Int64(reconnectCount),
                connectedAt: connectedAt,
                failToConnectCount: Int64(failToConnectCount),
                nativeBackgroundBytesConsumed: bytes,
                nativeBackgroundPacketsConsumed: packets
            )
            DispatchQueue.main.async {
                completion(.success(self.diagnosticsGeneration == generation ? result : BleDeviceDiagnostics(
                    disconnectHistory: [], reconnectionCount: 0, connectedAt: 0, failToConnectCount: 0,
                    nativeBackgroundBytesConsumed: 0, nativeBackgroundPacketsConsumed: 0
                )))
            }
        }
    }

    // MARK: - Battery History

    private static func batteryHistoryKey(_ uuid: String) -> String { "\(batteryHistoryKeyPrefix)\(uuid)" }

    /// The in-memory throttle baseline is lost on process restart; restore it
    /// from the newest persisted history entry before evaluating the first
    /// notification. Without this, a relaunch can rewrite the entire history
    /// ring even when the battery level has not meaningfully changed.
    private func rehydrateBatteryBaselineIfNeeded(uuid: String) {
        guard batteryBaselineRehydrated.insert(uuid).inserted else { return }
        guard let history = historyDefaults.array(forKey: Self.batteryHistoryKey(uuid)) as? [[String: Any]],
              let last = history.last,
              let ts = last["ts"] as? Int64,
              let level = last["level"] as? Int
        else { return }
        lastPersistedBatteryLevel[uuid] = level
        lastPersistedBatteryTimestampMs[uuid] = ts
        lastPersistedBatteryCharging[uuid] = last["charging"] as? Bool
    }

    /// Avoid reading the retiring identity's firmware while erasure is pending.
    private func firmwareObserved(_ uuid: String) -> String? {
        observedFirmware[uuid] ?? (pendingErasures == 0 ? UserDefaults.standard.string(forKey: "ble_observed_firmware_\(uuid)") : nil)
    }

    private func persistBatteryReading(uuid: String, level: Int) {
        guard diagnosticsEnabled else { return }
        guard let now = CheckedIntegerConversion.int64(Date().timeIntervalSince1970 * 1000) else { return }
        let charging = chargingState[uuid]
        let epoch = diagnosticsEpoch
        let firmwareSnapshot = observedFirmware[uuid]
        batteryHistoryQueue.async { [self] in
            guard healthStore.enabled else { return }
            rehydrateBatteryBaselineIfNeeded(uuid: uuid)
            guard OmiBleEnergyPolicy.shouldPersistBatteryReading(
                previousLevel: lastPersistedBatteryLevel[uuid],
                previousTimestampMs: lastPersistedBatteryTimestampMs[uuid],
                level: level,
                nowMs: now,
                chargingChanged: lastPersistedBatteryCharging[uuid] != charging
            ) else { return }

            lastPersistedBatteryLevel[uuid] = level
            lastPersistedBatteryTimestampMs[uuid] = now
            lastPersistedBatteryCharging[uuid] = charging
            let defaults = UserDefaults.standard
            let key = OmiBleManager.batteryHistoryKey(uuid)
            var history = self.historyDefaults.array(forKey: key) as? [[String: Any]] ?? []

            let cutoff = now - OmiBleManager.batteryHistoryRetentionMs
            history.removeAll { ($0["ts"] as? Int64 ?? 0) < cutoff }

            var point = OmiBleEnergyPolicy.batteryHistoryEntry(timestampMs: now, level: level, charging: charging)
            point["identity_epoch"] = epoch
            point["app_build"] = OmiDeviceHealthStore.build
            point["firmware"] = firmwareSnapshot ?? defaults.string(forKey: "ble_observed_firmware_\(uuid)")
            history.append(point)

            if history.count > OmiBleManager.maxBatteryHistoryEntries {
                history = Array(history.suffix(OmiBleManager.maxBatteryHistoryEntries))
            }

            let records: [[String: PlistValue]] = history.compactMap { entry in
                guard let timestamp = entry["ts"] as? Int64,
                      let batteryLevel = entry["level"] as? Int else { return nil }
                var record: [String: PlistValue] = ["ts": .int64(timestamp), "level": .int(batteryLevel)]
                if let epoch = entry["identity_epoch"] as? Int64 { record["identity_epoch"] = .int64(epoch) }
                if let build = entry["app_build"] as? String { record["app_build"] = .string(build) }
                if let firmware = entry["firmware"] as? String { record["firmware"] = .string(firmware) }
                if let charging = entry["charging"] as? Bool { record["charging"] = .bool(charging) }
                return record
            }
            do {
                try SafeDefaults.setPlistRecords(records, forKey: key, in: self.historyDefaults)
            } catch {
                return
            }
        }
    }

    func getBatteryHistory(uuid: String, completion: @escaping (Result<[BleBatteryPoint], Error>) -> Void) {
        let generation = diagnosticsGeneration
        batteryHistoryQueue.async { [self] in
            let key = Self.batteryHistoryKey(uuid)
            let history = historyDefaults.array(forKey: key) as? [[String: Any]] ?? []
            let cutoff = CheckedIntegerConversion.epochMs() - Self.batteryHistoryRetentionMs
            let points = history.compactMap { obj -> BleBatteryPoint? in
                guard let ts = obj["ts"] as? Int64, let level = obj["level"] as? Int, ts >= cutoff else { return nil }
                return BleBatteryPoint(timestamp: ts, level: Int64(level))
            }
            DispatchQueue.main.async {
                completion(.success(self.diagnosticsGeneration == generation ? points : []))
            }
        }
    }

    // MARK: - Audio Batch Helpers

    private func emitPeripheralDisconnected(_ uuid: String, error: String?,
                                            completion: @escaping (Result<Void, PigeonError>) -> Void) {
        audioBatches.flush(uuid)
        flutterApi?.onPeripheralDisconnected(peripheralUuid: uuid, error: error, completion: completion)
    }

    private func flushAudio(_ uuid: String, characteristic: CBCharacteristic) {
        guard let service = characteristic.service else { return }
        audioBatches.flush(uuid, stream: .init(service: fullUuidString(service.uuid),
                                               characteristic: fullUuidString(characteristic.uuid)))
    }

    private func cleanupPeripheral(_ peripheralUuid: String) {
        audioBatches.end(peripheralUuid)
        forwardedBatteryLevel.removeValue(forKey: peripheralUuid)
        if parkedLiveMark?.uuid == peripheralUuid { parkedLiveMark = nil }
        notificationRoutes.invalidate(peripheralUuid)
        sampledLinks.removeValue(forKey: peripheralUuid)
        headlessRetiringLinks.remove(peripheralUuid)
        timedOutNotifications = timedOutNotifications.filter { !$0.hasPrefix(peripheralUuid.lowercased() + ":") }
        freshConnections.remove(peripheralUuid)
        for key in notificationRequests.keys.filter({ $0.hasPrefix(peripheralUuid.lowercased() + ":") }) {
            finishNotification(key, uuid: peripheralUuid, error: PigeonError(code: "DISCONNECTED", message: "Link ended before notification confirmation", details: nil))
        }
        stopRssiDiagnosticsPolling(uuid: peripheralUuid)
        discoveredServices.removeValue(forKey: peripheralUuid)
        readyNotified.remove(peripheralUuid)
        failedReadyRequests.remove(peripheralUuid)
        discoveryStartedAt.removeValue(forKey: peripheralUuid)
        finishReadyRequest(uuid: peripheralUuid)

        // Clean up pending completions
        let completionKeys = readCompletions.keys.filter { $0.hasPrefix(peripheralUuid.lowercased()) }
        for key in completionKeys {
            let pending = readCompletions.removeValue(forKey: key) ?? []
            pending.forEach { $0.completion(.failure(PigeonError(code: "DISCONNECTED", message: "Peripheral disconnected", details: nil))) }
        }
        lateReadReply = lateReadReply.filter { !$0.hasPrefix(peripheralUuid.lowercased()) }
        lateWriteReply = lateWriteReply.filter { !$0.hasPrefix(peripheralUuid.lowercased()) }
        let writeKeys = writeCompletions.keys.filter { $0.hasPrefix(peripheralUuid.lowercased()) }
        for key in writeKeys {
            let pending = writeCompletions.removeValue(forKey: key) ?? []
            pending.forEach { $0.completion(.failure(PigeonError(code: "DISCONNECTED", message: "Peripheral disconnected", details: nil))) }
        }
    }
}

// MARK: - CBCentralManagerDelegate

extension OmiBleManager: CBCentralManagerDelegate {

    private func cancelConnectionWithoutCapture(_ peripheral: CBPeripheral, uuid: String) {
        if peripheral.state == .disconnected {
            headlessRetiringLinks.remove(uuid)
            return
        }
        headlessRetiringLinks.insert(uuid)
        // willRestoreState can arrive before the first powered-on callback.
        guard centralManager?.state == .poweredOn,
              peripheral.state == .connected || peripheral.state == .connecting else { return }
        logBle(uuid: uuid, event: "connect_cancelled", detail: "headless_audio_custody")
        centralManager?.cancelPeripheralConnection(peripheral)
    }

    /// Keeps a headless relaunch running until Dart manages the pendant; see OmiHeadlessAdoptionHold.
    private func holdUntilDartAdopts(_ uuid: String) {
        guard adoptionHold.wait(uuid) else { return }
        logBle(uuid: uuid, event: "headless_hold", detail: "started")
        startAdoptionHold()
    }

    private func startAdoptionHold() {
        adoptionHoldTask = UIApplication.shared.beginBackgroundTask(withName: "omi.ble.adopt") { [weak self] in
            self?.endAdoptionHold(adopted: nil)
        }
        // Cancelled with its hold: a timer frozen by suspension must not end the next one.
        let timeout = DispatchWorkItem { [weak self] in self?.endAdoptionHold(adopted: nil) }
        adoptionHoldTimeout = timeout
        DispatchQueue.main.asyncAfter(deadline: .now() + OmiHeadlessAdoptionHold.limit, execute: timeout)
    }

    /// The user left the app before Dart took a pendant: from here iOS may suspend it, so Dart gets a full
    /// hold, and a wake that became due on screen is armed.
    @objc private func watchForDartInBackground() {
        if !adoptionHold.waiting.isEmpty, adoptionHoldTimeout == nil { startAdoptionHold() }
        for uuid in savedReconnect { armHeadlessWake(uuid) }
    }

    /// Leaves a connect request with the OS for a pendant Dart missed. Its completion resumes or
    /// relaunches the app, and `didConnect` gives Dart another hold. The link itself is dropped
    /// unread, so the pendant keeps recording to its storage meanwhile.
    private func armHeadlessWake(_ uuid: String) {
        // iOS restores Bluetooth on a launch by the user too. On screen the app is not suspended and Dart is
        // still starting, however slowly: there is nothing to wake, and Dart connects by itself.
        guard UIApplication.shared.applicationState == .background else { return }
        let now = reconnectClock()
        guard centralManager?.state == .poweredOn, !canConnect(uuid), !headlessRetiringLinks.contains(uuid),
              savedReconnect.contains(uuid), shouldAutoReconnect(uuid: uuid, pairingLost: false),
              let remaining = adoptionHold.wakeRemaining(uuid, now: now) else { return }
        let known = peripherals[uuid] ?? UUID(uuidString: uuid).flatMap {
            centralManager?.retrievePeripherals(withIdentifiers: [$0]).first
        }
        guard let peripheral = known, peripheral.state != .connected else { return }
        peripheral.delegate = self
        peripherals[uuid] = peripheral
        let startDelay = max(remaining, (savedConnectRetryAfter[uuid] ?? 0) - now)
        if startDelay > 0, connectPacing.refusesDelay.contains(uuid) {
            switch connectPacing.undelayedWake(uuid, now: now) {
            case .pending: return
            case .send:
                // Sent in the refusal's own callback: iOS may suspend the app before any timer fires.
                connectPacing.sentUndelayedWake(uuid)
                logBle(uuid: uuid, event: "headless_wake", detail: "armed:undelayed")
                submitConnect(peripheral, uuid: uuid, startDelay: 0)
            case .wait(let floor): connectAfterAppWait(peripheral, uuid: uuid, delay: floor)
            case .spent: logBle(uuid: uuid, event: "headless_wake", detail: "ended:until_adopted")
            }
            return
        }
        logBle(uuid: uuid, event: "headless_wake", detail: "armed:start_delay_s=\(Int(startDelay))")
        submitConnect(peripheral, uuid: uuid, startDelay: startDelay)
    }

    private func endAdoptionHold(adopted uuid: String?) {
        if let uuid, adoptionHold.owesWake(uuid), !headlessRetiringLinks.contains(uuid),
           centralManager?.state == .poweredOn, let peripheral = peripherals[uuid], peripheral.state == .connecting {
            // Dart must not inherit the wake's start delay; its own request follows.
            logBle(uuid: uuid, event: "headless_wake", detail: "retired")
            centralManager?.cancelPeripheralConnection(peripheral)
        }
        if let uuid { connectPacing.adopted(uuid) }
        let onScreen = UIApplication.shared.applicationState != .background
        let ended = uuid.map { adoptionHold.adopted($0) ? [$0] : [] }
            ?? (onScreen ? [] : adoptionHold.expire(now: reconnectClock()))
        // On screen a pendant keeps waiting for Dart; only the runtime taken for it is given back.
        guard !ended.isEmpty || (uuid == nil && onScreen) else { return }
        for pendant in ended {
            logBle(uuid: pendant, event: "headless_hold", detail: uuid == nil ? "expired" : "adopted")
            armHeadlessWake(pendant) // Before the task ends: iOS may suspend the app right after.
        }
        adoptionHoldTimeout?.cancel()
        adoptionHoldTimeout = nil
        let task = adoptionHoldTask
        adoptionHoldTask = .invalid
        guard task != .invalid else { return }
        if uuid == nil {
            UIApplication.shared.endBackgroundTask(task)
        } else {
            // Dart's connect is sent later in this same main-thread turn. iOS can suspend the app 0.1 s after
            // the task ends, and then nothing would be left with the OS.
            DispatchQueue.main.async { UIApplication.shared.endBackgroundTask(task) }
        }
    }

    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        let state = getBluetoothState()
        if state == "on" || state == "off" { appendLifecycleEvent("bluetooth_\(state)") }
        if state == "unauthorized" { appendLifecycleEvent("bluetooth_permission_denied") }
        NSLog("[OmiBle] centralManagerDidUpdateState: \(state), flutterApi=\(flutterApi != nil)")
        if central.state != .poweredOn { audioBatches.flushAll() }
        flutterApi?.onBluetoothStateChanged(state: state) { _ in }

        if central.state == .poweredOn {
            for uuid in headlessRetiringLinks {
                if let peripheral = peripherals[uuid] {
                    cancelConnectionWithoutCapture(peripheral, uuid: uuid)
                }
            }
            for uuid in savedReconnect where shouldAutoReconnect(uuid: uuid, pairingLost: false) {
                reconcileSavedReconnect(uuid, source: "adapter_on")
            }
            // Legacy/restored owners may precede Dart's first saved-intent configuration.
            for uuid in everConnected.subtracting(savedReconnect) where shouldAutoReconnect(uuid: uuid, pairingLost: false) {
                if let peripheral = peripherals[uuid], peripheral.state != .connected {
                    issueConnect(peripheral, uuid: uuid, source: "adapter_on_restored")
                }
            }
            updateReconnectScan()
        } else {
            for uuid in savedReconnect {
                logBle(uuid: uuid, event: "reconnect_waiting", detail: "adapter=\(state)")
            }
        }

        if central.state == .poweredOn, !deferredConnects.isEmpty {
            let deferred = deferredConnects
            deferredConnects.removeAll()
            for uuid in deferred where dartConnectionTargets.contains(uuid) { connectPeripheral(uuid: uuid) }
        }

        // Execute queued scan if Bluetooth just became ready
        if central.state == .poweredOn, let pending = pendingScan {
            NSLog("[OmiBle] Executing queued scan (timeout=\(pending.timeout))")
            startScan(timeout: pending.timeout, serviceUuids: pending.serviceUuids)
        }
        finishPickerRestore()
    }

    func centralManager(_ central: CBCentralManager, willRestoreState dict: [String: Any]) {
        OmiBluetoothLaunchDiagnostics.record("restore_launch")
        appendLifecycleEvent("corebluetooth_restored")
        // CoreBluetooth can relaunch the process directly into the background;
        // applicationDidEnterBackground is not delivered for that lifecycle.
        // Start the native accounting window here so restored notifications are
        // represented in diagnostics instead of silently dropped.
        if UIApplication.shared.applicationState != .active {
            markBackgroundTelemetryStart()
        }

        // Restore previously connected peripherals after app relaunch
        if let restoredPeripherals = dict[CBCentralManagerRestoredStatePeripheralsKey] as? [CBPeripheral] {
            var uuids: [String] = []
            for peripheral in restoredPeripherals {
                let uuid = peripheralUuidString(peripheral)
                peripheral.delegate = self
                peripherals[uuid] = peripheral
                if !shouldAutoReconnect(uuid: uuid, pairingLost: false) {
                    // The process may have died after persisting the user's block
                    // but before cancelling the OS request. Retire that restored
                    // request too, including an already-connected restored link.
                    logBle(uuid: uuid, event: "connect_cancelled", detail: "restored_user_or_pairing_block")
                    central.cancelPeripheralConnection(peripheral)
                    continue
                }
                // An inherited link can still be in its prior live mode. Even
                // Limitless flash drain starts headlessly only on a fresh link.
                guard canConnect(uuid), peripheral.state != .connected || dartConnectionTargets.contains(uuid) else {
                    cancelConnectionWithoutCapture(peripheral, uuid: uuid)
                    if !dartConnectionTargets.contains(uuid) { holdUntilDartAdopts(uuid) }
                    continue
                }
                // State-restored peripherals have already connected in a prior
                // process lifetime; count a later connection as a reconnect.
                everConnected.insert(uuid)
                uuids.append(uuid)

                // Re-establish connection if not already connected. CoreBluetooth
                // may restore a complete GATT snapshot, so use it immediately.
                if peripheral.state == .connected {
                    beginPowerPolicies(for: peripheral, uuid: uuid)
                    startHealthSession(uuid)
                    if let bleServices = completedBleServices(for: peripheral) {
                        completeDeviceReady(peripheral, uuid: uuid, bleServices: bleServices, source: "restored_cache")
                    } else {
                        discoverServices(for: peripheral, uuid: uuid)
                    }
                } else if central.state == .poweredOn {
                    issueConnect(peripheral, uuid: uuid, source: "state_restoration")
                }
            }
            flutterApi?.onStateRestored(peripheralUuids: uuids) { _ in }
        }
        if central.state == .poweredOn {
            for uuid in savedReconnect { reconcileSavedReconnect(uuid, source: "restoration_saved_target") }
        }
    }

    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral, advertisementData: [String: Any], rssi RSSI: NSNumber) {
        let uuid = peripheralUuidString(peripheral)
        guard !isStranger(uuid) else { return }
        peripheral.delegate = self
        peripherals[uuid] = peripheral
        if var probe = presenceProbe, probe.ids.contains(uuid) {
            probe.seen[uuid] = max(probe.seen[uuid] ?? Int.min, RSSI.intValue)
            presenceProbe = probe
        }
        for target in savedScanTargets.union(diagnosticScanTargets) {
            scanObservations[target, default: 0] += 1
            if scanObservations[target] == 1 || target == uuid {
                logBle(uuid: target, event: "reconnect_scan_result", detail: "saved_target=\(target == uuid),rssi=\(RSSI.intValue)")
            }
        }

        let advertisedServices = advertisementData[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID] ?? []
        markBeeLink(uuid, services: advertisedServices)
        let serviceUuids = advertisedServices.map { $0.uuidString }

        let blePeripheral = BlePeripheral(
            uuid: uuid,
            name: OmiBleDiscoveryNaming.discoveredName(
                advertisedLocalName: advertisementData[CBAdvertisementDataLocalNameKey] as? String,
                cachedName: peripheral.name,
                advertisementData: advertisementData
            ),
            rssi: Int64(RSSI.intValue),
            serviceUuids: serviceUuids
        )

        flutterApi?.onPeripheralDiscovered(peripheral: blePeripheral) { _ in }
        if savedReconnect.contains(uuid), shouldAutoReconnect(uuid: uuid, pairingLost: false),
           peripheral.state == .disconnected || peripheral.state == .connecting {
            savedRetryTasks.removeValue(forKey: uuid)?.cancel()
            endSavedScan(uuid, reason: "saved_target_discovered")
            issueConnect(peripheral, uuid: uuid, source: "scan_result")
        }
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        let uuid = peripheralUuidString(peripheral)
        guard peripherals[uuid] === peripheral else { return }
        connectPacing.settled(uuid)
        // An OS-owned pending connect can complete as restoration cancels it.
        guard canConnect(uuid), !headlessRetiringLinks.contains(uuid) else {
            cancelConnectionWithoutCapture(peripheral, uuid: uuid)
            if adoptionHold.owesWake(uuid) { holdUntilDartAdopts(uuid) }
            return
        }
        logBle(uuid: uuid, event: "connect_completed", detail: "pending_since_ms=\(connectPendingSince.removeValue(forKey: uuid) ?? 0)")
        endSavedScan(uuid, reason: "connected")
        diagnosticScanStarted.remove(uuid)
        ringReadDiagnostics.connected(uuid)
        NSLog("[OmiBle] didConnect: \(peripheral.name ?? "<nil>"), uuid=\(uuid)")

        let connectionStartedAt = CheckedIntegerConversion.epochMs()
        healthStore.enqueueConnection(uuid, at: connectionStartedAt, knownInProcess: everConnected.contains(uuid)) {
            [self] hadConnection, marker in
            if hadConnection { incrementReconnectionCount(uuid: uuid) }
            backfillTimeToReconnect(uuid: uuid, marker: marker, hadConnection: hadConnection, now: connectionStartedAt)
        }
        everConnected.insert(uuid)
        freshConnections.insert(uuid)
        readyNotified.remove(uuid)
        discoveryStartedAt.removeValue(forKey: uuid)
        pairingRecoveryInFlight.remove(uuid)
        connectionStartTimes[uuid] = connectionStartedAt
        lastRssi.removeValue(forKey: uuid)
        rssiHistory.removeValue(forKey: uuid)
        // The charging flag comes only from firmware diagnostics reads, and the
        // state may have changed while disconnected. Clear it so new battery
        // points stay unknown (counted conservatively as drain by the rollup)
        // until the next read re-stamps the actual state; a retained stale
        // charging=true would exclude real drain intervals and the backfill
        // cannot correct an explicit flag.
        chargingState.removeValue(forKey: uuid)
        lastPacketIndex.removeValue(forKey: uuid)
        audioReceived[uuid] = 0
        audioExpected[uuid] = 0
        sampledLinks.removeValue(forKey: uuid)
        beginPowerPolicies(for: peripheral, uuid: uuid)
        logBle(uuid: uuid, event: "connected", detail: "")

        peripheral.delegate = self
        // Each new link starts with the narrow Bee look again.
        beeWideDiscovery.remove(uuid)
        discoverServices(for: peripheral, uuid: uuid)
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: Error?) {
        let uuid = peripheralUuidString(peripheral)
        guard OmiCaptureReconnect.acceptsDownCallback(
            currentOwner: peripherals[uuid] === peripheral, connected: peripheral.state == .connected
        ) else { return }
        savedRetryTasks.removeValue(forKey: uuid)?.cancel()
        if connectPacing.failed(uuid, error: error, now: reconnectClock()) {
            logBle(uuid: uuid, event: "connect_start_delay_refused", detail: "app_holds_the_wait")
        }
        logBle(uuid: uuid, event: "connect_down_callback", detail: "pending_since_ms=\(connectPendingSince.removeValue(forKey: uuid) ?? 0)")
        let isManual = manuallyDisconnected.contains(uuid)
        let pairingLost = OmiBlePairingPolicy.isPairingLost(error)
            || pairingRecoveryInFlight.remove(uuid) != nil
        if pairingLost { markPairingLost(uuid: uuid) }
        if !isManual, savedReconnect.contains(uuid) {
            savedRetryAttempts[uuid, default: 0] += 1
            savedConnectRetryAfter[uuid] = reconnectClock()
                + connectPacing.retryDelay(uuid, attempt: savedRetryAttempts[uuid] ?? 0)
        }
        if let recovery = captureReconnects[uuid] {
            cleanupPeripheral(uuid)
            recovery.finish(false)
            recovery.settleResume(true)
            if captureReconnects[uuid] === recovery { captureReconnects.removeValue(forKey: uuid) }
            scheduleSavedRetry(peripheral, uuid: uuid)
            return
        }
        NSLog("[OmiBle] didFailToConnect: \(peripheral.name ?? "<nil>"), uuid=\(uuid), error=\(error?.localizedDescription ?? "nil")")
        cleanupPeripheral(uuid)

        if !isManual {
            let reason = Self.bleReasonString(from: error)
            let code = (error as? CBError)?.code.rawValue ?? -1
            persistDisconnectEvent(
                uuid: uuid,
                reason: reason,
                reasonCode: Int(code),
                isManual: false,
                eventType: "fail_to_connect"
            )
        }

        emitPeripheralDisconnected(uuid, error: pairingLost ? "pairing_lost" : error?.localizedDescription) { _ in }

        reportSavedReconnect(uuid, result: pairingLost ? "failed:pairing_lost" : "failed:connect")
        if savedReconnect.contains(uuid) {
            scheduleSavedRetry(peripheral, uuid: uuid)
            return
        }

        // Retry previously-connected peripherals — otherwise a failed connect silently
        // drops the user. iOS queues this at the chipset level; it's free while waiting.
        if !isManual, shouldAutoReconnect(uuid: uuid, pairingLost: pairingLost), hasEverConnected(uuid) {
            DispatchQueue.main.asyncAfter(deadline: .now() + OmiBeeLinkPolicy.recoveryDelay(bee: isBeeLink(uuid))) { [weak self] in
                guard let self = self, self.shouldAutoReconnect(uuid: uuid, pairingLost: false),
                      self.centralManager?.state == .poweredOn else { return }
                self.issueConnect(peripheral, uuid: uuid, source: "native_recovery")
            }
        }
    }

    func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral, error: Error?) {
        let uuid = peripheralUuidString(peripheral)
        guard OmiCaptureReconnect.acceptsDownCallback(
            currentOwner: peripherals[uuid] === peripheral, connected: peripheral.state == .connected
        ) else { return }
        savedRetryTasks.removeValue(forKey: uuid)?.cancel()
        connectPacing.settled(uuid)
        logBle(uuid: uuid, event: "connect_down_callback", detail: "pending_since_ms=\(connectPendingSince.removeValue(forKey: uuid) ?? 0)")
        let isManual = manuallyDisconnected.contains(uuid)
        let pairingLost = OmiBlePairingPolicy.isPairingLost(error)
            || pairingRecoveryInFlight.remove(uuid) != nil
        NSLog("[OmiBle] didDisconnect: \(peripheral.name ?? "<nil>"), uuid=\(uuid), error=\(error?.localizedDescription ?? "nil")")
        if !isManual {
            persistDisconnectEvent(uuid: uuid, reason: Self.bleReasonString(from: error), reasonCode: (error as? CBError)?.code.rawValue ?? -1, isManual: false, eventType: "disconnect")
        }
        cleanupPeripheral(uuid)

        if pairingLost {
            markPairingLost(uuid: uuid)
        }

        // Finalize the in-progress batch recording so it's saved + ingestable right away
        // (a plain BLE disconnect never delivers another packet to trigger the gap finalize).
        OmiBatchAudioWriter.shared.stop("disconnected")
        LimitlessFlashDrainEngine.shared.onDeviceDisconnected(uuid)

        if let recovery = captureReconnects[uuid] {
            connectionStartTimes.removeValue(forKey: uuid)
            recovery.didDisconnect(pairingLost: pairingLost || isManual)
            if recovery.stage == .finished {
                recovery.settleResume(true)
                if captureReconnects[uuid] === recovery { captureReconnects.removeValue(forKey: uuid) }
                scheduleSavedRetry(peripheral, uuid: uuid)
            }
            return
        }
        captureSessions[uuid]?.disconnected(recovering: false)

        connectionStartTimes.removeValue(forKey: uuid)

        // Capture policy must not classify localized OS error prose. Manual
        // cancellation wins even if CoreBluetooth also reports a timeout.
        let captureDisconnectReason = pairingLost ? "pairing_lost" : (isManual ? "manual" : Self.bleReasonString(from: error))
        emitPeripheralDisconnected(uuid, error: captureDisconnectReason) { _ in }
        if savedReconnect.contains(uuid) {
            reportSavedReconnect(uuid, result: pairingLost ? "failed:pairing_lost" : "failed:disconnected")
            if shouldAutoReconnect(uuid: uuid, pairingLost: pairingLost), central.state == .poweredOn {
                // Establish the OS request in this callback, before iOS can suspend us.
                issueConnect(peripheral, uuid: uuid, source: "unexpected_disconnect")
            }
            return
        }


        // Auto-reconnect unless manually disconnected
        if !isManual, shouldAutoReconnect(uuid: uuid, pairingLost: pairingLost) {
            DispatchQueue.main.asyncAfter(deadline: .now() + OmiBeeLinkPolicy.recoveryDelay(bee: isBeeLink(uuid))) { [weak self] in
                guard let self = self, self.shouldAutoReconnect(uuid: uuid, pairingLost: false),
                      self.centralManager?.state == .poweredOn else { return }
                // iOS handles this at the BLE chipset level — zero CPU/radio cost while waiting
                self.issueConnect(peripheral, uuid: uuid, source: "native_recovery")
            }
        }
    }
}

// MARK: - CBPeripheralDelegate

extension OmiBleManager: CBPeripheralDelegate {

    func peripheral(_ peripheral: CBPeripheral, didModifyServices invalidatedServices: [CBService]) {
        let uuid = peripheralUuidString(peripheral)
        guard peripherals[uuid] === peripheral else { return }
        audioBatches.flush(uuid)
        notificationRoutes.invalidate(uuid)
        discoveredServices[uuid]?.removeAll { service in invalidatedServices.contains { $0 === service } }
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        let uuid = peripheralUuidString(peripheral)
        guard peripherals[uuid] === peripheral else { return }
        guard !readyNotified.contains(uuid), !failedReadyRequests.contains(uuid) else { return }

        // The narrow Bee look found no 128-bit Bee service: look at every service once, without using
        // the discovery retry.
        if beeNarrowDiscovery.remove(uuid) != nil, error == nil,
           !(peripheral.services ?? []).contains(where: { $0.uuid == OmiBeeLinkPolicy.serviceUuid }) {
            beeWideDiscovery.insert(uuid)
            logBle(uuid: uuid, event: "bee_discovery_all_services", detail: "")
            discoverServices(for: peripheral, uuid: uuid)
            return
        }

        guard error == nil, let services = peripheral.services, !services.isEmpty else {
            logBle(uuid: uuid, event: "service_discovery_failed", detail: error?.localizedDescription ?? "no_services")
            retryDiscoveryIfNeeded(for: peripheral, uuid: uuid, reason: "services_error")
            return
        }
        notificationRoutes.invalidate(uuid)
        discoveredServices[uuid] = services
        markBeeLink(uuid, services: services.map { $0.uuid })

        if let bleServices = completedBleServices(for: peripheral) {
            completeDeviceReady(peripheral, uuid: uuid, bleServices: bleServices, source: "discovery")
            return
        }

        // CoreBluetooth may have restored characteristics for some services.
        for service in services where service.characteristics == nil {
            let beeService = isBeeLink(uuid) && service.uuid == OmiBeeLinkPolicy.serviceUuid
            peripheral.discoverCharacteristics(beeService
                ? [OmiBeeLinkPolicy.controlCharacteristicUuid, OmiBeeLinkPolicy.audioCharacteristicUuid] : nil,
                for: service)
        }
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        let uuid = peripheralUuidString(peripheral)
        guard peripherals[uuid] === peripheral else { return }
        notificationRoutes.invalidate(uuid)
        guard !readyNotified.contains(uuid), !failedReadyRequests.contains(uuid) else { return }

        if let error {
            logBle(uuid: uuid, event: "characteristic_discovery_failed", detail: error.localizedDescription)
            retryDiscoveryIfNeeded(for: peripheral, uuid: uuid, reason: "characteristics_error")
            return
        }

        // Check if all services have had their characteristics discovered.
        if let bleServices = completedBleServices(for: peripheral) {
            completeDeviceReady(peripheral, uuid: uuid, bleServices: bleServices, source: "discovery")
        }
    }

    func peripheral(_ peripheral: CBPeripheral, didReadRSSI RSSI: NSNumber, error: Error?) {
        let uuid = peripheralUuidString(peripheral)
        guard error == nil, peripheral.state == .connected, sampledLinks[uuid] == ObjectIdentifier(peripheral) else { return }
        let value = Int64(RSSI.intValue)
        // Always remember the latest sample — used to annotate disconnect events
        // so we can tell signal-driven drops apart from drops with healthy RSSI.
        lastRssi[uuid] = value

        // Append to the trajectory window used by rssiTrend classification.
        let now = CheckedIntegerConversion.epochMs()
        var samples = rssiHistory[uuid] ?? []
        samples.append((ts: now, rssi: value))
        if samples.count > OmiBleManager.rssiHistoryLimit {
            samples.removeFirst(samples.count - OmiBleManager.rssiHistoryLimit)
        }
        rssiHistory[uuid] = samples

        // Forward to Flutter only while the diagnostics screen has subscribed.
        if isRssiStreamingEnabled, diagnosticsRssiPeripheralUuid == uuid {
            flutterApi?.onRssiUpdate(peripheralUuid: uuid, rssi: value) { _ in }
        }
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic, error: Error?) {
        guard let route = notificationRoutes.route(
            for: characteristic, link: peripheral, liveAudio: Self.liveAudioCharacteristics, omiAudio: Self.audioCharUuid,
            peripherals: peripherals, discoveredServices: discoveredServices
        ) else { return }
        let uuid = route.uuid
        let serviceUuid = route.stream.service
        let charUuid = route.stream.characteristic
        let key = route.key

        if characteristic.uuid != Self.diagnosticsCharUuid && OmiBleConnectionPolicy.requiresPairingRecovery(error) {
            beginPairingRecovery(for: peripheral, uuid: uuid)
        }

        // A timed-out read's late reply belongs to no waiter: issue the next op instead.
        // On a notifying characteristic it is indistinguishable from a notification.
        let lateReply = lateReadReply.remove(key) != nil
        if lateReply {
            DispatchQueue.main.async { [weak self] in self?.issueNextRead(key) }
            if !characteristic.isNotifying { return }
        }

        // Handle pending read completion
        if !lateReply, var queue = readCompletions[key], !queue.isEmpty {
            let completion = queue.removeFirst().completion
            readCompletions[key] = queue.isEmpty ? nil : queue
            defer { issueNextRead(key) }
            if let error = error {
                completion(.failure(error))
            } else {
                let data = characteristic.value ?? Data()
                if charUuid == "00002a26-0000-1000-8000-00805f9b34fb", let firmware = String(data: data, encoding: .utf8) {
                    observedFirmware[uuid] = firmware
                    // FIFO after any battery sample already queued, and off main.
                    batteryHistoryQueue.async {
                        try? SafeDefaults.store(.string(firmware), forKey: "ble_observed_firmware_\(uuid)")
                    }
                }
                completion(.success(FlutterStandardTypedData(bytes: data)))
            }
            return
        }

        if characteristic.uuid == Self.diagnosticsCharUuid {
            if error == nil, let value = characteristic.value { recordFirmwareDiagnostics(uuid: uuid, data: value) }
            return
        }

        // Handle notification
        guard error == nil, peripheral.state == .connected,
              let data = characteristic.value, !data.isEmpty else { return }

        guard peripherals[uuid] === peripheral else { return }
        ringReadDiagnostics.received(uuid, characteristic: charUuid, data: data, now: OmiRingReadDiagnostics.now())
        guard captureReconnects[uuid]?.disconnected != false else { return }
        let wasTransferring = captureStorageProgress.isActive(uuid, now: ProcessInfo.processInfo.systemUptime)
        captureStorageProgress.received(uuid, characteristic: charUuid, now: ProcessInfo.processInfo.systemUptime)
        if !wasTransferring && captureStorageProgress.isActive(uuid, now: ProcessInfo.processInfo.systemUptime) {
            logBle(uuid: uuid, event: "capture_recovery_deferred", detail: "storage_notification_progress")
        }

        if characteristic.uuid == Self.audioCharUuid {
            guard route.isCurrentOmiAudio else { return }
            recordAudioPacket(uuid: uuid, value: data)
            if pendingVoiceQuestion?.peripheralUuid == uuid { pendingVoiceQuestion?.append(packet: data) }
            if data.count > 3 { captureSessions[uuid]?.audio() }
        }

        if characteristic.uuid == OmiBleManager.batteryLevelCharUuid, let firstByte = data.first {
            persistBatteryReading(uuid: uuid, level: Int(firstByte))
            readFirmwareDiagnosticsIfDue(peripheral, uuid: uuid)
        }

        // Limitless Transcribe Later: while batch mode targets this pendant's RX
        // characteristic, the flash-drain engine consumes the packet natively.
        if LimitlessFlashDrainEngine.shared.handle(
            peripheralUuid: uuid,
            serviceUuid: serviceUuid,
            characteristicUuid: charUuid,
            value: data
        ) {
            recordNativeBackgroundPacket(uuid: uuid, bytes: data.count)
            return
        }

        // Batch (offline) mode: store audio natively and skip the Dart forward so the
        // Flutter engine stays idle. Returns true only for the configured audio
        // characteristic while batch mode is on; everything else falls through.
        if OmiBatchAudioWriter.shared.handle(
            peripheralUuid: uuid,
            serviceUuid: serviceUuid,
            characteristicUuid: charUuid,
            value: data
        ) {
            recordNativeBackgroundPacket(uuid: uuid, bytes: data.count)
            return
        }

        guard !pairingRecoveryInFlight.contains(uuid), !failedReadyRequests.contains(uuid) else { return }
        if absorbedBeforeDart(uuid, stream: route.stream, value: data) { return }
        guard let flutterApi else {
            if characteristic.uuid == Self.audioCharUuid {
                OmiBluetoothLaunchDiagnostics.recordAudioDropBeforeFlutter()
            } else if characteristic.uuid == Self.buttonCharUuid {
                if OmiPendantButtonMapping.fromUserDefaults().isAskTrigger(data) {
                    voiceQuestionTapBeforeFlutter(uuid: uuid)
                }
            }
            return
        }
        let isAudio = route.isAudio || (charUuid == Self.plaudNotify && data.first == 2)
        if isAudio && bleAudioBatchingEnabled {
            beginPowerPolicies(for: peripheral, uuid: uuid)
            audioBatches.append(uuid, link: peripheral, stream: route.stream, value: data)
            return
        }
        if !isAudio { audioBatches.flush(uuid) }
        let typedData = FlutterStandardTypedData(bytes: data)
        flutterApi.onCharacteristicValueUpdated(
            peripheralUuid: uuid,
            serviceUuid: serviceUuid,
            characteristicUuid: charUuid,
            value: typedData
        ) { _ in }
    }

    func peripheral(_ peripheral: CBPeripheral, didWriteValueFor characteristic: CBCharacteristic, error: Error?) {
        let uuid = peripheralUuidString(peripheral)
        guard let service = characteristic.service else { return }

        let key = "\(uuid):\(fullUuidString(service.uuid)):\(fullUuidString(characteristic.uuid))".lowercased()

        if lateWriteReply.remove(key) != nil {
            DispatchQueue.main.async { [weak self] in self?.issueNextWrite(key) }
        } else if var queue = writeCompletions[key], !queue.isEmpty {
            let completion = queue.removeFirst().completion
            writeCompletions[key] = queue.isEmpty ? nil : queue
            defer { issueNextWrite(key) }
            if let error = error {
                completion(.failure(error))
            } else {
                completion(.success(()))
            }
        }

        if OmiBleConnectionPolicy.requiresPairingRecovery(error) {
            beginPairingRecovery(for: peripheral, uuid: uuid)
        }
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateNotificationStateFor characteristic: CBCharacteristic, error: Error?) {
        let uuid = peripheralUuidString(peripheral)
        let charUuid = fullUuidString(characteristic.uuid)
        if peripherals[uuid] === peripheral, !characteristic.isNotifying { flushAudio(uuid, characteristic: characteristic) }
        if let service = characteristic.service {
            let key = "\(uuid):\(fullUuidString(service.uuid)):\(charUuid)".lowercased()
            if notificationRequests[key]?.characteristic === characteristic {
                finishNotification(key, uuid: uuid, error: error)
            }
        }
        if let error = error {
            NSLog("[OmiBle] Failed to update notification state for \(charUuid): \(error.localizedDescription)")
            if OmiBleConnectionPolicy.requiresPairingRecovery(error) {
                beginPairingRecovery(for: peripheral, uuid: uuid)
            }
        } else {
            NSLog("[OmiBle] Notification state updated for \(charUuid): isNotifying=\(characteristic.isNotifying)")
        }
    }

    /// Dart's voice question toggle, kept natively while no Flutter engine runs: the first tap starts a
    /// question, the second (or 15 s) ends it. Each tap gets Dart's acknowledgement vibration at once.
    private func voiceQuestionTapBeforeFlutter(uuid: String) {
        guard UserDefaults.standard.object(forKey: "flutter.omiButtonActionsEnabled") as? Bool ?? true else { return }
        // Signed out, nobody could be sent the answer: count the tap as lost instead of keeping a recording.
        guard let owner = UserDefaults.standard.string(forKey: "flutter.uid"), !owner.isEmpty else {
            OmiBluetoothLaunchDiagnostics.recordButtonTapBeforeFlutter()
            return
        }
        writeCharacteristic(peripheralUuid: uuid, serviceUuid: Self.speakerServiceUuid,
                            characteristicUuid: Self.speakerCharUuid,
                            data: FlutterStandardTypedData(bytes: Data([1]))) { _ in }
        if pendingVoiceQuestion != nil {
            finishVoiceQuestionBeforeFlutter()
            return
        }
        pendingVoiceQuestion = OmiPendingVoiceQuestion(ownerUid: owner, peripheralUuid: uuid, startedAt: Date())
        pendingVoiceQuestionRevision &+= 1
        let revision = pendingVoiceQuestionRevision
        logBle(uuid: uuid, event: "voice_question_before_flutter", detail: "started")
        DispatchQueue.main.asyncAfter(deadline: .now() + OmiPendingVoiceQuestion.maxSeconds) { [weak self] in
            guard let self, self.pendingVoiceQuestionRevision == revision else { return }
            self.finishVoiceQuestionBeforeFlutter()
        }
    }

    private func finishVoiceQuestionBeforeFlutter() {
        guard let question = pendingVoiceQuestion else { return }
        pendingVoiceQuestion = nil
        pendingVoiceQuestionRevision &+= 1
        let saved = question.save(in: OmiPendingVoiceQuestion.directory())
        // Dart reports a tap it never received as a no_flutter_engine drop.
        if !saved { OmiBluetoothLaunchDiagnostics.recordButtonTapBeforeFlutter() }
        logBle(uuid: question.peripheralUuid, event: "voice_question_before_flutter",
               detail: saved ? "saved:\(question.frames.count)" : "not_saved:\(question.frames.count)")
    }

    private func beginPairingRecovery(for peripheral: CBPeripheral, uuid: String) {
        guard pairingRecoveryInFlight.insert(uuid).inserted else { return }
        NSLog("[OmiBle] GATT authentication failed for \(uuid); pairing recovery required")
        markPairingLost(uuid: uuid)
        emitPeripheralDisconnected(uuid, error: "pairing_lost") { _ in }
        centralManager?.cancelPeripheralConnection(peripheral)
    }
}
