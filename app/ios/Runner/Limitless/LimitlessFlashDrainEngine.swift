import CryptoKit
import Flutter
import Foundation

/// Native flash-drain engine for the Limitless pendant (Transcribe Later).
///
/// With batch mode on, the pendant records to its onboard flash (the Dart connector
/// suppresses live streaming). This engine periodically drains that flash with the
/// Flutter engine idle: it queries the storage state (msg21), switches the pendant
/// into download mode (msg8 {1,0}), reassembles the pushed flash pages, appends the
/// extracted opus frames to `LimitlessBatchAudioWriter`, and ACKs (msg7) — strictly
/// after an fsync barrier, because an ACK deletes the pendant's copy. When caught up
/// (or stalled) it returns the pendant to record-to-flash ({0,0}). A damaged page is
/// asked for again before anything after it is ACKed (`LimitlessPageCheck`).
///
/// Hooked from `OmiBleManager`; all state is confined to `queue`. Wire codec lives
/// in `LimitlessProtocol` (pure, mirrors the Android/Dart golden fixtures).
final class LimitlessFlashDrainEngine {
    static let shared = LimitlessFlashDrainEngine()

    private static let limitlessServiceUuid = "632de001-604c-446b-a80f-7963e950f3fb"
    private static let limitlessRxCharUuid = "632de003-604c-446b-a80f-7963e950f3fb"
    private static let limitlessTxCharUuid = "632de002-604c-446b-a80f-7963e950f3fb"

    private let cycleMs = 90_000
    private let firstCycleDelayMs = 5_000
    private let statusTimeoutMs = 8_000
    private let stallMs: Int64 = 30_000
    private let stallCheckMs = 5_000
    private let ackEveryPages = 25
    private let modeSettleMs = 500
    private let storageFullFraction = 0.05

    private enum Phase { case idle, awaitingStatus, draining }

    private struct Config {
        let deviceId: String
        let serviceUuid: String
        let characteristicUuid: String
    }

    private let queue = DispatchQueue(label: "com.omi.limitlessDrain", qos: .utility)
    private let writer = LimitlessBatchAudioWriter()

    // All fields below are queue-confined.
    private var phase: Phase = .idle
    private var deviceUuid: String?
    private var messageIndex = 0
    private var requestId: Int64 = 0
    private var fragments = LimitlessFragmentAssembler()
    private var endPage = 0
    private var maxSeenPageIndex = -1
    private var lastAppendedPageIndex = -1
    private var lastAckedPageIndex = -1
    private var pagesSinceAck = 0
    private var pageCheck = LimitlessPageCheck()
    private var drainId = 0
    private var givenUp = (unreadable: 0, missing: 0)
    private var lastPageAtMs: Int64 = 0
    private var cycleTimer: DispatchSourceTimer?
    private var statusTimeoutTask: DispatchWorkItem?
    private var stallCheckTimer: DispatchSourceTimer?

    private init() {}

    /// A fresh Limitless link does not enable live streaming by itself. Only
    /// admit the saved Transcribe Later route: audio stays in flash until the
    /// native drain has subscribed, written the pages and fsynced before ACK.
    func canDrainAfterRelaunch(_ peripheralUuid: String, defaults: UserDefaults = .standard) -> Bool {
        guard let config = loadConfig(from: defaults) else { return false }
        return config.deviceId == peripheralUuid.lowercased()
            && config.serviceUuid == Self.limitlessServiceUuid
            && config.characteristicUuid == Self.limitlessRxCharUuid
    }

    /// Call on the main queue where the manager fires onDeviceReady. Subscribes the
    /// configured RX characteristic natively so drain works even when Dart never
    /// subscribed (state restoration without the Flutter engine).
    func onDeviceReady(_ peripheralUuid: String) {
        if let config = loadConfig(), config.deviceId == peripheralUuid.lowercased() {
            OmiBleManager.shared.subscribeCharacteristic(
                peripheralUuid: peripheralUuid,
                serviceUuid: config.serviceUuid,
                characteristicUuid: config.characteristicUuid
            ) { result in
                if case .failure(let error) = result {
                    NSLog("[LimitlessDrain] Subscription failed: \(error.localizedDescription)")
                }
            }
        }
        queue.async {
            if let config = self.loadConfig(), config.deviceId != peripheralUuid.lowercased() { return }
            self.deviceUuid = peripheralUuid
            if self.phase != .draining { self.setBoolPref("pendantDraining", false) }
            self.cycleTimer?.cancel()
            let timer = DispatchSource.makeTimerSource(queue: self.queue)
            timer.schedule(
                deadline: .now() + .milliseconds(self.firstCycleDelayMs),
                repeating: .milliseconds(self.cycleMs),
                leeway: .seconds(15)
            )
            timer.setEventHandler { [weak self] in self?.runCycle() }
            timer.resume()
            self.cycleTimer = timer
        }
    }

    func onDeviceDisconnected(_ peripheralUuid: String) {
        queue.async {
            guard self.deviceUuid?.lowercased() == peripheralUuid.lowercased() else { return }
            self.cycleTimer?.cancel()
            self.cycleTimer = nil
            self.resetDrainState("disconnected")
            self.deviceUuid = nil
            self.messageIndex = 0
            self.requestId = 0
            self.writer.stop("ble_disconnected")
        }
    }

    func stop(_ reason: String) {
        queue.async {
            self.cycleTimer?.cancel()
            self.cycleTimer = nil
            self.resetDrainState(reason)
        }
        writer.stop(reason)
    }

    /// Returns true when the packet was consumed for the drain engine (batch config
    /// matches this device + RX characteristic) — the caller must then skip the Dart
    /// forward so the Flutter engine stays idle.
    @discardableResult
    func handle(peripheralUuid: String, serviceUuid: String, characteristicUuid: String, value: Data) -> Bool {
        guard let config = loadConfig() else { return false }
        guard config.deviceId == peripheralUuid.lowercased() else { return false }
        guard config.serviceUuid == serviceUuid.lowercased(),
            config.characteristicUuid == characteristicUuid.lowercased() else { return false }
        queue.async { self.processPacket(value) }
        return true
    }

    // MARK: - Cycle (on `queue`)

    private func runCycle() {
        guard let uuid = deviceUuid else { return }
        guard phase == .idle else { return }
        guard let config = loadConfig() else {
            writer.stop("batch_disabled")
            return
        }
        guard config.deviceId == uuid.lowercased() else { return }

        phase = .awaitingStatus
        write(uuid, LimitlessProtocol.encodeSetCurrentTime(
            messageIndex: nextMessageIndex(), requestId: nextRequestId(), timestampMs: nowMs()))
        write(uuid, LimitlessProtocol.encodeGetDeviceStatus(
            messageIndex: nextMessageIndex(), requestId: nextRequestId()))

        statusTimeoutTask?.cancel()
        let task = DispatchWorkItem { [weak self] in
            guard let self = self else { return }
            if self.phase == .awaitingStatus {
                NSLog("[LimitlessDrain] storage status timed out — retrying next cycle")
                self.phase = .idle
            }
        }
        statusTimeoutTask = task
        queue.asyncAfter(deadline: .now() + .milliseconds(statusTimeoutMs), execute: task)
    }

    private func processPacket(_ data: Data) {
        if phase == .awaitingStatus, let state = LimitlessProtocol.parseDeviceStatus(data) {
            onStorageState(state)
        }

        guard let packet = LimitlessProtocol.parseBlePacket(data),
              let complete = fragments.add(
                index: packet.index, seq: packet.seq, numFrags: packet.numFrags, payload: packet.payload)
        else { return }

        if phase == .draining {
            for page in LimitlessProtocol.parsePendantMessage(complete) {
                processFlashPage(page)
            }
        }
    }

    private func onStorageState(_ state: LimitlessProtocol.StorageState) {
        publishStorageState(state)
        guard phase == .awaitingStatus else { return }
        statusTimeoutTask?.cancel()
        statusTimeoutTask = nil

        let pageCount = state.newestFlashPage - state.oldestFlashPage + 1
        if state.newestFlashPage < state.oldestFlashPage || pageCount <= 0 {
            phase = .idle
            return
        }

        guard let uuid = deviceUuid else {
            phase = .idle
            return
        }
        fragments.reset()
        endPage = state.newestFlashPage
        maxSeenPageIndex = -1
        lastAppendedPageIndex = -1
        lastAckedPageIndex = -1
        pagesSinceAck = 0
        pageCheck.begin(device: uuid, oldestPage: state.oldestFlashPage)
        drainId += 1
        lastPageAtMs = nowMs()
        phase = .draining
        setBoolPref("pendantDraining", true)
        NSLog("[LimitlessDrain] drain start: pages \(state.oldestFlashPage)..\(state.newestFlashPage) (\(pageCount))")
        write(uuid, LimitlessProtocol.encodeDownloadFlashPages(
            messageIndex: nextMessageIndex(), requestId: nextRequestId(), batchMode: true, realTime: false))

        stallCheckTimer?.cancel()
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(
            deadline: .now() + .milliseconds(stallCheckMs),
            repeating: .milliseconds(stallCheckMs),
            leeway: .seconds(1)
        )
        timer.setEventHandler { [weak self] in
            guard let self = self else { return }
            if self.phase == .draining, self.nowMs() - self.lastPageAtMs > self.stallMs {
                self.finishDrain("stall")
            }
        }
        timer.resume()
        stallCheckTimer = timer
    }

    private func processFlashPage(_ page: LimitlessProtocol.FlashPage) {
        guard phase == .draining else { return } // an earlier page of the same message ended the drain
        lastPageAtMs = nowMs()
        guard let index = page.index else { return }

        let checked = pageCheck.take(index, readable: page.unreadable == nil)
        givenUp.missing += checked.missing
        switch checked.step {
        case .skip:
            return
        case .askAgain:
            askAgain()
            return
        case .giveUp:
            guard let raw = page.unreadable, let owner = UserDefaults.standard.string(forKey: "flutter.uid"),
                LimitlessDamagedPages.save(raw, session: page.session, page: index, owner: owner)
            else {
                NSLog("[LimitlessDrain] damaged page not saved — it stays on the pendant")
                finishDrain("damaged_page_not_saved")
                return
            }
            givenUp.unreadable += 1
        case .keep:
            break
        }

        if !page.opusFrames.isEmpty {
            if !writer.append(page.opusFrames, pageTimestampMs: page.timestampMs) {
                NSLog("[LimitlessDrain] append failed (storage guard?) — pausing drain without ACKing unwritten pages")
                finishDrain("append_failed")
                return
            }
        }
        lastAppendedPageIndex = max(lastAppendedPageIndex, index)
        maxSeenPageIndex = max(maxSeenPageIndex, index)
        pagesSinceAck += 1

        if pagesSinceAck >= ackEveryPages {
            if !ackWritten() {
                finishDrain("fsync_failed")
                return
            }
        }
        if maxSeenPageIndex >= endPage {
            finishDrain("caught_up")
        }
    }

    /// ACKs the pages before the damaged one, then restarts the transfer. The pendant serves again
    /// from its oldest unACKed page, which is the damaged one.
    private func askAgain() {
        guard ackWritten() else {
            finishDrain("fsync_failed")
            return
        }
        // Pages keep arriving until the stop, so further damaged ones are counted in the same round.
        let drain = drainId
        for (wait, on) in [(modeSettleMs, false), (2 * modeSettleMs, true)] {
            queue.asyncAfter(deadline: .now() + .milliseconds(wait)) { [weak self] in
                guard let self = self, self.phase == .draining, self.drainId == drain else { return }
                self.setDownloadMode(on)
            }
        }
    }

    /// Does nothing once batch mode was turned off mid-drain: the Dart connector then owns the mode
    /// ({0,1}) and a late {0,0} here would silently stop realtime streaming.
    private func setDownloadMode(_ on: Bool) {
        guard let uuid = deviceUuid, loadConfig() != nil else { return }
        write(uuid, LimitlessProtocol.encodeDownloadFlashPages(
            messageIndex: nextMessageIndex(), requestId: nextRequestId(), batchMode: on, realTime: false))
    }

    /// fsync barrier, then ACK everything appended so far. Never ACKs unwritten pages.
    /// On a failed barrier the watermark rolls back to the last ACK — a later ACK is
    /// up-to-index and would otherwise cover the unconfirmed pages — and the caller
    /// must end the drain so those pages redeliver next cycle.
    @discardableResult
    private func ackWritten() -> Bool {
        guard let uuid = deviceUuid else { return true }
        if lastAppendedPageIndex <= lastAckedPageIndex { return true }
        if !writer.syncToDisk() {
            NSLog("[LimitlessDrain] fsync failed — dropping ACK watermark, pages redrain next cycle")
            lastAppendedPageIndex = lastAckedPageIndex
            return false
        }
        if givenUp != (0, 0) {
            NSLog("[LimitlessDrain] gave up on damaged pages: unreadable=\(givenUp.unreadable) (saved) missing=\(givenUp.missing)")
            givenUp = (0, 0)
        }
        write(uuid, LimitlessProtocol.encodeAcknowledgeProcessedData(
            messageIndex: nextMessageIndex(), requestId: nextRequestId(), upToIndex: lastAppendedPageIndex))
        lastAckedPageIndex = lastAppendedPageIndex
        pagesSinceAck = 0
        return true
    }

    private func finishDrain(_ reason: String) {
        guard phase == .draining else { return }
        stallCheckTimer?.cancel()
        stallCheckTimer = nil
        ackWritten()
        setDownloadMode(false) // back to record-to-flash
        phase = .idle
        setBoolPref("pendantDraining", false)
        NSLog("[LimitlessDrain] drain finished (\(reason)): appended<=\(lastAppendedPageIndex) acked<=\(lastAckedPageIndex) end=\(endPage)")
    }

    private func resetDrainState(_ reason: String) {
        statusTimeoutTask?.cancel()
        stallCheckTimer?.cancel()
        statusTimeoutTask = nil
        stallCheckTimer = nil
        fragments.reset()
        if phase == .draining {
            NSLog("[LimitlessDrain] drain aborted (\(reason)): acked<=\(lastAckedPageIndex)")
            setBoolPref("pendantDraining", false)
        }
        phase = .idle
    }

    // MARK: - IO helpers

    private func nextMessageIndex() -> Int {
        let value = messageIndex
        messageIndex += 1
        return value
    }

    private func nextRequestId() -> Int64 {
        requestId += 1
        return requestId
    }

    private func nowMs() -> Int64 {
        return CheckedIntegerConversion.epochMs()
    }

    private func write(_ peripheralUuid: String, _ data: Data) {
        DispatchQueue.main.async {
            OmiBleManager.shared.writeCharacteristic(
                peripheralUuid: peripheralUuid,
                serviceUuid: Self.limitlessServiceUuid,
                characteristicUuid: Self.limitlessTxCharUuid,
                data: FlutterStandardTypedData(bytes: data)
            ) { result in
                if case .failure(let error) = result {
                    NSLog("[LimitlessDrain] TX write failed: \(error.localizedDescription)")
                }
            }
        }
    }

    private func publishStorageState(_ state: LimitlessProtocol.StorageState) {
        let pageCount = max(0, state.newestFlashPage - state.oldestFlashPage + 1)
        let d = UserDefaults.standard
        try? SafeDefaults.store(.int(pageCount), forKey: "flutter.pendantPagesStored", in: d)
        if state.totalCapturePages > 0 {
            let almostFull = Double(state.freeCapturePages) < Double(state.totalCapturePages) * storageFullFraction
            try? SafeDefaults.store(.bool(almostFull), forKey: "flutter.pendantStorageAlmostFull", in: d)
        }
    }

    private func setBoolPref(_ key: String, _ value: Bool) {
        try? SafeDefaults.store(.bool(value), forKey: "flutter.\(key)")
    }

    // MARK: - Config

    private func loadConfig(from d: UserDefaults = .standard) -> Config? {
        guard d.bool(forKey: "flutter.batchModeEnabled") else { return nil }
        guard let raw = d.string(forKey: "flutter.nativeBleStreamConfig"), !raw.isEmpty,
            let data = raw.data(using: .utf8),
            let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        guard (json["deviceType"] as? String) == "limitless" else { return nil }
        guard let deviceId = json["deviceId"] as? String, !deviceId.isEmpty,
            let serviceUuid = json["serviceUuid"] as? String, !serviceUuid.isEmpty,
            let charUuid = json["characteristicUuid"] as? String, !charUuid.isEmpty else { return nil }
        return Config(
            deviceId: deviceId.lowercased(),
            serviceUuid: serviceUuid.lowercased(),
            characteristicUuid: charUuid.lowercased()
        )
    }
}

/// Reassembles a Limitless BLE message from its fragments (Dart: `LimitlessFragmentAssembler` in
/// `limitless_fragment_assembler.dart`, Android: `LimitlessFragmentAssembler` in
/// `LimitlessFlashDrainEngine.kt`). A message is emitted only when every fragment `0 ..< numFrags` is
/// present, so a lost fragment never splices a hole into a flash page. A fragment outside its message
/// is dropped, a fragment declaring a different count restarts its message so a stale fragment never
/// fills a gap, and messages more than `window` indices from the newest packet are evicted, so packets
/// lost for the rest of a connection never grow the buffer.
struct LimitlessFragmentAssembler {
    static let window = 64

    private struct PendingMessage {
        let numFrags: Int
        var fragments: [Int: Data] = [:]
    }

    private var buffer: [Int: PendingMessage] = [:]

    /// Messages waiting for a fragment.
    var pending: Int { buffer.count }

    /// The complete message once [payload] was its last missing fragment, else nil.
    mutating func add(index: Int, seq: Int, numFrags: Int, payload: Data) -> Data? {
        guard numFrags > 0, seq >= 0, seq < numFrags else {
            NSLog("[LimitlessDrain] dropped fragment outside its message: seq=\(seq) numFrags=\(numFrags)")
            return nil
        }
        if buffer.count > Self.window {
            buffer = buffer.filter { ($0.key &- index).magnitude <= UInt(Self.window) }
        }
        // A fragment declaring a different count belongs to another message under the same index:
        // restart the message so a stale fragment can never fill a gap in the new one.
        var entry: PendingMessage
        if let existing = buffer[index], existing.numFrags == numFrags {
            entry = existing
        } else {
            entry = PendingMessage(numFrags: numFrags)
        }
        entry.fragments[seq] = payload
        var message = Data()
        for partSeq in 0 ..< numFrags {
            guard let part = entry.fragments[partSeq] else {
                buffer[index] = entry
                return nil
            }
            message.append(part)
        }
        buffer.removeValue(forKey: index)
        return message
    }

    mutating func reset() { buffer.removeAll() }
}

/// Holds back the ACK of a damaged page (Dart: `LimitlessPageCheck` in `limitless_page_check.dart`,
/// Android: `LimitlessPageCheck.kt`). An ACK covers every page up to its number and the pendant then
/// erases them. Pages are numbered without gaps, so a skipped number is a page lost on the way. A lost or
/// unreadable page is asked for `askAgainLimit` more times and then given up, so one bad page never
/// stops a drain.
struct LimitlessPageCheck {
    enum Step { case skip, keep, askAgain, giveUp }

    static let askAgainLimit = 3

    private var device: String?
    private var next = 0
    private var lastReceived = -1
    private var awaitingRestart = false
    /// How often a page was found damaged. Kept when the link drops, so the limit still holds.
    private var found: [Int: Int] = [:]

    mutating func begin(device: String, oldestPage: Int) {
        if device != self.device { found.removeAll() }
        self.device = device
        next = oldestPage
        lastReceived = -1
        awaitingRestart = false
    }

    /// `missing`: pages before this one that never arrived and are given up.
    mutating func take(_ index: Int, readable: Bool) -> (missing: Int, step: Step) {
        // Numbers only go back when the pendant starts over; until then pages are from the earlier request.
        let restarted = index <= lastReceived
        lastReceived = index
        if awaitingRestart, !restarted {
            if !readable { found[index, default: 0] += 1 }
            return (0, .skip)
        }
        awaitingRestart = false
        if index < next { return (0, .skip) }
        if !readable { found[index, default: 0] += 1 }
        var missing = 0
        if index > next {
            found[next, default: 0] += 1
            if askable(next) { return (0, .askAgain) }
            missing = index - next
            next = index
        }
        if !readable, askable(index) { return (missing, .askAgain) }
        next = index + 1
        if readable { found.removeValue(forKey: index) }
        return (missing, readable ? .keep : .giveUp)
    }

    private mutating func askable(_ page: Int) -> Bool {
        awaitingRestart = found[page, default: 0] <= Self.askAgainLimit
        return awaitingRestart
    }
}

/// Keeps the raw bytes of a page the drain gives up on, in the folder the Dart sync uses and clears with
/// the account (`DamagedPages` in `limitless_page_check.dart`).
enum LimitlessDamagedPages {
    static func save(
        _ raw: Data, session: Int?, page: Int, owner: String,
        in base: URL? = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
    ) -> Bool {
        guard !owner.isEmpty, let base = base else { return false }
        let account = SHA256.hash(data: Data(owner.utf8)).map { String(format: "%02x", $0) }.joined()
        let folder = base.appendingPathComponent("limitless_damaged_pages/\(account)")
        let file = folder.appendingPathComponent("\(session ?? 0)_\(page).page")
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try raw.write(to: file)
            let handle = try FileHandle(forWritingTo: file)
            defer { try? handle.close() }
            try handle.synchronize()
            return true
        } catch {
            return false
        }
    }
}
