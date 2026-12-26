import CryptoKit
import Foundation

// Stand-ins for the parts of the app the drain engine talks to. Compiled by limitless_flash_drain_test.rb.
struct FlutterStandardTypedData {
    let data: Data
    init(bytes: Data) { data = bytes }
}

enum CheckedIntegerConversion {
    static func epochMs() -> Int64 { Int64(Date().timeIntervalSince1970 * 1000) }
}

enum SafeDefaults {
    enum Value { case int(Int), bool(Bool) }
    static func store(_ value: Value, forKey key: String, in defaults: UserDefaults = .standard) throws {}
}

final class LimitlessBatchAudioWriter {
    func append(_ frames: [Data], pageTimestampMs: Int64) -> Bool {
        Pendant.current.kept(Int(frames[0][1]))
        return true
    }
    func syncToDisk() -> Bool { true }
    func stop(_ reason: String) {}
}

final class OmiBleManager {
    static let shared = OmiBleManager()
    func subscribeCharacteristic(
        peripheralUuid: String, serviceUuid: String, characteristicUuid: String,
        completion: @escaping (Result<Void, Error>) -> Void
    ) {}
    func writeCharacteristic(
        peripheralUuid: String, serviceUuid: String, characteristicUuid: String, data: FlutterStandardTypedData,
        completion: @escaping (Result<Void, Error>) -> Void
    ) { Pendant.current.received(data.data) }
}

/// Serves its unconfirmed pages from the oldest on, and erases every page up to a confirmed number.
final class Pendant {
    static var current: Pendant!
    enum Page { case fine, damaged(times: Int), lost(times: Int) }

    let engine = LimitlessFlashDrainEngine()
    private let lock = NSRecursiveLock()
    private var pages: [Int: Page]
    private let newest: Int
    private var oldest: Int
    private var serving = 0
    private var packet = 0
    private(set) var keptPages: [Int] = []
    private(set) var requests = 0
    private(set) var modes: [Bool] = []
    var onRequest: ((Int) -> Void)?

    init(_ range: ClosedRange<Int>, _ special: [Int: Page] = [:]) {
        oldest = range.lowerBound
        newest = range.upperBound
        pages = Dictionary(uniqueKeysWithValues: range.map { ($0, special[$0] ?? .fine) })
        try? FileManager.default.removeItem(at: Pendant.folder("person"))
        Pendant.current = self
        engine.onDeviceReady("AA")
    }

    func locked<T>(_ body: () -> T) -> T { lock.lock(); defer { lock.unlock() }; return body() }
    var left: [Int] { locked { pages.keys.sorted() } }
    func kept(_ page: Int) { locked { keptPages.append(page) } }

    static func folder(_ owner: String) -> URL {
        let account = SHA256.hash(data: Data(owner.utf8)).map { String(format: "%02x", $0) }.joined()
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("limitless_damaged_pages/\(account)")
    }
    static func saved(_ page: Int) -> Data? { try? Data(contentsOf: folder("person").appendingPathComponent("7_\(page).page")) }

    private static func field(_ tag: UInt8, _ value: Data) -> Data {
        Data([tag]) + LimitlessProtocol.encodeVarint(Int64(value.count)) + value
    }
    static func raw(_ page: Int, readable: Bool) -> Data {
        let frame = Data([readable ? 0xb8 : 0x00, UInt8(page)]) + Data(repeating: 0x55, count: 38)
        return Data([0x08]) + LimitlessProtocol.encodeVarint(1_797_000_000_000 + Int64(page) * 1400)
            + field(0x1a, field(0x12, field(0x12, frame)))
    }

    private func notify(_ payload: Data) {
        packet += 1
        let whole = LimitlessProtocol.encodeBleWrapper(messageIndex: packet, payload: payload)
        engine.handle(
            peripheralUuid: "AA", serviceUuid: "632de001-604c-446b-a80f-7963e950f3fb",
            characteristicUuid: "632de003-604c-446b-a80f-7963e950f3fb", value: whole)
    }

    func received(_ data: Data) {
        let payload = LimitlessProtocol.parseBlePacket(data)!.payload
        switch payload[0] {
        case 0xaa: // status
            let state = locked { () -> Data in
                Data([0x08]) + LimitlessProtocol.encodeVarint(Int64(oldest)) + Data([0x10])
                    + LimitlessProtocol.encodeVarint(Int64(pages.isEmpty ? oldest - 1 : newest)) + Data([0x18, 7, 0x20, 100, 0x28, 100])
            }
            if !locked({ pages.isEmpty }) { notify(Pendant.field(0x2a, Pendant.field(0x2a, state)) + Data(repeating: 0, count: 8)) }
        case 0x3a: // confirm
            let upTo = Int(LimitlessProtocol.decodeVarint(payload, 3).0)
            locked {
                for page in pages.keys.sorted() where page <= upTo {
                    if !keptPages.contains(page) {
                        if case .lost = pages[page]! {} else {
                            precondition(Pendant.saved(page) != nil, "page \(page) erased, but neither kept nor saved")
                        }
                    }
                    pages.removeValue(forKey: page)
                }
                oldest = max(oldest, upTo + 1)
            }
        case 0x42: // mode
            let on = payload[3] == 1
            let run = locked { () -> Int in serving += 1; modes.append(on); if on { requests += 1 }; return serving }
            if on { serve(run); onRequest?(locked { requests }) }
        default: break
        }
    }

    private func serve(_ run: Int) {
        DispatchQueue.global().async { [self] in
            for page in left {
                usleep(1000)
                lock.lock()
                defer { lock.unlock() }
                guard serving == run else { return }
                var readable = true
                switch pages[page] {
                case .none: continue
                case .lost(let times) where times > 0:
                    pages[page] = .lost(times: times - 1)
                    continue
                case .damaged(let times) where times > 0:
                    pages[page] = .damaged(times: times - 1)
                    readable = false
                default: break
                }
                notify(Pendant.field(0x12, Data([0x10, 7, 0x28]) + LimitlessProtocol.encodeVarint(Int64(page))
                    + Pendant.field(0x32, Pendant.raw(page, readable: readable))))
            }
        }
    }

    func wait(_ what: String, seconds: Double = 12, until done: () -> Bool) {
        let end = Date().addingTimeInterval(seconds)
        while !done() {
            precondition(Date() < end, "\(what): left \(left), kept \(keptPages), requests \(requests)")
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
    }
    func finish() { engine.stop("test"); RunLoop.main.run(until: Date().addingTimeInterval(0.1)) }
}

@main
struct LimitlessFlashDrainTest {
    static let always = 1_000

    static func settings(owner: String?, batch: Bool = true) {
        let config = "{\"deviceType\":\"limitless\",\"deviceId\":\"AA\","
            + "\"serviceUuid\":\"632de001-604c-446b-a80f-7963e950f3fb\","
            + "\"characteristicUuid\":\"632de003-604c-446b-a80f-7963e950f3fb\"}"
        var values: [String: Any] = ["flutter.batchModeEnabled": batch, "flutter.nativeBleStreamConfig": config]
        values["flutter.uid"] = owner ?? ""
        UserDefaults.standard.register(defaults: values)
    }

    static func main() {
        settings(owner: "person")
        run("damaged once", 10...60, [30: .damaged(times: 1)], kept: Array(10...60), saved: [], requests: 2)
        run("always damaged", 10...60, [30: .damaged(times: always)], kept: (10...60).filter { $0 != 30 }, saved: [30], requests: 4)
        run("always damaged, last page", 10...20, [20: .damaged(times: always)], kept: Array(10...19), saved: [20], requests: 4)
        run("lost on the way once", 10...60, [30: .lost(times: 1), 31: .lost(times: 1)], kept: Array(10...60), saved: [], requests: 2)
        run("never arrives", 10...60, [30: .lost(times: always)], kept: (10...60).filter { $0 != 30 }, saved: [], requests: 4)
        run("many damaged", 10...60, Dictionary(uniqueKeysWithValues: (20...50).map { ($0, .damaged(times: always)) }),
            kept: Array(10...19) + Array(51...60), saved: Array(20...50), requests: nil)

        // The link drops while the app asks again: the pages before are kept once and the limit still holds.
        var pendant = Pendant(10...40, [25: .damaged(times: always)])
        pendant.onRequest = { [unowned pendant] request in
            guard request == 3 else { return }
            pendant.engine.onDeviceDisconnected("AA")
            pendant.engine.onDeviceReady("AA")
        }
        pendant.wait("link lost") { pendant.left.isEmpty }
        precondition(pendant.keptPages == (10...40).filter { $0 != 25 }, "link lost: \(pendant.keptPages)")
        precondition(Pendant.saved(25) == Pendant.raw(25, readable: false) && pendant.requests <= 5, "\(pendant.requests)")
        pendant.finish()

        // Signed out: nowhere to keep the page, so it stays on the Pendant with everything after it.
        settings(owner: nil)
        pendant = Pendant(10...40, [25: .damaged(times: always)])
        pendant.wait("signed out") { pendant.requests >= 6 }
        precondition(pendant.left == Array(25...40) && pendant.keptPages == Array(10...24), "signed out: \(pendant.left)")
        pendant.finish()
        settings(owner: "person")

        // Transcribe Later switched off while the app asks again: the Dart side owns the mode now.
        pendant = Pendant(10...40, [25: .damaged(times: always)])
        pendant.onRequest = { if $0 == 2 { settings(owner: "person", batch: false) } }
        pendant.wait("switched off") { pendant.requests == 2 }
        RunLoop.main.run(until: Date().addingTimeInterval(1.8))
        precondition(pendant.modes == [true, false, true], "switched off: \(pendant.modes)")
        print("limitless flash drain: ok")
    }

    static func run(
        _ name: String, _ range: ClosedRange<Int>, _ special: [Int: Pendant.Page], kept: [Int], saved: [Int], requests: Int?
    ) {
        let pendant = Pendant(range, special)
        pendant.wait(name) { pendant.left.isEmpty }
        precondition(pendant.keptPages == kept, "\(name): kept \(pendant.keptPages)")
        precondition(requests == nil || pendant.requests == requests, "\(name): asked \(pendant.requests) times")
        for page in range {
            precondition(Pendant.saved(page) == (saved.contains(page) ? Pendant.raw(page, readable: false) : nil), "\(name): saved \(page)")
        }
        pendant.finish()
        print("\(name): ok")
    }
}
