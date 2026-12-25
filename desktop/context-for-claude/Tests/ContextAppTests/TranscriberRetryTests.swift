import XCTest

@testable import ContextApp

/// A window leaves the buffer before the model sees it. When the model throws, those are words
/// someone said, so they go back to the model instead of disappearing.
final class TranscriberRetryTests: XCTestCase {
    /// Half a second of tone: long enough for the model, too short for the music classifier.
    private let speech = tone(seconds: 0.5)

    func testWindowThatFailedOnceIsStillTranscribedWithItsOwnTime() async throws {
        let model = FlakyModel(failures: 1)
        let lines = Lines()
        let transcriber = Transcriber(source: .mic, recognize: { try await model.recognize($0) })
        await transcriber.setOnLine { lines.add($0, $1, $2) }
        try await transcriber.start()
        await transcriber.append(speech)
        await transcriber.finish()

        let heard = lines.all
        XCTAssertEqual(heard.map(\.text), ["We ship on Tuesday"])
        XCTAssertEqual(try XCTUnwrap(heard.first).end - (heard.first?.start ?? 0), 0.5, accuracy: 0.001)
        let sizes = await model.sizes
        XCTAssertEqual(sizes, [8000, 8000], "the retry gets the same samples")
    }

    func testWindowThatAlwaysFailsIsGivenUpAndDoesNotHoldUpTheStop() async throws {
        let model = FlakyModel(failures: .max)
        let lines = Lines()
        let transcriber = Transcriber(source: .mic, recognize: { try await model.recognize($0) })
        await transcriber.setOnLine { lines.add($0, $1, $2) }
        try await transcriber.start()
        await transcriber.append(speech)
        await transcriber.finish()

        let sizes = await model.sizes
        XCTAssertEqual(sizes.count, 3)
        XCTAssertTrue(lines.all.isEmpty)
    }

    private static func tone(seconds: Double) -> Data {
        var data = Data()
        for index in 0..<Int(seconds * 16_000) {
            let sample = Int16(8_000 * sin(Double(index) * 2 * .pi * 220 / 16_000))
            withUnsafeBytes(of: sample.littleEndian) { data.append(contentsOf: $0) }
        }
        return data
    }
}

private struct ModelBusy: Error {}

private actor FlakyModel {
    private var failures: Int
    private(set) var sizes: [Int] = []

    init(failures: Int) { self.failures = failures }

    func recognize(_ samples: [Float]) throws -> (text: String, confidence: Float, rtfx: Float) {
        sizes.append(samples.count)
        guard failures == 0 else {
            failures -= 1
            throw ModelBusy()
        }
        return ("We ship on Tuesday", 0.9, 50)
    }
}

private final class Lines: @unchecked Sendable {
    private let lock = NSLock()
    private var stored: [(text: String, start: Double, end: Double)] = []

    var all: [(text: String, start: Double, end: Double)] { lock.withLock { stored } }

    func add(_ text: String, _ start: Double, _ end: Double) {
        lock.withLock { stored.append((text, start, end)) }
    }
}
