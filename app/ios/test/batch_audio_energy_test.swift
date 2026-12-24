import Foundation

// Stub only the Flutter delivery boundary; compile and execute the real writers.
final class OmiBleManager {
    static let shared = OmiBleManager()
    var flutterApi: TestFlutterApi?
}
final class TestFlutterApi {
    func onBatchRecordingFinalized(fileName: String, completion: (Bool) -> Void) {}
}
@main
struct BatchAudioEnergyTests {
    static func check(_ condition: Bool, file: StaticString = #file, line: UInt = #line) {
        precondition(condition, file: file, line: line)
    }

    static func directory() throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    static func main() throws {
        try testLockedPark()
        try testFrameWrites()
        try testCapturePolicyFixture()
        try testCapturePolicyAdmission()
        try testProcessMuteLatch()
        try testIngressPolicyDecodeEconomy()
        try testSharedPolicyDecodeMemo()
        try testRevisionRetiresQueuedBleWrites()
        try testConfigChanges()
        try testSilentDeviceClosesTheFile()
        try testLocationSnapshot()
        print("PASS: capture policy, revision retirement, single writes, partial failures, config changes, and location lifecycle")
    }

    static func testLockedPark() throws {
        let dir = try directory()
        let suite = "locked-park-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer {
            try? FileManager.default.removeItem(at: dir)
            defaults.removePersistentDomain(forName: suite)
        }
        defaults.set("owner", forKey: "flutter.uid")
        let config: [String: Any] = ["deviceId": "device", "serviceUuid": "svc", "characteristicUuid": "audio",
                                     "codec": "opus_fs320", "sampleRate": 16000, "deviceType": "omi",
                                     "dir": dir.path, "uid": "owner", "recordingSessionId": "session"]
        func packet(_ writer: OmiBatchAudioWriter, _ value: UInt8 = 5) -> Bool {
            writer.handle(peripheralUuid: "DEVICE", serviceUuid: "svc", characteristicUuid: "audio",
                          value: Data([0, 0, 0, value]))
        }

        let writer = OmiBatchAudioWriter(defaults: defaults)
        defaults.set(true, forKey: "flutter.batchModeEnabled")
        check(!writer.enterLockedPark(config))
        defaults.set(false, forKey: "flutter.batchModeEnabled")
        check(writer.enterLockedPark(config))
        var forwards = 0
        for _ in 0..<10 where !packet(writer) { forwards += 1 }
        defaults.set(true, forKey: "flutter.deviceMuted")
        check(packet(writer, 7))
        defaults.set(false, forKey: "flutter.deviceMuted")
        check(forwards == 0)
        writer.stop("disconnected")
        writer.queue.sync {}
        check(try FileManager.default.contentsOfDirectory(atPath: dir.path).filter { $0.hasSuffix(".bin") }.count == 1)
        check(packet(writer, 8))
        let files = writer.exitLockedPark()
        check(files.count == 2 && !packet(writer))
        check(try Data(contentsOf: files[0]) == Data(Array(repeating: [UInt8(1), 0, 0, 0, 5], count: 10).flatMap { $0 }))
        check(try Data(contentsOf: files[1]) == Data([1, 0, 0, 0, 8]))
        check(try String(contentsOf: files[0].appendingPathExtension("park.json"), encoding: .utf8).contains("owner"))

        // Thirty virtual minutes, one packet every 10 s. Two brief BLE
        // disconnects seal cuts but must not return packets to Dart/VAD.
        var timeMs: Int64 = 1_800_000_000_000
        let parked = OmiBatchAudioWriter(defaults: defaults, clockMs: { timeMs })
        check(parked.enterLockedPark(config))
        for second in stride(from: 0, to: 1800, by: 10) {
            if second == 120 || second == 1140 { parked.stop("disconnected") }
            check(packet(parked))
            timeMs += 10_000
        }
        let cuts = parked.exitLockedPark()
        check(cuts.count == 13)
        let recorded = try cuts.reduce(0) { try $0 + Data(contentsOf: $1).count }
        check(recorded == 180 * 5)

        let silent = OmiBatchAudioWriter(defaults: defaults, gapMs: 40)
        check(silent.enterLockedPark(config))
        check(packet(silent, 6))
        Thread.sleep(forTimeInterval: 0.25)
        check(silent.queue.sync { !silent.isOpen })
        check(silent.exitLockedPark().count == 1)

        var writes = 0
        let faulty = OmiBatchAudioWriter(defaults: defaults, writeData: { handle, data in
            writes += 1
            if writes > 1 { throw CocoaError(.fileWriteOutOfSpace) }
            try handle.write(contentsOf: data)
        })
        check(faulty.enterLockedPark(config))
        check(packet(faulty))
        check(!packet(faulty, 9) && !faulty.lockedParkActive && !packet(faulty))
        check(try Data(contentsOf: faulty.exitLockedPark()[0]) == Data([1, 0, 0, 0, 5]))

        let body = Data(#"{"job_id":"bp_good"}"#.utf8)
        let digest = OmiLockedParkUploader.digest(Data("abc".utf8))
        check(digest == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        for code in [0, 401, 503] {
            check(OmiLockedParkUploader.receipt(status: code, body: body, sha256: digest) == nil)
        }
        check(OmiLockedParkUploader.receipt(status: 202, body: Data("{}".utf8), sha256: digest) == nil)
        for code in [200, 202] {
            let receipt = OmiLockedParkUploader.receipt(status: code, body: body, sha256: digest)
            check(receipt?["syncJobId"] as? String == "bp_good" && receipt?["sha256"] as? String == digest)
        }
    }

    // Exercise the same decoder injected into the BLE ingress owner. Authorization
    // must see every durable change and the deny-only process latch immediately.
    static func testIngressPolicyDecodeEconomy() throws {
        let defaults = UserDefaults(suiteName: "ingress-decode-\(UUID().uuidString)")!
        CaptureAdmissionPolicy.resetProcessLatchForTesting()
        defer { CaptureAdmissionPolicy.resetProcessLatchForTesting() }
        var parses = 0
        let decoder = CaptureAdmissionPolicyDecoder {
            parses += 1
            return CaptureAdmissionPolicy.decodeCanonical($0)
        }
        let open = "{\"version\":1,\"revision\":7,\"muted\":false}"
        defaults.set(open, forKey: CaptureAdmissionPolicy.defaultsKey)
        for _ in 0..<10_000 {
            check(CaptureAdmissionPolicy.load(from: defaults, decoder: decoder) == .init(muted: false, revision: 7))
        }
        check(parses == 1)
        // Same revision is deliberately insufficient as a cache key.
        defaults.set("{\"version\":1,\"revision\":7,\"muted\":true}", forKey: CaptureAdmissionPolicy.defaultsKey)
        check(CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted)
        check(parses == 2)
        for value: Any in ["{broken", "{\"version\":2,\"revision\":8,\"muted\":false}", 123, String(repeating: "x", count: 4097)] {
            defaults.set(value, forKey: CaptureAdmissionPolicy.defaultsKey)
            check(CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted)
        }
        defaults.removeObject(forKey: CaptureAdmissionPolicy.defaultsKey)
        defaults.set(true, forKey: "flutter.deviceMuted")
        check(CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted)
        defaults.set(false, forKey: "flutter.deviceMuted")
        check(!CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted)
        defaults.set(open, forKey: CaptureAdmissionPolicy.defaultsKey)
        check(!CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted)
        check(CaptureAdmissionPolicy.applyProcessUpdate(muted: true, revision: 8, defaults: defaults) == .applied)
        check(CaptureAdmissionPolicy.load(from: defaults, decoder: decoder) == .init(muted: true, revision: 8))
        check(CaptureAdmissionPolicy.applyProcessUpdate(muted: false, revision: 8, defaults: defaults) == .persistenceNotReady)
        check(CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted)
        defaults.set("{\"version\":1,\"revision\":8,\"muted\":false}", forKey: CaptureAdmissionPolicy.defaultsKey)
        check(CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted)
        check(CaptureAdmissionPolicy.applyProcessUpdate(muted: false, revision: 8, defaults: defaults) == .applied)
        check(!CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted)

        if ProcessInfo.processInfo.environment["OMI_POLICY_BENCHMARK"] == "1" {
            let iterations = 100_000
            func measure(_ decoder: CaptureAdmissionPolicyDecoder?) -> Double {
                let start = ProcessInfo.processInfo.systemUptime
                for _ in 0..<iterations { check(!CaptureAdmissionPolicy.load(from: defaults, decoder: decoder).muted) }
                return ProcessInfo.processInfo.systemUptime - start
            }
            let uncached = measure(nil)
            let cached = measure(decoder)
            print("POLICY_BENCHMARK iterations=\(iterations) uncached_seconds=\(uncached) cached_seconds=\(cached)")
        }
    }

    // Callers without a decoder (writer, connect gate) share one process memo:
    // an identical raw string skips the decode, any change decodes again, and
    // malformed, non-string, oversized and absent values stay fail-closed.
    static func testSharedPolicyDecodeMemo() throws {
        let defaults = UserDefaults(suiteName: "shared-decode-\(UUID().uuidString)")!
        CaptureAdmissionPolicy.resetProcessLatchForTesting()
        defer { CaptureAdmissionPolicy.resetProcessLatchForTesting() }
        let open = "{\"version\":1,\"revision\":7,\"muted\":false}"
        defaults.set(open, forKey: CaptureAdmissionPolicy.defaultsKey)
        for _ in 0..<10_000 {
            check(CaptureAdmissionPolicy.load(from: defaults) == .init(muted: false, revision: 7))
        }
        check(CaptureAdmissionPolicy.sharedDecodeCountForTesting() == 1)
        defaults.set("{\"version\":1,\"revision\":7,\"muted\":true}", forKey: CaptureAdmissionPolicy.defaultsKey)
        check(CaptureAdmissionPolicy.load(from: defaults).muted)
        check(CaptureAdmissionPolicy.sharedDecodeCountForTesting() == 2)
        for value: Any in ["{broken", "{\"version\":2,\"revision\":8,\"muted\":false}", 123, String(repeating: "x", count: 4097)] {
            defaults.set(value, forKey: CaptureAdmissionPolicy.defaultsKey)
            check(CaptureAdmissionPolicy.load(from: defaults).muted)
            check(CaptureAdmissionPolicy.load(from: defaults).muted)
        }
        defaults.removeObject(forKey: CaptureAdmissionPolicy.defaultsKey)
        defaults.set(true, forKey: "flutter.deviceMuted")
        check(CaptureAdmissionPolicy.load(from: defaults).muted)
        defaults.set(false, forKey: "flutter.deviceMuted")
        check(!CaptureAdmissionPolicy.load(from: defaults).muted)
        let before = CaptureAdmissionPolicy.sharedDecodeCountForTesting()
        defaults.set(open, forKey: CaptureAdmissionPolicy.defaultsKey)
        check(CaptureAdmissionPolicy.load(from: defaults) == .init(muted: false, revision: 7))
        check(CaptureAdmissionPolicy.load(from: defaults) == .init(muted: false, revision: 7))
        check(CaptureAdmissionPolicy.sharedDecodeCountForTesting() == before + 1)
        // The deny-only process latch still wins over a cached open policy.
        check(CaptureAdmissionPolicy.applyProcessUpdate(muted: true, revision: 8, defaults: defaults) == .applied)
        check(CaptureAdmissionPolicy.load(from: defaults) == .init(muted: true, revision: 8))
    }

    private struct CapturePolicyFixture: Decodable {
        let name: String
        let policy: String?
        let deviceMuted: Bool
        let batchMuted: Bool
        let expectedMuted: Bool
        let expectedRevision: Int64
    }

    private struct CapturePolicyFixtureEnvelope: Decodable {
        let cases: [CapturePolicyFixture]
    }

    /// The same fixture drives the native iOS parser as the Flutter and
    /// Android implementations. The parent test harness owns the fixture at
    /// app/test/fixtures/capture_policy.json; keep this test tolerant while a
    /// checkout is being bootstrapped before that shared file is present.
    static func testCapturePolicyFixture() throws {
        let fixtureURL = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // ios/test
            .deletingLastPathComponent() // ios
            .deletingLastPathComponent() // app
            .appendingPathComponent("test/fixtures/capture_policy.json")
        guard FileManager.default.fileExists(atPath: fixtureURL.path) else { return }
        let fixtures = try JSONDecoder().decode(CapturePolicyFixtureEnvelope.self, from: Data(contentsOf: fixtureURL)).cases
        let suite = "omi.capture.policy.fixture.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        for fixture in fixtures {
            defaults.removeObject(forKey: CaptureAdmissionPolicy.defaultsKey)
            defaults.set(fixture.deviceMuted, forKey: "flutter.deviceMuted")
            defaults.set(fixture.batchMuted, forKey: "flutter.batchMuted")
            if let policy = fixture.policy {
                defaults.set(policy, forKey: CaptureAdmissionPolicy.defaultsKey)
            }
            let actual = CaptureAdmissionPolicy.load(from: defaults)
            precondition(actual.muted == fixture.expectedMuted, fixture.name)
            precondition(actual.revision == fixture.expectedRevision, fixture.name)
        }
    }

    static func testCapturePolicyAdmission() throws {
        let suite = "omi.capture.policy.admission.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        // A missing canonical value preserves the legacy mute behavior while
        // keeping the initial revision stable.
        defaults.set(false, forKey: "flutter.deviceMuted")
        defaults.set(false, forKey: "flutter.batchMuted")
        var policy = CaptureAdmissionPolicy.load(from: defaults)
        precondition(!policy.muted && policy.revision == 0)
        defaults.set(true, forKey: "flutter.deviceMuted")
        policy = CaptureAdmissionPolicy.load(from: defaults)
        precondition(policy.muted && policy.revision == 0)
        defaults.set(false, forKey: "flutter.deviceMuted")
        defaults.set(true, forKey: "flutter.batchMuted")
        policy = CaptureAdmissionPolicy.load(from: defaults)
        precondition(policy.muted && policy.revision == 0)

        // Canonical state supersedes both legacy booleans. Invalid canonical
        // state remains fail-closed even when the legacy flags are clear.
        defaults.set("{\"version\":1,\"revision\":7,\"muted\":false}", forKey: CaptureAdmissionPolicy.defaultsKey)
        policy = CaptureAdmissionPolicy.load(from: defaults)
        precondition(!policy.muted && policy.revision == 7)
        defaults.set("{\"version\":1,\"revision\":8,\"muted\":true}", forKey: CaptureAdmissionPolicy.defaultsKey)
        policy = CaptureAdmissionPolicy.load(from: defaults)
        precondition(policy.muted && policy.revision == 8)
        defaults.set("{\"version\":2,\"revision\":9,\"muted\":false}", forKey: CaptureAdmissionPolicy.defaultsKey)
        policy = CaptureAdmissionPolicy.load(from: defaults)
        precondition(policy.muted && policy.revision == 0)
        defaults.set("{broken", forKey: CaptureAdmissionPolicy.defaultsKey)
        policy = CaptureAdmissionPolicy.load(from: defaults)
        precondition(policy.muted && policy.revision == 0)
    }

    static func testProcessMuteLatch() throws {
        CaptureAdmissionPolicy.resetProcessLatchForTesting()
        defer { CaptureAdmissionPolicy.resetProcessLatchForTesting() }
        precondition(CaptureAdmissionPolicy.currentProcessRevision() == 0)
        precondition(CaptureAdmissionPolicy.channelRevision(NSNumber(value: Int32(1))) == 1)
        precondition(CaptureAdmissionPolicy.channelRevision(NSNumber(value: Int64(2))) == 2)
        precondition(CaptureAdmissionPolicy.channelRevision(NSNumber(value: true)) == nil)
        let suite = "omi.capture.policy.latch.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        defaults.set("{\"version\":1,\"revision\":1,\"muted\":false}", forKey: CaptureAdmissionPolicy.defaultsKey)
        precondition(!CaptureAdmissionPolicy.load(from: defaults).muted)

        // The native mute takes effect before the durable write and remains in
        // force while the old unmuted preference is still visible.
        precondition(CaptureAdmissionPolicy.applyProcessUpdate(muted: true, revision: 2, defaults: defaults) == .applied)
        precondition(CaptureAdmissionPolicy.currentProcessRevision() == 2)
        precondition(CaptureAdmissionPolicy.load(from: defaults).muted)
        precondition(CaptureAdmissionPolicy.applyProcessUpdate(muted: false, revision: 2, defaults: defaults) == .persistenceNotReady)

        // Persisting a mute does not release the latch. Only a matching
        // persisted unmute can do that.
        defaults.set("{\"version\":1,\"revision\":2,\"muted\":true}", forKey: CaptureAdmissionPolicy.defaultsKey)
        precondition(CaptureAdmissionPolicy.applyProcessUpdate(muted: false, revision: 2, defaults: defaults) == .persistenceNotReady)
        defaults.set("{\"version\":1,\"revision\":2,\"muted\":false}", forKey: CaptureAdmissionPolicy.defaultsKey)
        precondition(CaptureAdmissionPolicy.applyProcessUpdate(muted: false, revision: 2, defaults: defaults) == .applied)
        precondition(!CaptureAdmissionPolicy.load(from: defaults).muted)
        if case .stale(let currentRevision) = CaptureAdmissionPolicy.applyProcessUpdate(muted: true, revision: 1, defaults: defaults) {
            precondition(currentRevision == 2)
        } else {
            preconditionFailure("stale native policy revision was accepted")
        }

        // A malformed or muted durable value still denies capture when the
        // process latch is clear; the latch never authorizes audio by itself.
        defaults.set("broken", forKey: CaptureAdmissionPolicy.defaultsKey)
        precondition(CaptureAdmissionPolicy.load(from: defaults).muted)
    }

    /// Exercise the real BLE batch writer at both policy boundaries. The
    /// second packet is queued while revision 4 is current, then retired when
    /// revision 5 arrives before the writer queue drains.
    static func testRevisionRetiresQueuedBleWrites() throws {
        let dir = try directory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let suite = "omi.capture.policy.writer.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let writer = OmiBatchAudioWriter(defaults: defaults)
        defaults.set(true, forKey: "flutter.batchModeEnabled")
        defaults.set(dir.path, forKey: "flutter.batchAudioDir")
        defaults.set("{\"deviceId\":\"device\",\"serviceUuid\":\"service\",\"characteristicUuid\":\"char\"}", forKey: "flutter.nativeBleStreamConfig")

        func policy(_ revision: Int, muted: Bool) {
            defaults.set(
                "{\"version\":1,\"revision\":\(revision),\"muted\":\(muted ? "true" : "false")}",
                forKey: CaptureAdmissionPolicy.defaultsKey
            )
        }
        func enqueue(_ byte: UInt8) {
            precondition(writer.handle(
                peripheralUuid: "device", serviceUuid: "service", characteristicUuid: "char",
                value: Data([0, 0, 0, byte])
            ))
        }

        // Work admitted under revision 1 must be retired after mute revision 2
        // arrives, even though the BLE callback already returned to its caller.
        policy(1, muted: false)
        // Hold the writer queue so this test deterministically exercises queued
        // admission across a mute, rather than racing a frame written before it.
        let pendingAdmission = DispatchSemaphore(value: 0)
        writer.queue.async { pendingAdmission.wait() }
        enqueue(0x11)
        policy(2, muted: true)
        pendingAdmission.signal()
        writer.queue.sync {}
        precondition((try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil).isEmpty) == true)
        defaults.set(false, forKey: "flutter.batchModeEnabled")
        precondition(!writer.handle(
            peripheralUuid: "device", serviceUuid: "service", characteristicUuid: "char", value: Data([0, 0, 0, 0x12])
        ))
        writer.queue.sync {}
        defaults.set(true, forKey: "flutter.batchModeEnabled")
        // Re-enabling batch mode while muted remains safe: the native writer
        // consumes the configured characteristic but creates no file.
        enqueue(0x13)
        writer.queue.sync {}
        precondition((try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil).isEmpty) == true)

        // An unmuted packet writes normally. A revision-only transition retires
        // queued work too, while the current revision remains unmuted.
        policy(3, muted: false)
        enqueue(0x22)
        writer.queue.sync {}
        policy(4, muted: false)
        // Keep this packet pending until the revision changes. Otherwise a
        // fast writer may legitimately commit it before policy(5).
        let pendingRevision = DispatchSemaphore(value: 0)
        writer.queue.async { pendingRevision.wait() }
        enqueue(0x33)
        policy(5, muted: false)
        pendingRevision.signal()
        writer.queue.sync {}
        policy(5, muted: false)
        enqueue(0x44)
        writer.queue.sync {}

        // Mute remains authoritative while batch mode is alive; unmute under a
        // new revision resumes the same open file without admitting 0x55.
        policy(6, muted: true)
        enqueue(0x55)
        writer.queue.sync {}
        policy(7, muted: false)
        enqueue(0x66)
        writer.queue.sync {}
        defaults.set(false, forKey: "flutter.batchModeEnabled")
        precondition(!writer.handle(
            peripheralUuid: "device", serviceUuid: "service", characteristicUuid: "char", value: Data([0, 0, 0, 0x77])
        ))
        writer.queue.sync {}

        let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)
        let finalized = files.filter { $0.path.hasSuffix(".bin") }
        precondition(finalized.count == 1)
        let actual = try Data(contentsOf: finalized[0])
        check(actual == Data([
            1, 0, 0, 0, 0x22,
            1, 0, 0, 0, 0x44,
            1, 0, 0, 0, 0x66,
        ]))
    }

    static func testFrameWrites() throws {
        let dir = try directory()
        defer { try? FileManager.default.removeItem(at: dir) }
        var writes: [Data] = []
        var tearAt: Int?
        let writer = BaseBatchAudioWriter(tag: "test", queueLabel: "test", recoveryPrefix: "test_", writeData: { fh, data in
            writes.append(data)
            if let tearAt {
                try fh.write(contentsOf: data.prefix(tearAt))
                throw NSError(domain: "injected-write-failure", code: 1)
            }
            try fh.write(contentsOf: data)
        })
        try writer.queue.sync {
            precondition(!writer.writeFramesLocked([Data([1])]))
            precondition(writer.openLocked(dirPath: dir.path, fileName: "test_normal.bin.part", startSec: 1, nowMs: 0))
            let frames = [Data([0xaa, 0xbb]), Data(), Data(repeating: 0xcc, count: 320)]
            precondition(writer.writeFramesLocked(frames))
            precondition(writes.count == frames.count) // old code performed two writes per frame
            precondition(writes[0] == Data([2, 0, 0, 0, 0xaa, 0xbb]))
            precondition(writes[1] == Data([0, 0, 0, 0]))
            precondition(writes[2].prefix(4) == Data([0x40, 1, 0, 0]))
            precondition(writer.currentFrames == 3 && writer.currentBytes == 334)
            let expected = writes.reduce(into: Data()) { $0.append($1) }
            check(try Data(contentsOf: dir.appendingPathComponent("test_normal.bin.part")) == expected)
            precondition(writer.fsyncLocked())
            writer.closeCurrentLocked("test")
            check(try Data(contentsOf: dir.appendingPathComponent("test_normal.bin")) == expected)

            // Fail inside the header, at its boundary, and inside the payload.
            // Every failure must publish only the previously completed frame.
            for offset in [0, 2, 4, 5] {
                tearAt = nil
                let name = "test_torn_\(offset).bin"
                precondition(writer.openLocked(dirPath: dir.path, fileName: name + ".part", startSec: 2, nowMs: 0))
                precondition(writer.writeFramesLocked([Data([0x11])]))
                tearAt = offset
                precondition(!writer.writeFramesLocked([Data([0x22, 0x33]), Data([0x44])]))
                precondition(!writer.isOpen)
                check(try Data(contentsOf: dir.appendingPathComponent(name)) == Data([1, 0, 0, 0, 0x11]))
                precondition(!FileManager.default.fileExists(atPath: dir.appendingPathComponent(name + ".part").path))
            }
            // Failure in the first frame leaves no ingestable placeholder.
            tearAt = 5 // inject the failure explicitly; don't rely on loop leftovers
            precondition(writer.openLocked(dirPath: dir.path, fileName: "test_empty.bin.part", startSec: 3, nowMs: 0))
            precondition(!writer.writeFramesLocked([Data([1, 2])]))
            precondition(!FileManager.default.fileExists(atPath: dir.appendingPathComponent("test_empty.bin").path))
        }
    }

    /// A device that stops sending leaves no next packet to close the file on: the file is
    /// closed by the clock, and stays open for as long as packets keep coming.
    static func testSilentDeviceClosesTheFile() throws {
        let dir = try directory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let suite = "omi.batch.gap.test.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let writer = OmiBatchAudioWriter(defaults: defaults, gapMs: 500)
        defaults.set(true, forKey: "flutter.batchModeEnabled")
        defaults.set(dir.path, forKey: "flutter.batchAudioDir")
        defaults.set("{\"version\":1,\"revision\":1,\"muted\":false}", forKey: CaptureAdmissionPolicy.defaultsKey)
        defaults.set("{\"deviceId\":\"device\",\"serviceUuid\":\"service\",\"characteristicUuid\":\"char\"}", forKey: "flutter.nativeBleStreamConfig")
        func enqueue(_ byte: UInt8) {
            precondition(writer.handle(
                peripheralUuid: "device", serviceUuid: "service", characteristicUuid: "char",
                value: Data([0, 0, 0, byte])
            ))
        }
        func names(_ suffix: String) -> [String] {
            writer.queue.sync {}
            return ((try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []).filter { $0.hasSuffix(suffix) }
        }
        for _ in 0 ..< 6 {
            enqueue(0x22)
            Thread.sleep(forTimeInterval: 0.1)
        }
        // 600 ms of packets, each within the gap of the last: one file, still open.
        precondition(names(".part").count == 1 && names(".bin").isEmpty)
        Thread.sleep(forTimeInterval: 1.0)
        precondition(names(".part").isEmpty && names(".bin").count == 1)
        // The next sound opens a new file.
        enqueue(0x33)
        precondition(names(".part").count == 1 && names(".bin").count == 1)
        writer.stop("test")
        precondition(names(".bin").count == 2)
    }

    static func testConfigChanges() throws {
        let suite = "omi.batch.config.test.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        var decodes = 0
        let writer = OmiBatchAudioWriter(defaults: defaults, decodeJSON: { data in
            decodes += 1
            return try JSONSerialization.jsonObject(with: data)
        })
        func config(_ device: String) -> String {
            "{\"deviceId\":\"\(device)\",\"serviceUuid\":\"SERVICE\",\"characteristicUuid\":\"CHAR\"}"
        }
        func handle(_ device: String = "DEVICE") -> Bool {
            // Header-only packets exercise routing without creating files.
            writer.handle(peripheralUuid: device, serviceUuid: "service", characteristicUuid: "char", value: Data([1, 2, 3]))
        }
        defaults.set(true, forKey: "flutter.batchModeEnabled")
        defaults.set("/unused", forKey: "flutter.batchAudioDir")
        defaults.set(config("device"), forKey: "flutter.nativeBleStreamConfig")
        for _ in 0..<1_000 { precondition(handle()) }
        precondition(decodes == 1)
        defaults.set(true, forKey: "flutter.batchMuted")
        defaults.set(true, forKey: "flutter.batchCutRequested")
        precondition(handle())
        precondition(defaults.bool(forKey: "flutter.batchCutRequested"))
        defaults.set(false, forKey: "flutter.batchMuted")
        precondition(handle())
        precondition(!defaults.bool(forKey: "flutter.batchCutRequested"))
        defaults.set(config("other"), forKey: "flutter.nativeBleStreamConfig")
        precondition(!handle() && handle("other") && decodes == 2)
        defaults.set("{broken", forKey: "flutter.nativeBleStreamConfig")
        for _ in 0..<10 { precondition(!handle()) }
        precondition(decodes == 3)
        defaults.set(config("device"), forKey: "flutter.nativeBleStreamConfig")
        precondition(handle() && decodes == 4)
        defaults.set("/other", forKey: "flutter.batchAudioDir")
        precondition(handle() && decodes == 5)
        defaults.set(false, forKey: "flutter.batchModeEnabled")
        precondition(!handle())
        defaults.set(true, forKey: "flutter.batchModeEnabled")
        precondition(handle())
        defaults.removeObject(forKey: "flutter.nativeBleStreamConfig")
        precondition(!handle())
        defaults.set(config("device"), forKey: "flutter.nativeBleStreamConfig")
        defaults.set("", forKey: "flutter.batchAudioDir")
        precondition(!handle())
        writer.queue.sync {} // drain disable finalization before teardown

        // Exercise real bytes after a cache hit, including mute and manual cut.
        let dir = try directory()
        defer { try? FileManager.default.removeItem(at: dir) }
        defaults.set(dir.path, forKey: "flutter.batchAudioDir")
        precondition(handle()) // populate the exact config cache used by audio below
        let beforeAudioDecodes = decodes
        func audio(_ byte: UInt8) {
            precondition(writer.handle(peripheralUuid: "device", serviceUuid: "service", characteristicUuid: "char", value: Data([0, 0, 0, byte])))
            writer.queue.sync {}
        }
        audio(0x11)
        defaults.set(true, forKey: "flutter.batchMuted")
        audio(0x22)
        defaults.set(true, forKey: "flutter.batchCutRequested")
        defaults.set(false, forKey: "flutter.batchMuted")
        audio(0x33)
        precondition(decodes == beforeAudioDecodes)
        precondition(!defaults.bool(forKey: "flutter.batchCutRequested"))
        let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)
        let finalized = files.filter { $0.path.hasSuffix(".bin") }
        let active = files.filter { $0.path.hasSuffix(".bin.part") }
        precondition(finalized.count == 1 && active.count == 1)
        check(try Data(contentsOf: finalized[0]) == Data([1, 0, 0, 0, 0x11]))
        check(try Data(contentsOf: active[0]) == Data([1, 0, 0, 0, 0x33]))
        defaults.set(false, forKey: "flutter.batchModeEnabled")
        precondition(!handle())
        writer.queue.sync {}
    }

    static func testLocationSnapshot() throws {
        let dir = try directory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let writer = OmiBatchAudioWriter()
        let location = "{\"latitude\":1,\"longitude\":2}"
        let configKey = "flutter.nativeBleStreamConfig"
        let previousConfig = UserDefaults.standard.object(forKey: configKey)
        defer { UserDefaults.standard.set(previousConfig, forKey: configKey) }
        UserDefaults.standard.set("{\"geolocation\":\(location)}", forKey: configKey)
        let missing = dir.appendingPathComponent("not-created-yet")
        let audio = missing.appendingPathComponent("omibatch.bin")
        let sidecar = URL(fileURLWithPath: audio.path + ".geolocation.json")
        try writer.queue.sync {
            precondition(writer.openLocked(dirPath: dir.path, fileName: "omibatch.bin.part", startSec: 1, nowMs: 0))
            let openedSidecar = dir.appendingPathComponent("omibatch.bin.geolocation.json")
            let snapshot = try JSONSerialization.jsonObject(with: Data(contentsOf: openedSidecar)) as? [String: Int]
            precondition(snapshot == ["latitude": 1, "longitude": 2])
            writer.closeCurrentLocked("test")
            precondition(!writer.persistRecordingGeolocationSidecar(rawGeolocation: location, audioURL: audio))
            try FileManager.default.createDirectory(at: missing, withIntermediateDirectories: true)
            precondition(!writer.persistRecordingGeolocationSidecar(rawGeolocation: nil, audioURL: audio))
            precondition(writer.persistRecordingGeolocationSidecar(rawGeolocation: location, audioURL: audio))
            for newerLocation in ["{\"latitude\":9}", "broken", nil] as [String?] {
                precondition(writer.persistRecordingGeolocationSidecar(rawGeolocation: newerLocation, audioURL: audio))
            }
            check(try String(contentsOf: sidecar, encoding: .utf8) == location)
        }
    }
}
