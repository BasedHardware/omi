import Foundation
import XCTest

@testable import ContextApp

final class AudioMixerTests: XCTestCase {

    private final class Rig: @unchecked Sendable {
        var now = 0.0
        var output = Data()
    }

    /// While one source has not yet been declared stalled, everything the other one hears is held and
    /// then forwarded whole, oldest first.
    private func assertNothingIsLost(
        _ feed: (AudioMixer, Data) -> Void, file: StaticString = #filePath, line: UInt = #line
    ) {
        let rig = Rig()
        let mixer = AudioMixer(clock: { rig.now })
        mixer.start { rig.output.append($0) }

        var sent = Data()
        for index in 1...22 {
            let chunk = [Int16](repeating: Int16(index), count: AudioMixer.frameBytes / 2)
                .withUnsafeBufferPointer { Data(buffer: $0) }
            feed(mixer, chunk)
            sent.append(chunk)
            rig.now += 0.1
        }

        XCTAssertEqual(rig.output, sent, file: file, line: line)
    }

    func testMicrophoneIsForwardedWholeWhenTheSystemTapNeverDelivers() {
        assertNothingIsLost { $0.setMicAudio($1) }
    }

    func testSystemAudioIsForwardedWholeWhenTheMicrophoneNeverDelivers() {
        assertNothingIsLost { $0.setSystemAudio($1) }
    }
}
