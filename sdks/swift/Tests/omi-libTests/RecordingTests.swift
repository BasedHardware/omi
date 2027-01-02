import XCTest
import AVFoundation
@testable import omi_lib

final class RecordingTests: XCTestCase {
  private func packet(samples: Int, value: Int16) -> AudioPacket {
    let packet = AudioPacket(packetNumber: 0)
    packet.append(data: [Int16](repeating: value, count: samples).withUnsafeBytes { Data($0) })
    return packet
  }

  private func samples(at url: URL) throws -> [Int16] {
    let file = try AVAudioFile(forReading: url, commonFormat: .pcmFormatInt16, interleaved: false)
    guard file.length > 0 else { return [] }
    let buffer = try XCTUnwrap(
      AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: AVAudioFrameCount(file.length)))
    try file.read(into: buffer)
    return Array(UnsafeBufferPointer(start: buffer.int16ChannelData![0], count: Int(buffer.frameLength)))
  }

  func testRecordedAudioIsReadableWhileRecordingContinues() throws {
    let recording = Recording(filename: "\(UUID().uuidString).wav")
    XCTAssertTrue(recording.startRecording(usingCodec: PcmCodec(sampleRate: 16000)))
    defer {
      recording.closeRecording()
      try? FileManager.default.removeItem(at: recording.fileURL)
    }

    XCTAssertNil(recording.takeRecordedAudio())
    for (count, value) in [(1600, Int16(100)), (800, Int16(200))] {
      let firstURL = recording.fileURL
      recording.append(packets: [packet(samples: count, value: value)])
      let audioURL = try XCTUnwrap(recording.takeRecordedAudio())
      defer { try? FileManager.default.removeItem(at: audioURL) }

      XCTAssertEqual(try samples(at: audioURL), [Int16](repeating: value, count: count))
      XCTAssertFalse(FileManager.default.fileExists(atPath: firstURL.path))
    }
    XCTAssertNil(recording.takeRecordedAudio())
  }
}
