import Foundation

// Stub only the Flutter delivery boundary; compile and execute the real writers.
final class OmiBleManager {
    static let shared = OmiBleManager()
    var flutterApi: TestFlutterApi?
}
final class TestFlutterApi {
    func onBatchRecordingFinalized(fileName: String, completion: (Bool) -> Void) {}
}
/// Answers uploads in order from `replies`; the last one repeats. Records each bearer token.
final class StubServer: URLProtocol {
    enum Reply { case status(Int, String), offline }
    private static let lock = NSLock()
    private static var replies: [Reply] = []
    private static var seen: [(token: String, at: Date)] = []

    static func reset(_ next: [Reply]) {
        lock.lock()
        replies = next
        seen = []
        lock.unlock()
    }
    static var requests: [(token: String, at: Date)] {
        lock.lock()
        defer { lock.unlock() }
        return seen
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        Self.lock.lock()
        Self.seen.append((request.value(forHTTPHeaderField: "Authorization") ?? "", Date()))
        let reply = Self.replies.count > 1 ? Self.replies.removeFirst() : Self.replies[0]
        Self.lock.unlock()
        switch reply {
        case .offline:
            client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
        case .status(let code, let body):
            let response = HTTPURLResponse(url: request.url!, statusCode: code, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }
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

    static func testFlashDrainDoesNotClaimCapture() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let defaults = UserDefaults.standard
        let oldDir = defaults.object(forKey: "flutter.batchAudioDir")
        let oldUid = defaults.object(forKey: "flutter.uid")
        defer {
            defaults.set(oldDir, forKey: "flutter.batchAudioDir")
            defaults.set(oldUid, forKey: "flutter.uid")
            try? FileManager.default.removeItem(at: dir)
        }
        defaults.set(dir.path, forKey: "flutter.batchAudioDir")
        defaults.set("later", forKey: "flutter.uid")
        let writer = LimitlessBatchAudioWriter()
        precondition(writer.append([Data([1, 2, 3])], pageTimestampMs: 1_700_000_000_000))
        precondition(writer.syncToDisk())
        let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)
        precondition(files.contains { $0.pathExtension == "part" })
        precondition(!files.contains { $0.lastPathComponent.hasSuffix(".owner.json") })
    }

    static func main() throws {
        try testLockedPark()
        try testParkStampAndTermination()
        try testPacketPathReadsDefaultsOnce()
        try testParkUploads()
        testParkedHealthPublishesOnlyNews()
        try testFrameWrites()
        try testCapturePolicyFixture()
        try testCapturePolicyAdmission()
        try testProcessMuteLatch()
        try testIngressPolicyDecodeEconomy()
        try testSharedPolicyDecodeMemo()
        try testRevisionRetiresQueuedBleWrites()
        try testConfigChanges()
        try testSilentDeviceClosesTheFile()
        try testFlashDrainDoesNotClaimCapture()
        try testRecordingKeepsItsOwner()
        try testTakenNamesAreNeverReused()
        try testLaunchPublishesAnInterruptedFile()
        try testLocationSnapshot()
        print("PASS: parked uploads and ring stamps, cached preferences, capture policy, revision retirement, single writes, partial failures, config changes, and location lifecycle")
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

    private static func eventually(_ what: String, line: UInt = #line, _ condition: () -> Bool) {
        let deadline = Date().addingTimeInterval(10)
        while !condition() {
            precondition(Date() < deadline, "timed out: \(what)", line: line)
            Thread.sleep(forTimeInterval: 0.01)
        }
    }

    private static func stamp(_ file: URL) throws -> [String: Any] {
        let data = try Data(contentsOf: file.appendingPathExtension("park.json"))
        check(data.count <= 4096) // the Dart intake refuses a larger one
        return try JSONSerialization.jsonObject(with: data) as! [String: Any]
    }

    private static func parkFixture() throws -> (dir: URL, suite: String, defaults: UserDefaults, config: [String: Any]) {
        let dir = try directory()
        let suite = "park-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.set("owner", forKey: "flutter.uid")
        return (dir, suite, defaults, [
            "deviceId": "Device", "serviceUuid": "svc", "characteristicUuid": "audio", "codec": "opus_fs320",
            "sampleRate": 16000, "deviceType": "omi", "dir": dir.path, "uid": "owner",
            "recordingSessionId": "session", "apiBaseUrl": "https://stub.test",
        ])
    }

    static func testParkStampAndTermination() throws {
        let (dir, suite, defaults, base) = try parkFixture()
        defer {
            try? FileManager.default.removeItem(at: dir)
            defaults.removePersistentDomain(forName: suite)
        }
        let ring = Int64(bitPattern: 0xFEDC_BA98_7654_3210)
        func packet(_ writer: OmiBatchAudioWriter, _ number: UInt16) {
            check(writer.handle(peripheralUuid: "DEVICE", serviceUuid: "svc", characteristicUuid: "audio",
                                value: Data([UInt8(number & 0xFF), UInt8(number >> 8), 0, 5])))
        }
        func mark(_ writer: OmiBatchAudioWriter, ring: Int64, seq: UInt64, packet: UInt16) {
            var value = Data([0x06])
            withUnsafeBytes(of: UInt64(bitPattern: ring).bigEndian) { value.append(contentsOf: $0) }
            withUnsafeBytes(of: seq.bigEndian) { value.append(contentsOf: $0) }
            withUnsafeBytes(of: packet.bigEndian) { value.append(contentsOf: $0) }
            writer.observeLiveMark(peripheralUuid: "DEVICE", value: value)
        }

        let writer = OmiBatchAudioWriter(defaults: defaults)
        check(writer.enterLockedPark(base.merging(["ringId": ring, "ringEpoch": 3]) { $1 }))
        mark(writer, ring: ring, seq: 1, packet: 1) // no open cut to describe
        // The 16-bit counter wraps, and 65535 never arrived: the count shows the gap.
        for number: UInt16 in [65534, 0, 1] { packet(writer, number) }
        mark(writer, ring: ring, seq: 40, packet: 65535)
        mark(writer, ring: ring &+ 1, seq: 41, packet: 0) // another ring proves nothing here
        mark(writer, ring: ring, seq: 42, packet: 2)
        writer.stop("disconnected")
        writer.queue.sync {}
        packet(writer, 7)
        for seq in 100..<700 { mark(writer, ring: ring, seq: UInt64(seq), packet: UInt16(seq)) }

        // The process ends with a cut open: it is sealed, and the park needs no Dart to do it.
        writer.finishForTermination()
        let names = try FileManager.default.contentsOfDirectory(atPath: dir.path)
        check(names.filter { $0.hasSuffix(".bin") }.count == 2 && !names.contains { $0.hasSuffix(".part") })
        let files = writer.exitLockedPark()
        check(files.count == 2)

        let first = try stamp(files[0])
        check(first["uid"] as? String == "owner" && first["recordingSessionId"] as? String == "session")
        check(first["deviceId"] as? String == "Device")
        check(first["ringId"] as? Int64 == ring && first["ringEpoch"] as? Int == 3)
        check(first["firstPacketNumber"] as? Int == 65534 && first["lastPacketNumber"] as? Int == 1)
        check(first["packetCount"] as? Int == 3)
        check(first["liveMarks"] as? [[String: Int]] == [["seq": 40, "packet": 65535], ["seq": 42, "packet": 2]])

        // After a reconnect the packets no longer belong to the Dart connection that parked.
        let second = try stamp(files[1])
        check(second["ringId"] as? Int64 == ring && second["ringEpoch"] == nil && second["packetCount"] as? Int == 1)
        let marks = second["liveMarks"] as! [[String: Int]]
        check(marks.count <= 64 && marks.first?["seq"] == 100 && marks.last?["seq"] == 699)

        // Dart may not know the ring.
        check(writer.enterLockedPark(base))
        packet(writer, 1)
        let plain = try stamp(writer.exitLockedPark()[0])
        check(plain["ringId"] == nil && plain["ringEpoch"] == nil && (plain["liveMarks"] as? [Any])?.isEmpty == true)
        check(plain["packetCount"] as? Int == 1)
    }

    static func testPacketPathReadsDefaultsOnce() throws {
        CaptureAdmissionPolicy.resetProcessLatchForTesting()
        defer { CaptureAdmissionPolicy.resetProcessLatchForTesting() }
        let suite = "snapshot-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set("{\"version\":1,\"revision\":1,\"muted\":false}", forKey: CaptureAdmissionPolicy.defaultsKey)
        var reads = 0
        let snapshot = DefaultsSnapshot(defaults: defaults) { source -> CaptureAdmissionPolicy in
            reads += 1
            return CaptureAdmissionPolicy.durablePolicy(from: source)
        }
        for _ in 0..<10_000 { check(!snapshot.value.latched().muted) }
        check(reads == 1)
        // The mute latch is not a preference, and still stops the very next packet.
        check(CaptureAdmissionPolicy.applyProcessUpdate(muted: true, revision: 2, defaults: defaults) == .applied)
        check(snapshot.value.latched() == .init(muted: true, revision: 2) && reads == 1)
        CaptureAdmissionPolicy.resetProcessLatchForTesting()
        // A write from any thread is seen by the next read.
        let wrote = DispatchSemaphore(value: 0)
        Thread {
            defaults.set("{\"version\":1,\"revision\":3,\"muted\":true}", forKey: CaptureAdmissionPolicy.defaultsKey)
            wrote.signal()
        }.start()
        wrote.wait()
        check(snapshot.value == .init(muted: true, revision: 3) && reads == 2)
        check(snapshot.value.muted && reads == 2)
    }

    static func testParkUploads() throws {
        let (dir, suite, defaults, config) = try parkFixture()
        defer {
            try? FileManager.default.removeItem(at: dir)
            defaults.removePersistentDomain(forName: suite)
        }
        let accepted = StubServer.Reply.status(202, #"{"job_id":"job"}"#)
        func uploader() -> OmiLockedParkUploader {
            let session = URLSessionConfiguration.ephemeral
            session.protocolClasses = [StubServer.self]
            return OmiLockedParkUploader(defaults: defaults, configuration: session, directory: dir, retryBase: 0.1)
        }
        func cut() throws -> URL {
            let file = dir.appendingPathComponent("audio_omibatchpark\(UUID().uuidString).bin")
            try Data([1, 0, 0, 0, 5]).write(to: file)
            return file
        }
        func receipted(_ file: URL) -> Bool {
            FileManager.default.fileExists(atPath: file.appendingPathExtension("uploaded.json").path)
        }

        let background = OmiLockedParkUploader.backgroundConfiguration()
        check(!background.isDiscretionary && background.sessionSendsLaunchEvents && background.allowsCellularAccess)
        check(background.timeoutIntervalForResource == 3600)

        // Every cut asks for a token. A 401 forces exactly one refresh.
        var asked: [Bool] = []
        let refreshing = uploader()
        refreshing.tokenProvider = { uid, force, done in
            check(uid == "owner")
            asked.append(force)
            done("token-\(asked.count)")
        }
        StubServer.reset([accepted, .status(401, ""), accepted])
        for expected in 1...2 {
            let file = try cut()
            refreshing.enqueue(file, config: config)
            eventually("cut \(expected)") { receipted(file) }
        }
        check(StubServer.requests.map { $0.token } == ["Bearer token-1", "Bearer token-2", "Bearer token-3"])
        check(asked == [false, false, true])
        StubServer.reset([.status(401, "")])
        let refused = try cut()
        refreshing.enqueue(refused, config: config)
        eventually("second 401") { refreshing.notUploadedCounts["http_401"] == 1 }
        check(StubServer.requests.count == 2 && !receipted(refused))

        // Outages retry with growing delays, then succeed.
        let retrying = uploader()
        retrying.tokenProvider = { _, _, done in done("token") }
        StubServer.reset([.offline, .status(503, ""), .status(429, ""), accepted])
        let delayed = try cut()
        retrying.enqueue(delayed, config: config)
        eventually("retried cut") { receipted(delayed) }
        let times = StubServer.requests.map { $0.at }
        check(times.count == 4)
        for (index, least) in [0.1, 0.2, 0.4].enumerated() {
            check(times[index + 1].timeIntervalSince(times[index]) >= least * 0.9)
        }

        // A permanent refusal, or a server that keeps the audio on the device, is not retried.
        for (reply, reason) in [(StubServer.Reply.status(422, ""), "http_422"),
                                (.status(200, #"{"job_id":"x","status":"kept_on_device"}"#), "kept_or_no_job")] {
            StubServer.reset([reply])
            let file = try cut()
            retrying.enqueue(file, config: config)
            eventually(reason) { retrying.notUploadedCounts[reason] == 1 }
            Thread.sleep(forTimeInterval: 0.3)
            check(StubServer.requests.count == 1 && !receipted(file) && FileManager.default.fileExists(atPath: file.path))
        }

        // Another account's cut never leaves the phone, whichever side notices.
        StubServer.reset([accepted])
        let mismatched = uploader()
        mismatched.tokenProvider = { _, _, done in
            defaults.set("other", forKey: "flutter.uid") // the account changes during the fetch
            done("other-token")
        }
        mismatched.enqueue(try cut(), config: config)
        eventually("owner changed") { mismatched.notUploadedCounts["owner"] == 1 }
        mismatched.enqueue(try cut(), config: config)
        eventually("owner differs") { mismatched.notUploadedCounts["owner"] == 2 }
        defaults.set("owner", forKey: "flutter.uid")
        // Firebase signed in as someone else: the provider has no token, and the park's is not used.
        var refusals = 0
        mismatched.tokenProvider = { _, _, done in refusals += 1; done(nil) }
        mismatched.enqueue(try cut(), config: config.merging(["token": "park-token"]) { $1 })
        eventually("token retried") { refusals >= 2 }
        mismatched.endPark()
        check(StubServer.requests.isEmpty)

        // The park ends, or Dart claims the cut, while the token is on its way.
        for claim in [false, true] {
            let ending = uploader()
            var deliver: ((String?) -> Void)?
            let requested = DispatchSemaphore(value: 0)
            ending.tokenProvider = { _, _, done in deliver = done; requested.signal() }
            let file = try cut()
            ending.enqueue(file, config: config)
            requested.wait()
            if claim { ending.release([file.lastPathComponent]) {} } else { ending.endPark() }
            _ = ending.notUploadedCounts // drains the queue
            deliver?("late-token")
            Thread.sleep(forTimeInterval: 0.2)
            check(StubServer.requests.isEmpty && !receipted(file))
        }

        // Without a provider the park's own token still works.
        let plain = uploader()
        let file = try cut()
        plain.enqueue(file, config: config.merging(["token": "park-token"]) { $1 })
        eventually("config token") { receipted(file) }
        check(StubServer.requests.map { $0.token } == ["Bearer park-token"])
    }

    static func testParkedHealthPublishesOnlyNews() {
        var time: TimeInterval = 1_000
        var parked = false
        var published: [[String: Any]] = []
        let session = OmiBleCaptureSession(
            health: OmiCaptureHealth { _ in true }, now: { time }, permitted: { true }, parked: { parked },
            repair: { _ in }, reconnect: { _ in }, publish: { published.append($0) }
        )
        session.ready(fresh: true)
        session.authorize(true)
        session.subscribed(true)
        session.audio()
        // A minute of audio with the 5 s tick: twelve wakes before, three while parked.
        func minute() -> Int {
            published.removeAll()
            for step in 1...600 {
                time += 0.1
                session.audio()
                if step % 50 == 0 { session.tick() }
                let lease = published.last?["valid_until_ms"] as? Int64
                check(lease == nil || Double(lease!) / 1000 > time) // Dart never sees it lapse
            }
            return published.count
        }
        let before = minute()
        parked = true
        let after = minute()
        check(before >= 11 && after <= 3)
        // The last sound renews the lease once more and each recovery step is news.
        // Continued silence is not.
        published.removeAll()
        for _ in 0..<60 { time += 5; session.tick() }
        check(published.map { $0["phase"] as? String } == ["flowing", "repairing", "reconnecting"])
        session.authorize(false)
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
            precondition(writer.openLocked(dirPath: dir.path, fileName: "test_normal.bin.part", startSec: 1, nowMs: 0, owner: nil))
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
                precondition(writer.openLocked(dirPath: dir.path, fileName: name + ".part", startSec: 2, nowMs: 0, owner: nil))
                precondition(writer.writeFramesLocked([Data([0x11])]))
                tearAt = offset
                precondition(!writer.writeFramesLocked([Data([0x22, 0x33]), Data([0x44])]))
                precondition(!writer.isOpen)
                check(try Data(contentsOf: dir.appendingPathComponent(name)) == Data([1, 0, 0, 0, 0x11]))
                precondition(!FileManager.default.fileExists(atPath: dir.appendingPathComponent(name + ".part").path))
            }
            // Failure in the first frame leaves no ingestable placeholder.
            tearAt = 5 // inject the failure explicitly; don't rely on loop leftovers
            precondition(writer.openLocked(dirPath: dir.path, fileName: "test_empty.bin.part", startSec: 3, nowMs: 0, owner: nil))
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

    /// The account that recorded is stored before the first byte, and outlives a kill, a rename and the next sign-in.
    static func testRecordingKeepsItsOwner() throws {
        let dir = try directory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let suite = "omi.batch.owner.test.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set(true, forKey: "flutter.batchModeEnabled")
        defaults.set(dir.path, forKey: "flutter.batchAudioDir")
        defaults.set("{\"deviceId\":\"device\",\"serviceUuid\":\"service\",\"characteristicUuid\":\"char\"}", forKey: "flutter.nativeBleStreamConfig")
        func names(_ suffix: String) -> [URL] {
            ((try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? [])
                .filter { $0.path.hasSuffix(suffix) }.sorted { $0.path < $1.path }
        }
        func packet(_ writer: OmiBatchAudioWriter, _ byte: UInt8) {
            precondition(writer.handle(peripheralUuid: "device", serviceUuid: "service", characteristicUuid: "char", value: Data([0, 0, 0, byte])))
            writer.queue.sync {}
        }

        // A recorded, and the app died with the file open.
        let cut = dir.appendingPathComponent("audio_omibatch_opus_16000_1_fs160_1700000000.bin")
        NativeRecordingOwner.write(cut, uid: "A")
        try Data([1, 0, 0, 0, 0xaa]).write(to: cut.appendingPathExtension("part"))

        // B is signed in when the next file opens: both recordings keep their own account.
        defaults.set("B", forKey: "flutter.uid")
        let writer = OmiBatchAudioWriter(defaults: defaults)
        packet(writer, 0x01)
        precondition(names(".part").count == 1)
        precondition(NativeRecordingOwner.read(names(".part")[0].deletingPathExtension()) == "B")
        precondition(names(".bin").map { $0.lastPathComponent } == [cut.lastPathComponent] && NativeRecordingOwner.read(cut) == "A")

        // Signing out leaves the open file to B; the next account starts its own.
        defaults.removeObject(forKey: "flutter.uid")
        packet(writer, 0x02)
        precondition(names(".part").count == 1 && names(".bin").count == 1)
        defaults.set("C", forKey: "flutter.uid")
        packet(writer, 0x03)
        writer.stop("test")
        writer.queue.sync {}
        let files = names(".bin")
        precondition(files.map { NativeRecordingOwner.read($0) } == ["A", "B", "C"])
        check(try Data(contentsOf: files[1]) == Data([1, 0, 0, 0, 0x01, 1, 0, 0, 0, 0x02]))
        check(try Data(contentsOf: files[2]) == Data([1, 0, 0, 0, 0x03]))

        // A packet waits behind slow disk work while the account changes: it stays its account's.
        let busy = DispatchSemaphore(value: 0)
        writer.queue.async { busy.wait() }
        for (uid, byte) in [("C", UInt8(0x04)), ("D", 0x05)] {
            defaults.set(uid, forKey: "flutter.uid")
            precondition(writer.handle(peripheralUuid: "device", serviceUuid: "service", characteristicUuid: "char", value: Data([0, 0, 0, byte])))
        }
        busy.signal()
        writer.stop("test")
        writer.queue.sync {}
        let later = names(".bin").suffix(2)
        precondition(later.map { NativeRecordingOwner.read($0) } == ["C", "D"])
        check(try later.map { try Data(contentsOf: $0).last } == [0x04, 0x05])

        // A stamp that could not be written is retried before the file closes, for the account that opened it.
        packet(writer, 0x06)
        let unnamed = names(".part")[0].deletingPathExtension()
        try FileManager.default.removeItem(at: NativeRecordingOwner.stamp(unnamed))
        defaults.set("E", forKey: "flutter.uid")
        writer.stop("test")
        writer.queue.sync {}
        precondition(NativeRecordingOwner.read(unnamed) == "D")
    }

    /// A finished, unfinished or only stamped recording keeps its name; the next one takes the next free name.
    static func testTakenNamesAreNeverReused() throws {
        let dir = try directory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let defaults = UserDefaults(suiteName: "omi.batch.names.\(UUID().uuidString)")!
        func url(_ second: Int) -> URL { dir.appendingPathComponent("audio_omibatch_opus_16000_1_fs160_\(second).bin") }
        try Data([1, 0, 0, 0, 1]).write(to: url(1))
        try Data([1, 0, 0, 0, 2]).write(to: url(1).appendingPathExtension("part")) // both, from an older version
        NativeRecordingOwner.write(url(3), uid: "B")
        let writer = OmiBatchAudioWriter(defaults: defaults)
        writer.recoverInterrupted(in: dir)
        for byte: UInt8 in [4, 5] {
            writer.queue.sync {
                precondition(writer.openLocked(dirPath: dir.path, fileName: url(1).lastPathComponent + ".part", startSec: 1, nowMs: 0, owner: "A"))
                precondition(writer.writeFramesLocked([Data([byte])]))
                writer.closeCurrentLocked("test")
            }
        }
        for second in [1, 2, 4, 5] { check(try Data(contentsOf: url(second)) == Data([1, 0, 0, 0, UInt8(second)])) }
        precondition([1, 2, 3, 4, 5].map { NativeRecordingOwner.read(url($0)) } == [nil, nil, "B", "A", "A"])
    }

    /// The app died while recording and offline capture is off now: no next file will be opened.
    static func testLaunchPublishesAnInterruptedFile() throws {
        let dir = try directory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let defaults = UserDefaults(suiteName: "omi.batch.launch.\(UUID().uuidString)")!
        func url(_ name: String) -> URL { dir.appendingPathComponent(name) }
        func has(_ name: String) -> Bool { FileManager.default.fileExists(atPath: url(name).path) }
        func put(_ name: String, _ bytes: [UInt8], owner: String? = "A") throws {
            NativeRecordingOwner.write(url(name), uid: owner)
            try Data(bytes).write(to: url(name + ".part"))
        }
        let whole: [UInt8] = [1, 0, 0, 0, 42]
        // One whole frame and a torn one. In the other, a length broken in the middle hides none of the frames after it.
        let cutBytes = whole + [3, 0, 0, 0, 7], brokenBytes = whole + [0xff, 0xff, 0, 0, 43] + whole + whole
        let cut = "audio_omibatch_opus_16000_1_fs160_1.bin", old = "audio_omibatch_opus_16000_1_fs160_2.bin"
        let empty = "audio_omibatch_opus_16000_1_fs160_3.bin", torn = "audio_omibatch_opus_16000_1_fs160_4.bin"
        let locked = "audio_omibatch_opus_16000_1_fs160_5.bin", broken = "audio_omibatch_opus_16000_1_fs160_7.bin"
        let other = "audio_omibatchlimitless_opus_fs320_16000_1_fs320_1.bin"
        try put(cut, cutBytes)
        try put(broken, brokenBytes)
        try put(old, whole, owner: nil)
        try put(empty, [])
        try put(torn, [9, 0, 0, 0, 1])
        try put(locked, whole)
        try put(other, whole)
        func protect(_ mode: Int) throws {
            try FileManager.default.setAttributes([.posixPermissions: mode], ofItemAtPath: url(locked + ".part").path)
        }
        try protect(0o000)

        let writer = OmiBatchAudioWriter(defaults: defaults)
        func launch(_ writer: OmiBatchAudioWriter) {
            writer.recoverInterrupted(in: dir)
            writer.queue.sync {}
        }
        launch(writer)
        for (name, bytes) in [(cut, cutBytes), (broken, brokenBytes), (torn, [9, 0, 0, 0, 1])] {
            check(try Data(contentsOf: url(name)) == Data(bytes)) // published with every byte it had
        }
        precondition(!has(cut + ".part") && NativeRecordingOwner.read(url(cut)) == "A")
        // Published too, still naming nobody: the intake judges it without waiting for another recording.
        precondition(has(old) && !has(old + ".part") && NativeRecordingOwner.read(url(old)) == nil)
        precondition(!has(empty + ".part") && !has(empty) && !has(empty + ".owner.json"))
        precondition(has(locked + ".part") && !has(locked), "unreadable now: kept for the next launch")
        precondition(has(other + ".part") && !has(other), "each writer publishes only its own files")

        try protect(0o600)
        launch(OmiBatchAudioWriter(defaults: defaults))
        check(try Data(contentsOf: url(locked)) == Data(whole))

        // Never under an open file.
        let next = "audio_omibatch_opus_16000_1_fs160_6.bin"
        writer.queue.sync {
            precondition(writer.openLocked(dirPath: dir.path, fileName: next + ".part", startSec: 6, nowMs: 0, owner: "A"))
            precondition(writer.writeFramesLocked([Data([42])]))
        }
        launch(writer)
        precondition(has(next + ".part"))
        writer.stop("test")
        writer.queue.sync {}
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
            precondition(writer.openLocked(dirPath: dir.path, fileName: "omibatch.bin.part", startSec: 1, nowMs: 0, owner: nil))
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
